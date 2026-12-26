"""Immutable event envelope definitions for Combat V2."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


COMBAT_V2_EVENT_SCHEMA_VERSION = 1


class CombatV2EventType(str, Enum):
    """Stable authoritative event types emitted by the Combat V2 simulator."""

    BATTLE_PREPARED = "BATTLE_PREPARED"
    BATTLE_STARTED = "BATTLE_STARTED"
    PHASE_CHANGED = "PHASE_CHANGED"
    SPAWN = "SPAWN"
    TARGET_LOCKED = "TARGET_LOCKED"
    TARGET_SPOTTED = "TARGET_SPOTTED"
    TARGET_LOST = "TARGET_LOST"
    MOVE = "MOVE"
    STOP = "STOP"
    TERRAIN_ENTERED = "TERRAIN_ENTERED"
    TERRAIN_EXITED = "TERRAIN_EXITED"
    HAZARD_DAMAGE = "HAZARD_DAMAGE"
    ATTACK_START = "ATTACK_START"
    BASIC_ATTACK_START = "BASIC_ATTACK_START"
    ATTACK = "ATTACK"
    MISS = "MISS"
    DODGE = "DODGE"
    SKILL_CAST_START = "SKILL_CAST_START"
    SKILL_CAST_COMMIT = "SKILL_CAST_COMMIT"
    SKILL_CAST_END = "SKILL_CAST_END"
    SKILL_INTERRUPTED = "SKILL_INTERRUPTED"
    SKILL_FAILED = "SKILL_FAILED"
    PROJECTILE_SPAWNED = "PROJECTILE_SPAWNED"
    PROJECTILE_IMPACT = "PROJECTILE_IMPACT"
    DAMAGE = "DAMAGE"
    HEAL = "HEAL"
    STAMINA_SPENT = "STAMINA_SPENT"
    STAMINA_RESTORED = "STAMINA_RESTORED"
    COOLDOWN_STARTED = "COOLDOWN_STARTED"
    COOLDOWN_READY = "COOLDOWN_READY"
    BUFF_APPLIED = "BUFF_APPLIED"
    BUFF_REFRESHED = "BUFF_REFRESHED"
    BUFF_EXPIRED = "BUFF_EXPIRED"
    DEBUFF_APPLIED = "DEBUFF_APPLIED"
    DEBUFF_REFRESHED = "DEBUFF_REFRESHED"
    DEBUFF_EXPIRED = "DEBUFF_EXPIRED"
    CONTROL_APPLIED = "CONTROL_APPLIED"
    CONTROL_REFRESHED = "CONTROL_REFRESHED"
    CONTROL_EXPIRED = "CONTROL_EXPIRED"
    DEATH = "DEATH"
    KILL = "KILL"
    CHECKPOINT_WRITTEN = "CHECKPOINT_WRITTEN"
    BATTLE_ENDED = "BATTLE_ENDED"
    # Optional telemetry: clients should ignore if unknown (see runtime contract appendix).
    EFFECTIVE_COMBAT_STATS = "EFFECTIVE_COMBAT_STATS"


class BattleEvent(BaseModel):
    """Immutable authoritative Combat V2 event envelope."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int = Field(
        default=COMBAT_V2_EVENT_SCHEMA_VERSION,
        ge=1,
    )
    battle_uuid: str = Field(min_length=1)
    seq: int = Field(ge=0)
    tick: int = Field(ge=0)
    time_ms: int = Field(ge=0)
    phase: str = Field(min_length=1)
    event_type: CombatV2EventType
    actor_combatant_id: str | None = None
    target_ids: list[str] = Field(default_factory=list)
    position_x_cm: int | None = None
    position_z_cm: int | None = None
    facing_deg: int | None = None
    importance: int = Field(default=0, ge=0)
    cinematic_tags: list[str] = Field(default_factory=list)
    presentation_hints: dict[str, Any] = Field(default_factory=dict)
    payload: dict[str, Any] = Field(default_factory=dict)

    @property
    def sort_key(self) -> tuple[int, int]:
        """Deterministic ordering key within a battle event stream."""

        return (self.tick, self.seq)
