"""A1.2 observer contracts over real HP-link and kernel transitions.

No test helper heals or debits resources on behalf of the subsystem. Payload
tampering is confined to detached JSON copies of authoritative captures.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json

import pytest

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.services.combat_v2.hp_link_events import (
    HP_LINK_EVENT_CONTRACT_VERSION, HpLinkEventCollector, validate_hp_link_event_contract,
)
from app.services.combat_v2.hp_link_runtime import (
    HP_LINK_FIXTURE_MARKER, CancelRedirect, CreateRedirect, CreateSource, EndSource,
    HpLinkCommand, HpLinkFixture, HpLinkState, HpLinkValidationError, HpRedirectSpec,
    HpSourceSpec, install_fixture, process_hp_links,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel, run_battle
from scripts.run_hp_link_fixture import fixture_commands, fixture_initial_state, resource_view


TYPE_BY_KIND = {
    "source_created": "HP_LINK_SOURCE_CREATED",
    "link_created": "HP_LINK_REDIRECT_CREATED",
    "link_cancelled": "HP_LINK_REDIRECT_TERMINATED",
    "source_ended": "HP_LINK_SOURCE_TERMINATED",
    "pulse": "HP_LINK_PULSE_RESOLVED",
}


def new_context(*, initial=None, fixture=None, trace=False, capture_enabled=True):
    context = SimulationContext.from_initial_state(initial or fixture_initial_state(),
                                                    enable_decision_trace=trace)
    for actor in context.combatants_by_id.values():
        actor.hit_stagger_until_tick = 100
        actor.stamina_regen_blocked_until_tick = 100
    install_fixture(context, fixture or fixture_commands(expiry=6))
    capture = HpLinkEventCollector() if capture_enabled else None
    if capture is not None:
        capture.attach(context)
    return context, capture


def advance(context, tick, *, kernel=None):
    context.current_tick = tick
    if kernel is None:
        process_hp_links(context)
    else:
        kernel._process_tick(context)


def paid_context(**kwargs):
    context, capture = new_context(**kwargs)
    advance(context, 0)
    advance(context, 1)
    return context, capture


def snapshot(context):
    return (deepcopy(resource_view(context)), context.hp_link_state.local_dump(),
            [row.model_dump(mode="json") for row in context.events], context.rng.getstate(),
            context.emitter._seq,
            {cid: (actor.state, actor.healing_done, actor.snapshot.model_dump(mode="json"))
             for cid, actor in context.combatants_by_id.items()})


def export(context, capture):
    before = snapshot(context)
    packet = capture.export(context)
    copied = json.loads(json.dumps(packet))
    validated = validate_hp_link_event_contract(context, copied)
    assert validated.to_dict() == copied
    assert snapshot(context) == before
    return copied


def transitions(packet, kind=None):
    rows = [row["transition"] for row in packet["events"]]
    return [row for row in rows if row["kind"] == kind] if kind else rows


def assert_rejected(context, packet):
    before = snapshot(context)
    with pytest.raises((HpLinkValidationError, ValueError)):
        validate_hp_link_event_contract(context, packet)
    assert snapshot(context) == before


def close_initial():
    initial = fixture_initial_state()
    return initial.model_copy(update={"participants": [
        actor.model_copy(update={"spawn_x_cm": -2000, "spawn_z_cm": -1100})
        if actor.combatant_id == "e0" else actor for actor in initial.participants]})


@pytest.mark.parametrize("initial_options,fixture_options,expected", [
    ({}, {}, (8, 12, 0, 0, 5)),
    ({"hp_a": 100}, {}, (0, 12, 8, 0, 5)),
    ({"hp_c": 97}, {}, (8, 3, 0, 9, 5)),
    ({"hp_c": 100}, {}, (8, 0, 0, 12, 5)),
    ({"stamina_b": 4}, {}, (20, 0, 0, 0, 0)),
    ({"stamina_b": 5}, {}, (8, 12, 0, 0, 5)),
    ({}, {"fraction": 0}, (20, 0, 0, 0, 5)),
    ({}, {"upkeep": 0}, (8, 12, 0, 0, 0)),
    ({"hp_a": 100, "hp_c": 100}, {"fraction": 0, "upkeep": 0}, (0, 0, 20, 0, 0)),
    ({}, {"budget": 7, "fraction": 500000}, (4, 3, 0, 0, 5)),
    ({}, {"with_link": False}, (20, 0, 0, 0, 0)),
])
def test_accounting_events_reconcile_actual_kernel_hp_stamina_and_legacy_effects(
    initial_options, fixture_options, expected,
):
    context, capture = new_context(initial=fixture_initial_state(**initial_options),
                                   fixture=fixture_commands(expiry=6, **fixture_options))
    before = resource_view(context)
    kernel = CombatV2SimulationKernel(max_ticks=2)
    advance(context, 0, kernel=kernel)
    advance(context, 1, kernel=kernel)
    packet = export(context, capture)
    pulse = transitions(packet, "pulse")[0]
    restored_a, restored_c, over_a, over_c, paid = expected
    assert (pulse["donor_restored"], pulse["recipient_restored"], pulse["donor_overheal"],
            pulse["recipient_overheal"], pulse["paid_stamina"]) == expected
    assert context.combatants_by_id["a0"].hp - before["a0"]["hp"] == restored_a
    assert context.combatants_by_id["c0"].hp - before["c0"]["hp"] == restored_c
    assert before["b0"]["stamina"] - context.combatants_by_id["b0"].stamina == paid
    assert context.combatants_by_id["b0"].hp == before["b0"]["hp"]
    assert pulse["source_raw"] == restored_a + restored_c + over_a + over_c
    assert pulse["source_raw"] == pulse["donor_raw"] + pulse["recipient_raw"]
    ordinary_heals = [row for row in context.events if row.event_type == CombatV2EventType.HEAL
                      and row.payload.get("pulse_id") == pulse["pulse_id"]]
    ordinary_payments = [row for row in context.events if row.event_type == CombatV2EventType.STAMINA_SPENT
                         and row.payload.get("pulse_id") == pulse["pulse_id"]]
    assert sum(row.payload["amount"] for row in ordinary_heals) == restored_a + restored_c
    assert sum(row.payload["amount"] for row in ordinary_payments) == paid
    linked = initial_options.get("stamina_b", 50) >= fixture_options.get("upkeep", 5) and fixture_options.get("with_link", True)
    assert pulse["link_id"] == ("link:abc" if linked else None)
    assert pulse["payer_id"] == ("b0" if linked else None)
    if initial_options.get("stamina_b") == 4:
        cancellation = transitions(packet, "link_cancelled")
        assert cancellation[0]["cancellation_reason"] == "insufficient_stamina"
        assert cancellation[0]["sequence"] < pulse["sequence"]
    if initial_options.get("stamina_b") == 5:
        assert sum(row.event_type == CombatV2EventType.STAMINA_EXHAUSTED for row in context.events) == 1


def test_source_and_link_lifecycle_have_required_versioned_identity_and_one_shared_order():
    context, capture = new_context(fixture=fixture_commands(expiry=3))
    for tick in range(4):
        advance(context, tick)
    packet = export(context, capture)
    assert packet["contract_version"] == HP_LINK_EVENT_CONTRACT_VERSION == "hp_link_events_v1"
    assert packet["fixture_experiment"] == HP_LINK_FIXTURE_MARKER
    assert set(packet["required_event_types"]) == set(TYPE_BY_KIND.values())
    assert [row["kind"] for row in transitions(packet)] == [
        "source_created", "link_created", "pulse", "pulse", "source_ended", "link_cancelled"]
    for row in packet["events"]:
        transition = row["transition"]
        assert row["required"] is True
        assert row["event_type"] == TYPE_BY_KIND[transition["kind"]]
        assert row["fixture_experiment"] == HP_LINK_FIXTURE_MARKER
        assert row["battle_uuid"] == packet["battle_uuid"] == context.battle_uuid
        assert row["tick"] == transition["tick"]
        assert row["time_ms"] == row["tick"] * 1000 // context.tick_rate
        assert row["source"]["source_id"] == transition["source_id"] == "source:a"
        assert row["source"]["origin_skill_id"] == transition["origin_skill_id"] == 1001
        assert row["source"]["owner_id"] == transition["owner_id"] == "a0"
    seqs = [row["seq"] for row in packet["events"]]
    positions = [(row["seq"], row["transition"]["sequence"]) for row in packet["events"]]
    ordinary_seqs = [row.seq for row in context.events]
    assert positions == sorted(set(positions))
    assert seqs == sorted(seqs) and seqs[0] == seqs[1] == 0
    assert ordinary_seqs == list(range(context.emitter._seq))
    assert all(0 <= seq <= context.emitter._seq for seq in seqs)
    for row in packet["events"]:
        if row["transition"]["kind"] == "pulse":
            effects = [event for event in context.events
                       if event.payload.get("pulse_id") == row["transition"]["pulse_id"]]
            assert row["seq"] == max(event.seq for event in effects) + 1
    assert len({row["event_id"] for row in packet["events"]}) == len(packet["events"])
    assert transitions(packet, "source_ended")[0]["cancellation_reason"] == "source_expired"
    assert transitions(packet, "link_cancelled")[0]["cancellation_reason"] == "source_expired"


@pytest.mark.parametrize("case,reason", [
    ("missing_a0", "source_missing"), ("missing_b0", "controller_missing"),
    ("missing_c0", "recipient_missing"), ("team_changed", "team_changed"),
    ("range_ab", "source_controller_range"), ("range_bc", "controller_recipient_range"),
    ("los_ab", "source_controller_los"), ("los_bc", "controller_recipient_los"),
    ("stun", "controller_stunned"), ("silence", "controller_silenced"),
    ("link_expiry", "link_expired"),
])
def test_terminal_event_reasons_follow_actual_boundary_and_never_pay_again(case, reason):
    fixture = fixture_commands(expiry=8, interval=2)
    if case == "link_expiry":
        fixture = replace(fixture, commands=(fixture.commands[0], replace(fixture.commands[1],
            operation=CreateRedirect(replace(fixture.commands[1].operation.spec, expiry_tick=2)))))
    context, capture = paid_context(fixture=fixture)
    if case.startswith("missing_"):
        del context.combatants_by_id[case.removeprefix("missing_")]
    elif case == "team_changed":
        actor = context.combatants_by_id["b0"]
        actor.snapshot = actor.snapshot.model_copy(update={"team_id": "b"})
    elif case.startswith("range_"):
        context.combatants_by_id["a0" if case.endswith("ab") else "c0"].position_z_cm = 200
    elif case.startswith("los_"):
        from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
        from app.services.combat_v2.arena.arena_schema import ArenaObstacle
        x = -1925 if case.endswith("ab") else -1775
        wall = ArenaObstacle(id="event_fixture_wall", shape="rect", tags=["vision_blocking"],
            min_x=x - 10, max_x=x + 10, min_z=-1250, max_z=-1150)
        context.arena_runtime = ArenaRuntime(context.arena_runtime.arena_definition.model_copy(update={"obstacles": [wall]}))
    elif case in {"stun", "silence"}:
        context.combatants_by_id["b0"].control_state = case
    advance(context, 2)
    packet = export(context, capture)
    terminated = transitions(packet, "link_cancelled")
    assert len(terminated) == 1
    assert (terminated[0]["tick"], terminated[0]["cancellation_reason"]) == (2, reason)
    assert terminated[0]["paid_stamina"] == 0
    assert context.hp_link_state.links["link:abc"].last_paid_tick == 1
    assert context.hp_link_state.links["link:abc"].cancellation_reason == reason
    before = snapshot(context)
    assert export(context, capture) == packet
    process_hp_links(context)
    assert snapshot(context) == before


def successor_fixture(*, diagnostics=True):
    base = fixture_commands(expiry=7, interval=2, diagnostics=diagnostics)
    successor = replace(base.commands[1].operation.spec, link_id="link:successor", activation_tick=2)
    return replace(base, commands=base.commands + (
        HpLinkCommand("cancel:first", 2, 0, CancelRedirect("link:abc")),
        HpLinkCommand("create:successor", 2, 1, CreateRedirect(successor)),
        HpLinkCommand("end:source", 4, 0, EndSource("source:a"))))


def test_explicit_cancel_create_successor_and_source_end_describe_completed_transitions():
    context, capture = new_context(fixture=successor_fixture())
    for tick in range(5):
        advance(context, tick)
    packet = export(context, capture)
    rows = transitions(packet)
    assert [(row["kind"], row["link_id"]) for row in rows if row["tick"] == 2] == [
        ("link_cancelled", "link:abc"), ("link_created", "link:successor")]
    assert [(row["tick"], row["link_id"]) for row in transitions(packet, "pulse")] == [
        (1, "link:abc"), (3, "link:successor")]
    assert transitions(packet, "source_ended")[0]["cancellation_reason"] == "source_removed"
    assert transitions(packet, "link_cancelled")[-1]["cancellation_reason"] == "source_removed"
    assert context.combatants_by_id["b0"].stamina == 40


def mutual_fixture(*, reverse=False, diagnostics=True):
    base = fixture_commands(expiry=6, diagnostics=diagnostics)
    source = HpSourceSpec("source:c", "c0", 1003, 20, 0, 1, 6, 1)
    link = HpRedirectSpec("link:cba", "source:c", "b0", "a0", 600000, 5, 0, 6, 1000, 1000)
    commands = base.commands + (HpLinkCommand("create:source:c", 0, 2, CreateSource(source)),
                               HpLinkCommand("create:link:cba", 0, 3, CreateRedirect(link)))
    return HpLinkFixture(tuple(reversed(commands)) if reverse else commands, diagnostics_enabled=diagnostics)


def test_independent_mutual_sources_and_dictionary_order_have_identical_events_without_rng_use():
    contexts = []
    packets = []
    for reverse in (False, True):
        context, capture = new_context(fixture=mutual_fixture(reverse=reverse))
        advance(context, 0)
        if reverse:
            context.hp_link_state.sources = dict(reversed(list(context.hp_link_state.sources.items())))
            context.hp_link_state.links = dict(reversed(list(context.hp_link_state.links.items())))
            context.combatants_by_id = dict(reversed(list(context.combatants_by_id.items())))
        rng = context.rng.getstate()
        advance(context, 1)
        assert context.rng.getstate() == rng
        contexts.append(context)
        packets.append(export(context, capture))
    assert packets[0] == packets[1]
    assert resource_view(contexts[0]) == resource_view(contexts[1])
    assert contexts[0].combatants_by_id["a0"].hp == contexts[0].combatants_by_id["c0"].hp == 60
    assert contexts[0].combatants_by_id["b0"].stamina == 40
    assert [row["source_id"] for row in transitions(packets[0], "pulse")] == ["source:a", "source:c"]


def test_duplicate_operations_repeated_boundary_and_failed_commands_do_not_emit_transitions():
    fixture = fixture_commands(expiry=6)
    context, capture = new_context(fixture=fixture)
    advance(context, 0)
    packet, before = export(context, capture), snapshot(context)
    for command in fixture.commands:
        context.hp_link_state.apply(context, command)
    process_hp_links(context)
    assert export(context, capture) == packet and snapshot(context) == before
    context.current_tick = 1
    with pytest.raises(HpLinkValidationError):
        context.hp_link_state.apply(context, HpLinkCommand("invalid:second", 1, 0,
            CreateRedirect(replace(fixture.commands[1].operation.spec, link_id="link:second", activation_tick=1))))
    assert export(context, capture) == packet and snapshot(context) == before
    context.hp_link_state.apply(context, HpLinkCommand("retry:source", 1, 0, fixture.commands[0].operation))
    context.hp_link_state.apply(context, HpLinkCommand("retry:link", 1, 1, fixture.commands[1].operation))
    advance(context, 1)
    pulse_packet, paid = export(context, capture), snapshot(context)
    process_hp_links(context)
    assert export(context, capture) == pulse_packet and snapshot(context) == paid
    assert len(transitions(pulse_packet, "source_created")) == len(transitions(pulse_packet, "link_created")) == 1
    assert len(transitions(pulse_packet, "pulse")) == 1


@pytest.mark.parametrize("diagnostics", [True, False])
def test_consumed_pulse_local_restore_retains_collector_and_never_duplicates_output(diagnostics):
    first, first_capture = paid_context(fixture=successor_fixture(diagnostics=diagnostics))
    restored, restored_capture = paid_context(fixture=successor_fixture(diagnostics=diagnostics))
    before = snapshot(restored)
    packet = export(restored, restored_capture)
    payload = json.loads(json.dumps(restored.hp_link_state.local_dump()))
    restored.hp_link_state = HpLinkState.from_local_dump(restored, payload)
    assert restored.hp_link_event_capture is restored_capture
    process_hp_links(restored)
    assert snapshot(restored) == before and export(restored, restored_capture) == packet
    for tick in range(2, 5):
        advance(first, tick)
        advance(restored, tick)
    assert export(first, first_capture) == export(restored, restored_capture)
    assert resource_view(first) == resource_view(restored)


def test_serialization_is_repeatable_detached_and_has_no_resource_event_or_rng_effect():
    context, capture = paid_context()
    first = export(context, capture)
    before = snapshot(context)
    for _ in range(3):
        assert export(context, capture) == first
    altered = deepcopy(first)
    altered["events"][0]["source"]["budget_hp"] = 999
    assert export(context, capture) == first
    assert snapshot(context) == before


@pytest.mark.parametrize("diagnostics", [True, False])
def test_decision_trace_does_not_change_experimental_events_and_diagnostics_are_optional(diagnostics):
    outputs = []
    for trace in (False, True):
        context, capture = new_context(trace=trace, fixture=fixture_commands(expiry=6, diagnostics=diagnostics))
        for tick in range(3):
            advance(context, tick, kernel=CombatV2SimulationKernel())
        outputs.append((export(context, capture), resource_view(context)))
    assert outputs[0] == outputs[1]
    assert bool(outputs[0][0]["local_state"]["diagnostics"]) is diagnostics
    assert len(outputs[0][0]["events"]) == 4


def test_capture_and_diagnostic_flags_do_not_change_combat_resources_or_rng():
    contexts, packets = [], []
    for enabled, diagnostics in ((False, True), (True, True), (True, False)):
        context, capture = new_context(capture_enabled=enabled,
            fixture=fixture_commands(expiry=6, diagnostics=diagnostics))
        for tick in range(3):
            advance(context, tick)
        contexts.append(context)
        if capture:
            packets.append(export(context, capture))
    assert all(resource_view(context) == resource_view(contexts[0]) for context in contexts)
    assert all(context.rng.getstate() == contexts[0].rng.getstate() for context in contexts)
    assert packets[0]["events"] == packets[1]["events"]
    ordinary = [[event.model_dump(mode="json") for event in context.events] for context in contexts]
    assert ordinary[0] == ordinary[1] == ordinary[2]


@pytest.mark.parametrize("case", [
    "unknown_version", "unknown_required", "missing_required", "unknown_event", "disguised_heal",
    "optional_event", "extra_envelope", "extra_row", "missing_identifier", "empty_identifier",
    "wrong_encounter", "duplicate_event_id", "wrong_seq_anchor", "duplicate_order_position", "reversed_events", "wrong_tick",
    "wrong_time", "wrong_origin", "wrong_owner", "wrong_link", "wrong_payer", "wrong_payment",
    "bad_conservation", "donor_only_rewrite", "forged_local_state", "missing_event",
])
def test_malformed_or_forged_required_contract_is_rejected_detached(case):
    context, capture = paid_context()
    packet = export(context, capture)
    pulse_row = next(row for row in packet["events"] if row["transition"]["kind"] == "pulse")
    pulse = pulse_row["transition"]
    if case == "unknown_version":
        packet["contract_version"] = "hp_link_events_future"
    elif case == "unknown_required":
        packet["required_event_types"].append("HP_LINK_UNKNOWN_REQUIRED")
    elif case == "missing_required":
        packet["required_event_types"].pop()
    elif case == "unknown_event":
        pulse_row["event_type"] = "HP_LINK_UNKNOWN_REQUIRED"
    elif case == "disguised_heal":
        pulse_row["event_type"] = "HEAL"
    elif case == "optional_event":
        pulse_row["required"] = False
    elif case == "extra_envelope":
        packet["unexpected"] = "ignored"
    elif case == "extra_row":
        pulse_row["unexpected"] = "ignored"
    elif case == "missing_identifier":
        del pulse_row["event_id"]
    elif case == "empty_identifier":
        pulse_row["event_id"] = " "
    elif case == "wrong_encounter":
        pulse_row["battle_uuid"] = "another-encounter"
    elif case == "duplicate_event_id":
        pulse_row["event_id"] = packet["events"][0]["event_id"]
    elif case == "wrong_seq_anchor":
        pulse_row["seq"] = packet["events"][0]["seq"]
    elif case == "duplicate_order_position":
        pulse_row["seq"] = packet["events"][0]["seq"]
        pulse["sequence"] = packet["events"][0]["transition"]["sequence"]
    elif case == "reversed_events":
        packet["events"].reverse()
    elif case == "wrong_tick":
        pulse_row["tick"] = 2
    elif case == "wrong_time":
        pulse_row["time_ms"] += 1
    elif case == "wrong_origin":
        pulse["origin_skill_id"] = pulse_row["source"]["origin_skill_id"] = 99999
    elif case == "wrong_owner":
        pulse["owner_id"] = pulse_row["source"]["owner_id"] = "e0"
    elif case == "wrong_link":
        pulse_row["link"]["recipient_id"] = pulse["recipient_id"] = "e0"
    elif case == "wrong_payer":
        pulse["payer_id"] = "a0"
    elif case == "wrong_payment":
        pulse["paid_stamina"] = 0
    elif case == "bad_conservation":
        pulse["donor_raw"] += 1
    elif case == "donor_only_rewrite":
        pulse_row["link"] = None
        pulse.update(link_id=None, controller_id=None, recipient_id=None, fraction_ppm=0,
            donor_raw=20, donor_restored=20, donor_overheal=0, recipient_raw=0,
            recipient_restored=0, recipient_overheal=0, payer_id=None, paid_stamina=0)
    elif case == "forged_local_state":
        packet["local_state"]["links"][0]["last_paid_tick"] = None
    else:
        packet["events"].pop()
    assert_rejected(context, packet)


@pytest.mark.parametrize("path,value", [
    (("tick_rate",), True), (("last_processed_tick",), True),
    (("events", 0, "seq"), False), (("events", 0, "tick"), False),
    (("events", 0, "time_ms"), False), (("events", 0, "required"), 1),
    (("events", 0, "transition", "sequence"), False),
    (("events", 0, "source", "budget_hp"), True),
    (("events", 1, "link", "fraction_ppm"), True),
    (("events", 1, "link", "requires_los"), 1),
    (("events", 2, "transition", "paid_stamina"), True),
    (("events", 2, "transition", "donor_restored"), 8.0),
    (("events", 2, "transition", "source_raw"), "20"),
    (("events", 2, "transition", "recipient_overheal"), -1),
    (("events", 2, "source", "budget_hp"), 2**53),
    (("local_state", "last_processed_tick"), True),
    (("local_state", "links", 0, "last_paid_tick"), True),
    (("local_state", "sources", 0, "spec", "budget_hp"), True),
])
def test_all_layers_reject_noncanonical_strict_numeric_values(path, value):
    context, capture = paid_context()
    packet = export(context, capture)
    cursor = packet
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value
    assert_rejected(context, packet)


@pytest.mark.parametrize("case", ["heal_amount", "heal_target", "missing_heal", "upkeep_amount",
                                  "upkeep_actor", "upkeep_pulse", "missing_upkeep"])
def test_captured_packet_must_also_reconcile_with_actual_resource_event_ledger(case):
    context, capture = paid_context()
    packet = export(context, capture)
    kind = CombatV2EventType.STAMINA_SPENT if "upkeep" in case else CombatV2EventType.HEAL
    index = next(index for index, row in enumerate(context.events) if row.event_type == kind)
    original = context.events[index]
    payload = deepcopy(original.payload)
    updates = {"payload": payload}
    if case == "heal_amount":
        payload["amount"] += 1
    elif case == "heal_target":
        payload["target_id"] = "b0"
        updates["target_ids"] = ["b0"]
    elif case == "missing_heal":
        updates["event_type"] = CombatV2EventType.BUFF_APPLIED
    elif case == "upkeep_amount":
        payload.update(amount=4.0, after=46.0, remaining_stamina=46.0)
    elif case == "upkeep_actor":
        updates["actor_combatant_id"] = "a0"
    elif case == "upkeep_pulse":
        payload["pulse_id"] = "source:a@999"
    else:
        updates["event_type"] = CombatV2EventType.STAMINA_RESTORED
    context.events[index] = original.model_copy(update=updates)
    assert_rejected(context, packet)


def test_self_consistent_identifier_cannot_authorize_a_forged_sequence_anchor():
    context, capture = paid_context()
    packet = export(context, capture)
    row = packet["events"][-1]
    row["seq"] = 0
    row["event_id"] = f"{context.battle_uuid}:hp-link:0:{row['transition']['sequence']}"
    assert_rejected(context, packet)


def test_matching_conserving_local_diagnostic_cannot_rewrite_the_captured_hp_transition():
    context, capture = paid_context()
    packet = export(context, capture)
    transition = packet["events"][-1]["transition"]
    transition.update(donor_restored=7, donor_overheal=1)
    packet["local_state"]["diagnostics"][-1].update(donor_restored=7, donor_overheal=1)
    # R1 intentionally cannot authenticate historic clipping from current HP.
    # A valid structural restore must still agree with this retained A1.2 capture.
    context.hp_link_state = HpLinkState.from_local_dump(context, packet["local_state"])
    assert transition["donor_raw"] == transition["donor_restored"] + transition["donor_overheal"] == 8
    assert_rejected(context, packet)


def test_kernel_opt_in_produces_detached_packet_without_adding_result_or_public_schema_fields():
    initial = close_initial()
    capture = HpLinkEventCollector()
    result = run_battle(initial, max_ticks=4, hp_link_fixture=fixture_commands(expiry=3),
                        hp_link_event_capture=capture)
    packet = capture.packet
    assert packet is not None and packet["contract_version"] == HP_LINK_EVENT_CONTRACT_VERSION
    assert len(transitions(packet, "pulse")) == 2
    assert len(transitions(packet, "source_ended")) == 1
    assert result.fixture_experiment == HP_LINK_FIXTURE_MARKER
    assert not any("hp_link_event" in key for key in result.model_dump(mode="json"))
    for row in packet["events"]:
        with pytest.raises(ValueError):
            BattleEvent.model_validate(row)


def test_ordinary_no_fixture_battle_and_no_link_serialization_remain_unchanged():
    initial = close_initial()
    baseline = run_battle(initial, max_ticks=2)
    explicit_none = run_battle(initial, max_ticks=2, hp_link_event_capture=None)
    assert baseline.model_dump(mode="json") == explicit_none.model_dump(mode="json")
    assert all("hp_link" not in key and key != "fixture_experiment"
               for key in baseline.model_dump(mode="json"))
    with pytest.raises((ValueError, TypeError)):
        run_battle(initial, max_ticks=2, hp_link_event_capture=HpLinkEventCollector())


def test_actual_combat_capture_opt_in_preserves_all_legacy_events_and_results():
    initial = close_initial()
    fixture = fixture_commands(expiry=12, upkeep=0)
    baseline = run_battle(initial, max_ticks=16, hp_link_fixture=fixture)
    capture = HpLinkEventCollector()
    observed = run_battle(initial, max_ticks=16, hp_link_fixture=fixture, hp_link_event_capture=capture)
    assert observed.model_dump(mode="json") == baseline.model_dump(mode="json")
    assert any(event.event_type == CombatV2EventType.DAMAGE for event in observed.events)
    assert [event.seq for event in observed.events] == list(range(len(observed.events)))
    assert capture.packet is not None and transitions(capture.packet, "pulse")


def test_capture_rejects_late_attachment_and_ordinary_export_rejects_experimental_packets(tmp_path):
    from app.services.combat_v2.combat_trace_export import write_combat_v2_battle_trace
    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    context, _ = paid_context(capture_enabled=False)
    before = snapshot(context)
    with pytest.raises((ValueError, TypeError)):
        HpLinkEventCollector().attach(context)
    assert snapshot(context) == before
    context, capture = paid_context()
    packet = export(context, capture)
    for value in (packet, packet["events"], packet["events"][0]):
        with pytest.raises(ValueError):
            reject_experimental_result(value)
    with pytest.raises(ValueError):
        write_combat_v2_battle_trace(initial_state=fixture_initial_state(), simulation_result=packet,
                                     output_dir=tmp_path / "forbidden")
    assert list(tmp_path.iterdir()) == []


def test_empty_typed_capture_and_contract_keep_export_guards():
    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    unattached = HpLinkEventCollector()
    with pytest.raises(ValueError):
        reject_experimental_result(unattached)
    context, capture = new_context(fixture=HpLinkFixture(()))
    packet = export(context, capture)
    typed = validate_hp_link_event_contract(context, packet)
    assert typed.events == () and packet["events"] == []
    for value in (capture, typed, packet):
        with pytest.raises(ValueError):
            reject_experimental_result(value)
