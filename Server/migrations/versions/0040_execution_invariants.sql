ALTER TABLE combat_execution_budget ADD COLUMN policy_checksum varchar(64), ADD COLUMN policy_json jsonb;
-- statement
CREATE FUNCTION combat_execution_job_invariants() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (NEW.job_id,NEW.battle_id,NEW.battle_uuid,NEW.room_id,NEW.room_epoch,NEW.input_checksum,
     NEW.source_sha256,NEW.payload,NEW.policy_checksum,NEW.policy_json,NEW.cost_class,NEW.created_at)
    IS DISTINCT FROM
    (OLD.job_id,OLD.battle_id,OLD.battle_uuid,OLD.room_id,OLD.room_epoch,OLD.input_checksum,
     OLD.source_sha256,OLD.payload,OLD.policy_checksum,OLD.policy_json,OLD.cost_class,OLD.created_at)
 THEN RAISE EXCEPTION 'immutable execution identity' USING ERRCODE='23514'; END IF;
 IF NEW.generation<OLD.generation OR NEW.attempt_count<OLD.attempt_count OR NEW.status_version<OLD.status_version
 THEN RAISE EXCEPTION 'execution counters cannot rewind' USING ERRCODE='23514'; END IF;
 IF OLD.state IN ('COMPLETED','TECHNICAL_CANCELLED') AND NEW IS DISTINCT FROM OLD
 THEN RAISE EXCEPTION 'execution terminal cannot change' USING ERRCODE='23514'; END IF;
 IF OLD.artifact_checksum IS NOT NULL AND NEW.artifact_checksum IS DISTINCT FROM OLD.artifact_checksum
 THEN RAISE EXCEPTION 'execution result commitment cannot change' USING ERRCODE='23514'; END IF;
 IF jsonb_typeof(NEW.prefix_json) IS DISTINCT FROM 'array' OR
    jsonb_array_length(NEW.prefix_json)<jsonb_array_length(OLD.prefix_json) OR EXISTS(
       SELECT 1 FROM jsonb_array_elements(OLD.prefix_json) WITH ORDINALITY AS p(value,n)
       WHERE NEW.prefix_json -> ((p.n-1)::integer) IS DISTINCT FROM p.value)
 THEN RAISE EXCEPTION 'durable execution prefix cannot change' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER combat_execution_job_invariants BEFORE UPDATE ON combat_execution_jobs
 FOR EACH ROW EXECUTE FUNCTION combat_execution_job_invariants();
-- statement
CREATE FUNCTION combat_execution_artifact_invariants() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.job_id IS DISTINCT FROM OLD.job_id OR NEW.body_checksum IS DISTINCT FROM OLD.body_checksum
 THEN RAISE EXCEPTION 'execution artifact identity cannot change' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER combat_execution_artifact_invariants BEFORE UPDATE ON combat_execution_artifacts
 FOR EACH ROW EXECUTE FUNCTION combat_execution_artifact_invariants();
-- statement
CREATE FUNCTION combat_execution_outbox_invariants() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (NEW.id,NEW.job_id,NEW.payload,NEW.created_at) IS DISTINCT FROM (OLD.id,OLD.job_id,OLD.payload,OLD.created_at)
    OR NEW.generation<OLD.generation
 THEN RAISE EXCEPTION 'execution outbox identity cannot change' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER combat_execution_outbox_invariants BEFORE UPDATE ON combat_execution_outbox
 FOR EACH ROW EXECUTE FUNCTION combat_execution_outbox_invariants();
