-- No account, enrollment, historical battle or existing profile is inferred.
CREATE TABLE training_offers (
 id varchar(36) PRIMARY KEY,
 owner_id integer NOT NULL REFERENCES users(id),
 hero_id integer NOT NULL,
 owner_epoch bigint NOT NULL,
 fingerprint varchar(64) NOT NULL,
 issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 FOREIGN KEY(hero_id,owner_epoch) REFERENCES hero_owner_history(hero_id,owner_epoch),
 CHECK (expires_at > issued_at)
);
-- statement
CREATE INDEX training_offer_owner ON training_offers(owner_id,hero_id,expires_at DESC);
-- statement
CREATE TABLE training_sessions (
 id varchar(36) PRIMARY KEY,
 operation_id varchar(36) NOT NULL UNIQUE,
 offer_id varchar(36) NOT NULL UNIQUE REFERENCES training_offers(id),
 owner_id integer NOT NULL REFERENCES users(id),
 hero_id integer NOT NULL, owner_epoch bigint NOT NULL,
 intent_id varchar(128) NOT NULL, fingerprint varchar(64) NOT NULL,
 state text NOT NULL DEFAULT 'QUEUED' CHECK (state IN ('QUEUED','LEASED','RUNNING','COMPLETED','FAILED','CANCELLED')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 queued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 first_started_at timestamptz, started_at timestamptz, finished_at timestamptz,
 generation integer NOT NULL DEFAULT 0 CHECK (generation>=0),
 attempt_id varchar(36), worker_id text, lease_expires_at timestamptz, heartbeat_at timestamptz,
 process_pid integer, process_created_at timestamptz, process_host text,
 block_index integer NOT NULL DEFAULT 0 CHECK (block_index BETWEEN 0 AND 128),
 attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
 input_json jsonb NOT NULL, continuation jsonb, last_error text, report jsonb,
 UNIQUE(owner_id,intent_id),
 FOREIGN KEY(operation_id,owner_id) REFERENCES service_deliveries(id,account_id),
 FOREIGN KEY(hero_id,owner_epoch) REFERENCES hero_owner_history(hero_id,owner_epoch),
 CHECK ((state IN ('COMPLETED','FAILED','CANCELLED'))=(finished_at IS NOT NULL)),
 CHECK (state NOT IN ('LEASED','RUNNING') OR (attempt_id IS NOT NULL AND worker_id IS NOT NULL AND lease_expires_at IS NOT NULL)),
 CHECK (state<>'RUNNING' OR (process_pid>0 AND process_pid IS NOT NULL AND process_host IS NOT NULL
           AND process_created_at IS NOT NULL AND first_started_at IS NOT NULL)),
 CHECK (state<>'CANCELLED' OR first_started_at IS NULL),
 CHECK (state<>'COMPLETED' OR (report IS NOT NULL AND first_started_at IS NOT NULL))
);
-- statement
CREATE UNIQUE INDEX one_lesson_per_account ON training_sessions(owner_id) WHERE finished_at IS NULL;
-- statement
CREATE UNIQUE INDEX one_heavy_lesson ON training_sessions((true)) WHERE state IN ('LEASED','RUNNING');
-- statement
CREATE INDEX training_fifo ON training_sessions(queued_at,id) WHERE state='QUEUED';
-- statement
CREATE TABLE training_blocks (
 session_id varchar(36) NOT NULL REFERENCES training_sessions(id),
 block_index integer NOT NULL CHECK(block_index>=0),
 generation integer NOT NULL, attempt_id varchar(36) NOT NULL,
 input_digest varchar(64) NOT NULL, output_digest varchar(64) NOT NULL,
 result jsonb NOT NULL, finished_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(session_id,block_index), UNIQUE(session_id,generation)
);
-- statement
CREATE TABLE hero_policy_versions (
 hero_id integer NOT NULL, revision integer NOT NULL CHECK(revision>0), parent_revision integer NOT NULL,
 owner_epoch bigint NOT NULL, session_id varchar(36) NOT NULL UNIQUE REFERENCES training_sessions(id),
 capability text NOT NULL CHECK (capability='active_dodge'), semantic_major integer NOT NULL CHECK(semantic_major=1),
 feature_schema text NOT NULL, method text NOT NULL, inputs_digest varchar(64) NOT NULL,
 compatibility text NOT NULL, artifact jsonb NOT NULL, measurements jsonb NOT NULL,
 approved boolean NOT NULL, checksum varchar(64) NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(hero_id,revision), FOREIGN KEY(hero_id,owner_epoch) REFERENCES hero_owner_history(hero_id,owner_epoch),
 CHECK(parent_revision>=0 AND parent_revision<revision)
);
-- statement
CREATE TABLE hero_progress (
 hero_id integer PRIMARY KEY REFERENCES heroes(id),
 last_applied bigint NOT NULL DEFAULT 0 CHECK(last_applied>=0),
 battle_xp bigint NOT NULL DEFAULT 0 CHECK (battle_xp>=0),
 mastery integer NOT NULL DEFAULT 0 CHECK (mastery BETWEEN 0 AND 10000),
 samples bigint NOT NULL DEFAULT 0 CHECK(samples>=0),
 policy_revision integer NOT NULL DEFAULT 0 CHECK(policy_revision>=0)
);
-- statement
CREATE TABLE hero_progress_events (
 hero_id integer NOT NULL, seq bigint NOT NULL CHECK(seq>0),
 kind text NOT NULL CHECK(kind IN ('lesson','duel','selection')),
 effect_id varchar(160) NOT NULL, owner_id integer NOT NULL REFERENCES users(id), owner_epoch bigint NOT NULL,
 opponent_id integer, battle_xp integer NOT NULL DEFAULT 0 CHECK(battle_xp BETWEEN 0 AND 100),
 mastery integer NOT NULL DEFAULT 0 CHECK(mastery BETWEEN 0 AND 100),
 samples integer NOT NULL DEFAULT 0 CHECK(samples>=0),
 revision integer NOT NULL CHECK(revision>=0), evidence jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(hero_id,seq), UNIQUE(hero_id,kind,effect_id),
 FOREIGN KEY(hero_id,owner_epoch) REFERENCES hero_owner_history(hero_id,owner_epoch),
 CHECK(kind='duel' OR (battle_xp=0 AND opponent_id IS NULL)),
 CHECK(kind='lesson' OR mastery=0)
);
-- statement
CREATE INDEX progress_repeat_opponent ON hero_progress_events(hero_id,opponent_id,created_at)
 WHERE kind='duel' AND battle_xp>0;
-- statement
CREATE TRIGGER immutable_training_block BEFORE UPDATE OR DELETE ON training_blocks
 FOR EACH ROW EXECUTE FUNCTION arena_immutable_evidence();
-- statement
CREATE TRIGGER immutable_hero_policy BEFORE UPDATE OR DELETE ON hero_policy_versions
 FOR EACH ROW EXECUTE FUNCTION arena_immutable_evidence();
-- statement
CREATE TRIGGER immutable_progress_event BEFORE UPDATE OR DELETE ON hero_progress_events
 FOR EACH ROW EXECUTE FUNCTION arena_immutable_evidence();
-- statement
CREATE FUNCTION arena_training_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' OR OLD.finished_at IS NOT NULL OR
    (NEW.id,NEW.operation_id,NEW.offer_id,NEW.owner_id,NEW.hero_id,NEW.owner_epoch,NEW.intent_id,
     NEW.fingerprint,NEW.created_at,NEW.input_json)
    IS DISTINCT FROM
    (OLD.id,OLD.operation_id,OLD.offer_id,OLD.owner_id,OLD.hero_id,OLD.owner_epoch,OLD.intent_id,
     OLD.fingerprint,OLD.created_at,OLD.input_json)
    OR (OLD.first_started_at IS NOT NULL AND NEW.first_started_at IS DISTINCT FROM OLD.first_started_at)
    OR NEW.block_index NOT BETWEEN OLD.block_index AND OLD.block_index+1
    OR NOT (
      (OLD.state='QUEUED' AND NEW.state='LEASED' AND NEW.generation=OLD.generation+1)
      OR (OLD.state='QUEUED' AND NEW.state IN ('CANCELLED','FAILED') AND NEW.generation=OLD.generation)
      OR (OLD.state IN ('LEASED','RUNNING') AND NEW.generation=OLD.generation AND
          (NEW.state IN ('FAILED','QUEUED') OR
           (NEW.state='COMPLETED' AND OLD.state='RUNNING') OR
           (NEW.state='RUNNING' AND NEW.attempt_id=OLD.attempt_id AND NEW.worker_id=OLD.worker_id))))
 THEN RAISE EXCEPTION 'TRAINING_TRANSITION_INVALID' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
-- statement
CREATE TRIGGER training_transition BEFORE UPDATE OR DELETE ON training_sessions
 FOR EACH ROW EXECUTE FUNCTION arena_training_transition();
-- statement
CREATE FUNCTION arena_training_commit() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE fence jsonb; recovery boolean;
BEGIN
 IF OLD.state IN ('LEASED','RUNNING') THEN
   fence:=NULLIF(current_setting('arena.training_fence',true),'')::jsonb;
   recovery:=coalesce((fence->>'recovery')::boolean,false);
   IF (fence->>'id',fence->>'generation',fence->>'attempt_id',fence->>'worker_id')
       IS DISTINCT FROM (OLD.id::text,OLD.generation::text,OLD.attempt_id::text,OLD.worker_id)
      OR (NOT recovery AND OLD.lease_expires_at<=clock_timestamp())
      OR (recovery AND (OLD.lease_expires_at>clock_timestamp() OR NEW.state NOT IN ('QUEUED','FAILED')
                       OR NEW.block_index<>OLD.block_index))
   THEN RAISE EXCEPTION 'STALE_TRAINING_FENCE' USING ERRCODE='23514'; END IF;
 END IF;
 IF NEW.state IN ('LEASED','RUNNING') AND NEW.lease_expires_at<=clock_timestamp()
 THEN RAISE EXCEPTION 'TRAINING_LEASE_EXPIRED' USING ERRCODE='23514'; END IF;
 IF EXISTS (SELECT FROM training_reconciliation WHERE id=NEW.id)
 THEN RAISE EXCEPTION 'TRAINING_RECONCILIATION_REQUIRED' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
-- statement
CREATE VIEW training_reconciliation AS
SELECT t.id,t.state,t.hero_id,t.generation,t.block_index FROM training_sessions t
JOIN service_deliveries d ON d.id=t.operation_id
JOIN training_offers o ON o.id=t.offer_id
LEFT JOIN introductory_claims i ON i.operation_id=t.operation_id
WHERE (d.hero_id,d.owner_epoch,d.action,d.account_id) IS DISTINCT FROM (t.hero_id,t.owner_epoch,'intro'::text,t.owner_id)
   OR (o.hero_id,o.owner_epoch,o.owner_id) IS DISTINCT FROM (t.hero_id,t.owner_epoch,t.owner_id)
   OR i.state IS DISTINCT FROM CASE t.state WHEN 'COMPLETED' THEN 'CONSUMED'
                               WHEN 'CANCELLED' THEN 'RELEASED' WHEN 'FAILED' THEN 'RELEASED' ELSE 'HELD' END
   OR d.state IS DISTINCT FROM CASE t.state WHEN 'COMPLETED' THEN 'DELIVERED'
      WHEN 'FAILED' THEN 'FAILED' WHEN 'CANCELLED' THEN 'CANCELLED'
      ELSE CASE WHEN t.first_started_at IS NULL THEN 'HELD' ELSE 'STARTED' END END
   OR t.block_index<>(SELECT count(*) FROM training_blocks b WHERE b.session_id=t.id)
   OR ((t.state='COMPLETED') IS DISTINCT FROM EXISTS
         (SELECT FROM hero_progress_events e WHERE e.kind='lesson' AND e.effect_id=t.id AND e.hero_id=t.hero_id));
-- statement
CREATE CONSTRAINT TRIGGER training_commit_fence AFTER INSERT OR UPDATE ON training_sessions
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_training_commit();
-- statement
CREATE FUNCTION arena_training_block() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM training_sessions t WHERE t.id=NEW.session_id AND t.state='RUNNING'
        AND t.block_index=NEW.block_index AND t.generation=NEW.generation AND t.attempt_id=NEW.attempt_id
        AND t.lease_expires_at>clock_timestamp() FOR UPDATE)
 THEN RAISE EXCEPTION 'STALE_TRAINING_BLOCK' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
