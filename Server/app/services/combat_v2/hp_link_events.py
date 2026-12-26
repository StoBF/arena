"""Detached, opt-in HP-link transition contract; never a public replay schema.

The runtime's canonical transition record is the sole producer. A capture reads
the existing battle emitter's next sequence when that transition has occurred.
Export/validation are observers and require the same encounter's trusted capture,
R1 state and resource-event ledger; they do not restore a whole battle.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from decimal import Decimal
import json
from math import isfinite
from typing import Any, TYPE_CHECKING

from app.services.combat_v2.hp_link_runtime import (
    HP_LINK_FIXTURE_MARKER, PPM, HpLinkDiagnostic, HpLinkState,
    HpLinkValidationError, HpRedirectSpec, HpSourceSpec, _CANCELLATION_REASONS,
    _identifier, _integer, _keys, _spec_load, _validate_diagnostic,
    _validate_link_references, _validate_origin,
)

if TYPE_CHECKING:
    from app.services.combat_v2.simulation_context import SimulationContext


HP_LINK_EVENT_CONTRACT_VERSION = "hp_link_events_v1"
EVENT_TYPES = {
    "source_created": "HP_LINK_SOURCE_CREATED",
    "link_created": "HP_LINK_REDIRECT_CREATED",
    "link_cancelled": "HP_LINK_REDIRECT_TERMINATED",
    "source_ended": "HP_LINK_SOURCE_TERMINATED",
    "pulse": "HP_LINK_PULSE_RESOLVED",
}
HP_LINK_REQUIRED_EVENT_TYPES = tuple(EVENT_TYPES.values())
MAX_EXPERIMENTAL_EVENTS = 100_000
_PHASES = frozenset({"ENGAGEMENT", "MID_FIGHT", "FATIGUE", "ENDED"})
_EVENT_FIELDS = {"fixture_experiment", "battle_uuid", "event_id", "required", "event_type",
                 "seq", "tick", "time_ms", "phase", "transition", "source", "link"}
_CONTRACT_FIELDS = {"contract_version", "fixture_experiment", "battle_uuid", "tick_rate",
                    "last_processed_tick", "required_event_types", "events", "local_state"}


def _text(value: Any, name: str, limit: int = 384) -> str:
    if type(value) is not str or not value or value != value.strip() or len(value) > limit:
        raise HpLinkValidationError(f"invalid experimental {name}")
    return value


def _transition(raw: Any) -> HpLinkDiagnostic:
    _keys(raw, {item.name for item in fields(HpLinkDiagnostic)}, "experimental transition")
    for name in ("sequence", "tick", "source_raw", "donor_raw", "donor_restored", "donor_overheal",
                 "recipient_raw", "recipient_restored", "recipient_overheal", "paid_stamina"):
        _integer(raw[name], "transition." + name)
    _integer(raw["origin_skill_id"], "transition.origin_skill_id", 1)
    _integer(raw["fraction_ppm"], "transition.fraction_ppm", 0, PPM)
    for name in ("source_id", "owner_id"):
        _identifier(raw[name], "transition." + name)
    for name in ("link_id", "controller_id", "recipient_id", "payer_id"):
        if raw[name] is not None:
            _identifier(raw[name], "transition." + name)
    if raw["pulse_id"] is not None:
        _text(raw["pulse_id"], "pulse_id")
    if type(raw["kind"]) is not str or raw["kind"] not in EVENT_TYPES:
        raise HpLinkValidationError("unknown experimental transition kind")
    reason = raw["cancellation_reason"]
    if reason is not None and (type(reason) is not str or reason not in _CANCELLATION_REASONS):
        raise HpLinkValidationError("unknown experimental terminal reason")
    return HpLinkDiagnostic(**raw)


@dataclass(frozen=True, slots=True)
class HpLinkExperimentalEvent:
    fixture_experiment: str
    battle_uuid: str
    event_id: str
    required: bool
    event_type: str
    seq: int
    tick: int
    time_ms: int
    phase: str
    transition: HpLinkDiagnostic
    source: HpSourceSpec
    link: HpRedirectSpec | None

    def __post_init__(self) -> None:
        if type(self.fixture_experiment) is not str or self.fixture_experiment != HP_LINK_FIXTURE_MARKER:
            raise HpLinkValidationError("experimental marker is required")
        _identifier(self.battle_uuid, "event.battle_uuid")
        _text(self.event_id, "event_id")
        if self.required is not True or type(self.event_type) is not str or self.event_type not in HP_LINK_REQUIRED_EVENT_TYPES:
            raise HpLinkValidationError("unknown or non-required experimental event type")
        for name in ("seq", "tick", "time_ms"):
            _integer(getattr(self, name), "event." + name)
        if type(self.phase) is not str or self.phase not in _PHASES:
            raise HpLinkValidationError("invalid experimental event phase")
        if type(self.transition) is not HpLinkDiagnostic or type(self.source) is not HpSourceSpec:
            raise HpLinkValidationError("typed experimental transition/source required")
        if self.link is not None and type(self.link) is not HpRedirectSpec:
            raise HpLinkValidationError("typed experimental redirect required")
        _transition(self.transition.to_dict())
        if (self.event_id != f"{self.battle_uuid}:hp-link:{self.seq}:{self.transition.sequence}"
                or self.event_type != EVENT_TYPES[self.transition.kind]
                or self.tick != self.transition.tick
                or self.transition.source_id != self.source.source_id
                or self.transition.owner_id != self.source.owner_id
                or self.transition.origin_skill_id != self.source.origin_skill_id
                or self.transition.link_id != (self.link.link_id if self.link else None)
                or self.transition.controller_id != (self.link.controller_id if self.link else None)
                or self.transition.recipient_id != (self.link.recipient_id if self.link else None)
                or (self.link is not None and self.link.source_id != self.source.source_id)):
            raise HpLinkValidationError("experimental envelope differs from its transition provenance")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class HpLinkEventContract:
    battle_uuid: str
    tick_rate: int
    last_processed_tick: int
    events: tuple[HpLinkExperimentalEvent, ...]
    _local_state_json: str

    @property
    def fixture_experiment(self) -> str:
        return HP_LINK_FIXTURE_MARKER

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": HP_LINK_EVENT_CONTRACT_VERSION,
            "fixture_experiment": HP_LINK_FIXTURE_MARKER,
            "battle_uuid": self.battle_uuid, "tick_rate": self.tick_rate,
            "last_processed_tick": self.last_processed_tick,
            "required_event_types": list(HP_LINK_REQUIRED_EVENT_TYPES),
            "events": [event.to_dict() for event in self.events],
            "local_state": json.loads(self._local_state_json),
        }


class HpLinkEventCollector:
    """One encounter-owned, append-only transition journal enabled explicitly.

    The collector remains attached when only hp_link_state is replaced by R1
    restore. Attaching after consumed transitions is rejected: missing historical
    HP/resource evidence is never fabricated from current actor values.
    """

    def __init__(self) -> None:
        self._context: SimulationContext | None = None
        self._events: list[HpLinkExperimentalEvent] = []
        self.packet: dict[str, Any] | None = None

    @property
    def fixture_experiment(self) -> str:
        return HP_LINK_FIXTURE_MARKER

    @property
    def events(self) -> tuple[HpLinkExperimentalEvent, ...]:
        return tuple(self._events)

    def attach(self, context: SimulationContext) -> None:
        if self._context is not None or context.hp_link_event_capture is not None:
            raise HpLinkValidationError("experimental collector is already attached")
        state = context.hp_link_state
        if type(state) is not HpLinkState or state.next_record_sequence != 0:
            raise HpLinkValidationError("event capture must start before the first fixture transition")
        _identifier(context.battle_uuid, "battle_uuid")
        _integer(context.tick_rate, "tick_rate", 1)
        if context.emitter is None or type(getattr(context.emitter, "next_sequence", None)) is not int:
            raise HpLinkValidationError("experimental capture requires the existing battle event clock")
        HpLinkState.from_local_dump(context, state.local_dump())
        self._context = context
        context.hp_link_event_capture = self

    def capture(self, context, state, record, source, link) -> None:
        if self._context is not context or context.hp_link_event_capture is not self or context.hp_link_state is not state:
            raise HpLinkValidationError("experimental capture belongs to a different encounter")
        if type(record) is not HpLinkDiagnostic or record.sequence != len(self._events):
            raise HpLinkValidationError("experimental transition sequence is not contiguous")
        if len(self._events) >= MAX_EXPERIMENTAL_EVENTS:
            raise HpLinkValidationError("experimental event limit exceeded")
        _transition(record.to_dict())
        _validate_origin(context, source.spec, original=True)
        if link is not None:
            _validate_link_references(context, link.spec, source, original=True)
        # Reading an anchor cannot perturb ordinary seq-based combat hashes.
        # Existing transition.sequence breaks ties before the next legacy event.
        seq = context.emitter.next_sequence
        self._events.append(HpLinkExperimentalEvent(
            HP_LINK_FIXTURE_MARKER, context.battle_uuid,
            f"{context.battle_uuid}:hp-link:{seq}:{record.sequence}",
            True, EVENT_TYPES[record.kind], seq, record.tick,
            record.tick * 1000 // context.tick_rate, context.current_phase,
            record, source.spec, link.spec if link else None,
        ))
        self.packet = None

    def export(self, context: SimulationContext) -> dict[str, Any]:
        if self._context is not context:
            raise HpLinkValidationError("experimental export belongs to a different encounter")
        state = context.hp_link_state
        if type(state) is not HpLinkState:
            raise HpLinkValidationError("experimental export requires fixture state")
        raw = {
            "contract_version": HP_LINK_EVENT_CONTRACT_VERSION,
            "fixture_experiment": HP_LINK_FIXTURE_MARKER,
            "battle_uuid": context.battle_uuid, "tick_rate": context.tick_rate,
            "last_processed_tick": state.last_processed_tick,
            "required_event_types": list(HP_LINK_REQUIRED_EVENT_TYPES),
            "events": [event.to_dict() for event in self._events], "local_state": state.local_dump(),
        }
        return validate_hp_link_event_contract(context, raw).to_dict()

    def finalize(self, context: SimulationContext) -> None:
        self.packet = self.export(context)


def _parse_event(raw: Any) -> HpLinkExperimentalEvent:
    _keys(raw, _EVENT_FIELDS, "experimental event")
    return HpLinkExperimentalEvent(**{
        **raw, "transition": _transition(raw["transition"]),
        "source": _spec_load(HpSourceSpec, raw["source"]),
        "link": _spec_load(HpRedirectSpec, raw["link"]) if raw["link"] is not None else None,
    })


def _number(value: Any, name: str) -> Decimal:
    # Existing stamina ledger deliberately uses rounded floats. The experimental
    # contract quantities remain strict integers; legacy evidence is not coerced.
    if type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= 2**53 - 1:
        raise HpLinkValidationError(f"invalid resource ledger {name}")
    return Decimal(str(value))


def _validate_resource_ledger(context, events: tuple[HpLinkExperimentalEvent, ...]) -> None:
    """Reconcile actual completed HEAL/debit records, without applying effects."""
    legacy = context.events
    legacy_positions: set[int] = set()
    previous_seq = previous_tick = -1
    resource_rows: dict[str, list[Any]] = {}
    for event in legacy:
        _integer(event.seq, "legacy.seq")
        _integer(event.tick, "legacy.tick")
        if event.battle_uuid != context.battle_uuid or event.seq <= previous_seq or event.tick < previous_tick:
            raise HpLinkValidationError("legacy evidence identity/order mismatch")
        previous_seq, previous_tick = event.seq, event.tick
        legacy_positions.add(event.seq)
        name = event.event_type.value
        payload = event.payload
        is_fixture_heal = name == "HEAL" and payload.get("source_kind") == "hp_link_fixture"
        is_upkeep = name == "STAMINA_SPENT" and payload.get("reason") == "hp_link_upkeep"
        if is_fixture_heal or is_upkeep:
            if payload.get("fixture_experiment") != HP_LINK_FIXTURE_MARKER:
                raise HpLinkValidationError("fixture resource event lost its experimental marker")
            pulse_id = _text(payload.get("pulse_id"), "resource pulse_id")
            resource_rows.setdefault(pulse_id, []).append(event)
    if (legacy_positions != set(range(len(legacy)))
            or context.emitter.next_sequence != len(legacy)):
        raise HpLinkValidationError("ordinary battle event positions conflict or have gaps")
    for event in events:
        if (event.seq > len(legacy)
                or (event.seq > 0 and legacy[event.seq - 1].tick > event.tick)
                or (event.seq < len(legacy) and legacy[event.seq].tick < event.tick)):
            raise HpLinkValidationError("experimental event anchor contradicts ordinary battle order")
    previous_transition_seq = -1
    consumed: set[str] = set()
    for event in events:
        row = event.transition
        if row.kind == "pulse":
            evidence = resource_rows.get(row.pulse_id, [])
            heals = [item for item in evidence if item.event_type.value == "HEAL"]
            payments = [item for item in evidence if item.event_type.value == "STAMINA_SPENT"]
            expected = [(row.owner_id, row.donor_raw, row.donor_restored, row.donor_overheal)]
            if event.link is not None:
                expected.append((row.recipient_id, row.recipient_raw, row.recipient_restored, row.recipient_overheal))
            if len(heals) != len(expected) or len(payments) != (1 if row.paid_stamina > 0 else 0):
                raise HpLinkValidationError("experimental pulse differs from actual HP/upkeep event count")
            for item, (target, raw, restored, overheal) in zip(heals, expected):
                payload = item.payload
                for key in ("amount", "raw_amount", "overheal", "resulting_hp", "source_skill_id"):
                    _integer(payload.get(key), "HEAL." + key)
                if (item.actor_combatant_id != row.owner_id or item.target_ids != [target]
                        or payload.get("target_id") != target or payload.get("source_id") != row.source_id
                        or payload.get("source_skill_id") != row.origin_skill_id
                        or payload.get("link_id") != row.link_id or payload.get("controller_id") != row.controller_id
                        or (payload["raw_amount"], payload["amount"], payload["overheal"]) != (raw, restored, overheal)
                        or payload["resulting_hp"] < restored):
                    raise HpLinkValidationError("experimental pulse differs from actual HEAL allocation")
            if payments:
                item = payments[0]
                payload = item.payload
                before = _number(payload.get("before"), "before")
                after = _number(payload.get("after"), "after")
                amount = _number(payload.get("amount"), "amount")
                remaining = _number(payload.get("remaining_stamina"), "remaining_stamina")
                if (item.actor_combatant_id != row.payer_id or payload.get("source_id") != row.source_id
                        or payload.get("link_id") != row.link_id or amount != row.paid_stamina
                        or before - after != amount or remaining != after or item.seq >= heals[0].seq):
                    raise HpLinkValidationError("experimental pulse differs from actual upkeep debit")
            if any(item.tick != event.tick or not previous_transition_seq <= item.seq < event.seq for item in evidence):
                raise HpLinkValidationError("resource effects must precede their completed pulse transition")
            consumed.add(row.pulse_id)
        previous_transition_seq = event.seq
    if consumed != set(resource_rows):
        raise HpLinkValidationError("fixture resource effects have no completed experimental pulse")


def validate_hp_link_event_contract(context: SimulationContext, payload: Any) -> HpLinkEventContract:
    """Strict semantic validation against trusted encounter, state and journals.

    Caller-supplied payload definitions never authorize their own actors/abilities.
    The runtime capture is required because current HP cannot prove old overheal.
    """
    _keys(payload, _CONTRACT_FIELDS, "experimental contract")
    if type(payload["contract_version"]) is not str or payload["contract_version"] != HP_LINK_EVENT_CONTRACT_VERSION:
        raise HpLinkValidationError("unsupported experimental HP-link contract version")
    if type(payload["fixture_experiment"]) is not str or payload["fixture_experiment"] != HP_LINK_FIXTURE_MARKER:
        raise HpLinkValidationError("experimental contract marker is required")
    _identifier(payload["battle_uuid"], "contract.battle_uuid")
    _integer(payload["tick_rate"], "contract.tick_rate", 1)
    _integer(payload["last_processed_tick"], "contract.last_processed_tick", -1)
    required = payload["required_event_types"]
    if type(required) is not list or any(type(value) is not str for value in required) or required != list(HP_LINK_REQUIRED_EVENT_TYPES):
        raise HpLinkValidationError("unsupported required experimental event set")
    rows = payload["events"]
    if type(rows) is not list or len(rows) > MAX_EXPERIMENTAL_EVENTS:
        raise HpLinkValidationError("invalid experimental event collection")
    events = tuple(_parse_event(raw) for raw in rows)
    capture = context.hp_link_event_capture
    if type(capture) is not HpLinkEventCollector or capture._context is not context:
        raise HpLinkValidationError("trusted encounter transition capture is required")
    authoritative = context.hp_link_state
    if type(authoritative) is not HpLinkState:
        raise HpLinkValidationError("trusted encounter fixture state is required")
    state = HpLinkState.from_local_dump(context, payload["local_state"])
    if (payload["battle_uuid"] != context.battle_uuid or payload["tick_rate"] != context.tick_rate
            or payload["last_processed_tick"] != state.last_processed_tick
            or payload["local_state"] != authoritative.local_dump()):
        raise HpLinkValidationError("experimental contract differs from authoritative encounter state")
    if len(events) != state.next_record_sequence or len(events) != len(capture._events):
        raise HpLinkValidationError("experimental contract omits or duplicates authoritative transitions")
    previous_seq = previous_tick = -1
    created_sources: set[str] = set()
    created_links: set[str] = set()
    ended_sources: set[str] = set()
    ended_links: set[str] = set()
    for index, event in enumerate(events):
        row = event.transition
        if (event.battle_uuid != context.battle_uuid or row.sequence != index
                or event.seq < previous_seq or event.tick < previous_tick
                or event.time_ms != event.tick * 1000 // context.tick_rate):
            raise HpLinkValidationError("experimental event identity/order/time mismatch")
        previous_seq, previous_tick = event.seq, event.tick
        _validate_diagnostic(row.to_dict(), state, state.last_processed_tick + 1)
        source = state.sources.get(row.source_id)
        link = state.links.get(row.link_id) if row.link_id is not None else None
        if source is None or event.source != source.spec or event.link != (link.spec if link else None):
            raise HpLinkValidationError("experimental event has inconsistent source/link provenance")
        if row.kind == "source_created":
            if row.source_id in created_sources:
                raise HpLinkValidationError("duplicate experimental source creation")
            created_sources.add(row.source_id)
        elif row.source_id not in created_sources:
            raise HpLinkValidationError("experimental transition precedes source creation")
        if row.kind == "link_created":
            if row.link_id in created_links or row.source_id in ended_sources:
                raise HpLinkValidationError("experimental link creation is out of order")
            created_links.add(row.link_id)
        elif row.link_id is not None and row.link_id not in created_links:
            raise HpLinkValidationError("experimental transition precedes redirect creation")
        if row.kind == "source_ended":
            if row.source_id in ended_sources:
                raise HpLinkValidationError("duplicate experimental source termination")
            ended_sources.add(row.source_id)
        if row.kind == "link_cancelled":
            if row.link_id in ended_links:
                raise HpLinkValidationError("duplicate experimental redirect termination")
            ended_links.add(row.link_id)
        if row.kind == "pulse" and (row.source_id in ended_sources or row.link_id in ended_links):
            raise HpLinkValidationError("experimental pulse follows termination")
        if state.fixture.diagnostics_enabled and row != state.diagnostics[index]:
            raise HpLinkValidationError("experimental event differs from diagnostic observer")
        if event != capture._events[index]:
            raise HpLinkValidationError("experimental event differs from captured authoritative transition")
    _validate_resource_ledger(context, events)
    return HpLinkEventContract(context.battle_uuid, context.tick_rate, state.last_processed_tick, events,
                               json.dumps(payload["local_state"], ensure_ascii=False, allow_nan=False))


__all__ = ["HP_LINK_EVENT_CONTRACT_VERSION", "HP_LINK_REQUIRED_EVENT_TYPES", "HpLinkExperimentalEvent",
           "HpLinkEventContract", "HpLinkEventCollector", "validate_hp_link_event_contract"]
