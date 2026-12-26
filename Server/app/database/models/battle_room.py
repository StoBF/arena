"""
Tactical battle-planning room system.

Flow:
  1. POST /battle/room/create  → BattleRoom (status=waiting)
  2. POST /battle/room/join    → sets team_b_ids, status=planning
  3. WS  /ws/battle/{room_id} → real-time order sync
  4. POST /battle/room/order   → HeroOrder upsert
  5. POST /battle/room/ready   → player marks ready; auto-simulate when all ready
  6. GET  /battle/room/{id}/result → BattleResult

Stances: attack | defense | control | support | intercept | reserve
"""
from __future__ import annotations

import enum

from sqlalchemy import (
    Column, Integer, String, JSON, DateTime, Boolean,
    ForeignKey, Enum as SAEnum, Text, UniqueConstraint, Index, CheckConstraint,
)
from sqlalchemy.orm import relationship

from app.core.time import utcnow_naive as utcnow
from app.database.base import Base


class BattleRoomStatus(str, enum.Enum):
    waiting   = "waiting"
    planning  = "planning"
    simulating = "simulating"
    completed = "completed"
    cancelled = "cancelled"


class BattleRoomMode(str, enum.Enum):
    """
    Canonical authoritative room mode for tactical PvP rooms.

    Stored values match the stable API contract (snake_case), not legacy shorthands.

    IMPORTANT: This field must be stable and never inferred from roster contents.
    """

    one_v_one = "one_v_one"
    five_v_five = "five_v_five"


class HeroStance(str, enum.Enum):
    attack    = "attack"
    defense   = "defense"
    control   = "control"
    support   = "support"
    intercept = "intercept"
    reserve   = "reserve"


class BattleRoom(Base):
    """
    A tactical battle room that holds two teams and their pre-battle plans.
    """
    __tablename__ = "battle_rooms"

    id              = Column(Integer, primary_key=True, index=True)
    creator_id      = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    mode            = Column(
        SAEnum(BattleRoomMode, name="tactical_battle_room_mode"),
        nullable=False,
        default=BattleRoomMode.one_v_one,
        index=True,
    )
    status          = Column(SAEnum(BattleRoomStatus, name="battle_room_status"),
                             nullable=False, default=BattleRoomStatus.waiting)

    state_version = Column(Integer, nullable=False, default=1, server_default="1")
    __mapper_args__ = {"version_id_col": state_version}

    # Team A = creator's side, Team B = opponent's side (player user ids)
    team_a_ids      = Column(JSON, nullable=False, default=list)   # [user_id, ...]
    team_b_ids      = Column(JSON, nullable=False, default=list)
    # Hero ids participating in combat (parallel to team_a_ids / team_b_ids by slot owner)
    team_a_hero_ids = Column(JSON, nullable=False, default=list)
    team_b_hero_ids = Column(JSON, nullable=False, default=list)

    # Server-side planning phase deadline (UTC); when reached, battle auto-starts.
    planning_ends_at = Column(DateTime, nullable=True)

    # Shared team directives (set by each team captain)
    team_a_directives = Column(JSON, nullable=False, default=dict)
    team_b_directives = Column(JSON, nullable=False, default=dict)

    # Governance MVP: captain + plan version + optional pending proposal (non-captain draft)
    team_a_captain_user_id = Column(Integer, nullable=True)
    team_b_captain_user_id = Column(Integer, nullable=True)
    team_a_plan_version = Column(Integer, nullable=False, default=1)
    team_b_plan_version = Column(Integer, nullable=False, default=1)
    team_a_directive_proposal = Column(JSON, nullable=True)
    team_b_directive_proposal = Column(JSON, nullable=True)

    # Which users have pressed "ready"
    ready_a         = Column(JSON, nullable=False, default=list)   # [user_id, ...]
    ready_b         = Column(JSON, nullable=False, default=list)

    created_at      = Column(DateTime, default=utcnow, nullable=False)
    started_at      = Column(DateTime, nullable=True)
    finished_at     = Column(DateTime, nullable=True)

    orders          = relationship("HeroOrder", back_populates="room",
                                   cascade="all, delete-orphan")
    result          = relationship("BattleResult", back_populates="room",
                                   uselist=False, cascade="all, delete-orphan")
    chat_messages   = relationship("TacticalRoomChatMessage", back_populates="room",
                                   cascade="all, delete-orphan")


