CREATE TABLE combat_execution_budget (
 id integer PRIMARY KEY CHECK (id=1)
);
INSERT INTO combat_execution_budget(id) VALUES (1);
-- statement
CREATE TABLE combat_execution_jobs (
 job_id varchar(128) PRIMARY KEY,
 battle_id bigint NOT NULL UNIQUE REFERENCES combat_v2_battles(id),
 battle_uuid varchar(36) NOT NULL UNIQUE,
 room_id integer REFERENCES battle_rooms(id), room_epoch varchar(36),
 input_checksum varchar(64) NOT NULL, source_sha256 varchar(64) NOT NULL,
 payload jsonb NOT NULL, policy_checksum varchar(64) NOT NULL, policy_json jsonb NOT NULL,
 cost_class varchar(8) NOT NULL CONSTRAINT ck_execution_cost CHECK (cost_class IN ('light','heavy')),
 state varchar(24) NOT NULL DEFAULT 'QUEUED',
 status_version bigint NOT NULL DEFAULT 1, generation bigint NOT NULL DEFAULT 0,
 attempt_count integer NOT NULL DEFAULT 0,
 owner varchar(128), attempt_id varchar(36), secret_hash varchar(64),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), queued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 lease_expires_at timestamptz, heartbeat_at timestamptz, started_at timestamptz, finished_at timestamptz,
 prefix_json jsonb NOT NULL, prefix_checksum varchar(64) NOT NULL,
 artifact_checksum varchar(64), last_error varchar(128),
 CONSTRAINT ck_execution_counters CHECK(generation>=0 AND attempt_count>=0 AND status_version>0),
 CONSTRAINT ck_execution_state CHECK(state IN ('QUEUED','LEASED','RUNNING','RESULT_READY','RETRY_PENDING','RECOVERY_BLOCKED','COMPLETED','TECHNICAL_CANCELLED'))
);
CREATE INDEX ix_execution_claim ON combat_execution_jobs(state,queued_at,job_id);
-- statement
CREATE TABLE combat_execution_room_bindings (
 room_id integer PRIMARY KEY REFERENCES battle_rooms(id),
 epoch varchar(36) NOT NULL, policy_checksum varchar(64) NOT NULL,
 job_id varchar(128) UNIQUE REFERENCES combat_execution_jobs(job_id)
);
-- statement
CREATE TABLE combat_execution_attempts (
 attempt_id varchar(36) PRIMARY KEY, job_id varchar(128) NOT NULL REFERENCES combat_execution_jobs(job_id),
 generation bigint NOT NULL, owner varchar(128) NOT NULL, state varchar(24) NOT NULL,
 started_at timestamptz NOT NULL DEFAULT clock_timestamp(), finished_at timestamptz, error_code varchar(128),
 CONSTRAINT uq_execution_attempt_fence UNIQUE(job_id,generation)
);
-- statement
CREATE TABLE combat_execution_artifacts (
 job_id varchar(128) PRIMARY KEY REFERENCES combat_execution_jobs(job_id),
 attempt_id varchar(36) NOT NULL, generation bigint NOT NULL,
 body_checksum varchar(64) NOT NULL, artifact_bytes bytea NOT NULL
);
-- statement
CREATE TABLE combat_execution_outbox (
 id bigserial PRIMARY KEY, job_id varchar(128) NOT NULL UNIQUE REFERENCES combat_execution_jobs(job_id),
 payload jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(), delivered_at timestamptz,
 owner varchar(128), generation bigint NOT NULL DEFAULT 0, secret_hash varchar(64), lease_expires_at timestamptz
);
