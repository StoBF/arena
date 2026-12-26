"""Additive Combat V2 persistence models."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from app.database.base import Base
from app.core.time import utcnow_naive as _utcnow


def _json_payload_type():
    return JSON().with_variant(JSONB(), "postgresql")


def _bigint_type():
    return BigInteger().with_variant(Integer(), "sqlite")


class CombatV2Battle(Base):
    """Authoritative prepared/completed battle row for Combat V2."""

    __tablename__ = "combat_v2_battles"

    id = Column(_bigint_type(), primary_key=True)
    battle_uuid = Column(String(36), nullable=False, unique=True, index=True)
    room_id = Column(Integer, nullable=True, index=True)
    mode = Column(String(32), nullable=False, index=True)
    arena_id = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False, default="prepared", index=True)
    sim_version = Column(String(32), nullable=False)
    # ``sim_version`` is retained for diagnostics/backward compatibility;
    # engine_version is the explicit compatibility diagnostic and is never
    # used as deterministic identity material.
    engine_version = Column(String(64), nullable=False, default="combat-v2")
    event_schema_version = Column(Integer, nullable=False, default=1)
    replay_schema_version = Column(Integer, nullable=False, default=1)
    checkpoint_schema_version = Column(Integer, nullable=False, default=1)
    arena_schema_version = Column(Integer, nullable=False, default=1)
    arena_checksum = Column(String(80), nullable=False, default="")
    tick_rate = Column(Integer, nullable=False, default=10)
    seed_fingerprint = Column(String(64), nullable=False)
    snapshot_checksum = Column(String(64), nullable=False, index=True)
    winner_team = Column(String(8), nullable=True)
    total_ticks = Column(Integer, nullable=False, default=0)
    total_events = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    summary_json = Column(_json_payload_type(), nullable=False, default=dict)

    participants = relationship(
        "CombatV2BattleParticipant",
        back_populates="battle",
        cascade="all, delete-orphan",
        order_by="CombatV2BattleParticipant.id",
    )
    events = relationship(
        "CombatV2BattleEvent",
        back_populates="battle",
        cascade="all, delete-orphan",
        order_by="CombatV2BattleEvent.seq",
    )
    checkpoints = relationship(
        "CombatV2BattleCheckpoint",
        back_populates="battle",
        cascade="all, delete-orphan",
        order_by="CombatV2BattleCheckpoint.tick",
    )
    manifest = relationship(
        "CombatV2ReplayManifest",
        back_populates="battle",
        cascade="all, delete-orphan",
        uselist=False,
    )


class CombatV2BattleParticipant(Base):
    """Immutable participant snapshot persisted per battle."""

    __tablename__ = "combat_v2_battle_participants"

    id = Column(_bigint_type(), primary_key=True)
    battle_id = Column(
        _bigint_type(),
        ForeignKey("combat_v2_battles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    combatant_id = Column(String(64), nullable=False)
    hero_id = Column(Integer, nullable=False, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    team_id = Column(String(1), nullable=False, index=True)
    slot_index = Column(Integer, nullable=False)
    display_name = Column(String(120), nullable=False)
    primary_role = Column(String(32), nullable=False)
    secondary_role = Column(String(32), nullable=True)
    spawn_x_cm = Column(Integer, nullable=False)
    spawn_z_cm = Column(Integer, nullable=False)
    spawn_facing_deg = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    snapshot_json = Column(_json_payload_type(), nullable=False, default=dict)

    battle = relationship("CombatV2Battle", back_populates="participants")

    __table_args__ = (
        UniqueConstraint("battle_id", "combatant_id", name="uq_combat_v2_battle_combatant"),
        Index("ix_combat_v2_participants_battle_team_slot", "battle_id", "team_id", "slot_index"),
        Index("ix_combat_v2_participants_battle_hero", "battle_id", "hero_id"),
    )


class CombatV2BattleEvent(Base):
    """Append-only authoritative event stream row."""

    __tablename__ = "combat_v2_battle_events"

    id = Column(_bigint_type(), primary_key=True)
    battle_id = Column(
        _bigint_type(),
        ForeignKey("combat_v2_battles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seq = Column(_bigint_type(), nullable=False)
    tick = Column(Integer, nullable=False, index=True)
    time_ms = Column(Integer, nullable=False, default=0)
    phase = Column(String(24), nullable=False)
    event_type = Column(String(40), nullable=False, index=True)
    event_schema_version = Column(Integer, nullable=False, default=1)
    actor_combatant_id = Column(String(64), nullable=True, index=True)
    primary_target_combatant_id = Column(String(64), nullable=True, index=True)
    position_x_cm = Column(Integer, nullable=True)
    position_z_cm = Column(Integer, nullable=True)
    facing_deg = Column(Integer, nullable=True)
    importance = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    target_ids_json = Column(_json_payload_type(), nullable=False, default=list)
    cinematic_tags_json = Column(_json_payload_type(), nullable=False, default=list)
    presentation_hints_json = Column(_json_payload_type(), nullable=False, default=dict)
    payload_json = Column(_json_payload_type(), nullable=False, default=dict)

    battle = relationship("CombatV2Battle", back_populates="events")

    __table_args__ = (
        UniqueConstraint("battle_id", "seq", name="uq_combat_v2_battle_seq"),
        Index("ix_combat_v2_events_battle_tick_seq", "battle_id", "tick", "seq"),
        Index("ix_combat_v2_events_battle_type_tick", "battle_id", "event_type", "tick"),
    )


class CombatV2BattleCheckpoint(Base):
    """Deterministic replay/resume checkpoint row."""

    __tablename__ = "combat_v2_battle_checkpoints"

    id = Column(_bigint_type(), primary_key=True)
    battle_id = Column(
        _bigint_type(),
        ForeignKey("combat_v2_battles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tick = Column(Integer, nullable=False)
    seq_after = Column(_bigint_type(), nullable=False, default=0)
    checkpoint_schema_version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    combatant_states_json = Column(_json_payload_type(), nullable=False, default=list)
    arena_state_json = Column(_json_payload_type(), nullable=False, default=dict)
    metadata_json = Column(_json_payload_type(), nullable=False, default=dict)

    battle = relationship("CombatV2Battle", back_populates="checkpoints")

    __table_args__ = (
        UniqueConstraint("battle_id", "tick", name="uq_combat_v2_battle_checkpoint_tick"),
        Index("ix_combat_v2_checkpoints_battle_seq_after", "battle_id", "seq_after"),
    )


class CombatV2ReplayManifest(Base):
    """Persisted replay manifest plus authoritative initial-state payload."""

    __tablename__ = "combat_v2_replay_manifests"

    id = Column(_bigint_type(), primary_key=True)
    battle_id = Column(
        _bigint_type(),
        ForeignKey("combat_v2_battles.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    battle_uuid = Column(String(36), nullable=False, index=True)
    room_id = Column(Integer, nullable=True, index=True)
    schema_version = Column(Integer, nullable=False, default=1)
    replay_schema_version = Column(Integer, nullable=False, default=1)
    event_schema_version = Column(Integer, nullable=False, default=1)
    checkpoint_schema_version = Column(Integer, nullable=False, default=1)
    engine_version = Column(String(64), nullable=False, default="combat-v2")
    arena_schema_version = Column(Integer, nullable=False, default=1)
    arena_checksum = Column(String(80), nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)
    initial_state_json = Column(_json_payload_type(), nullable=False, default=dict)
    manifest_json = Column(_json_payload_type(), nullable=False, default=dict)
    presentation_defaults_json = Column(_json_payload_type(), nullable=False, default=dict)

    battle = relationship("CombatV2Battle", back_populates="manifest")
