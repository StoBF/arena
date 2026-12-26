"""Opt-in durable execution infrastructure; CombatV2Battle remains result authority."""
from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from app.database.base import Base


def _json():
    return JSON().with_variant(JSONB(), "postgresql")


class CombatExecutionBudget(Base):
    __tablename__ = "combat_execution_budget"
    id = Column(Integer, primary_key=True)
    policy_checksum = Column(String(64), nullable=True)
    policy_json = Column(_json(), nullable=True)
    __table_args__ = (CheckConstraint("id = 1", name="ck_execution_budget_singleton"),)


class CombatExecutionJob(Base):
    __tablename__ = "combat_execution_jobs"
    job_id = Column(String(128), primary_key=True)
    battle_id = Column(BigInteger, ForeignKey("combat_v2_battles.id"), nullable=False, unique=True)
    battle_uuid = Column(String(36), nullable=False, unique=True)
    room_id = Column(Integer, ForeignKey("battle_rooms.id"), nullable=True)
    room_epoch = Column(String(36), nullable=True)
    input_checksum = Column(String(64), nullable=False)
    source_sha256 = Column(String(64), nullable=False)
    payload = Column(_json(), nullable=False)
    policy_checksum = Column(String(64), nullable=False)
    policy_json = Column(_json(), nullable=False)
    cost_class = Column(String(8), nullable=False)
    arena_key = Column(String(128), nullable=False)
    eligible_at = Column(DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()"))
    state = Column(String(24), nullable=False, server_default="QUEUED")
    status_version = Column(BigInteger, nullable=False, server_default="1")
    generation = Column(BigInteger, nullable=False, server_default="0")
    attempt_count = Column(Integer, nullable=False, server_default="0")
    owner = Column(String(128), nullable=True)
    attempt_id = Column(String(36), nullable=True)
    secret_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()"))
    queued_at = Column(DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()"))
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    heartbeat_at = Column(DateTime(timezone=True), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    prefix_json = Column(_json(), nullable=False, default=list)
    prefix_checksum = Column(String(64), nullable=False)
    artifact_checksum = Column(String(64), nullable=True)
    last_error = Column(String(128), nullable=True)
    __table_args__ = (
        CheckConstraint("cost_class IN ('light','heavy')", name="ck_execution_cost"),
        CheckConstraint("generation >= 0 AND attempt_count >= 0 AND status_version > 0", name="ck_execution_counters"),
        CheckConstraint("state IN ('QUEUED','LEASED','RUNNING','RESULT_READY','RETRY_PENDING','RECOVERY_BLOCKED','COMPLETED','TECHNICAL_CANCELLED')", name="ck_execution_state"),
        Index("ix_execution_claim", "state", "queued_at", "job_id"),
        Index("uq_execution_active_arena", "arena_key", unique=True,
              postgresql_where=text("state IN ('LEASED','RUNNING','RESULT_READY')"),
              sqlite_where=text("state IN ('LEASED','RUNNING','RESULT_READY')")),
        Index("ix_execution_pending_fifo", "queued_at", "job_id",
              postgresql_where=text("state IN ('QUEUED','RETRY_PENDING')")),
        Index("ix_execution_light_pending_fifo", "queued_at", "job_id",
              postgresql_where=text("state IN ('QUEUED','RETRY_PENDING') AND cost_class = 'light'")),
    )


class ExecutionRoomBinding(Base):
    __tablename__ = "combat_execution_room_bindings"
    room_id = Column(Integer, ForeignKey("battle_rooms.id"), primary_key=True)
    epoch = Column(String(36), nullable=False)
    policy_checksum = Column(String(64), nullable=False)
    job_id = Column(String(128), ForeignKey("combat_execution_jobs.job_id"), nullable=True, unique=True)
    admission_error_code = Column(String(128), nullable=True)


class CombatExecutionAttempt(Base):
    __tablename__ = "combat_execution_attempts"
    attempt_id = Column(String(36), primary_key=True)
    job_id = Column(String(128), ForeignKey("combat_execution_jobs.job_id"), nullable=False)
    generation = Column(BigInteger, nullable=False)
    owner = Column(String(128), nullable=False)
    state = Column(String(24), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()"))
    finished_at = Column(DateTime(timezone=True), nullable=True)
    error_code = Column(String(128), nullable=True)
    __table_args__ = (UniqueConstraint("job_id", "generation", name="uq_execution_attempt_fence"),)


class CombatExecutionArtifact(Base):
    __tablename__ = "combat_execution_artifacts"
    job_id = Column(String(128), ForeignKey("combat_execution_jobs.job_id"), primary_key=True)
    attempt_id = Column(String(36), nullable=False)
    generation = Column(BigInteger, nullable=False)
    body_checksum = Column(String(64), nullable=False)
    artifact_bytes = Column(LargeBinary, nullable=False)


class CombatExecutionOutbox(Base):
    __tablename__ = "combat_execution_outbox"
    id = Column(BigInteger, primary_key=True)
    job_id = Column(String(128), ForeignKey("combat_execution_jobs.job_id"), nullable=False, unique=True)
    payload = Column(_json(), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()"))
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    owner = Column(String(128), nullable=True)
    generation = Column(BigInteger, nullable=False, server_default="0")
    secret_hash = Column(String(64), nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
