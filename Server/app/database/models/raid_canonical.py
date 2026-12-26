"""Typed SQLAlchemy foundation for the canonical Raid V2 authority.

These models describe durable identity, snapshots, reservations, linkage and
settlement keys.  They intentionally contain no lifecycle or reward behavior;
all write routes remain disabled by the Phase 2A gate.
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Enum, ForeignKey, Integer, JSON, Numeric,
    String, Text, UniqueConstraint, CheckConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.database.models.models import Base


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _enum(enum_type):
    return Enum(enum_type, native_enum=False, length=32)


class RaidCatalogCategory(str, enum.Enum):
    SOLO = "SOLO"
    TWO_CLAN = "TWO_CLAN"
    THREE_CLAN = "THREE_CLAN"
    APEX = "APEX"


class RaidIncarnationState(str, enum.Enum):
    SCHEDULED = "SCHEDULED"
    ALIVE = "ALIVE"
    CHALLENGED = "CHALLENGED"
    DEFEATED = "DEFEATED"
    RESPAWN_PENDING = "RESPAWN_PENDING"
    CANCELLED = "CANCELLED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_TERMINAL = "FAILED_TERMINAL"
    QUARANTINED = "QUARANTINED"


class CanonicalRaidRoomState(str, enum.Enum):
    PREPARING = "PREPARING"
    LOCKED = "LOCKED"
    READY_COUNTDOWN = "READY_COUNTDOWN"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_TERMINAL = "FAILED_TERMINAL"
    QUARANTINED = "QUARANTINED"


class RaidHeroReservationState(str, enum.Enum):
    PREPARING = "PREPARING"
    LOCKED = "LOCKED"
    READY_COUNTDOWN = "READY_COUNTDOWN"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    RELEASED = "RELEASED"
    CONSUMED = "CONSUMED"
    QUARANTINED = "QUARANTINED"


class RaidOutcome(str, enum.Enum):
    RAIDERS_VICTORY = "RAIDERS_VICTORY"
    BOSS_VICTORY = "BOSS_VICTORY"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    TECHNICAL_FAILURE = "TECHNICAL_FAILURE"


class RaidCombatLinkageStatus(str, enum.Enum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_TERMINAL = "FAILED_TERMINAL"
    QUARANTINED = "QUARANTINED"


class RaidSettlementState(str, enum.Enum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_TERMINAL = "FAILED_TERMINAL"
    QUARANTINED = "QUARANTINED"


class RaidEffectType(str, enum.Enum):
    CURRENCY = "CURRENCY"
    RESOURCE = "RESOURCE"
    TICKET = "TICKET"
    PHYSICAL_ITEM = "PHYSICAL_ITEM"
    PLAYER = "PLAYER"
    CLAN = "CLAN"
    COALITION = "COALITION"
    BOSS_PROGRESS = "BOSS_PROGRESS"


class RaidEffectState(str, enum.Enum):
    PENDING = "PENDING"
    APPLIED = "APPLIED"
    FAILED = "FAILED"
    QUARANTINED = "QUARANTINED"


class RaidOutboxState(str, enum.Enum):
    PENDING = "PENDING"
    IN_FLIGHT = "IN_FLIGHT"
    DELIVERED = "DELIVERED"
    DEAD_LETTER = "DEAD_LETTER"
    QUARANTINED = "QUARANTINED"


class RaidTicketReservationState(str, enum.Enum):
    RESERVED = "RESERVED"
    CONSUMED = "CONSUMED"
    RELEASED = "RELEASED"
    QUARANTINED = "QUARANTINED"


class RaidQueueStatus(str, enum.Enum):
    NONE = "NONE"
    QUEUED = "QUEUED"
    ACTIVE_CHALLENGER = "ACTIVE_CHALLENGER"
    BLOCKED_BY_POLICY = "BLOCKED_BY_POLICY"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class RaidParticipantState(str, enum.Enum):
    ACTIVE = "ACTIVE"
    DISCONNECTED = "DISCONNECTED"
    LEFT = "LEFT"
    REMOVED = "REMOVED"
    QUARANTINED = "QUARANTINED"


class RaidParticipantRole(str, enum.Enum):
    PARTICIPANT = "PARTICIPANT"
    LEADER = "LEADER"
    CAPTAIN = "CAPTAIN"


class RaidLifecycleLeaseStatus(str, enum.Enum):
    CLAIMED = "CLAIMED"
    RELEASED = "RELEASED"
    FAILED = "FAILED"
    QUARANTINED = "QUARANTINED"


class RaidCatalogVersion(Base):
    __tablename__ = "raid_catalog_versions"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    catalog_key = Column(String(64), nullable=False)
    version = Column(Integer, nullable=False)
    is_active = Column(Boolean, nullable=False, default=False)
    policy_snapshot = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)


class RaidBossIdentity(Base):
    __tablename__ = "raid_boss_identities"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    catalog_version_id = Column(String(36), ForeignKey("raid_catalog_versions.id"), nullable=False)
    canonical_code = Column(String(64), nullable=False)
    display_name = Column(String(128), nullable=False)
    category = Column(_enum(RaidCatalogCategory), nullable=False)
    max_clans = Column(Integer, nullable=False)
    max_heroes = Column(Integer, nullable=False, default=5)
    current_level = Column(Integer, nullable=False, default=1)
    current_xp = Column(Integer, nullable=False, default=0)
    evolution_tier = Column(Integer, nullable=False, default=0)
    arena_family = Column(String(32), nullable=False)
    balance_policy_version = Column(String(64), nullable=False)
    state_version = Column(Integer, nullable=False, default=1)
    policy_snapshot = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    catalog_version = relationship("RaidCatalogVersion")


class RaidBossIncarnation(Base):
    __tablename__ = "raid_boss_incarnations"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    boss_identity_id = Column(String(36), ForeignKey("raid_boss_identities.id"), nullable=False)
    incarnation_sequence = Column(Integer, nullable=False)
    state = Column(_enum(RaidIncarnationState), nullable=False, default=RaidIncarnationState.SCHEDULED)
    spawned_at = Column(DateTime(timezone=True), nullable=True)
    challenged_at = Column(DateTime(timezone=True), nullable=True)
    defeated_at = Column(DateTime(timezone=True), nullable=True)
    respawn_at = Column(DateTime(timezone=True), nullable=True)
    deterministic_respawn_seed = Column(String(128), nullable=False)
    boss_state_snapshot = Column(JSON, nullable=False, default=dict)
    balance_policy_version = Column(String(64), nullable=False)
    arena_family = Column(String(32), nullable=False)
    state_version = Column(Integer, nullable=False, default=1)
    failure_classification = Column(String(32), nullable=True)
    current_challenge_room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    open_operation_key = Column(String(160), nullable=True)
    scheduler_lease_owner = Column(String(128), nullable=True)
    scheduler_lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    retry_count = Column(Integer, nullable=False, default=0)
    next_retry_at = Column(DateTime(timezone=True), nullable=True)


class RaidCanonicalRoom(Base):
    __tablename__ = "raid_canonical_rooms"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    legacy_room_id = Column(Integer, ForeignKey("raid_rooms.id"), nullable=True)
    incarnation_id = Column(String(36), ForeignKey("raid_boss_incarnations.id"), nullable=False)
    creator_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    raid_leader_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    room_category = Column(String(32), nullable=False)
    state = Column(_enum(CanonicalRaidRoomState), nullable=False, default=CanonicalRaidRoomState.PREPARING)
    state_version = Column(Integer, nullable=False, default=1)
    room_idempotency_key = Column(String(128), nullable=False)
    queue_position = Column(BigInteger, nullable=True)
    is_active_challenge = Column(Boolean, nullable=False, default=False)
    capacity_snapshot = Column(JSON, nullable=False, default=dict)
    clan_count_required = Column(Integer, nullable=False)
    hero_count_required = Column(Integer, nullable=False)
    preparing_expires_at = Column(DateTime(timezone=True), nullable=True)
    locked_at = Column(DateTime(timezone=True), nullable=True)
    ready_deadline = Column(DateTime(timezone=True), nullable=True)
    countdown_deadline = Column(DateTime(timezone=True), nullable=True)
    start_operation_key = Column(String(128), nullable=True)
    cancellation_reason = Column(String(512), nullable=True)
    terminal_failure_reason = Column(String(512), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    queue_status = Column(_enum(RaidQueueStatus), nullable=False, default=RaidQueueStatus.NONE)
    challenge_operation_key = Column(String(160), nullable=True)
    lock_operation_key = Column(String(160), nullable=True)
    preparing_last_activity_at = Column(DateTime(timezone=True), nullable=True)
    empty_expires_at = Column(DateTime(timezone=True), nullable=True)
    leader_disconnected_at = Column(DateTime(timezone=True), nullable=True)
    cancellation_votes_required = Column(Integer, nullable=False, default=1)
    incarnation = relationship("RaidBossIncarnation", foreign_keys=[incarnation_id])
    clans = relationship("RaidRoomClan", back_populates="room", cascade="all, delete-orphan")
    reservations = relationship("RaidHeroReservation", back_populates="room", cascade="all, delete-orphan")
    lock_snapshot = relationship("RaidRoomLockSnapshot", back_populates="room", uselist=False)
    participants = relationship("RaidRoomParticipant", back_populates="room", cascade="all, delete-orphan")


class RaidRoomClan(Base):
    __tablename__ = "raid_room_clans"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False)
    clan_id = Column(Integer, ForeignKey("clans.id"), nullable=False)
    role = Column(String(24), nullable=False, default="PARTICIPANT")
    accepted = Column(Boolean, nullable=False, default=False)
    officer_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    clan_snapshot = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    accepted_at = Column(DateTime(timezone=True), nullable=True)
    room = relationship("RaidCanonicalRoom", back_populates="clans")


class RaidHeroReservation(Base):
    __tablename__ = "raid_hero_reservations"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    hero_id = Column(Integer, ForeignKey("heroes.id"), nullable=False)
    clan_id = Column(Integer, ForeignKey("clans.id"), nullable=True)
    state = Column(_enum(RaidHeroReservationState), nullable=False, default=RaidHeroReservationState.PREPARING)
    reservation_business_key = Column(String(160), nullable=False)
    expected_hero_ownership_version = Column(Integer, nullable=True)
    reserved_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    consumed_at = Column(DateTime(timezone=True), nullable=True)
    released_at = Column(DateTime(timezone=True), nullable=True)
    release_reason = Column(String(256), nullable=True)
    terminal_at = Column(DateTime(timezone=True), nullable=True)
    room = relationship("RaidCanonicalRoom", back_populates="reservations")


class RaidRoomLockSnapshot(Base):
    __tablename__ = "raid_room_lock_snapshots"
    # Private custody evidence, never sent through the public replay payload.
    physical_sources = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=True)
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False)
    snapshot_version = Column(Integer, nullable=False, default=1)
    snapshot_checksum = Column(String(128), nullable=False)
    snapshot_json = Column(JSON, nullable=False)
    rng_seed = Column(String(128), nullable=False)
    arena_id = Column(String(64), nullable=False)
    arena_version = Column(String(32), nullable=False)
    arena_checksum = Column(String(128), nullable=False)
    contribution_policy_version = Column(String(64), nullable=False)
    reward_policy_version = Column(String(64), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    room = relationship("RaidCanonicalRoom", back_populates="lock_snapshot")


class RaidCombatLinkage(Base):
    __tablename__ = "raid_combat_linkages"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False)
    logical_operation_key = Column(String(128), nullable=False)
    combat_battle_uuid = Column(String(36), nullable=True)
    attempt_number = Column(Integer, nullable=False, default=1)
    max_attempts = Column(Integer, nullable=False, default=3)
    status = Column(_enum(RaidCombatLinkageStatus), nullable=False, default=RaidCombatLinkageStatus.PENDING)
    outcome = Column(_enum(RaidOutcome), nullable=True)
    replay_manifest_id = Column(String(36), nullable=True)
    replay_visible_to_participants_at = Column(DateTime(timezone=True), nullable=True)
    replay_visible_to_clans_at = Column(DateTime(timezone=True), nullable=True)
    replay_public_at = Column(DateTime(timezone=True), nullable=True)
    last_error_code = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class RaidContributionSnapshot(Base):
    __tablename__ = "raid_contribution_snapshots"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False)
    combat_linkage_id = Column(String(36), ForeignKey("raid_combat_linkages.id", ondelete="CASCADE"), nullable=False)
    contribution_key = Column(String(160), nullable=False)
    scope_type = Column(String(16), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    hero_id = Column(Integer, ForeignKey("heroes.id"), nullable=True)
    clan_id = Column(Integer, ForeignKey("clans.id"), nullable=True)
    policy_version = Column(String(64), nullable=False)
    score = Column(Numeric(20, 6), nullable=False, default=0)
    normalized_share = Column(Numeric(20, 12), nullable=False, default=0)
    meaningful_action = Column(Boolean, nullable=False, default=False)
    eligible = Column(Boolean, nullable=False, default=False)
    source_event_start = Column(Integer, nullable=True)
    source_event_end = Column(Integer, nullable=True)
    source_checksum = Column(String(128), nullable=True)
    component_snapshot = Column(JSON, nullable=False, default=dict)
    finalized_at = Column(DateTime(timezone=True), nullable=True)


class RaidRewardSettlement(Base):
    __tablename__ = "raid_reward_settlements"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False)
    combat_linkage_id = Column(String(36), ForeignKey("raid_combat_linkages.id"), nullable=False)
    outcome = Column(_enum(RaidOutcome), nullable=False)
    policy_version = Column(String(64), nullable=False)
    input_snapshot = Column(JSON, nullable=False)
    result_snapshot = Column(JSON, nullable=True)
    state = Column(_enum(RaidSettlementState), nullable=False, default=RaidSettlementState.PENDING)
    settlement_business_key = Column(String(160), nullable=False)
    attempt_count = Column(Integer, nullable=False, default=0)
    next_retry_at = Column(DateTime(timezone=True), nullable=True)
    lease_owner = Column(String(128), nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    terminal_reason = Column(String(512), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)


class RaidSettlementEffect(Base):
    __tablename__ = "raid_settlement_effects"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    settlement_id = Column(String(36), ForeignKey("raid_reward_settlements.id", ondelete="CASCADE"), nullable=False)
    effect_key = Column(String(192), nullable=False)
    effect_type = Column(_enum(RaidEffectType), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    clan_id = Column(Integer, ForeignKey("clans.id"), nullable=True)
    payload_snapshot = Column(JSON, nullable=False)
    physical_item_ownership_id = Column(Integer, ForeignKey("item_ownership.id", ondelete="RESTRICT"), nullable=True)
    state = Column(_enum(RaidEffectState), nullable=False, default=RaidEffectState.PENDING)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    applied_at = Column(DateTime(timezone=True), nullable=True)


class RaidOutbox(Base):
    __tablename__ = "raid_outbox"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    event_key = Column(String(192), nullable=False)
    event_type = Column(String(64), nullable=False)
    aggregate_type = Column(String(32), nullable=False)
    aggregate_id = Column(String(128), nullable=False)
    payload_snapshot = Column(JSON, nullable=False)
    state = Column(_enum(RaidOutboxState), nullable=False, default=RaidOutboxState.PENDING)
    attempt_count = Column(Integer, nullable=False, default=0)
    lease_owner = Column(String(128), nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    next_retry_at = Column(DateTime(timezone=True), nullable=True)
    dead_letter_reason = Column(String(512), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)


class RaidTicketReservation(Base):
    __tablename__ = "raid_ticket_reservations"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False)
    reservation_id = Column(String(36), ForeignKey("raid_hero_reservations.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    ticket_id = Column(Integer, nullable=True)
    reservation_business_key = Column(String(160), nullable=False)
    state = Column(_enum(RaidTicketReservationState), nullable=False, default=RaidTicketReservationState.RESERVED)
    reserved_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    consumed_at = Column(DateTime(timezone=True), nullable=True)
    released_at = Column(DateTime(timezone=True), nullable=True)
    release_reason = Column(String(256), nullable=True)


class RaidAdminAction(Base):
    __tablename__ = "raid_admin_actions"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    actor_type = Column(String(24), nullable=False)
    actor_id = Column(String(128), nullable=True)
    operation = Column(String(64), nullable=False)
    target_type = Column(String(64), nullable=False)
    target_id = Column(String(128), nullable=True)
    reason = Column(String(512), nullable=False)
    idempotency_key = Column(String(160), nullable=False)
    before_metadata = Column(JSON, nullable=True)
    after_metadata = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)


class RaidCatalogPublication(Base):
    __tablename__ = "raid_catalog_publications"
    __table_args__ = (CheckConstraint('boss_count = 9 OR (boss_count = 1 AND COALESCE(CAST(policy_snapshot AS jsonb)->\'local_profile\' = CAST(\'{"absorption": false,"boss_progression": false,"currency_rewards": false,"nonfatal": true,"permanent_death": false,"profile":"mvp_raid_nonfatal_v1","version": 1}\' AS jsonb), FALSE))', name="ck_raid_catalog_publication_boss_count"),)
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    catalog_version_id = Column(String(36), ForeignKey("raid_catalog_versions.id", ondelete="RESTRICT"), nullable=False, unique=True)
    operation_key = Column(String(160), nullable=False, unique=True)
    publisher_type = Column(String(24), nullable=False)
    publisher_id = Column(String(128), nullable=True)
    boss_count = Column(Integer, nullable=False, default=9)
    policy_snapshot = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)


class RaidRoomParticipant(Base):
    __tablename__ = "raid_room_participants"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    hero_id = Column(Integer, ForeignKey("heroes.id", ondelete="RESTRICT"), nullable=False)
    clan_id = Column(Integer, ForeignKey("clans.id", ondelete="RESTRICT"), nullable=True)
    reservation_id = Column(String(36), ForeignKey("raid_hero_reservations.id", ondelete="RESTRICT"), nullable=False, unique=True)
    role = Column(_enum(RaidParticipantRole), nullable=False, default=RaidParticipantRole.PARTICIPANT)
    participant_state = Column(_enum(RaidParticipantState), nullable=False, default=RaidParticipantState.ACTIVE)
    is_ready = Column(Boolean, nullable=False, default=False)
    readiness_state_version = Column(Integer, nullable=False, default=1)
    expected_hero_ownership_version = Column(Integer, nullable=True)
    joined_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    disconnected_at = Column(DateTime(timezone=True), nullable=True)
    removed_at = Column(DateTime(timezone=True), nullable=True)
    readiness_at = Column(DateTime(timezone=True), nullable=True)
    operation_key = Column(String(160), nullable=False, unique=True)
    room = relationship("RaidCanonicalRoom", back_populates="participants")


class RaidRoomCancellationVote(Base):
    __tablename__ = "raid_room_cancellation_votes"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    state_version = Column(Integer, nullable=False)
    vote = Column(Boolean, nullable=False)
    operation_key = Column(String(160), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)


class RaidLifecycleTransition(Base):
    __tablename__ = "raid_lifecycle_transitions"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    room_id = Column(String(36), ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=True)
    incarnation_id = Column(String(36), ForeignKey("raid_boss_incarnations.id", ondelete="CASCADE"), nullable=True)
    actor_type = Column(String(24), nullable=False)
    actor_id = Column(String(128), nullable=True)
    operation = Column(String(64), nullable=False)
    from_state = Column(String(32), nullable=True)
    to_state = Column(String(32), nullable=False)
    expected_state_version = Column(Integer, nullable=True)
    new_state_version = Column(Integer, nullable=True)
    operation_key = Column(String(160), nullable=False, unique=True)
    transition_metadata = Column("metadata", JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)


class RaidLifecycleLease(Base):
    __tablename__ = "raid_lifecycle_leases"
    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    lease_key = Column(String(192), nullable=False, unique=True)
    subject_type = Column(String(32), nullable=False)
    subject_id = Column(String(128), nullable=False)
    owner_id = Column(String(128), nullable=False)
    status = Column(_enum(RaidLifecycleLeaseStatus), nullable=False, default=RaidLifecycleLeaseStatus.CLAIMED)
    lease_expires_at = Column(DateTime(timezone=True), nullable=False)
    heartbeat_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    attempt_count = Column(Integer, nullable=False, default=0)
    next_retry_at = Column(DateTime(timezone=True), nullable=True)
    last_error_code = Column(String(96), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utc)
    released_at = Column(DateTime(timezone=True), nullable=True)


# Backward-compatible service-layer spelling used by the lifecycle contract.
# The canonical table/model name remains ``RaidCanonicalRoom``.
CanonicalRaidRoom = RaidCanonicalRoom
RaidCanonicalRoomState = CanonicalRaidRoomState
