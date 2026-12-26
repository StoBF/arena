"""Fixture-only presentation of verified HP-link transitions.

This is not a public replay serializer. A trusted fixture observes each isolated
HP-link boundary immediately after processing, before other combat phases. The
adapter validates A1.2 against its live context, then copies absolute resource
values from the actual resource ledger. It never heals, spends or runs combat.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from math import isfinite
from typing import TYPE_CHECKING, Any

from app.services.combat_v2.hp_link_events import (
    HP_LINK_EVENT_CONTRACT_VERSION, HP_LINK_REQUIRED_EVENT_TYPES,
    HpLinkEventCollector, validate_hp_link_event_contract,
)
from app.services.combat_v2.hp_link_runtime import (
    HP_LINK_FIXTURE_MARKER, HpLinkState, HpLinkValidationError, _identifier, _integer,
)
from app.services.combat_v2.stamina_runtime import stamina_max

if TYPE_CHECKING:
    from app.services.combat_v2.simulation_context import SimulationContext


HP_LINK_PRESENTATION_VERSION = "hp_link_presentation_v1"
HP_LINK_PRESENTATION_BUNDLE_VERSION = "hp_link_presentation_cases_v1"
_SAFE = 2**53 - 1
_METADATA = ("id", "label", "team_id", "position_cm", "max_hp", "max_stamina", "present")


def _display_integer(value: Any, name: str, minimum: int = 0) -> int:
    """Encode trusted exact-integral legacy numbers; never round a fraction."""
    if (type(value) not in (int, float) or not isfinite(value)
            or value != int(value) or not minimum <= value <= _SAFE):
        raise HpLinkValidationError(f"presentation {name} requires an exact safe integer")
    return int(value)


@dataclass(frozen=True, slots=True)
class _ActorView:
    id: str
    label: str
    team_id: str
    position_cm: tuple[int, int, int]
    hp: int
    max_hp: int
    stamina: int
    max_stamina: int
    present: bool

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["position_cm"] = list(self.position_cm)
        return result


def _actor_view(actor: Any) -> _ActorView:
    snapshot = actor.snapshot
    actor_id = _identifier(snapshot.combatant_id, "presentation actor")
    label = _identifier(snapshot.display_name, "presentation label")
    if snapshot.team_id not in ("a", "b"):
        raise HpLinkValidationError("unsupported presentation team")
    maximum = _display_integer(snapshot.max_hp, "max_hp", 1)
    stamina_capacity = _display_integer(stamina_max(actor), "max_stamina", 1)
    hp = _display_integer(actor.hp, "hp")
    stamina = _display_integer(actor.stamina, "stamina")
    if hp > maximum or stamina > stamina_capacity:
        raise HpLinkValidationError("presentation resource exceeds capacity")
    return _ActorView(actor_id, label, snapshot.team_id,
                      (_display_integer(actor.position_x_cm, "x", -_SAFE), 0,
                       _display_integer(actor.position_z_cm, "z", -_SAFE)),
                      hp, maximum, stamina, stamina_capacity, True)


class HpLinkPresentationCapture:
    """Trusted complete-boundary observations; no detached packet input API."""

    def __init__(self, context: SimulationContext) -> None:
        state = context.hp_link_state
        capture = context.hp_link_event_capture
        if (type(state) is not HpLinkState or type(capture) is not HpLinkEventCollector
                or state.next_record_sequence != 0 or state.last_processed_tick != state.start_tick - 1
                or context.current_tick != state.start_tick):
            raise HpLinkValidationError("presentation capture requires an unprocessed attached fixture")
        # This proves the empty starting journal belongs to this actual context.
        validate_hp_link_event_contract(context, capture.export(context))
        self._context = context
        self._collector = capture
        self._start_tick = context.current_tick
        self._initial = tuple(_actor_view(context.combatants_by_id[cid])
                              for cid in sorted(context.combatants_by_id))
        if not self._initial:
            raise HpLinkValidationError("presentation requires original actors")
        self._frames: dict[int, tuple[_ActorView, ...]] = {}

    @property
    def fixture_experiment(self) -> str:
        return HP_LINK_FIXTURE_MARKER

    def observe_boundary(self, context: SimulationContext) -> None:
        if context is not self._context or context.hp_link_event_capture is not self._collector:
            raise HpLinkValidationError("presentation observation belongs to another context")
        if set(context.combatants_by_id) - {actor.id for actor in self._initial}:
            raise HpLinkValidationError("presentation does not support actors added after capture")
        tick = _integer(context.current_tick, "presentation observation tick")
        if tick != self._start_tick + len(self._frames) or context.hp_link_state.last_processed_tick != tick:
            raise HpLinkValidationError("presentation requires every completed boundary exactly once")
        previous = self._frames[tick - 1] if self._frames else self._initial
        frame = []
        for initial, old in zip(self._initial, previous):
            actor = context.combatants_by_id.get(initial.id)
            current = _actor_view(actor) if actor is not None else replace(old, present=False)
            if (current.id, current.label, current.max_hp, current.max_stamina) != (
                initial.id, initial.label, initial.max_hp, initial.max_stamina,
            ):
                raise HpLinkValidationError("presentation immutable actor identity/capacity changed")
            frame.append(current)
        self._frames[tick] = tuple(frame)

    def project(self, context: SimulationContext, *, case_id: str, label: str) -> dict[str, Any]:
        if context is not self._context or context.hp_link_event_capture is not self._collector:
            raise HpLinkValidationError("presentation projection belongs to another context")
        if set(context.combatants_by_id) - {actor.id for actor in self._initial}:
            raise HpLinkValidationError("presentation does not support actors added after capture")
        _identifier(case_id, "presentation case_id")
        _identifier(label, "presentation case label")
        # No raw packet can replace the retained server journal/ledger authority.
        contract = validate_hp_link_event_contract(context, self._collector.export(context))
        end = contract.last_processed_tick
        if (end < self._start_tick or len(self._frames) != end - self._start_tick + 1
                or context.current_tick != end):
            raise HpLinkValidationError("presentation boundary history is incomplete")
        state = context.hp_link_state
        if (any(source.status != "ended" for source in state.sources.values())
                or any(link.status != "cancelled" for link in state.links.values())
                or any(command.tick > end for command in state.fixture.commands)):
            raise HpLinkValidationError("presentation fixture must include its complete terminal history")
        roles = {event.source.owner_id for event in contract.events}
        for event in contract.events:
            if event.link is not None:
                roles.update((event.link.controller_id, event.link.recipient_id))
        initial_by_id = {actor.id: actor for actor in self._initial}
        if not roles or not roles <= set(initial_by_id):
            raise HpLinkValidationError("presentation roles lack original actor views")
        actor_ids = sorted(roles)
        final_frame = {actor.id: actor for actor in self._frames[end]}
        for cid in actor_ids:
            actor = context.combatants_by_id.get(cid)
            current = _actor_view(actor) if actor is not None else replace(final_frame[cid], present=False)
            if current != final_frame[cid]:
                raise HpLinkValidationError("live actor changed after the last observed presentation boundary")
        actors = {cid: initial_by_id[cid].to_dict() for cid in actor_ids}
        initial_actors = [deepcopy(actors[cid]) for cid in actor_ids]
        events_by_tick: dict[int, list] = {}
        for event in contract.events:
            events_by_tick.setdefault(event.tick, []).append(event)
        output = []
        legacy_index = 0

        def apply_resource(event: Any) -> None:
            payload = event.payload
            kind = event.event_type.value
            if kind == "HEAL":
                target = payload.get("target_id")
                if target not in actors:
                    return
                if (payload.get("source_kind") != "hp_link_fixture"
                        or payload.get("fixture_experiment") != HP_LINK_FIXTURE_MARKER):
                    raise HpLinkValidationError("presentation cannot omit unrelated healing history")
                actors[target]["hp"] = _integer(payload.get("resulting_hp"), "presentation resulting_hp")
            elif kind == "STAMINA_SPENT" and event.actor_combatant_id in actors:
                if (payload.get("reason") != "hp_link_upkeep"
                        or payload.get("fixture_experiment") != HP_LINK_FIXTURE_MARKER):
                    raise HpLinkValidationError("presentation cannot omit unrelated spending history")
                actors[event.actor_combatant_id]["stamina"] = _display_integer(payload.get("after"), "upkeep.after")
            elif kind in {"DAMAGE", "HAZARD_DAMAGE", "STAMINA_RESTORED"} and (
                event.actor_combatant_id in actors or any(target in actors for target in event.target_ids)
            ):
                raise HpLinkValidationError("presentation is limited to isolated HP-link resource history")

        for tick in range(self._start_tick, end + 1):
            frame = {actor.id: actor.to_dict() for actor in self._frames[tick]}
            transitions = events_by_tick.get(tick, [])
            changed_metadata = any(any(actors[cid][key] != frame[cid][key] for key in _METADATA)
                                   for cid in actor_ids)
            if changed_metadata and not transitions:
                raise HpLinkValidationError("presentation metadata change lacks an observable transition")
            for cid in actor_ids:
                for key in _METADATA:
                    actors[cid][key] = deepcopy(frame[cid][key])
            for event in transitions:
                while legacy_index < len(context.events) and context.events[legacy_index].seq < event.seq:
                    apply_resource(context.events[legacy_index])
                    legacy_index += 1
                row = event.to_dict()
                row["actors_after"] = [deepcopy(actors[cid]) for cid in actor_ids]
                output.append(row)
            while legacy_index < len(context.events) and context.events[legacy_index].tick <= tick:
                apply_resource(context.events[legacy_index])
                legacy_index += 1
            for cid in actor_ids:
                if (actors[cid]["hp"], actors[cid]["stamina"]) != (frame[cid]["hp"], frame[cid]["stamina"]):
                    raise HpLinkValidationError("absolute resource ledger differs from observed fixture boundary")
        if legacy_index != len(context.events):
            raise HpLinkValidationError("presentation has unobserved future ordinary events")
        return {
            "projection_version": HP_LINK_PRESENTATION_VERSION,
            "source_contract_version": HP_LINK_EVENT_CONTRACT_VERSION,
            "fixture_experiment": HP_LINK_FIXTURE_MARKER,
            "case_id": case_id, "label": label, "battle_uuid": context.battle_uuid,
            "tick_rate": context.tick_rate, "start_tick": self._start_tick, "end_tick": end,
            "complete_history": True, "event_count": len(output),
            "required_event_types": list(HP_LINK_REQUIRED_EVENT_TYPES),
            "initial_actors": initial_actors, "events": output,
        }


__all__ = ["HP_LINK_PRESENTATION_VERSION", "HP_LINK_PRESENTATION_BUNDLE_VERSION",
           "HpLinkPresentationCapture"]