class HeroOrder(Base):
    """
    Tactical order assigned to a single hero before battle.
    Each player sets one order per hero they control.
    """
    __tablename__ = "hero_orders"

    id               = Column(Integer, primary_key=True, index=True)
    room_id          = Column(Integer, ForeignKey("battle_rooms.id", ondelete="CASCADE"),
                               nullable=False, index=True)
    user_id          = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    hero_id          = Column(Integer, ForeignKey("heroes.id", ondelete="CASCADE"), nullable=False)

    # Tactical plan
    stance           = Column(SAEnum(HeroStance, name="hero_stance"),
                               nullable=False, default=HeroStance.attack)
    primary_action   = Column(String(64),  nullable=False, default="basic_attack")
    primary_target   = Column(String(128), nullable=True)   # hero_id or targeting rule
    fallback_rule    = Column(String(256), nullable=True)
    reactive_trigger = Column(String(256), nullable=True)

    room  = relationship("BattleRoom", back_populates="orders")


class BattleResult(Base):
    """
    Outcome of a simulated battle room.
    Rewards JSON holds per-player distributions.
    """
    __tablename__ = "battle_results"

    id             = Column(Integer, primary_key=True, index=True)
    room_id        = Column(Integer, ForeignKey("battle_rooms.id", ondelete="CASCADE"),
                             nullable=False, unique=True)

    winner_team    = Column(String(8), nullable=True)    # "a" | "b" | "draw"
    battle_log     = Column(JSON, nullable=False, default=list)
    # MVP tactical debrief: phase recaps, tagged timeline, narrative (see domain/tactical_recap.py)
    tactical_recap = Column(JSON, nullable=True)
    rewards        = Column(JSON, nullable=False, default=dict)   # {user_id: {currency, resources}}
    created_at     = Column(DateTime, default=utcnow, nullable=False)

    room = relationship("BattleRoom", back_populates="result")


class HeroPairTrust(Base):
    """
    Persistent trust between two heroes (unordered pair: ``hero_a_id < hero_b_id``).

    Gained when both fight on the same team in a completed PvP room; consumed by
    ``BattleSimulator`` for coordination-only modifiers (no raw damage stat buff).
    """
    __tablename__ = "hero_pair_trust"

    id = Column(Integer, primary_key=True, autoincrement=True)
    hero_a_id = Column(Integer, ForeignKey("heroes.id", ondelete="CASCADE"), nullable=False, index=True)
    hero_b_id = Column(Integer, ForeignKey("heroes.id", ondelete="CASCADE"), nullable=False, index=True)
    trust_points = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("hero_a_id", "hero_b_id", name="uq_hero_pair_trust_ab"),
        CheckConstraint("hero_a_id < hero_b_id", name="ck_hero_pair_trust_order"),
    )


class TeamPlanningChatMessage(Base):
    """
    Team-scoped planning chat (team A / team B channels). Persisted per room.
    Invariants enforced in router: caller must be on the same team as ``team``.
    """
    __tablename__ = "team_planning_chat_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    room_id = Column(Integer, ForeignKey("battle_rooms.id", ondelete="CASCADE"), nullable=False, index=True)
    team = Column(String(1), nullable=False)  # "a" or "b"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    body = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_team_planning_chat_room_team_created", "room_id", "team", "created_at"),
    )


class TacticalRoomChatMessage(Base):
    """
    Persisted whole-room tactical chat.

    This is the canonical chat table for ``/battle/room`` tactical rooms. Team-scoped
    planning chat remains in ``TeamPlanningChatMessage``.
    """
    __tablename__ = "tactical_room_chat_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    room_id = Column(Integer, ForeignKey("battle_rooms.id", ondelete="CASCADE"), nullable=False, index=True)
    sender_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    sender_name = Column(String(128), nullable=False, default="")
    channel_scope = Column(String(16), nullable=False, default="room")
    body = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    room = relationship("BattleRoom", back_populates="chat_messages")

    __table_args__ = (
        Index("ix_tactical_room_chat_room_created", "room_id", "created_at", "id"),
    )


class PlayerResourceInventory(Base):
    """
    Tracks how many units of each GameResource a player owns.
    """
    __tablename__ = "player_resource_inventory"

    id          = Column(Integer, primary_key=True, index=True)
    user_id     = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    resource_id = Column(Integer, ForeignKey("resources.id"), nullable=False)
    quantity    = Column(Integer, nullable=False, default=0)

    resource    = relationship("GameResource")

    __table_args__ = (
        UniqueConstraint("user_id", "resource_id", name="uq_player_resource_inv"),
    )
