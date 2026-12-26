"""Internal A1.1 HP-stream fixtures; not a replay or production ability contract.

The kernel calls this once per tick, after legacy periodic effects and their
deaths, before projectiles, hazards, decisions, and stamina regeneration. Source
IDs determine competing upkeep order. Each pulse rounds its PPM allocation down
independently, favoring the donor by the discarded fraction; there is no carry.
The local serializer covers only this subsystem, not whole-kernel recovery.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields
from math import isfinite
from typing import TYPE_CHECKING, Any, Iterable

if TYPE_CHECKING:
    from app.services.combat_v2.runtime_models import CombatantSnapshot
    from app.services.combat_v2.simulation_context import SimulationContext


HP_LINK_FIXTURE_MARKER = "hm_synergy_a1_1_hp_link_fixture_v1"
LOCAL_STATE_VERSION = "hp_link_local_state_v1"
PPM = 1_000_000
_MAX_SAFE_INTEGER = 2**53 - 1


class HpLinkValidationError(ValueError):
    """An invalid internal fixture/state is rejected, never silently repaired."""


@dataclass(frozen=True, slots=True)
class HpLinkEncounterAbilityIdentity:
    skill_instance_id: int
    inert_fixture_origin: bool


@dataclass(frozen=True, slots=True)
class HpLinkEncounterActorIdentity:
    """Original encounter provenance, independent of mutable live snapshots."""

    combatant_id: str
    team_id: str
    abilities: tuple[HpLinkEncounterAbilityIdentity, ...]


def _is_inert_fixture_origin(skill: Any) -> bool:
    if skill.source_type != "hp_link_fixture":
        return False
    from app.services.combat_v2.skill_runtime import classify_skill
    return classify_skill(skill) is None


def capture_hp_link_encounter_identity(
    participants: Iterable[CombatantSnapshot],
) -> tuple[HpLinkEncounterActorIdentity, ...]:
    """Capture only immutable scalars once, before live actors can change.

    This is constructor-owned provenance, never loaded from local HP-link state.
    Capturing it does not install or activate a fixture.
    """
    return tuple(HpLinkEncounterActorIdentity(
        snapshot.combatant_id, snapshot.team_id,
        tuple(HpLinkEncounterAbilityIdentity(skill.skill_instance_id, _is_inert_fixture_origin(skill))
              for skill in snapshot.skills),
    ) for snapshot in participants)


def _integer(value: Any, name: str, minimum: int = 0, maximum: int = _MAX_SAFE_INTEGER) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise HpLinkValidationError(f"{name} must be an integer in [{minimum}, {maximum}]")
    return value


def _identifier(value: Any, name: str) -> str:
    if type(value) is not str or not value or value != value.strip() or len(value) > 160:
        raise HpLinkValidationError(f"{name} must be a nonempty, trimmed identifier (<=160 characters)")
    return value


def _boolean(value: Any, name: str) -> bool:
    if type(value) is not bool:
        raise HpLinkValidationError(f"{name} must be a boolean")
    return value


@dataclass(frozen=True, slots=True)
class HpSourceSpec:
    source_id: str
    owner_id: str
    origin_skill_id: int
    budget_hp: int
    activation_tick: int
    first_due_tick: int
    expiry_tick: int
    interval_ticks: int

    def __post_init__(self) -> None:
        _identifier(self.source_id, "source_id")
        _identifier(self.owner_id, "owner_id")
        _integer(self.origin_skill_id, "origin_skill_id", 1)
        _integer(self.budget_hp, "budget_hp", 1)
        for name in ("activation_tick", "first_due_tick", "expiry_tick"):
            _integer(getattr(self, name), name)
        _integer(self.interval_ticks, "interval_ticks", 1)
        if not self.activation_tick <= self.first_due_tick < self.expiry_tick:
            raise HpLinkValidationError("source requires activation <= first_due < expiry")


@dataclass(frozen=True, slots=True)
class HpRedirectSpec:
    link_id: str
    source_id: str
    controller_id: str
    recipient_id: str
    fraction_ppm: int
    upkeep_stamina: int
    activation_tick: int
    expiry_tick: int
    source_controller_range_cm: int
    controller_recipient_range_cm: int
    requires_los: bool = True

    def __post_init__(self) -> None:
        for name in ("link_id", "source_id", "controller_id", "recipient_id"):
            _identifier(getattr(self, name), name)
        _integer(self.fraction_ppm, "fraction_ppm", maximum=PPM)
        for name in ("upkeep_stamina", "activation_tick", "expiry_tick",
                     "source_controller_range_cm", "controller_recipient_range_cm"):
            _integer(getattr(self, name), name)
        _boolean(self.requires_los, "requires_los")
        if self.activation_tick >= self.expiry_tick:
            raise HpLinkValidationError("link requires activation < expiry")


@dataclass(frozen=True, slots=True)
class CreateSource:
    spec: HpSourceSpec

    def __post_init__(self) -> None:
        if type(self.spec) is not HpSourceSpec:
            raise HpLinkValidationError("CreateSource requires HpSourceSpec")


@dataclass(frozen=True, slots=True)
class CreateRedirect:
    spec: HpRedirectSpec

    def __post_init__(self) -> None:
        if type(self.spec) is not HpRedirectSpec:
            raise HpLinkValidationError("CreateRedirect requires HpRedirectSpec")


@dataclass(frozen=True, slots=True)
class CancelRedirect:
    link_id: str

    def __post_init__(self) -> None:
        _identifier(self.link_id, "link_id")


@dataclass(frozen=True, slots=True)
class EndSource:
    source_id: str

    def __post_init__(self) -> None:
        _identifier(self.source_id, "source_id")


HpLinkOperation = CreateSource | CreateRedirect | CancelRedirect | EndSource


@dataclass(frozen=True, slots=True)
class HpLinkCommand:
    operation_id: str
    tick: int
    sequence: int
    operation: HpLinkOperation

    def __post_init__(self) -> None:
        _identifier(self.operation_id, "operation_id")
        _integer(self.tick, "command.tick")
        _integer(self.sequence, "command.sequence")
        if type(self.operation) not in (CreateSource, CreateRedirect, CancelRedirect, EndSource):
            raise HpLinkValidationError("unsupported HP-link operation")

    @property
    def order_key(self) -> tuple[int, int, str]:
        return self.tick, self.sequence, self.operation_id


@dataclass(frozen=True, slots=True)
class HpLinkFixture:
    commands: tuple[HpLinkCommand, ...]
    diagnostics_enabled: bool = True

    @property
    def fixture_experiment(self) -> str:
        return HP_LINK_FIXTURE_MARKER

    def __post_init__(self) -> None:
        if type(self.commands) is not tuple or any(type(c) is not HpLinkCommand for c in self.commands):
            raise HpLinkValidationError("fixture.commands must be a tuple of typed HpLinkCommand")
        _boolean(self.diagnostics_enabled, "diagnostics_enabled")
        identifiers: dict[str, HpLinkCommand] = {}
        boundaries: dict[tuple[int, int], HpLinkCommand] = {}
        for command in self.commands:
            previous = identifiers.get(command.operation_id)
            if previous is not None and previous != command:
                raise HpLinkValidationError("conflicting operation_id")
            previous = boundaries.get((command.tick, command.sequence))
            if previous is not None and previous != command:
                raise HpLinkValidationError("ambiguous fixture operation sequence")
            identifiers[command.operation_id] = command
            boundaries[command.tick, command.sequence] = command


@dataclass(slots=True)
class HpSourceState:
    spec: HpSourceSpec
    status: str = "active"
    last_resolved_tick: int | None = None
    ended_at_tick: int | None = None
    cancellation_reason: str | None = None


@dataclass(slots=True)
class HpRedirectState:
    spec: HpRedirectSpec
    source_spec: HpSourceSpec
    status: str = "active"
    last_paid_tick: int | None = None
    last_resolved_tick: int | None = None
    cancelled_at_tick: int | None = None
    cancellation_reason: str | None = None


@dataclass(frozen=True, slots=True)
class HpLinkDiagnostic:
    sequence: int
    kind: str
    tick: int
    source_id: str
    origin_skill_id: int
    owner_id: str
    link_id: str | None = None
    controller_id: str | None = None
    recipient_id: str | None = None
    pulse_id: str | None = None
    source_raw: int = 0
    fraction_ppm: int = 0
    donor_raw: int = 0
    donor_restored: int = 0
    donor_overheal: int = 0
    recipient_raw: int = 0
    recipient_restored: int = 0
    recipient_overheal: int = 0
    payer_id: str | None = None
    paid_stamina: int = 0
    cancellation_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def reject_experimental_result(value: Any) -> None:
    """Fail closed before an ordinary writer decomposes an experimental result.

    Marker checks include event payloads so extracting result.events does not
    accidentally advertise those events as a negotiated legacy replay.
    """
    seen: set[int] = set()

    def visit(item: Any) -> None:
        if item is None or isinstance(item, (str, bytes, int, float, bool)):
            return
        identity = id(item)
        if identity in seen:
            return
        seen.add(identity)
        if isinstance(item, Mapping):
            if item.get("fixture_experiment") is not None:
                raise HpLinkValidationError("experimental HP-link result has no public replay/persistence contract")
            for child in item.values():
                visit(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                visit(child)
        else:
            if getattr(item, "fixture_experiment", None) is not None:
                raise HpLinkValidationError("experimental HP-link result has no public replay/persistence contract")
            for name in ("events", "payload", "raw_payload", "simulation_result", "decision_trace", "rows"):
                child = getattr(item, name, None)
                if child is not None:
                    visit(child)

    visit(value)


def _actor(context: SimulationContext, actor_id: str):
    actor = context.combatants_by_id.get(actor_id)
    if actor is None or actor.snapshot.combatant_id != actor_id:
        raise HpLinkValidationError(f"unknown actor reference: {actor_id}")
    return actor


def _living(actor: Any) -> bool:
    return actor is not None and actor.state != "dead" and actor.hp > 0


def _encounter_actor(context: SimulationContext, actor_id: str) -> HpLinkEncounterActorIdentity:
    matches = [actor for actor in context.hp_link_encounter_identity if actor.combatant_id == actor_id]
    if len(matches) != 1:
        raise HpLinkValidationError(f"unknown original encounter actor reference: {actor_id}")
    return matches[0]


def _validate_origin(context: SimulationContext, spec: HpSourceSpec, *, original: bool = False) -> None:
    if original:
        owner = _encounter_actor(context, spec.owner_id)
        origins = [skill for skill in owner.abilities if skill.skill_instance_id == spec.origin_skill_id]
        if len(origins) != 1 or not origins[0].inert_fixture_origin:
            raise HpLinkValidationError("source origin must identify an original owned inert fixture ability")
        return
    owner = _actor(context, spec.owner_id)
    origins = [skill for skill in owner.snapshot.skills if skill.skill_instance_id == spec.origin_skill_id]
    if len(origins) != 1:
        raise HpLinkValidationError("source origin must identify exactly one existing owner ability")
    # The fixture origin is intentionally inert to ordinary skill execution.
    # It is neither a second legacy HoT nor an authorization for a real skill.
    if not _is_inert_fixture_origin(origins[0]):
        raise HpLinkValidationError("source origin must be an inert hp_link_fixture ability")


def _validate_link_references(context: SimulationContext, spec: HpRedirectSpec, source: HpSourceState,
                              *, original: bool = False) -> None:
    actor_ids = (source.spec.owner_id, spec.controller_id, spec.recipient_id)
    # Restoration authenticates history, not current eligibility. Live absence,
    # death or team changes are observed by process at its next tick boundary.
    teams = ({_encounter_actor(context, actor_id).team_id for actor_id in actor_ids} if original else
             {_actor(context, actor_id).snapshot.team_id for actor_id in actor_ids})
    if len({source.spec.owner_id, spec.controller_id, spec.recipient_id}) != 3:
        raise HpLinkValidationError("source owner, controller, and recipient must be distinct")
    if len(teams) != 1:
        raise HpLinkValidationError("source owner, controller, and recipient must be allies")
    if not source.spec.activation_tick <= spec.activation_tick < spec.expiry_tick <= source.spec.expiry_tick:
        raise HpLinkValidationError("link lifetime must be inside source lifetime")


def _validate_context(context: SimulationContext) -> None:
    _integer(context.current_tick, "context.current_tick")
    if context.combat_profile is not None or context.precision_evidence is not None or context.numeric_execution is not None:
        raise HpLinkValidationError("A1.1 fixtures do not negotiate full/precision/tactical profiles")
    if context.arena_runtime is None:
        raise HpLinkValidationError("fixture requires existing authoritative arena geometry")


@dataclass(slots=True)
class HpLinkState:
    fixture: HpLinkFixture
    start_tick: int = 0
    last_processed_tick: int = -1
    sources: dict[str, HpSourceState] = field(default_factory=dict)
    links: dict[str, HpRedirectState] = field(default_factory=dict)
    applied_operations: dict[str, HpLinkCommand] = field(default_factory=dict)
    last_operation_key: tuple[int, int, str] | None = None
    next_record_sequence: int = 0
    diagnostics: list[HpLinkDiagnostic] = field(default_factory=list)

    def _record(self, context: SimulationContext, kind: str, tick: int, source: HpSourceState,
                link: HpRedirectState | None = None, **values: Any) -> None:
        record = HpLinkDiagnostic(
            sequence=self.next_record_sequence, kind=kind, tick=tick,
            source_id=source.spec.source_id, origin_skill_id=source.spec.origin_skill_id,
            owner_id=source.spec.owner_id,
            link_id=link.spec.link_id if link else None,
            controller_id=link.spec.controller_id if link else None,
            recipient_id=link.spec.recipient_id if link else None,
            **values,
        )
        self.next_record_sequence += 1
        if self.fixture.diagnostics_enabled:
            self.diagnostics.append(record)
        # Both observers describe this completed authoritative transition. The
        # opt-in event capture never drives healing, upkeep or local restoration.
        if context.hp_link_event_capture is not None:
            context.hp_link_event_capture.capture(context, self, record, source, link)

    def apply(self, context: SimulationContext, command: HpLinkCommand) -> None:
        """Apply a typed operation before its boundary; exact retries are no-ops."""
        if type(command) is not HpLinkCommand:
            raise HpLinkValidationError("typed HpLinkCommand required")
        _validate_context(context)
        if command.tick != context.current_tick:
            raise HpLinkValidationError("operation must use its exact current tick boundary")
        previous = self.applied_operations.get(command.operation_id)
        if previous is not None:
            if previous != command:
                raise HpLinkValidationError("conflicting operation_id")
            return
        tick = context.current_tick
        if command.tick != tick or tick != self.last_processed_tick + 1 or tick < self.start_tick:
            raise HpLinkValidationError("operation must precede its exact unresolved tick boundary")
        if self.last_operation_key is not None and command.order_key <= self.last_operation_key:
            raise HpLinkValidationError("operation sequence is out of order")
        if any(c.tick == tick and c.sequence == command.sequence for c in self.applied_operations.values()):
            raise HpLinkValidationError("ambiguous operation sequence")
        operation = command.operation
        if type(operation) is CreateSource:
            spec = operation.spec
            existing = self.sources.get(spec.source_id)
            if existing is not None:
                if existing.spec != spec:
                    raise HpLinkValidationError("conflicting source_id")
            else:
                if spec.source_id in self.links:
                    raise HpLinkValidationError("redirect output cannot be a source identity")
                if spec.activation_tick != tick:
                    raise HpLinkValidationError("source creation must occur at activation_tick")
                _validate_origin(context, spec, original=True)
                _validate_origin(context, spec)
                if not _living(_actor(context, spec.owner_id)):
                    raise HpLinkValidationError("source owner must be alive at creation")
                source = HpSourceState(spec)
                self.sources[spec.source_id] = source
                self._record(context, "source_created", tick, source)
        elif type(operation) is CreateRedirect:
            spec = operation.spec
            existing = self.links.get(spec.link_id)
            if existing is not None:
                if existing.spec != spec:
                    raise HpLinkValidationError("conflicting link_id")
            else:
                if spec.link_id in self.sources:
                    raise HpLinkValidationError("source and link identities must be distinct")
                source = self.sources.get(spec.source_id)
                if source is None or source.status != "active":
                    raise HpLinkValidationError("redirect requires a known active source, never an output/link")
                if spec.activation_tick != tick:
                    raise HpLinkValidationError("redirect creation must occur at activation_tick")
                _validate_link_references(context, spec, source, original=True)
                _validate_link_references(context, spec, source)
                if any(link.status == "active" and link.spec.source_id == spec.source_id for link in self.links.values()):
                    raise HpLinkValidationError("source already has an active outgoing redirect")
                for actor_id in (source.spec.owner_id, spec.controller_id, spec.recipient_id):
                    if not _living(_actor(context, actor_id)):
                        raise HpLinkValidationError("redirect participants must be alive at creation")
                link = HpRedirectState(spec, source.spec)
                self.links[spec.link_id] = link
                self._record(context, "link_created", tick, source, link)
        elif type(operation) is CancelRedirect:
            link = self.links.get(operation.link_id)
            if link is None:
                raise HpLinkValidationError("unknown link reference")
            self._cancel(context, link, tick, "explicit_cancel")
        else:
            source = self.sources.get(operation.source_id)
            if source is None:
                raise HpLinkValidationError("unknown source reference")
            self._end(context, source, tick, "source_removed")
        self.applied_operations[command.operation_id] = command
        self.last_operation_key = command.order_key

    def _cancel(self, context: SimulationContext, link: HpRedirectState, tick: int, reason: str) -> None:
        if link.status != "active":
            return
        source = self.sources.get(link.spec.source_id)
        if source is None:
            raise HpLinkValidationError("corrupted link source reference")
        link.status = "cancelled"
        link.cancelled_at_tick = tick
        link.cancellation_reason = reason
        self._record(context, "link_cancelled", tick, source, link, cancellation_reason=reason)

    def _end(self, context: SimulationContext, source: HpSourceState, tick: int, reason: str) -> None:
        if source.status != "active":
            return
        source.status = "ended"
        source.ended_at_tick = tick
        source.cancellation_reason = reason
        self._record(context, "source_ended", tick, source, cancellation_reason=reason)
        for link_id in sorted(self.links):
            link = self.links[link_id]
            if link.spec.source_id == source.spec.source_id:
                self._cancel(context, link, tick, reason)

    def _link_invalid_reason(self, context: SimulationContext, source: HpSourceState, link: HpRedirectState) -> str | None:
        if context.current_tick >= link.spec.expiry_tick:
            return "link_expired"
        controller = context.combatants_by_id.get(link.spec.controller_id)
        recipient = context.combatants_by_id.get(link.spec.recipient_id)
        for prefix, actor in (("controller", controller), ("recipient", recipient)):
            if actor is None:
                return prefix + "_missing"
            if not _living(actor):
                return prefix + "_dead"
        owner = context.combatants_by_id.get(source.spec.owner_id)
        if owner is None:
            return "source_missing"
        if len({owner.snapshot.team_id, controller.snapshot.team_id, recipient.snapshot.team_id}) != 1:
            return "team_changed"
        # Inspect resolved control state AND active timed control effects: the
        # ordinary per-actor sync runs later in this tick.
        controls = {controller.control_state}
        controls.update(effect.control_state for effect in controller.active_effects
                        if effect.expires_at_tick > context.current_tick)
        if "stun" in controls:
            return "controller_stunned"
        if "silence" in controls:
            return "controller_silenced"
        from app.services.combat_v2.skill_runtime import _distance_cm
        for prefix, first, second, limit in (
            ("source_controller", owner, controller, link.spec.source_controller_range_cm),
            ("controller_recipient", controller, recipient, link.spec.controller_recipient_range_cm),
        ):
            if _distance_cm(first, second) > limit:
                return prefix + "_range"
            if link.spec.requires_los and not context.arena_runtime.has_line_of_sight(
                {"x": first.position_x_cm, "z": first.position_z_cm},
                {"x": second.position_x_cm, "z": second.position_z_cm},
            ):
                return prefix + "_los"
        return None

    def process(self, context: SimulationContext) -> None:
        _validate_context(context)
        tick = context.current_tick
        if tick == self.last_processed_tick:
            return
        if tick != self.last_processed_tick + 1 or tick < self.start_tick:
            raise HpLinkValidationError("HP-link boundaries must be consecutive and never run backwards")
        for command in sorted(self.fixture.commands, key=lambda item: item.order_key):
            if command.tick == tick:
                self.apply(context, command)
        # Normal removal uses EndSource and retains its tombstone. If an owner
        # of the surrounding runtime removes a registry entry, a live link's
        # immutable provenance still permits fail-closed cancellation without
        # losing identity or accidentally turning its output into a source.
        for link_id in sorted(self.links):
            orphan = self.links[link_id]
            if orphan.status == "active" and orphan.spec.source_id not in self.sources:
                spec = orphan.source_spec
                previous_due = (spec.first_due_tick
                                + (self.last_processed_tick - spec.first_due_tick) // spec.interval_ticks
                                * spec.interval_ticks)
                source = HpSourceState(spec, last_resolved_tick=(
                    previous_due if previous_due >= spec.first_due_tick else None))
                self.sources[spec.source_id] = source
                self._end(context, source, tick, "source_missing")
        for source_id in sorted(self.sources):
            source = self.sources[source_id]
            if source.status != "active":
                continue
            owner = context.combatants_by_id.get(source.spec.owner_id)
            reason = ("source_expired" if tick >= source.spec.expiry_tick else
                      "source_missing" if owner is None else "source_dead" if not _living(owner) else None)
            if reason is not None:
                self._end(context, source, tick, reason)
                continue
            active_links = sorted((link for link in self.links.values()
                                   if link.status == "active" and link.spec.source_id == source_id),
                                  key=lambda item: item.spec.link_id)
            if len(active_links) > 1:
                raise HpLinkValidationError("corrupted state: multiple outgoing redirects")
            link = active_links[0] if active_links else None
            if link is not None:
                reason = self._link_invalid_reason(context, source, link)
                if reason is not None:
                    self._cancel(context, link, tick, reason)
                    link = None
            if tick < source.spec.first_due_tick or (tick - source.spec.first_due_tick) % source.spec.interval_ticks:
                continue
            if source.last_resolved_tick is not None and tick <= source.last_resolved_tick:
                raise HpLinkValidationError("source pulse is already resolved or out of order")
            if link is not None:
                reason = self._link_invalid_reason(context, source, link)
                if reason is not None:
                    self._cancel(context, link, tick, reason)
                    link = None
            # Validate every destination before upkeep or the first HP write.
            # A malformed recipient must not leave a paid/partly healed pulse.
            _validate_hp(_actor(context, source.spec.owner_id))
            if link is not None:
                _validate_hp(_actor(context, link.spec.recipient_id))
            if link is not None and not self._pay(context, source, link):
                self._cancel(context, link, tick, "insufficient_stamina")
                link = None
            self._pulse(context, source, link)
        self.last_processed_tick = tick

    def _pay(self, context: SimulationContext, source: HpSourceState, link: HpRedirectState) -> bool:
        from app.services.combat_v2.stamina_runtime import can_spend_stamina, spend_stamina
        controller = _actor(context, link.spec.controller_id)
        value = controller.stamina
        if type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= _MAX_SAFE_INTEGER:
            raise HpLinkValidationError("payer stamina must be finite, nonnegative, safe legacy numeric state")
        tick = context.current_tick
        if link.last_paid_tick is not None and tick <= link.last_paid_tick:
            raise HpLinkValidationError("link pulse payment is already consumed")
        cost = link.spec.upkeep_stamina
        if not can_spend_stamina(controller, cost):
            return False
        # Existing spending clamps by design. Ensure a fully representable debit
        # before calling it, rather than relying on that clamp for affordability.
        if value - (value - cost) != cost:
            raise HpLinkValidationError("upkeep is not exactly representable in payer stamina")
        spend_stamina(context=context, combatant=controller, amount=cost,
                      reason="hp_link_upkeep", extra_payload={
                          "fixture_experiment": HP_LINK_FIXTURE_MARKER,
                          "source_id": source.spec.source_id, "link_id": link.spec.link_id,
                          "pulse_id": f"{source.spec.source_id}@{tick}",
                      })
        link.last_paid_tick = tick
        link.last_resolved_tick = tick
        return True

    def _pulse(self, context: SimulationContext, source: HpSourceState, link: HpRedirectState | None) -> None:
        tick = context.current_tick
        budget = source.spec.budget_hp
        fraction = link.spec.fraction_ppm if link else 0
        recipient_raw = budget * fraction // PPM
        donor_raw = budget - recipient_raw
        owner = _actor(context, source.spec.owner_id)
        donor_restored, donor_overheal = _restore_hp(context, owner, owner, donor_raw, source, link)
        recipient_restored = recipient_overheal = 0
        if link is not None:
            recipient = _actor(context, link.spec.recipient_id)
            recipient_restored, recipient_overheal = _restore_hp(context, owner, recipient, recipient_raw, source, link)
        source.last_resolved_tick = tick
        self._record(context, "pulse", tick, source, link, pulse_id=f"{source.spec.source_id}@{tick}",
                     source_raw=budget, fraction_ppm=fraction,
                     donor_raw=donor_raw, donor_restored=donor_restored, donor_overheal=donor_overheal,
                     recipient_raw=recipient_raw, recipient_restored=recipient_restored,
                     recipient_overheal=recipient_overheal,
                     payer_id=link.spec.controller_id if link else None,
                     paid_stamina=link.spec.upkeep_stamina if link else 0)

    def local_dump(self) -> dict[str, Any]:
        """Versioned LOCAL state only; deliberately rejected by replay writers."""
        return {
            "version": LOCAL_STATE_VERSION, "fixture_experiment": HP_LINK_FIXTURE_MARKER,
            "commands": [_command_dump(c) for c in sorted(self.fixture.commands, key=lambda c: c.order_key)],
            "diagnostics_enabled": self.fixture.diagnostics_enabled,
            "start_tick": self.start_tick, "last_processed_tick": self.last_processed_tick,
            "applied_operations": [_command_dump(c) for c in sorted(self.applied_operations.values(), key=lambda c: c.order_key)],
            "last_operation_key": list(self.last_operation_key) if self.last_operation_key is not None else None,
            "sources": [asdict(self.sources[key]) for key in sorted(self.sources)],
            "links": [asdict(self.links[key]) for key in sorted(self.links)],
            "next_record_sequence": self.next_record_sequence,
            "diagnostics": [record.to_dict() for record in self.diagnostics],
        }

    @classmethod
    def from_local_dump(cls, context: SimulationContext, payload: Mapping[str, Any]) -> HpLinkState:
        """Validate into detached state; never touch actors or install on failure."""
        _validate_context(context)
        expected = {"version", "fixture_experiment", "commands", "diagnostics_enabled", "start_tick",
                    "last_processed_tick", "applied_operations", "last_operation_key", "sources", "links",
                    "next_record_sequence", "diagnostics"}
        _keys(payload, expected, "local state")
        if payload["version"] != LOCAL_STATE_VERSION or payload["fixture_experiment"] != HP_LINK_FIXTURE_MARKER:
            raise HpLinkValidationError("unsupported local HP-link state contract")
        commands = tuple(_command_load(c) for c in _list(payload["commands"], "commands"))
        fixture = HpLinkFixture(commands, _boolean(payload["diagnostics_enabled"], "diagnostics_enabled"))
        start = _integer(payload["start_tick"], "start_tick")
        last = _integer(payload["last_processed_tick"], "last_processed_tick", -1)
        if last < start - 1 or context.current_tick not in (last, last + 1):
            raise HpLinkValidationError("local state/context boundary mismatch")
        state = cls(fixture, start_tick=start, last_processed_tick=last)
        for raw in _list(payload["applied_operations"], "applied_operations"):
            command = _command_load(raw)
            if command.operation_id in state.applied_operations or not start <= command.tick <= last + 1:
                raise HpLinkValidationError("invalid operation receipt")
            if state.last_operation_key is not None and command.order_key <= state.last_operation_key:
                raise HpLinkValidationError("unordered operation receipts")
            state.applied_operations[command.operation_id] = command
            state.last_operation_key = command.order_key
        # Direct operations use the same unambiguous sequence contract as
        # scheduled commands, including during local state restoration.
        HpLinkFixture(tuple(state.applied_operations.values()), fixture.diagnostics_enabled)
        key = payload["last_operation_key"]
        if key is not None:
            if type(key) is not list or len(key) != 3:
                raise HpLinkValidationError("invalid operation boundary shape")
            _integer(key[0], "last_operation_key.tick")
            _integer(key[1], "last_operation_key.sequence")
            _identifier(key[2], "last_operation_key.operation_id")
        if payload["last_operation_key"] != (list(state.last_operation_key) if state.last_operation_key else None):
            raise HpLinkValidationError("operation boundary does not match receipts")
        for raw in _list(payload["sources"], "sources"):
            _keys(raw, {f.name for f in fields(HpSourceState)}, "source state")
            spec = _spec_load(HpSourceSpec, raw["spec"])
            _validate_origin(context, spec, original=True)
            if spec.source_id in state.sources:
                raise HpLinkValidationError("duplicate restored source")
            _status_fields(raw, "active", "ended", "ended_at_tick", last + 1)
            resolved = _optional_tick(raw["last_resolved_tick"], "last_resolved_tick", last)
            end = raw["ended_at_tick"]
            if end is not None and (end < spec.activation_tick or raw["cancellation_reason"] not in
                                    {"source_missing", "source_dead", "source_expired", "source_removed"}):
                raise HpLinkValidationError("invalid source termination")
            if end is not None and end > last and raw["cancellation_reason"] != "source_removed":
                raise HpLinkValidationError("automatic source termination precedes an unresolved boundary")
            if raw["cancellation_reason"] == "source_expired" and end != spec.expiry_tick:
                raise HpLinkValidationError("source expiry tombstone has the wrong boundary")
            through = min(last, spec.expiry_tick - 1, end - 1 if end is not None else last)
            expected_resolved = (spec.first_due_tick + (through - spec.first_due_tick) // spec.interval_ticks * spec.interval_ticks
                                 if through >= spec.first_due_tick else None)
            if resolved != expected_resolved:
                raise HpLinkValidationError("source consumed-pulse boundary is inconsistent")
            if raw["status"] == "active" and last >= spec.expiry_tick:
                raise HpLinkValidationError("expired source restored as active")
            state.sources[spec.source_id] = HpSourceState(spec, raw["status"], resolved, end, raw["cancellation_reason"])
        for raw in _list(payload["links"], "links"):
            _keys(raw, {f.name for f in fields(HpRedirectState)}, "link state")
            spec = _spec_load(HpRedirectSpec, raw["spec"])
            source_spec = _spec_load(HpSourceSpec, raw["source_spec"])
            source = state.sources.get(spec.source_id)
            if source is None or spec.link_id in state.links or spec.link_id in state.sources:
                raise HpLinkValidationError("invalid restored link/source identity")
            if source_spec != source.spec:
                raise HpLinkValidationError("restored link origin differs from its source")
            _validate_link_references(context, spec, source, original=True)
            _status_fields(raw, "active", "cancelled", "cancelled_at_tick", last + 1)
            cancelled = raw["cancelled_at_tick"]
            if cancelled is not None and cancelled < spec.activation_tick:
                raise HpLinkValidationError("link cancelled before activation")
            if cancelled is not None and cancelled > last and raw["cancellation_reason"] not in {
                "explicit_cancel", "source_removed",
            }:
                raise HpLinkValidationError("automatic link cancellation precedes an unresolved boundary")
            if raw["cancellation_reason"] == "link_expired" and cancelled != spec.expiry_tick:
                raise HpLinkValidationError("link expiry tombstone has the wrong boundary")
            paid = _optional_tick(raw["last_paid_tick"], "last_paid_tick", last)
            resolved = _optional_tick(raw["last_resolved_tick"], "last_resolved_tick", last)
            if paid != resolved:
                raise HpLinkValidationError("link payment and pulse boundaries differ")
            if paid is not None and (paid < spec.activation_tick or paid >= spec.expiry_tick
                    or paid < source.spec.first_due_tick
                    or (paid - source.spec.first_due_tick) % source.spec.interval_ticks
                    or source.last_resolved_tick is None or paid > source.last_resolved_tick
                    or (raw["cancelled_at_tick"] is not None and paid >= raw["cancelled_at_tick"])):
                raise HpLinkValidationError("invalid consumed link payment")
            if raw["status"] == "active" and (source.status != "active" or last >= spec.expiry_tick):
                raise HpLinkValidationError("inactive source/expired link restored as active")
            through = min(last, spec.expiry_tick - 1,
                          cancelled - 1 if cancelled is not None else last)
            latest_due = (source.spec.first_due_tick
                          + (through - source.spec.first_due_tick) // source.spec.interval_ticks
                          * source.spec.interval_ticks)
            expected_paid = latest_due if latest_due >= max(spec.activation_tick, source.spec.first_due_tick) else None
            if paid != expected_paid:
                raise HpLinkValidationError("link consumed-payment boundary is inconsistent")
            state.links[spec.link_id] = HpRedirectState(spec, source_spec, raw["status"], paid, resolved,
                                                      raw["cancelled_at_tick"], raw["cancellation_reason"])
        state._validate_receipts()
        state.next_record_sequence = _integer(payload["next_record_sequence"], "next_record_sequence")
        expected_records = len(state.sources) + len(state.links)
        expected_records += sum(source.status == "ended" for source in state.sources.values())
        expected_records += sum(link.status == "cancelled" for link in state.links.values())
        expected_records += sum((source.last_resolved_tick - source.spec.first_due_tick) // source.spec.interval_ticks + 1
                                for source in state.sources.values() if source.last_resolved_tick is not None)
        if state.next_record_sequence != expected_records:
            raise HpLinkValidationError("record sequence differs from lifecycle and consumed pulse state")
        diagnostic_identities: set[tuple] = set()
        for raw in _list(payload["diagnostics"], "diagnostics"):
            _keys(raw, {f.name for f in fields(HpLinkDiagnostic)}, "diagnostic")
            _validate_diagnostic(raw, state, last + 1)
            record = HpLinkDiagnostic(**raw)
            identity = (("pulse", record.source_id, record.tick) if record.kind == "pulse"
                        else (record.kind, record.link_id or record.source_id))
            if identity in diagnostic_identities:
                raise HpLinkValidationError("duplicate diagnostic lifecycle/pulse identity")
            diagnostic_identities.add(identity)
            if record.sequence != len(state.diagnostics):
                raise HpLinkValidationError("unordered diagnostic sequence")
            if state.diagnostics and record.tick < state.diagnostics[-1].tick:
                raise HpLinkValidationError("diagnostic ticks run backwards")
            state.diagnostics.append(record)
        if (fixture.diagnostics_enabled and len(state.diagnostics) != state.next_record_sequence
                or not fixture.diagnostics_enabled and state.diagnostics):
            raise HpLinkValidationError("diagnostic sequence/trace policy mismatch")
        if state.local_dump() != dict(payload):
            raise HpLinkValidationError("local state is not canonical")
        return state

    def _validate_receipts(self) -> None:
        sources: dict[str, HpSourceSpec] = {}
        links: dict[str, HpRedirectSpec] = {}
        ended_by_operations: set[str] = set()
        cancelled_by_operations: set[str] = set()
        for command in self.applied_operations.values():
            op = command.operation
            if type(op) is CreateSource:
                if op.spec.source_id in sources and sources[op.spec.source_id] != op.spec:
                    raise HpLinkValidationError("conflicting source receipts")
                if op.spec.source_id not in sources and command.tick != op.spec.activation_tick:
                    raise HpLinkValidationError("invalid source activation receipt")
                sources[op.spec.source_id] = op.spec
            elif type(op) is CreateRedirect:
                if op.spec.source_id not in sources:
                    raise HpLinkValidationError("link receipt precedes source")
                if op.spec.link_id in links and links[op.spec.link_id] != op.spec:
                    raise HpLinkValidationError("conflicting link receipts")
                if op.spec.link_id not in links:
                    if command.tick != op.spec.activation_tick:
                        raise HpLinkValidationError("invalid link activation receipt")
                    source = self.sources.get(op.spec.source_id)
                    if source is None or (source.ended_at_tick is not None and (
                        source.ended_at_tick < command.tick or op.spec.source_id in ended_by_operations
                    )):
                        raise HpLinkValidationError("link creation receipt follows source termination")
                    # Commands execute before automatic invalidation. At the
                    # same tick only an earlier explicit cancellation can free
                    # the one outgoing slot; an expiry later in that tick cannot.
                    for previous_id, previous_spec in links.items():
                        if previous_spec.source_id != op.spec.source_id:
                            continue
                        previous = self.links.get(previous_id)
                        if previous is None:
                            raise HpLinkValidationError("link receipt has no state")
                        if previous_id not in cancelled_by_operations and (
                            previous.cancelled_at_tick is None or previous.cancelled_at_tick >= command.tick
                        ):
                            raise HpLinkValidationError("overlapping outgoing redirect creation receipts")
                links[op.spec.link_id] = op.spec
            elif type(op) is CancelRedirect and op.link_id not in links:
                raise HpLinkValidationError("cancel receipt has no link")
            elif type(op) is EndSource and op.source_id not in sources:
                raise HpLinkValidationError("end receipt has no source")
            if type(op) is CancelRedirect:
                link = self.links.get(op.link_id)
                if link is None or link.status != "cancelled" or link.cancelled_at_tick > command.tick:
                    raise HpLinkValidationError("cancel receipt cannot restore an active link or later tombstone")
                if (link.cancelled_at_tick == command.tick and op.link_id not in cancelled_by_operations
                        and link.cancellation_reason != "explicit_cancel"):
                    raise HpLinkValidationError("cancel receipt disagrees with same-boundary termination order")
                cancelled_by_operations.add(op.link_id)
            if type(op) is EndSource:
                source = self.sources.get(op.source_id)
                if source is None or source.status != "ended" or source.ended_at_tick > command.tick:
                    raise HpLinkValidationError("end receipt cannot restore an active source or later tombstone")
                if (source.ended_at_tick == command.tick and op.source_id not in ended_by_operations
                        and source.cancellation_reason != "source_removed"):
                    raise HpLinkValidationError("end receipt disagrees with same-boundary termination order")
                ended_by_operations.add(op.source_id)
                cancelled_by_operations.update(link_id for link_id, spec in links.items()
                                               if spec.source_id == op.source_id)
        if sources != {key: item.spec for key, item in self.sources.items()} or links != {key: item.spec for key, item in self.links.items()}:
            raise HpLinkValidationError("state identities differ from creation receipts")
        for source_id in self.sources:
            if sum(link.status == "active" and link.spec.source_id == source_id for link in self.links.values()) > 1:
                raise HpLinkValidationError("multiple restored outgoing redirects")
        for source in self.sources.values():
            if source.cancellation_reason == "source_removed" and not any(
                type(command.operation) is EndSource and command.operation.source_id == source.spec.source_id
                and command.tick == source.ended_at_tick for command in self.applied_operations.values()
            ):
                raise HpLinkValidationError("source removal is missing its operation receipt")
        for link in self.links.values():
            source = self.sources[link.spec.source_id]
            if source.status == "ended" and (link.status != "cancelled" or link.cancelled_at_tick > source.ended_at_tick):
                raise HpLinkValidationError("ended source did not terminate its dependent link")
            if link.cancellation_reason in {"source_missing", "source_dead", "source_expired", "source_removed"} and (
                source.status != "ended" or link.cancelled_at_tick != source.ended_at_tick
                or link.cancellation_reason != source.cancellation_reason
            ):
                raise HpLinkValidationError("dependent source cancellation lost its provenance")
            if link.cancellation_reason == "explicit_cancel" and not any(
                type(command.operation) is CancelRedirect and command.operation.link_id == link.spec.link_id
                and command.tick == link.cancelled_at_tick for command in self.applied_operations.values()
            ):
                raise HpLinkValidationError("explicit cancellation is missing its operation receipt")
        for command in self.fixture.commands:
            previous = self.applied_operations.get(command.operation_id)
            if previous is not None and previous != command:
                raise HpLinkValidationError("future fixture conflicts with operation receipt")
            if command.tick <= self.last_processed_tick and previous is None:
                raise HpLinkValidationError("processed boundary has an unconsumed command")

    def _link_for_consumed_pulse(self, source_id: str, tick: int) -> HpRedirectState | None:
        """Resolve historical attribution from lifecycle/payment state alone."""
        matches = [link for link in self.links.values()
                   if link.spec.source_id == source_id
                   and link.spec.activation_tick <= tick < link.spec.expiry_tick
                   and (link.cancelled_at_tick is None or tick < link.cancelled_at_tick)]
        if len(matches) > 1:
            raise HpLinkValidationError("multiple historical outgoing redirects for one pulse")
        if not matches:
            return None
        link = matches[0]
        if link.last_paid_tick is None or tick > link.last_paid_tick or link.last_resolved_tick != link.last_paid_tick:
            raise HpLinkValidationError("historical redirect pulse lacks its consumed payment")
        return link


def _restore_hp(context: SimulationContext, owner: Any, target: Any, raw: int,
                source: HpSourceState, link: HpRedirectState | None) -> tuple[int, int]:
    from app.schemas.combat_v2_events import CombatV2EventType
    from app.services.combat_v2.precision_runtime import pre_heal
    before, maximum = _validate_hp(target)
    restored = min(maximum - before, raw)
    pre_heal(context, owner, target, restored, raw)
    target.hp = before + restored
    owner.healing_done += restored
    owner.last_target_id = target.snapshot.combatant_id
    context.emitter.emit(tick=context.current_tick, phase=context.current_phase,
                         event_type=CombatV2EventType.HEAL, actor=owner, targets=[target],
                         position_x_cm=target.position_x_cm, position_z_cm=target.position_z_cm,
                         facing_deg=target.facing_deg, payload={
                             "fixture_experiment": HP_LINK_FIXTURE_MARKER,
                             "source_kind": "hp_link_fixture", "source_id": source.spec.source_id,
                             "source_skill_id": source.spec.origin_skill_id,
                             "link_id": link.spec.link_id if link else None,
                             "controller_id": link.spec.controller_id if link else None,
                             "pulse_id": f"{source.spec.source_id}@{context.current_tick}",
                             "amount": restored, "raw_amount": raw, "overheal": raw - restored,
                             "resulting_hp": target.hp, "target_id": target.snapshot.combatant_id,
                         }, importance=20, cinematic_tags=["periodic_tick"])
    return restored, raw - restored


def _validate_hp(target: Any) -> tuple[int, int]:
    if not _living(target):
        raise HpLinkValidationError("HP stream cannot restore a dead target")
    before = _integer(target.hp, "target.hp")
    maximum = _integer(target.snapshot.max_hp, "target.max_hp", 1)
    if before > maximum:
        raise HpLinkValidationError("target HP exceeds maximum")
    return before, maximum


def install_fixture(context: SimulationContext, fixture: HpLinkFixture) -> HpLinkState:
    if type(fixture) is not HpLinkFixture:
        raise HpLinkValidationError("explicit typed HpLinkFixture required")
    _validate_context(context)
    if context.hp_link_state is not None:
        raise HpLinkValidationError("HP-link fixture already installed")
    if any(command.tick < context.current_tick for command in fixture.commands):
        raise HpLinkValidationError("fixture contains operations before installation")
    state = HpLinkState(fixture, start_tick=context.current_tick, last_processed_tick=context.current_tick - 1)
    context.hp_link_state = state
    return state


def process_hp_links(context: SimulationContext) -> None:
    state = context.hp_link_state
    if state is None:
        return
    if type(state) is not HpLinkState:
        raise HpLinkValidationError("invalid HP-link subsystem state")
    state.process(context)


def _keys(raw: Any, expected: set[str], name: str) -> None:
    if type(raw) is not dict or set(raw) != expected:
        raise HpLinkValidationError(f"invalid {name} fields")


def _list(raw: Any, name: str) -> list:
    if type(raw) is not list:
        raise HpLinkValidationError(f"{name} must be a list")
    return raw


def _spec_load(cls: Any, raw: Any):
    _keys(raw, {f.name for f in fields(cls)}, cls.__name__)
    return cls(**raw)


def _command_dump(command: HpLinkCommand) -> dict[str, Any]:
    return {"operation_id": command.operation_id, "tick": command.tick, "sequence": command.sequence,
            "operation": {"kind": type(command.operation).__name__, **asdict(command.operation)}}


def _command_load(raw: Any) -> HpLinkCommand:
    _keys(raw, {"operation_id", "tick", "sequence", "operation"}, "command")
    op = raw["operation"]
    if type(op) is not dict:
        raise HpLinkValidationError("invalid operation")
    kind = op.get("kind")
    if kind in ("CreateSource", "CreateRedirect"):
        _keys(op, {"kind", "spec"}, "create operation")
        operation = (CreateSource(_spec_load(HpSourceSpec, op["spec"])) if kind == "CreateSource"
                     else CreateRedirect(_spec_load(HpRedirectSpec, op["spec"])))
    elif kind == "CancelRedirect":
        _keys(op, {"kind", "link_id"}, "cancel operation")
        operation = CancelRedirect(op["link_id"])
    elif kind == "EndSource":
        _keys(op, {"kind", "source_id"}, "end operation")
        operation = EndSource(op["source_id"])
    else:
        raise HpLinkValidationError("unsupported operation kind")
    return HpLinkCommand(raw["operation_id"], raw["tick"], raw["sequence"], operation)


def _optional_tick(value: Any, name: str, latest: int) -> int | None:
    if value is not None:
        _integer(value, name)
        if value > latest:
            raise HpLinkValidationError(f"{name} is after the resolved boundary")
    return value


def _status_fields(raw: dict, active: str, inactive: str, time_key: str, latest: int) -> None:
    if type(raw["status"]) is not str or raw["status"] not in (active, inactive):
        raise HpLinkValidationError("unknown lifecycle status")
    at = _optional_tick(raw[time_key], time_key, latest)
    reason = raw["cancellation_reason"]
    if raw["status"] == active:
        if at is not None or reason is not None:
            raise HpLinkValidationError("active state has cancellation tombstone")
    elif at is None or type(reason) is not str or reason not in _CANCELLATION_REASONS:
        raise HpLinkValidationError("inactive state is missing a valid tombstone")


_CANCELLATION_REASONS = frozenset({
    "source_missing", "source_dead", "source_expired", "source_removed", "controller_missing",
    "controller_dead", "recipient_missing", "recipient_dead", "controller_stunned", "controller_silenced",
    "source_controller_range", "source_controller_los", "controller_recipient_range", "controller_recipient_los",
    "link_expired", "explicit_cancel", "insufficient_stamina", "team_changed",
})


def _validate_diagnostic(raw: dict, state: HpLinkState, latest: int) -> None:
    for name in ("sequence", "tick", "origin_skill_id", "source_raw", "fraction_ppm", "donor_raw", "donor_restored",
                 "donor_overheal", "recipient_raw", "recipient_restored", "recipient_overheal", "paid_stamina"):
        _integer(raw[name], "diagnostic." + name)
    for name in ("source_id", "owner_id"):
        _identifier(raw[name], "diagnostic." + name)
    for name in ("link_id", "controller_id", "recipient_id", "payer_id"):
        if raw[name] is not None:
            _identifier(raw[name], "diagnostic." + name)
    if type(raw["kind"]) is not str:
        raise HpLinkValidationError("invalid diagnostic kind")
    if raw["tick"] > latest or raw["kind"] not in {"source_created", "link_created", "source_ended", "link_cancelled", "pulse"}:
        raise HpLinkValidationError("invalid diagnostic kind/boundary")
    source = state.sources.get(raw["source_id"])
    if source is None or raw["origin_skill_id"] != source.spec.origin_skill_id or raw["owner_id"] != source.spec.owner_id:
        raise HpLinkValidationError("invalid diagnostic provenance")
    link = state.links.get(raw["link_id"]) if raw["link_id"] is not None else None
    if raw["link_id"] is not None and (link is None or link.spec.source_id != source.spec.source_id):
        raise HpLinkValidationError("invalid diagnostic link")
    if raw["controller_id"] != (link.spec.controller_id if link else None) or raw["recipient_id"] != (link.spec.recipient_id if link else None):
        raise HpLinkValidationError("invalid diagnostic attribution")
    if raw["kind"] == "pulse":
        expected_link = state._link_for_consumed_pulse(source.spec.source_id, raw["tick"])
        if raw["link_id"] != (expected_link.spec.link_id if expected_link else None):
            raise HpLinkValidationError("diagnostic pulse link differs from lifecycle/payment history")
        link = expected_link
        if (raw["tick"] > state.last_processed_tick or raw["tick"] < source.spec.first_due_tick
                or (raw["tick"] - source.spec.first_due_tick) % source.spec.interval_ticks
                or raw["tick"] >= source.spec.expiry_tick
                or source.last_resolved_tick is None or raw["tick"] > source.last_resolved_tick
                or (source.ended_at_tick is not None and raw["tick"] >= source.ended_at_tick)
                or (link is not None and (raw["tick"] < link.spec.activation_tick or raw["tick"] >= link.spec.expiry_tick
                    or (link.cancelled_at_tick is not None and raw["tick"] >= link.cancelled_at_tick)))
                or raw["source_raw"] != source.spec.budget_hp or raw["fraction_ppm"] != (link.spec.fraction_ppm if link else 0)
                or raw["recipient_raw"] != raw["source_raw"] * raw["fraction_ppm"] // PPM
                or raw["donor_raw"] + raw["recipient_raw"] != raw["source_raw"]
                or raw["donor_restored"] + raw["donor_overheal"] != raw["donor_raw"]
                or raw["recipient_restored"] + raw["recipient_overheal"] != raw["recipient_raw"]
                or raw["paid_stamina"] != (link.spec.upkeep_stamina if link else 0)
                or raw["payer_id"] != (link.spec.controller_id if link else None)
                or raw["pulse_id"] != f"{source.spec.source_id}@{raw['tick']}"):
            raise HpLinkValidationError("diagnostic pulse does not conserve/account its source")
        if raw["cancellation_reason"] is not None:
            raise HpLinkValidationError("pulse record has a cancellation reason")
    else:
        if any(raw[name] != 0 for name in ("source_raw", "fraction_ppm", "donor_raw", "donor_restored",
                                          "donor_overheal", "recipient_raw", "recipient_restored",
                                          "recipient_overheal", "paid_stamina")) or raw["pulse_id"] is not None or raw["payer_id"] is not None:
            raise HpLinkValidationError("lifecycle record cannot claim a pulse or resource payment")
        kind = raw["kind"]
        if kind == "source_created":
            valid = link is None and raw["tick"] == source.spec.activation_tick and raw["cancellation_reason"] is None
        elif kind == "link_created":
            valid = link is not None and raw["tick"] == link.spec.activation_tick and raw["cancellation_reason"] is None
        elif kind == "source_ended":
            valid = (link is None and source.status == "ended" and raw["tick"] == source.ended_at_tick
                     and raw["cancellation_reason"] == source.cancellation_reason)
        else:
            valid = (link is not None and link.status == "cancelled" and raw["tick"] == link.cancelled_at_tick
                     and raw["cancellation_reason"] == link.cancellation_reason)
        if not valid:
            raise HpLinkValidationError("lifecycle diagnostic differs from its state tombstone")


__all__ = ["HP_LINK_FIXTURE_MARKER", "LOCAL_STATE_VERSION", "HpLinkValidationError", "HpSourceSpec",
           "HpRedirectSpec", "CreateSource", "CreateRedirect", "CancelRedirect", "EndSource", "HpLinkCommand",
           "HpLinkFixture", "HpLinkDiagnostic", "HpLinkState", "install_fixture", "process_hp_links",
           "reject_experimental_result"]