-- statement
CREATE TRIGGER training_block_proof BEFORE INSERT ON training_blocks FOR EACH ROW EXECUTE FUNCTION arena_training_block();
-- statement
CREATE VIEW hero_progress_reconciliation AS
WITH totals AS (
 SELECT hero_id, count(*) n, max(seq) last_seq, sum(battle_xp) xp, sum(mastery) mastery, sum(samples) samples
 FROM hero_progress_events GROUP BY hero_id
)
SELECT coalesce(p.hero_id,t.hero_id) hero_id,p.last_applied,t.last_seq
FROM hero_progress p FULL JOIN totals t ON p.hero_id=t.hero_id
WHERE p.hero_id IS NULL OR (p.last_applied,p.last_applied,p.battle_xp,p.mastery,p.samples)
 IS DISTINCT FROM (coalesce(t.n,0),coalesce(t.last_seq,0),coalesce(t.xp,0),coalesce(t.mastery,0),coalesce(t.samples,0))
 OR (p.policy_revision<>0 AND NOT EXISTS(SELECT FROM hero_policy_versions v
     WHERE v.hero_id=p.hero_id AND v.revision=p.policy_revision AND v.approved))
 OR (p.last_applied>0 AND NOT EXISTS(SELECT FROM hero_progress_events e
     WHERE e.hero_id=p.hero_id AND e.seq=p.last_applied AND e.revision=p.policy_revision));
-- statement
CREATE FUNCTION arena_check_hero_progress() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF EXISTS(SELECT FROM hero_progress_reconciliation WHERE hero_id=NEW.hero_id)
 THEN RAISE EXCEPTION 'PROGRESS_RECONCILIATION_REQUIRED' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
-- statement
CREATE CONSTRAINT TRIGGER progress_event_check AFTER INSERT ON hero_progress_events
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_check_hero_progress();
-- statement
CREATE CONSTRAINT TRIGGER progress_projection_check AFTER INSERT OR UPDATE ON hero_progress
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION arena_check_hero_progress();
