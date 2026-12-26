"""Immutable event envelope definitions for Combat V2."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


COMBAT_V2_EVENT_SCHEMA_VERSION = 2


class CombatV2EventType(str, Enum):
    """Stable authoritative event types emitted by the Combat V2 simulator."""

    BATTLE_PREPARED = "BATTLE_PREPARED"
    BATTLE_STARTED = "BATTLE_STARTED"
    PHASE_CHANGED = "PHASE_CHANGED"
    SPAWN = "SPAWN"
    TARGET_LOCKED = "TARGET_LOCKED"
    TARGET_SPOTTED = "TARGET_SPOTTED"
    TARGET_REVEALED = "TARGET_REVEALED"
    TARGET_LOST = "TARGET_LOST"
    SEARCH_POINT_SELECTED = "SEARCH_POINT_SELECTED"
    SEARCH_POINT_REACHED = "SEARCH_POINT_REACHED"
    DECISION_BLOCKED = "DECISION_BLOCKED"
    RETREAT_ENTER = "RETREAT_ENTER"
    RETREAT_EXIT = "RETREAT_EXIT"
    COUNTER_WINDOW_OPEN = "COUNTER_WINDOW_OPEN"
    COUNTER_WINDOW_OPENED = "COUNTER_WINDOW_OPENED"
    COUNTER_WINDOW_CLOSE = "COUNTER_WINDOW_CLOSE"
    COUNTER_ATTACK_START = "COUNTER_ATTACK_START"
    COUNTER_ATTACK = "COUNTER_ATTACK"
    COUNTER_MISS = "COUNTER_MISS"
    COUNTER_DODGE = "COUNTER_DODGE"
    COUNTER_DAMAGE = "COUNTER_DAMAGE"
    MOVE = "MOVE"
    TRAVERSAL_START = "TRAVERSAL_START"
    TRAVERSAL_LANDED = "TRAVERSAL_LANDED"
    TRAVERSAL_INTERRUPTED = "TRAVERSAL_INTERRUPTED"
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
    PROJECTILE_BLOCKED = "PROJECTILE_BLOCKED"
    GUARD_ENTER = "GUARD_ENTER"
    GUARD_EXIT = "GUARD_EXIT"
    BLOCK = "BLOCK"
    PERFECT_BLOCK = "PERFECT_BLOCK"
    PARRY_START = "PARRY_START"
    PARRY = "PARRY"
    PARRY_FAILED = "PARRY_FAILED"
    POSTURE_DAMAGE = "POSTURE_DAMAGE"
    POSTURE_RECOVERED = "POSTURE_RECOVERED"
    GUARD_BREAK = "GUARD_BREAK"
    ATTACK_CANCELLED = "ATTACK_CANCELLED"
    KNOCKDOWN = "KNOCKDOWN"
    DOWNED = "DOWNED"
    GET_UP_START = "GET_UP_START"
    GET_UP_COMPLETE = "GET_UP_COMPLETE"
    WALL_IMPACT = "WALL_IMPACT"
    HIT_REACTION = "HIT_REACTION"
    TRAUMA_CHANGED = "TRAUMA_CHANGED"
    INJURY_APPLIED = "INJURY_APPLIED"
    INJURY_WORSENED = "INJURY_WORSENED"
    DAMAGE = "DAMAGE"
    HEAL = "HEAL"
    STAMINA_SPENT = "STAMINA_SPENT"
    STAMINA_RESTORED = "STAMINA_RESTORED"
    STAMINA_EXHAUSTED = "STAMINA_EXHAUSTED"
    STAMINA_RECOVERED = "STAMINA_RECOVERED"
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
        default=1,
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

    @model_validator(mode="after")
    def _validate_anatomical_event(self):
        from app.services.combat_v2.anatomy_policy import ZONES, SEVERITIES, validate_state
        import math
        if self.schema_version not in (1, 2):
            raise ValueError("Unsupported event schema")
        if self.schema_version == 2:
            payload = self.payload
            zone = payload.get("hit_zone")
            if zone is not None and zone not in ZONES:
                raise ValueError("Unknown v2 anatomical hit zone")
            if self.event_type == CombatV2EventType.SPAWN:
                validate_state(payload)
            if self.event_type in (CombatV2EventType.TRAUMA_CHANGED, CombatV2EventType.INJURY_APPLIED, CombatV2EventType.INJURY_WORSENED):
                if zone not in ZONES or not self.target_ids:
                    raise ValueError("Trauma event requires an anatomical zone and target")
                for key in ("trauma_before", "trauma_after"):
                    value = payload.get(key)
                    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 100:
                        raise ValueError("Invalid or missing trauma delta")
                if "new_severity" not in payload or payload["new_severity"] not in (None, *SEVERITIES):
                    raise ValueError("Invalid or missing injury severity")
                if self.event_type != CombatV2EventType.TRAUMA_CHANGED and payload["new_severity"] is None:
                    raise ValueError("Injury transition requires severity")
        return self

    @property
    def sort_key(self) -> tuple[int, int]:
        """Deterministic ordering key within a battle event stream."""

        return (self.tick, self.seq)
