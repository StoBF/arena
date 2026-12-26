"""A1.1 encounter-local contracts; fixtures never authorize production heroes.

The suite combines arithmetic/state checks with the actual kernel boundary and
bounded complete battles. It does not claim whole-kernel recovery or replay seek.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.hp_link_runtime import (
    HP_LINK_FIXTURE_MARKER, CancelRedirect, CreateRedirect, CreateSource, EndSource,
    HpLinkCommand, HpLinkFixture, HpLinkState, HpLinkValidationError,
    HpRedirectSpec, HpSourceSpec, install_fixture, process_hp_links,
)
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel, run_battle
from scripts.run_hp_link_fixture import (
    accounting_examples, bounded_fights, fixture_commands, fixture_initial_state,
    held_context, resource_view,
)


def context_with_fixture(*, initial=None, fixture=None):
    context = held_context(initial)
    install_fixture(context, fixture or fixture_commands())
    process_hp_links(context)
    return context


def advance(context, tick, *, kernel=None):
    context.current_tick = tick
    if kernel is None:
        process_hp_links(context)
    else:
        kernel._process_tick(context)


def pulses(context):
    return [row.to_dict() for row in context.hp_link_state.diagnostics if row.kind == "pulse"]


def operation(context, op, *, key="operation:extra", sequence=10):
    if context.current_tick <= context.hp_link_state.last_processed_tick:
        context.current_tick = context.hp_link_state.last_processed_tick + 1
    command = HpLinkCommand(key, context.current_tick, sequence, op)
    context.hp_link_state.apply(context, command)
    return command


def core_state(context):
    payload = deepcopy(context.hp_link_state.local_dump())
    for key in ("diagnostics", "diagnostics_enabled", "next_record_sequence"):
        payload.pop(key, None)
    return payload


@pytest.mark.parametrize("name,donor,recipient,donor_over,recipient_over,paid", [
    ("split_20", 8, 12, 0, 0, 5), ("full_donor", 0, 12, 8, 0, 5),
    ("recipient_missing_3", 8, 3, 0, 9, 5), ("cannot_pay", 20, 0, 0, 0, 0),
    ("odd_budget", 4, 3, 0, 0, 5), ("source_only", 20, 0, 0, 0, 0),
])
def test_required_examples_reconcile_actual_kernel_hp_and_stamina(
    name, donor, recipient, donor_over, recipient_over, paid,
):
    row = next(row for row in accounting_examples() if row["case"] == name)
    pulse = row["pulse"]
    assert row["reconciled"]
    assert (pulse["donor_restored"], pulse["recipient_restored"],
            pulse["donor_overheal"], pulse["recipient_overheal"], pulse["paid_stamina"]) == (
                donor, recipient, donor_over, recipient_over, paid)
    assert pulse["source_raw"] == pulse["donor_raw"] + pulse["recipient_raw"]
    assert pulse["donor_raw"] == donor + donor_over
    assert pulse["recipient_raw"] == recipient + recipient_over


def test_unmitigated_stream_does_not_change_legacy_hot_mitigation():
    from app.services.combat_v2.periodic_runtime import apply_periodic_effects, resolve_due_periodic_ticks
    from app.services.combat_v2.runtime_models import CompiledEffect
    from app.services.combat_v2.stat_coupling import mitigate_periodic_damage
    initial = fixture_initial_state(defense=500)
    context = context_with_fixture(initial=initial)
    advance(context, 1)
    assert context.combatants_by_id["a0"].hp == 48
    assert context.combatants_by_id["c0"].hp == 52
    old = held_context(initial)
    actor = old.combatants_by_id["a0"]
    skill = actor.snapshot.skills[0].model_copy(update={"effects": [CompiledEffect(
        effect_row_id=99, effect_type="heal", effect_target="health", magnitude=20,
        duration_ticks=4, tick_interval_ticks=1)]})
    apply_periodic_effects(context=old, source=actor, target=actor, skill=skill)
    old.current_tick = 1
    resolve_due_periodic_ticks(old)
    expected = mitigate_periodic_damage(20, target=actor.snapshot, true_damage=False)
    assert actor.hp == 40 + expected
    assert expected < 20


@pytest.mark.parametrize("field,value", [
    ("budget_hp", True), ("budget_hp", 1.5), ("budget_hp", "20"),
    ("budget_hp", -1), ("budget_hp", 0), ("budget_hp", 10**100),
    ("interval_ticks", False), ("interval_ticks", 0), ("interval_ticks", -1),
    ("activation_tick", -1), ("activation_tick", True), ("first_due_tick", -1),
    ("expiry_tick", 0), ("expiry_tick", 1), ("origin_skill_id", True),
])
def test_source_numeric_and_schedule_inputs_are_strict(field, value):
    source = fixture_commands().commands[0].operation.spec
    with pytest.raises((HpLinkValidationError, TypeError, ValueError)):
        changed = replace(source, **{field: value})
        context = held_context()
        install_fixture(context, HpLinkFixture((HpLinkCommand("bad", 0, 0, CreateSource(changed)),)))
        process_hp_links(context)


@pytest.mark.parametrize("field,value", [
    ("fraction_ppm", True), ("fraction_ppm", 0.6), ("fraction_ppm", -1),
    ("fraction_ppm", 1000001), ("upkeep_stamina", False), ("upkeep_stamina", -1),
    ("upkeep_stamina", 2.5), ("source_controller_range_cm", -1),
    ("source_controller_range_cm", True), ("controller_recipient_range_cm", "1000"),
    ("expiry_tick", 0), ("activation_tick", -1), ("requires_los", 1),
])
def test_redirect_numeric_and_schedule_inputs_are_strict(field, value):
    fixture = fixture_commands()
    link = fixture.commands[1].operation.spec
    with pytest.raises((HpLinkValidationError, TypeError, ValueError)):
        changed = replace(link, **{field: value})
        context = held_context()
        install_fixture(context, HpLinkFixture((fixture.commands[0],
            HpLinkCommand("bad", 0, 1, CreateRedirect(changed)))))
        process_hp_links(context)


@pytest.mark.parametrize("field,value", [
    ("owner_id", "missing"), ("origin_skill_id", 99999),
    ("origin_skill_id", 1002),
])
def test_incompatible_source_references_are_rejected_atomically(field, value):
    context = context_with_fixture(fixture=fixture_commands(with_link=False))
    before = context.hp_link_state.local_dump()
    spec = replace(fixture_commands().commands[0].operation.spec,
                   source_id="source:invalid", activation_tick=1, first_due_tick=2, **{field: value})
    with pytest.raises(HpLinkValidationError):
        operation(context, CreateSource(spec))
    assert context.hp_link_state.local_dump() == before


@pytest.mark.parametrize("field,value", [
    ("source_id", "missing"), ("source_id", "link:abc"),
    ("controller_id", "missing"), ("recipient_id", "missing"),
    ("controller_id", "e0"), ("recipient_id", "e0"),
    ("controller_id", "a0"), ("recipient_id", "a0"), ("recipient_id", "b0"),
])
def test_redirect_references_and_output_as_source_are_rejected_atomically(field, value):
    context = context_with_fixture()
    before = context.hp_link_state.local_dump()
    spec = replace(fixture_commands().commands[1].operation.spec,
                   link_id="link:invalid", activation_tick=1, **{field: value})
    with pytest.raises(HpLinkValidationError):
        operation(context, CreateRedirect(spec))
    assert context.hp_link_state.local_dump() == before


def test_duplicate_commands_source_identity_cancel_and_boundary_are_idempotent():
    fixture = fixture_commands()
    context = context_with_fixture(fixture=fixture)
    initial_state = context.hp_link_state.local_dump()
    for command in fixture.commands:
        context.hp_link_state.apply(context, command)
    assert context.hp_link_state.local_dump() == initial_state
    operation(context, CreateSource(fixture.commands[0].operation.spec), key="same-source")
    operation(context, CreateRedirect(fixture.commands[1].operation.spec), key="same-link", sequence=11)
    advance(context, 1)
    after = resource_view(context), context.hp_link_state.local_dump(), len(context.events)
    process_hp_links(context)
    assert (resource_view(context), context.hp_link_state.local_dump(), len(context.events)) == after
    cancelled = operation(context, CancelRedirect("link:abc"), key="cancel", sequence=12)
    context.hp_link_state.apply(context, cancelled)
    operation(context, CancelRedirect("link:abc"), key="cancel-again", sequence=13)
    assert sum(row.kind == "link_cancelled" for row in context.hp_link_state.diagnostics) == 1
    advance(context, 2)
    assert context.combatants_by_id["b0"].stamina == 45
    assert pulses(context)[-1]["donor_raw"] == 20
    assert len(context.hp_link_state.sources) == 1


def test_conflicting_ids_second_link_and_backwards_processing_fail_without_mutation():
    context = context_with_fixture()
    fixture = fixture_commands()
    operations = [
        CreateSource(replace(fixture.commands[0].operation.spec, budget_hp=21)),
        CreateRedirect(replace(fixture.commands[1].operation.spec, fraction_ppm=1)),
        CreateRedirect(replace(fixture.commands[1].operation.spec, link_id="second", activation_tick=1)),
    ]
    for index, op in enumerate(operations):
        before = context.hp_link_state.local_dump()
        with pytest.raises(HpLinkValidationError):
            operation(context, op, key=f"conflict:{index}")
        assert context.hp_link_state.local_dump() == before
    with pytest.raises(HpLinkValidationError):
        context.hp_link_state.apply(context, replace(fixture.commands[0],
            operation=CreateSource(replace(fixture.commands[0].operation.spec, budget_hp=2))))
    advance(context, 1)
    for tick in (0, 3):
        context.current_tick = tick
        with pytest.raises(HpLinkValidationError):
            process_hp_links(context)


@pytest.mark.parametrize("fraction", [0, 1000000])
def test_fraction_endpoints_and_full_recipient_still_pay(fraction):
    context = context_with_fixture(initial=fixture_initial_state(hp_c=100),
        fixture=fixture_commands(fraction=fraction))
    advance(context, 1)
    assert context.hp_link_state.links["link:abc"].status == "active"
    assert context.combatants_by_id["b0"].stamina == 45
    assert pulses(context)[0]["recipient_overheal"] == (20 if fraction else 0)


def test_exact_payment_depletion_nonpulse_ticks_and_no_cooldown_or_snapshot_mutation():
    initial = fixture_initial_state(stamina_b=5)
    frozen = initial.model_dump(mode="json")
    context = context_with_fixture(initial=initial, fixture=fixture_commands(interval=2, expiry=6))
    payer = context.combatants_by_id["b0"]
    payer.cooldowns_until_tick[1002] = 99
    payer.global_cooldown_until_tick = 7
    advance(context, 1)
    assert payer.stamina == 0
    assert context.hp_link_state.links["link:abc"].last_paid_tick == 1
    advance(context, 2)
    assert len(pulses(context)) == 1 and payer.stamina == 0
    advance(context, 3)
    assert pulses(context)[-1]["donor_raw"] == 20 and payer.stamina == 0
    assert context.hp_link_state.links["link:abc"].cancellation_reason == "insufficient_stamina"
    assert payer.cooldowns_until_tick == {1002: 99} and payer.global_cooldown_until_tick == 7
    assert initial.model_dump(mode="json") == frozen
    assert all(actor.snapshot.model_dump() == snapshot.model_dump()
               for snapshot in initial.participants
               for actor in [context.combatants_by_id[snapshot.combatant_id]])


@pytest.mark.parametrize("actor_id", ["a0", "c0"])
@pytest.mark.parametrize("invalid_hp", [True, 101])
def test_invalid_destination_hp_rejects_before_payment_or_any_pulse_mutation(actor_id, invalid_hp):
    context = context_with_fixture()
    context.combatants_by_id[actor_id].hp = invalid_hp
    before = resource_view(context), context.hp_link_state.local_dump(), len(context.events)
    with pytest.raises(HpLinkValidationError):
        advance(context, 1)
    assert (resource_view(context), context.hp_link_state.local_dump(), len(context.events)) == before
    assert context.combatants_by_id["b0"].stamina == 50


@pytest.mark.parametrize("actor_id,missing,reason", [
    ("a0", False, "source_dead"), ("b0", False, "controller_dead"),
    ("c0", False, "recipient_dead"), ("b0", True, "controller_missing"),
    ("c0", True, "recipient_missing"), ("a0", True, "source_missing"),
])
def test_dead_or_missing_actors_cancel_before_allocation(actor_id, missing, reason):
    context = context_with_fixture()
    actor = context.combatants_by_id[actor_id]
    if missing:
        del context.combatants_by_id[actor_id]
    else:
        actor.hp, actor.state = 0, "dead"
    advance(context, 1)
    assert context.hp_link_state.links["link:abc"].cancellation_reason == reason
    assert actor.hp == ((100 if actor_id == "b0" else 40) if missing else 0)
    if actor_id == "a0":
        assert pulses(context) == []
    else:
        assert pulses(context)[0]["donor_raw"] == 20
    assert context.combatants_by_id.get("b0", actor).stamina == 50


@pytest.mark.parametrize("owner_state", ["stun", "silence"])
@pytest.mark.parametrize("controller_state,cancelled", [("stun", True), ("silence", True), ("root", False)])
def test_controller_interrupt_policy_and_passive_owner_controls(owner_state, controller_state, cancelled):
    context = context_with_fixture()
    context.combatants_by_id["a0"].control_state = owner_state
    context.combatants_by_id["b0"].control_state = controller_state
    advance(context, 1)
    assert context.hp_link_state.sources["source:a"].status == "active"
    assert (context.hp_link_state.links["link:abc"].status == "cancelled") is cancelled
    assert pulses(context)[0]["recipient_restored"] == (0 if cancelled else 12)


@pytest.mark.parametrize("end_source", [False, True])
def test_explicit_cancel_or_source_removal_never_restarts(end_source):
    context = context_with_fixture()
    operation(context, EndSource("source:a") if end_source else CancelRedirect("link:abc"))
    for tick in range(1, 5):
        advance(context, tick)
    assert context.hp_link_state.links["link:abc"].status == "cancelled"
    assert context.combatants_by_id["c0"].hp == 40
    assert context.combatants_by_id["b0"].stamina == 50
    assert len(pulses(context)) == (0 if end_source else 4)


def test_expiry_is_exclusive_and_lifetime_is_checked_on_nonpulse_ticks():
    context = context_with_fixture(fixture=fixture_commands(expiry=3, interval=3))
    for tick in (1, 2, 3):
        advance(context, tick)
    assert [row["tick"] for row in pulses(context)] == [1]
    assert context.hp_link_state.sources["source:a"].status == "ended"
    assert context.hp_link_state.links["link:abc"].cancellation_reason == "source_expired"
    assert context.combatants_by_id["b0"].stamina == 45


def test_link_expiry_on_nonpulse_boundary_does_not_end_source():
    fixture = fixture_commands(expiry=6, interval=3)
    link = replace(fixture.commands[1].operation.spec, expiry_tick=2)
    context = context_with_fixture(fixture=HpLinkFixture((fixture.commands[0],
        replace(fixture.commands[1], operation=CreateRedirect(link)))))
    for tick in (1, 2, 3, 4):
        advance(context, tick)
    assert context.hp_link_state.links["link:abc"].cancellation_reason == "link_expired"
    assert context.hp_link_state.sources["source:a"].status == "active"
    assert [(row["tick"], row["donor_raw"]) for row in pulses(context)] == [(1, 8), (4, 20)]
    assert context.combatants_by_id["b0"].stamina == 45


def test_orphaned_runtime_source_reference_cancels_without_payment_or_heal():
    context = context_with_fixture()
    advance(context, 1)
    before = resource_view(context)
    del context.hp_link_state.sources["source:a"]
    advance(context, 2)
    assert resource_view(context) == before
    assert context.hp_link_state.links["link:abc"].cancellation_reason == "source_missing"
    assert len(pulses(context)) == 1
    restored = HpLinkState.from_local_dump(context, context.hp_link_state.local_dump())
    assert restored.local_dump() == context.hp_link_state.local_dump()


@pytest.mark.parametrize("leg", ["source_controller", "controller_recipient"])
@pytest.mark.parametrize("failure", ["range", "los"])
def test_each_geometry_leg_uses_authoritative_range_and_los(leg, failure):
    from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
    from app.services.combat_v2.arena.arena_schema import ArenaObstacle
    context = context_with_fixture(fixture=fixture_commands(interval=2))
    if failure == "range":
        context.combatants_by_id["a0" if leg == "source_controller" else "c0"].position_z_cm = 200
    else:
        x = -1925 if leg == "source_controller" else -1775
        obstacle = ArenaObstacle(id="fixture_los_wall", shape="rect", tags=["vision_blocking"],
            min_x=x - 10, max_x=x + 10, min_z=-1250, max_z=-1150)
        definition = context.arena_runtime.arena_definition.model_copy(update={"obstacles": [obstacle]})
        context.arena_runtime = ArenaRuntime(definition)
    advance(context, 1)
    assert context.hp_link_state.links["link:abc"].cancellation_reason == f"{leg}_{failure}"
    assert pulses(context)[0]["donor_raw"] == 20
    assert context.combatants_by_id["b0"].stamina == 50


def mutual_fixture(reverse=False):
    first = fixture_commands(upkeep=5)
    source = HpSourceSpec("source:c", "c0", 1003, 20, 0, 1, 5, 1)
    link = HpRedirectSpec("link:cba", "source:c", "b0", "a0", 600000, 5, 0, 5, 1000, 1000)
    commands = first.commands + (HpLinkCommand("create:source:c", 0, 2, CreateSource(source)),
                                HpLinkCommand("create:link:cba", 0, 3, CreateRedirect(link)))
    return HpLinkFixture(tuple(reversed(commands)) if reverse else commands)


def test_independent_mutual_support_is_valid_without_recursive_sources():
    context = context_with_fixture(fixture=mutual_fixture())
    advance(context, 1)
    assert context.combatants_by_id["a0"].hp == 60
    assert context.combatants_by_id["c0"].hp == 60
    assert context.combatants_by_id["b0"].hp == 100
    assert context.combatants_by_id["b0"].stamina == 40
    assert [row["source_id"] for row in pulses(context)] == ["source:a", "source:c"]


def test_competing_links_stable_order_insertion_invariance_and_rng_nonconsumption():
    contexts = [context_with_fixture(initial=fixture_initial_state(stamina_b=5),
                fixture=mutual_fixture(reverse)) for reverse in (False, True)]
    for context in contexts:
        context.hp_link_state.sources = dict(reversed(list(context.hp_link_state.sources.items())))
        rng_before = context.rng.getstate()
        advance(context, 1)
        assert context.rng.getstate() == rng_before
        assert context.hp_link_state.links["link:abc"].last_paid_tick == 1
        assert context.hp_link_state.links["link:cba"].cancellation_reason == "insufficient_stamina"
        assert [row["source_id"] for row in pulses(context)] == ["source:a", "source:c"]
    assert core_state(contexts[0]) == core_state(contexts[1])
    assert resource_view(contexts[0]) == resource_view(contexts[1])
    assert pulses(contexts[0]) == pulses(contexts[1])


@pytest.mark.parametrize("cancelled", [False, True])
def test_subsystem_state_roundtrip_after_paid_or_cancelled_boundary(cancelled):
    first = context_with_fixture()
    advance(first, 1)
    if cancelled:
        operation(first, CancelRedirect("link:abc"), key="cancel:roundtrip")
        advance(first, 2)
    encoded = json.loads(json.dumps(first.hp_link_state.local_dump()))
    restored = held_context()
    restored.current_tick = first.current_tick
    for cid, actor in first.combatants_by_id.items():
        restored.combatants_by_id[cid].hp = actor.hp
        restored.combatants_by_id[cid].stamina = actor.stamina
    restored.hp_link_state = HpLinkState.from_local_dump(restored, encoded)
    before = resource_view(restored)
    process_hp_links(restored)
    assert resource_view(restored) == before
    for tick in range(first.current_tick + 1, 6):
        advance(first, tick)
        advance(restored, tick)
    assert first.hp_link_state.local_dump() == restored.hp_link_state.local_dump()
    assert resource_view(first) == resource_view(restored)


@pytest.mark.parametrize("field,value", [("version", "future"), ("last_processed_tick", True),
                                          ("fixture_experiment", "legacy")])
def test_malformed_restoration_is_rejected_without_actor_or_state_mutation(field, value):
    context = context_with_fixture()
    advance(context, 1)
    before = context.hp_link_state.local_dump(), resource_view(context)
    payload = deepcopy(before[0])
    payload[field] = value
    with pytest.raises(HpLinkValidationError):
        HpLinkState.from_local_dump(context, payload)
    assert (context.hp_link_state.local_dump(), resource_view(context)) == before


@pytest.mark.parametrize("case", ["missing_source", "unknown_recipient", "fraction_bool",
                                 "paid_future", "paid_lost", "forged_origin", "wrong_budget_ledger"])
def test_restore_rejects_bad_references_payments_and_forged_ledger(case):
    context = context_with_fixture()
    advance(context, 1)
    original = context.hp_link_state.local_dump()
    before = resource_view(context)
    payload = deepcopy(original)
    link = payload["links"][0]
    if case == "missing_source":
        payload["sources"] = []
    elif case == "unknown_recipient":
        link["spec"]["recipient_id"] = "missing"
    elif case == "fraction_bool":
        link["spec"]["fraction_ppm"] = True
    elif case == "paid_future":
        link["last_paid_tick"] = 2
    elif case == "paid_lost":
        link["last_paid_tick"] = link["last_resolved_tick"] = None
    elif case == "forged_origin":
        link["source_spec"]["owner_id"] = "c0"
    else:
        payload["diagnostics"][-1]["source_raw"] = 21
    with pytest.raises(HpLinkValidationError):
        HpLinkState.from_local_dump(context, payload)
    assert context.hp_link_state.local_dump() == original
    assert resource_view(context) == before


@pytest.mark.parametrize("end_source", [False, True])
def test_restore_cannot_reactivate_an_explicit_lifecycle_receipt(end_source):
    fixture = fixture_commands(expiry=20, interval=10)
    source = replace(fixture.commands[0].operation.spec, first_due_tick=0)
    fixture = HpLinkFixture((replace(fixture.commands[0], operation=CreateSource(source)),
                             fixture.commands[1]))
    context = context_with_fixture(fixture=fixture)
    operation(context, EndSource("source:a") if end_source else CancelRedirect("link:abc"))
    advance(context, 1)
    original = context.hp_link_state.local_dump()
    before = resource_view(context)
    payload = deepcopy(original)
    link = payload["links"][0]
    link.update(status="active", cancelled_at_tick=None, cancellation_reason=None)
    if end_source:
        payload["sources"][0].update(status="active", ended_at_tick=None, cancellation_reason=None)
    with pytest.raises(HpLinkValidationError):
        HpLinkState.from_local_dump(context, payload)
    assert context.hp_link_state.local_dump() == original
    assert resource_view(context) == before


@pytest.mark.parametrize("case", ["bool_tick", "bool_sequence", "duplicate_order", "duplicate_pulse"])
def test_restore_rejects_ambiguous_operation_or_pulse_identity(case):
    context = context_with_fixture()
    advance(context, 1)
    original = context.hp_link_state.local_dump()
    before = resource_view(context)
    payload = deepcopy(original)
    if case == "bool_tick":
        payload["last_operation_key"][0] = False
    elif case == "bool_sequence":
        payload["last_operation_key"][1] = True
    elif case == "duplicate_order":
        receipt = deepcopy(payload["applied_operations"][0])
        receipt.update(operation_id="zz_duplicate_order", sequence=1)
        payload["applied_operations"].append(receipt)
        payload["last_operation_key"] = [0, 1, receipt["operation_id"]]
    else:
        duplicate = deepcopy(payload["diagnostics"][-1])
        duplicate["sequence"] = payload["next_record_sequence"]
        payload["diagnostics"].append(duplicate)
        payload["next_record_sequence"] += 1
    with pytest.raises(HpLinkValidationError):
        HpLinkState.from_local_dump(context, payload)
    assert context.hp_link_state.local_dump() == original
    assert resource_view(context) == before


@pytest.mark.parametrize("field,value", [("tick", True), ("tick", 0.5), ("tick", -1),
    ("sequence", False), ("sequence", 0.5), ("sequence", -1), ("operation_id", "")])
def test_operation_identity_and_order_types_are_strict(field, value):
    with pytest.raises(HpLinkValidationError):
        replace(fixture_commands().commands[0], **{field: value})


def test_trace_toggle_same_input_preserves_state_events_and_rng():
    contexts = [context_with_fixture(fixture=fixture_commands(diagnostics=enabled))
                for enabled in (True, False)]
    for context in contexts:
        for tick in range(1, 5):
            advance(context, tick)
    assert core_state(contexts[0]) == core_state(contexts[1])
    assert resource_view(contexts[0]) == resource_view(contexts[1])
    assert [e.model_dump() for e in contexts[0].events] == [e.model_dump() for e in contexts[1].events]
    assert contexts[0].rng.getstate() == contexts[1].rng.getstate()
    assert contexts[0].hp_link_state.diagnostics and not contexts[1].hp_link_state.diagnostics


def test_kernel_legacy_periodic_death_is_seen_before_link_boundary():
    from app.services.combat_v2.runtime_models import ActiveEffectRuntime
    context = context_with_fixture()
    target = context.combatants_by_id["c0"]
    target.active_effects.append(ActiveEffectRuntime(
        "legacy:lethal", "e0", "c0", 1004, "damage", "health", "debuff", 1000, 1,
        0, 5, next_tick_at=1, payload={"tick_interval_ticks": 1, "true_damage": True}))
    advance(context, 1, kernel=CombatV2SimulationKernel())
    assert target.hp == 0 and target.state == "dead"
    assert context.hp_link_state.links["link:abc"].cancellation_reason == "recipient_dead"
    assert pulses(context)[0]["recipient_restored"] == 0
    assert pulses(context)[0]["donor_raw"] == 20
    assert context.combatants_by_id["b0"].stamina == 50


def test_kernel_later_hazard_death_does_not_retroactively_cancel_paid_pulse():
    from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
    from app.services.combat_v2.arena.arena_schema import ArenaHazardZone
    context = context_with_fixture()
    target = context.combatants_by_id["c0"]
    hazard = ArenaHazardZone(id="fixture_lethal", shape="rect", min_x=-1720, max_x=-1680,
        min_z=-1220, max_z=-1180, hazard_type="fixture", damage=1000, tick_interval=1)
    context.arena_runtime = ArenaRuntime(context.arena_runtime.arena_definition.model_copy(
        update={"hazard_zones": [hazard]}))
    target.current_hazard_zone_ids = [hazard.id]
    target.hazard_next_tick_by_zone_id = {hazard.id: 1}
    kernel = CombatV2SimulationKernel()
    advance(context, 1, kernel=kernel)
    assert pulses(context)[0]["recipient_restored"] == 12
    assert context.combatants_by_id["b0"].stamina == 45
    assert target.hp == 0 and target.state == "dead"
    assert context.hp_link_state.links["link:abc"].status == "active"
    advance(context, 2, kernel=kernel)
    assert context.hp_link_state.links["link:abc"].cancellation_reason == "recipient_dead"
    assert pulses(context)[-1]["donor_raw"] == 20
    assert context.combatants_by_id["b0"].stamina == 45


def test_kernel_cannot_spend_stamina_regenerated_later_in_same_tick():
    context = context_with_fixture(initial=fixture_initial_state(stamina_b=4))
    payer = context.combatants_by_id["b0"]
    payer.stamina_regen_blocked_until_tick = 0
    advance(context, 1, kernel=CombatV2SimulationKernel())
    assert context.hp_link_state.links["link:abc"].cancellation_reason == "insufficient_stamina"
    assert payer.stamina > 4
    assert pulses(context)[0]["paid_stamina"] == 0
    assert pulses(context)[0]["donor_raw"] == 20


def test_no_link_kernel_baseline_equivalence_and_legacy_serialization():
    contexts = [held_context(), held_context()]
    install_fixture(contexts[1], HpLinkFixture(()))
    kernels = [CombatV2SimulationKernel(), CombatV2SimulationKernel()]
    for tick in range(3):
        for context, kernel in zip(contexts, kernels):
            advance(context, tick, kernel=kernel)
    assert resource_view(contexts[0]) == resource_view(contexts[1])
    assert [e.model_dump() for e in contexts[0].events] == [e.model_dump() for e in contexts[1].events]
    assert contexts[0].rng.getstate() == contexts[1].rng.getstate()
    baseline = run_battle(fixture_initial_state(), max_ticks=3)
    explicit_none = run_battle(fixture_initial_state(), max_ticks=3, hp_link_fixture=None)
    assert baseline.model_dump(mode="json") == explicit_none.model_dump(mode="json")
    for key in ("fixture_experiment", "hp_link_state", "hp_link_diagnostics"):
        assert key not in baseline.model_dump(mode="json")
        assert key not in fixture_initial_state().model_dump(mode="json")


@pytest.mark.parametrize("field", ["hp_link_fixture", "fixture_experiment", "hp_link_state"])
def test_public_initial_schema_cannot_activate_fixture(field):
    raw = fixture_initial_state().model_dump(mode="json")
    raw[field] = {"enabled": True}
    with pytest.raises(ValueError):
        InitialBattleState.model_validate(raw)


def test_result_marker_survives_construction_and_roundtrip():
    from app.services.combat_v2.simulation_kernel import SimulationResult
    result = run_battle(fixture_initial_state(), max_ticks=2, hp_link_fixture=fixture_commands())
    assert result.fixture_experiment == HP_LINK_FIXTURE_MARKER
    dumped = result.model_dump(mode="json")
    assert dumped["hp_link_state"]["fixture_experiment"] == HP_LINK_FIXTURE_MARKER
    assert SimulationResult.model_validate(dumped).fixture_experiment == HP_LINK_FIXTURE_MARKER
    assert any(event.payload.get("fixture_experiment") == HP_LINK_FIXTURE_MARKER for event in result.events)


def test_run_battle_installs_and_resolves_tick_zero_before_any_actor_action():
    from app.schemas.combat_v2_events import CombatV2EventType
    fixture = fixture_commands()
    source = replace(fixture.commands[0].operation.spec, first_due_tick=0)
    fixture = HpLinkFixture((replace(fixture.commands[0], operation=CreateSource(source)),
                             fixture.commands[1]))
    result = run_battle(fixture_initial_state(), max_ticks=1, hp_link_fixture=fixture)
    rows = result.hp_link_diagnostics
    assert [(row["kind"], row["tick"]) for row in rows] == [
        ("source_created", 0), ("link_created", 0), ("pulse", 0)]
    assert rows[-1]["donor_restored"] == 8
    assert rows[-1]["recipient_restored"] == 12
    assert rows[-1]["paid_stamina"] == 5
    heals = [event for event in result.events
             if event.event_type == CombatV2EventType.HEAL
             and event.payload.get("pulse_id") == "source:a@0"]
    assert len(heals) == 2
    assert all(event.tick == 0 for event in heals)
    assert result.hp_link_state["last_processed_tick"] == 0


def test_ordinary_export_and_projection_fail_closed_before_files(tmp_path, monkeypatch):
    from app.services.combat_v2.combat_trace_export import write_combat_v2_battle_trace
    from app.services.combat_v2.replay_debug_export import write_compact_replay_debug_trace
    from app.services.combat_v2.result_projection import project_completed_battle_result
    from app.services.combat_v2.trace_file_export import write_combat_v2_decision_trace_artifacts
    initial = fixture_initial_state()
    result = run_battle(initial, max_ticks=2, hp_link_fixture=fixture_commands(), enable_decision_trace=True)
    monkeypatch.setattr("app.services.combat_v2.trace_file_export._server_root", lambda: tmp_path / "trace")
    calls = [
        lambda: write_combat_v2_battle_trace(initial_state=initial, simulation_result=result, output_dir=tmp_path / "full"),
        lambda: write_compact_replay_debug_trace(battle_uuid=result.battle_uuid, initial_state=initial,
            events=result.events, output_path=tmp_path / "compact" / "replay.json"),
        lambda: write_combat_v2_decision_trace_artifacts(battle_uuid=result.battle_uuid, trace=result.decision_trace),
        lambda: project_completed_battle_result(initial_state=initial, completed_result=result,
            hero_names=None, hero_team=None, team_directives=None, planning_governance=None),
    ]
    for call in calls:
        with pytest.raises(ValueError, match="(?i)(fixture|experiment|hp.link)"):
            call()
    assert list(tmp_path.iterdir()) == []


class NoDatabase:
    def __getattr__(self, name):
        raise AssertionError(f"No database/session operation is allowed: {name}")


@pytest.mark.asyncio
async def test_persistence_boundaries_reject_before_session_operations():
    from app.services.combat_v2.persistence_service import CombatV2PersistenceService
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    from app.services.combat_v2.tactical_persistence import persist_result
    initial = fixture_initial_state()
    result = run_battle(initial, max_ticks=2, hp_link_fixture=fixture_commands())
    service = CombatV2SimulationPersistenceService(NoDatabase())
    for callback in (
        lambda: service._build_checkpoints(initial_state=initial, simulation_result=result),
        lambda: service._build_final_checkpoint(initial_state=initial, simulation_result=result),
        lambda: service._build_completed_manifest(prepared_manifest=None, simulation_result=result, checkpoints=[]),
    ):
        with pytest.raises(ValueError, match="(?i)(fixture|experiment|hp.link)"):
            callback()
    with pytest.raises(ValueError, match="(?i)(fixture|experiment|hp.link)"):
        await persist_result(None, initial, result)
    with pytest.raises(ValueError, match="(?i)(fixture|experiment|hp.link)"):
        await CombatV2PersistenceService(NoDatabase()).create_events(
            battle=SimpleNamespace(event_schema_version=1), events=result.events)


def test_durable_result_and_detached_event_validation_fail_closed():
    from app.services.battle_execution.execution import _validate_artifact, validate_prefix
    result = run_battle(fixture_initial_state(), max_ticks=2, hp_link_fixture=fixture_commands())
    with pytest.raises(ValueError, match="(?i)(fixture|experiment|hp.link)"):
        validate_prefix(None, result.events)
    with pytest.raises(ValueError, match="(?i)(fixture|experiment|hp.link)"):
        _validate_artifact({}, {"body": {"simulation_result": result.model_dump(mode="json")}}, "")


def test_small_bounded_real_kernel_matrix_is_reproducible_not_a_balance_claim():
    first, second = bounded_fights(), bounded_fights()
    assert first == second
    assert len(first) == 3
    for row in first:
        assert 0 <= row["total_ticks"] <= row["tick_cap"]
        assert row["end_reason"] in {"elimination", "team_eliminated", "time_limit", "draw"}
        assert row["fixture_experiment"] == HP_LINK_FIXTURE_MARKER
        assert any(record["kind"] == "pulse" for record in row["hp_link_diagnostics"])


def test_full_kernel_decision_trace_does_not_change_hp_link_outcome():
    first = run_battle(fixture_initial_state(), max_ticks=8, hp_link_fixture=fixture_commands())
    second = run_battle(fixture_initial_state(), max_ticks=8, hp_link_fixture=fixture_commands(), enable_decision_trace=True)
    a = first.model_dump(mode="json", exclude={"decision_trace"})
    b = second.model_dump(mode="json", exclude={"decision_trace"})
    assert a == b
