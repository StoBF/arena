"""Deterministic Combat V2 event creation utilities."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from typing import TYPE_CHECKING

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.services.combat_v2.runtime_models import CombatantRuntime, CombatantSnapshot

if TYPE_CHECKING:
    from app.services.combat_v2.decision_trace import DecisionTraceRecorder


_EventActor = CombatantRuntime | CombatantSnapshot | str | None


class BattleEventEmitter:
    """Create append-only battle events with deterministic sequence numbers."""

    def __init__(
        self,
        *,
        battle_uuid: str,
        tick_rate: int,
        sink: list[BattleEvent] | None = None,
        event_schema_version: int = 1,
        decision_trace_recorder: "DecisionTraceRecorder | None" = None,
        combatants_by_id: dict[str, CombatantRuntime] | None = None,
        precision_evidence: Any = None,
    ) -> None:
        self.battle_uuid = battle_uuid
        self.event_schema_version = event_schema_version
        self.tick_rate = max(1, int(tick_rate))
        self._seq = 0
        self._events = sink if sink is not None else []
        self.decision_trace_recorder = decision_trace_recorder
        self.combatants_by_id = combatants_by_id
        self.precision_evidence = precision_evidence

    @property
    def events(self) -> list[BattleEvent]:
        """Return the collected event stream."""

        return self._events

    @property
    def next_sequence(self) -> int:
        """Read the next ordinary event position without advancing combat order.

        Detached observations occur before the ordinary event at this position;
        their authoritative transition order disambiguates a shared position.
        """
        return self._seq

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

        event_payload = dict(payload or {})
        if self.event_schema_version == 2 and event_type == CombatV2EventType.SPAWN:
            snapshot = actor.snapshot if isinstance(actor, CombatantRuntime) else actor
            event_payload.update(anatomy_version=2, zone_order=list(snapshot.zone_order),
                                 zone_trauma=dict(snapshot.zone_trauma), injuries=dict(snapshot.injuries))
        if self.precision_evidence is not None and getattr(self.precision_evidence, "rational", False):
            from app.services.combat_v2.rational_runtime import public_tree as encode_rational
            event_payload = encode_rational(event_payload)
        event = BattleEvent(
            schema_version=self.event_schema_version,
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
            payload=event_payload,
        )
        if self.precision_evidence is not None:
            from app.services.combat_v2.precision_numeric import public_tree
            public_tree(event.model_dump(mode='json'),'event')
            self.precision_evidence.observe(event)
        self._events.append(event)
        self._seq += 1
        if actor_id is not None and self.combatants_by_id is not None:
            runtime_actor = self.combatants_by_id.get(actor_id)
            if runtime_actor is not None:
                runtime_actor.ticks_since_last_event = 0
                event_name = str(event.event_type.value if hasattr(event.event_type, "value") else event.event_type)
                if event_name == "MOVE":
                    runtime_actor.ticks_since_last_move = 0
                    runtime_actor.engaging_silent_ticks = 0
                elif event_name in {"ATTACK", "ATTACK_START", "BASIC_ATTACK_START"}:
                    runtime_actor.ticks_since_last_attack = 0
                    runtime_actor.engaging_silent_ticks = 0
                elif event_name in {"DAMAGE", "MISS", "DODGE", "DECISION_BLOCKED"}:
                    runtime_actor.engaging_silent_ticks = 0
        if self.decision_trace_recorder is not None and self.combatants_by_id is not None:
            self.decision_trace_recorder.record_event(
                event=event,
                combatants_by_id=self.combatants_by_id,
            )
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
