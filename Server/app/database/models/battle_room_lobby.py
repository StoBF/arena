from __future__ import annotations

import enum

from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    Enum as SAEnum,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import relationship

from app.core.time import utcnow_naive
from app.database.base import Base


class BattleRoomMode(str, enum.Enum):
    one_v_one = "1v1"
    five_v_five = "5v5"
    raid = "raid"


class BattleRoomLifecycle(str, enum.Enum):
    waiting = "waiting"
    ready = "ready"
    in_progress = "in_progress"
    finished = "finished"


class BattleTeam(str, enum.Enum):
    A = "A"
    B = "B"


class BattleRoomLobby(Base):
    __tablename__ = "battle_rooms_lobby"

    id = Column(Integer, primary_key=True, index=True)
    mode = Column(SAEnum(BattleRoomMode, name="battle_room_mode"), nullable=False, index=True)
    status = Column(SAEnum(BattleRoomLifecycle, name="battle_room_lifecycle"), nullable=False, default=BattleRoomLifecycle.waiting, index=True)
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive, index=True)

    participants = relationship("BattleRoomParticipant", back_populates="room", cascade="all, delete-orphan")
    chat_messages = relationship("BattleRoomChatMessage", back_populates="room", cascade="all, delete-orphan")


class BattleRoomParticipant(Base):
    __tablename__ = "battle_room_participants"

    id = Column(Integer, primary_key=True, index=True)
    room_id = Column(Integer, ForeignKey("battle_rooms_lobby.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    hero_id = Column(Integer, ForeignKey("heroes.id", ondelete="CASCADE"), nullable=False, index=True)
    team = Column(SAEnum(BattleTeam, name="battle_team"), nullable=False)
    slot_index = Column(Integer, nullable=False, default=0)
    ready_status = Column(Integer, nullable=False, default=0)  # 0/1 keeps db compatibility simple
    created_at = Column(DateTime, nullable=False, default=utcnow_naive)

    room = relationship("BattleRoomLobby", back_populates="participants")

    __table_args__ = (
        UniqueConstraint("room_id", "hero_id", name="uq_room_participant_hero"),
        UniqueConstraint("room_id", "team", "slot_index", name="uq_room_team_slot"),
        Index("ix_room_participant_user_room", "user_id", "room_id"),
    )


class BattleRoomChatMessage(Base):
    __tablename__ = "battle_room_chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    room_id = Column(Integer, ForeignKey("battle_rooms_lobby.id", ondelete="CASCADE"), nullable=False, index=True)
    sender_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    text = Column(String(500), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow_naive, index=True)

    room = relationship("BattleRoomLobby", back_populates="chat_messages")
