"""Deterministic Combat V2 event creation utilities."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.services.combat_v2.runtime_models import CombatantRuntime, CombatantSnapshot


_EventActor = CombatantRuntime | CombatantSnapshot | str | None


class BattleEventEmitter:
    """Create append-only battle events with deterministic sequence numbers."""

    def __init__(
        self,
        *,
        battle_uuid: str,
        tick_rate: int,
        sink: list[BattleEvent] | None = None,
    ) -> None:
        self.battle_uuid = battle_uuid
        self.tick_rate = max(1, int(tick_rate))
        self._seq = 0
        self._events = sink if sink is not None else []

    @property
    def events(self) -> list[BattleEvent]:
        """Return the collected event stream."""

        return self._events

    def emit(
        self,
        *,
        tick: int,
        phase: str,
        event_type: CombatV2EventType,
        actor: _EventActor = None,
        targets: Sequence[_EventActor] | None = None,
        position_x_cm: int | None = None,
        position_z_cm: int | None = None,
        facing_deg: int | None = None,
        importance: int = 0,
        cinematic_tags: Sequence[str] | None = None,
        presentation_hints: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> BattleEvent:
        """Append a new event using deterministic sequence and timing."""

        actor_id = self._resolve_combatant_id(actor)
        target_ids = [
            resolved
            for resolved in (
                self._resolve_combatant_id(target)
                for target in (targets or [])
            )
            if resolved is not None
        ]

        resolved_x = position_x_cm
        resolved_z = position_z_cm
        resolved_facing = facing_deg
        if isinstance(actor, CombatantRuntime):
            if resolved_x is None:
                resolved_x = int(actor.position_x_cm)
            if resolved_z is None:
                resolved_z = int(actor.position_z_cm)
            if resolved_facing is None:
                resolved_facing = int(actor.facing_deg)
        elif isinstance(actor, CombatantSnapshot):
            if resolved_x is None:
                resolved_x = int(actor.spawn_x_cm)
            if resolved_z is None:
                resolved_z = int(actor.spawn_z_cm)
            if resolved_facing is None:
                resolved_facing = int(actor.spawn_facing_deg)

        event = BattleEvent(
            battle_uuid=self.battle_uuid,
            seq=self._seq,
            tick=max(0, int(tick)),
            time_ms=self._time_ms_for_tick(tick),
            phase=str(phase).strip() or "ENGAGEMENT",
            event_type=event_type,
            actor_combatant_id=actor_id,
            target_ids=target_ids,
            position_x_cm=resolved_x,
            position_z_cm=resolved_z,
            facing_deg=resolved_facing,
            importance=max(0, int(importance)),
            cinematic_tags=list(cinematic_tags or []),
            presentation_hints=dict(presentation_hints or {}),
            payload=dict(payload or {}),
        )
        self._events.append(event)
        self._seq += 1
        return event

    def _time_ms_for_tick(self, tick: int) -> int:
        return max(0, int(tick)) * 1000 // self.tick_rate

    def _resolve_combatant_id(self, actor: _EventActor) -> str | None:
        if actor is None:
            return None
        if isinstance(actor, CombatantRuntime):
            return actor.snapshot.combatant_id
        if isinstance(actor, CombatantSnapshot):
            return actor.combatant_id
        text = str(actor).strip()
        return text or None


__all__ = ["BattleEventEmitter"]
