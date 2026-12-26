CREATE FUNCTION combat_execution_commit_fence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ctx jsonb; job combat_execution_jobs%ROWTYPE; deadline timestamptz; require_worker boolean;
BEGIN
 ctx := NULLIF(current_setting('arena.execution_fence',true),'')::jsonb;
 IF TG_TABLE_NAME='combat_execution_jobs' THEN
   job := OLD;
   deadline := OLD.lease_expires_at;
   require_worker := (NEW.state IN ('RUNNING','RESULT_READY','COMPLETED') AND OLD.state<>NEW.state)
       OR NEW.prefix_json IS DISTINCT FROM OLD.prefix_json
       OR NEW.artifact_checksum IS DISTINCT FROM OLD.artifact_checksum
       OR (OLD.state IN ('LEASED','RUNNING','RESULT_READY') AND NEW.lease_expires_at>OLD.lease_expires_at);
 ELSE
   SELECT * INTO job FROM combat_execution_jobs WHERE job_id=NEW.job_id;
   deadline := job.lease_expires_at;
   require_worker := true;
   IF NEW.generation<>job.generation OR NEW.attempt_id<>job.attempt_id THEN
     RAISE EXCEPTION 'stale execution artifact fence' USING ERRCODE='23514';
   END IF;
 END IF;
 -- A reaper/admission transaction has no worker context. It may invalidate
 -- authority, but cannot publish, extend a lease or stage producer evidence.
 IF ctx IS NULL AND NOT require_worker THEN RETURN NEW; END IF;
 IF ctx IS NULL OR ctx->>'job_id' IS DISTINCT FROM job.job_id
    OR ctx->>'owner' IS DISTINCT FROM job.owner
    OR (ctx->>'generation')::bigint IS DISTINCT FROM job.generation
    OR ctx->>'attempt_id' IS DISTINCT FROM job.attempt_id
    OR ctx->>'secret_hash' IS DISTINCT FROM job.secret_hash
    OR deadline IS NULL OR deadline<=clock_timestamp()
 THEN RAISE EXCEPTION 'stale execution fence at COMMIT' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER combat_execution_job_commit_fence
 AFTER UPDATE ON combat_execution_jobs DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION combat_execution_commit_fence();
CREATE CONSTRAINT TRIGGER combat_execution_artifact_commit_fence
 AFTER INSERT OR UPDATE ON combat_execution_artifacts DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION combat_execution_commit_fence();
