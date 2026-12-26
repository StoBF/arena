CREATE OR REPLACE FUNCTION combat_execution_job_invariants() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prior_prefix jsonb; prior_length integer;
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
 -- JSONB array subscripting is linear in position. The old per-element
 -- NEW.prefix_json->ordinal loop was quadratic, even on heartbeat-only writes.
 IF NEW.prefix_json IS DISTINCT FROM OLD.prefix_json THEN
   IF jsonb_typeof(NEW.prefix_json) IS DISTINCT FROM 'array' THEN
     RAISE EXCEPTION 'durable execution prefix must be array' USING ERRCODE='23514';
   END IF;
   prior_length := jsonb_array_length(OLD.prefix_json);
   IF jsonb_array_length(NEW.prefix_json)<prior_length THEN
     RAISE EXCEPTION 'durable execution prefix cannot shrink' USING ERRCODE='23514';
   END IF;
   -- Expand once, retain the old-length ordered prefix, then compare once.
   -- No repeated random indexing into a large JSONB array.
   SELECT COALESCE(jsonb_agg(p.value ORDER BY p.n),'[]'::jsonb) INTO prior_prefix
     FROM jsonb_array_elements(NEW.prefix_json) WITH ORDINALITY AS p(value,n)
     WHERE p.n<=prior_length;
   IF prior_prefix IS DISTINCT FROM OLD.prefix_json THEN
     RAISE EXCEPTION 'durable execution prefix cannot change' USING ERRCODE='23514';
   END IF;
 END IF;
 RETURN NEW;
END $$;
