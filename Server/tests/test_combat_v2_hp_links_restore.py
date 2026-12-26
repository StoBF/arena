"""R1 local-state integrity regressions using actual encounter/runtime helpers.

These tests restore only the HP-link subsystem, never a whole kernel or replay.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json

import pytest

from app.services.combat_v2.hp_link_runtime import (
    CancelRedirect, CreateRedirect, CreateSource, EndSource, HpLinkCommand,
    HpLinkFixture, HpLinkState, HpLinkValidationError, HpSourceSpec,
    install_fixture, process_hp_links,
)
from scripts.run_hp_link_fixture import fixture_commands, fixture_initial_state, held_context, resource_view


def advance(context, tick):
    context.current_tick = tick
    process_hp_links(context)


def paid_context(*, diagnostics=True, fixture=None, initial=None):
    context = held_context(initial)
    install_fixture(context, fixture or fixture_commands(expiry=8, interval=2, diagnostics=diagnostics))
    advance(context, 0)
    advance(context, 1)
    return context


def json_dump(context):
    return json.loads(json.dumps(context.hp_link_state.local_dump()))


def unchanged_view(context):
    return {
        "state": deepcopy(context.hp_link_state.local_dump()),
        "actors": {cid: {"resources": resource_view(context)[cid], "state": actor.state,
                         "snapshot": actor.snapshot.model_dump(mode="json"),
                         "healing_done": actor.healing_done}
                   for cid, actor in context.combatants_by_id.items()},
        "events": [event.model_dump(mode="json") for event in context.events],
    }


def invalidate(context, case):
    if case.startswith("missing_"):
        del context.combatants_by_id[case.removeprefix("missing_")]
    elif case == "team_changed":
        actor = context.combatants_by_id["b0"]
        actor.snapshot = actor.snapshot.model_copy(update={"team_id": "b"})
    elif case.startswith("dead_"):
        actor = context.combatants_by_id[case.removeprefix("dead_")]
        actor.hp, actor.state = 0, "dead"
    else:
        raise AssertionError(case)


@pytest.mark.parametrize("case,reason", [
    ("missing_a0", "source_missing"),
    ("missing_b0", "controller_missing"),
    ("missing_c0", "recipient_missing"),
    ("team_changed", "team_changed"),
])
def test_r1_runtime_terminal_dump_roundtrips_after_actor_disappearance_or_team_change(case, reason):
    context = paid_context()
    assert resource_view(context)["a0"]["hp"] == 48
    assert resource_view(context)["c0"]["hp"] == 52
    assert resource_view(context)["b0"]["stamina"] == 45
    invalidate(context, case)
    advance(context, 2)
    assert context.hp_link_state.links["link:abc"].cancellation_reason == reason
    payload = json_dump(context)
    before = unchanged_view(context)
    restored = HpLinkState.from_local_dump(context, payload)
    assert restored.local_dump() == payload
    assert unchanged_view(context) == before
    context.hp_link_state = restored
    process_hp_links(context)
    assert unchanged_view(context) == before


def test_r2_exact_paid_link_pulse_rewritten_as_donor_only_is_rejected_detached():
    context = paid_context()
    original = json_dump(context)
    payload = deepcopy(original)
    pulse = next(row for row in payload["diagnostics"] if row["kind"] == "pulse")
    assert (pulse["donor_restored"], pulse["recipient_restored"], pulse["paid_stamina"]) == (8, 12, 5)
    pulse.update(link_id=None, controller_id=None, recipient_id=None, fraction_ppm=0,
                 donor_raw=20, donor_restored=20, donor_overheal=0,
                 recipient_raw=0, recipient_restored=0, recipient_overheal=0,
                 payer_id=None, paid_stamina=0)
    assert payload["links"][0]["last_paid_tick"] == pulse["tick"] == 1
    assert {key: value for key, value in payload.items() if key != "diagnostics"} == {
        key: value for key, value in original.items() if key != "diagnostics"}
    before = unchanged_view(context)
    with pytest.raises(HpLinkValidationError):
        HpLinkState.from_local_dump(context, payload)
    assert unchanged_view(context) == before


def apply_operation(context, operation, *, key, tick, sequence=10):
    context.current_tick = tick
    context.hp_link_state.apply(context, HpLinkCommand(key, tick, sequence, operation))


def independent_fixture(*, diagnostics=True, link_expiry=None, source_expiry=8):
    base = fixture_commands(expiry=source_expiry, interval=2, diagnostics=diagnostics)
    commands = list(base.commands)
    if link_expiry is not None:
        commands[1] = replace(commands[1], operation=CreateRedirect(
            replace(commands[1].operation.spec, expiry_tick=link_expiry)))
    other = HpSourceSpec("source:independent", "e0", 1004, 7, 0, 1, 8, 2)
    commands.append(HpLinkCommand("create:independent", 0, 2, CreateSource(other)))
    return HpLinkFixture(tuple(commands), diagnostics_enabled=diagnostics)


def scenario(case, *, diagnostics):
    initial = fixture_initial_state()
    initial = initial.model_copy(update={"participants": [
        actor.model_copy(update={"starting_hp": 30}) if actor.combatant_id == "e0" else actor
        for actor in initial.participants]})
    context = paid_context(initial=initial, fixture=independent_fixture(
        diagnostics=diagnostics, link_expiry=2 if case == "link_expired" else None,
        source_expiry=3 if case == "source_expired" else 8))
    removed = None
    if case.startswith("missing_"):
        removed = context.combatants_by_id[case.removeprefix("missing_")]
        invalidate(context, case)
    elif case in {"team_changed", "dead_b0"}:
        invalidate(context, case)
    elif case == "explicit_cancel":
        apply_operation(context, CancelRedirect("link:abc"), key="cancel:scenario", tick=2)
    elif case == "insufficient_stamina":
        context.combatants_by_id["b0"].stamina = 0
    elif case == "source_registry_missing":
        del context.hp_link_state.sources["source:a"]
    elif case not in {"active", "link_expired", "source_expired"}:
        raise AssertionError(case)
    advance(context, 2)
    if case in {"insufficient_stamina", "source_expired"}:
        advance(context, 3)
    return context, removed


@pytest.mark.parametrize("case,reason", [
    ("missing_a0", "source_missing"), ("missing_b0", "controller_missing"),
    ("missing_c0", "recipient_missing"), ("team_changed", "team_changed"),
    ("active", None), ("dead_b0", "controller_dead"),
    ("explicit_cancel", "explicit_cancel"), ("link_expired", "link_expired"),
    ("source_expired", "source_expired"), ("insufficient_stamina", "insufficient_stamina"),
    ("source_registry_missing", "source_missing"),
])
@pytest.mark.parametrize("diagnostics", [True, False])
@pytest.mark.parametrize("next_boundary", [False, True])
def test_terminal_and_positive_controls_continue_identically_after_json_restore(
    case, reason, diagnostics, next_boundary,
):
    continuous, returned_continuous = scenario(case, diagnostics=diagnostics)
    restored, returned_restored = scenario(case, diagnostics=diagnostics)
    assert continuous.hp_link_state.links["link:abc"].cancellation_reason == reason
    assert restored.hp_link_state.links["link:abc"].last_paid_tick == 1
    last = restored.hp_link_state.last_processed_tick
    if next_boundary:
        restored.current_tick = last + 1
    payload = json_dump(restored)
    before = unchanged_view(restored)
    for _ in range(2):
        detached = HpLinkState.from_local_dump(restored, payload)
        assert detached.local_dump() == payload
        assert unchanged_view(restored) == before
    restored.hp_link_state = detached
    if not next_boundary:
        process_hp_links(restored)
        assert unchanged_view(restored) == before
    for tick in range(last + 1, 8):
        if tick == 4:
            for context, returned in ((continuous, returned_continuous), (restored, returned_restored)):
                if returned is not None:
                    context.combatants_by_id[returned.snapshot.combatant_id] = returned
                elif case == "team_changed":
                    actor = context.combatants_by_id["b0"]
                    actor.snapshot = actor.snapshot.model_copy(update={"team_id": "a"})
        advance(continuous, tick)
        advance(restored, tick)
        assert unchanged_view(restored) == unchanged_view(continuous)
        after = unchanged_view(restored)
        process_hp_links(restored)
        assert unchanged_view(restored) == after
    assert restored.combatants_by_id["e0"].hp == 58
    assert restored.hp_link_state.links["link:abc"].cancellation_reason == reason
    if reason is not None:
        assert restored.hp_link_state.links["link:abc"].last_paid_tick == 1
    if not diagnostics:
        assert restored.hp_link_state.diagnostics == []
    final_payload = json_dump(restored)
    final_before = unchanged_view(restored)
    assert HpLinkState.from_local_dump(restored, final_payload).local_dump() == final_payload
    assert unchanged_view(restored) == final_before


@pytest.mark.parametrize("case,reason", [
    ("missing_a0", "source_missing"), ("missing_b0", "controller_missing"),
    ("missing_c0", "recipient_missing"), ("team_changed", "team_changed"),
    ("dead_c0", "recipient_dead"),
])
@pytest.mark.parametrize("diagnostics", [True, False])
@pytest.mark.parametrize("next_boundary", [False, True])
def test_loading_after_later_phase_change_does_not_backdate_cancellation(
    case, reason, diagnostics, next_boundary,
):
    context = paid_context(diagnostics=diagnostics)
    invalidate(context, case)
    if next_boundary:
        context.current_tick = 2
    before = unchanged_view(context)
    payload = json_dump(context)
    restored = HpLinkState.from_local_dump(context, payload)
    assert restored.local_dump() == payload
    assert unchanged_view(context) == before
    assert restored.links["link:abc"].status == "active"
    assert restored.links["link:abc"].last_paid_tick == 1
    context.hp_link_state = restored
    if not next_boundary:
        process_hp_links(context)
        assert unchanged_view(context) == before
    resources, events = resource_view(context), list(context.events)
    advance(context, 2)
    assert restored.links["link:abc"].cancellation_reason == reason
    assert restored.links["link:abc"].cancelled_at_tick == 2
    assert resource_view(context) == resources
    assert context.events == events


def successor_context(*, diagnostics=True, fraction=600000, upkeep=5, full=False):
    base = fixture_commands(expiry=8, interval=2, diagnostics=diagnostics,
                            fraction=fraction, upkeep=upkeep)
    first = replace(base.commands[1].operation.spec, activation_tick=2)
    successor = replace(first, link_id="link:successor", activation_tick=4)
    commands = (base.commands[0], HpLinkCommand("create:delayed", 2, 0, CreateRedirect(first)),
        HpLinkCommand("cancel:delayed", 4, 0, CancelRedirect(first.link_id)),
        HpLinkCommand("create:successor", 4, 1, CreateRedirect(successor)),
        HpLinkCommand("cancel:successor", 6, 0, CancelRedirect(successor.link_id)))
    initial = fixture_initial_state(hp_a=100 if full else 40, hp_c=100 if full else 40)
    context = held_context(initial)
    install_fixture(context, HpLinkFixture(commands, diagnostics_enabled=diagnostics))
    for tick in range(8):
        advance(context, tick)
    return context


@pytest.mark.parametrize("fraction,upkeep,full", [
    (600000, 5, False), (0, 5, False), (600000, 0, False),
    (600000, 5, True), (0, 0, True),
])
@pytest.mark.parametrize("diagnostics", [True, False])
def test_successive_links_and_legitimate_donor_only_or_zero_output_pulses_restore(
    fraction, upkeep, full, diagnostics,
):
    context = successor_context(diagnostics=diagnostics, fraction=fraction, upkeep=upkeep, full=full)
    before = unchanged_view(context)
    payload = json_dump(context)
    restored = HpLinkState.from_local_dump(context, payload)
    assert restored.local_dump() == payload
    assert unchanged_view(context) == before
    if diagnostics:
        pulses = [row for row in payload["diagnostics"] if row["kind"] == "pulse"]
        assert [(row["tick"], row["link_id"]) for row in pulses] == [
            (1, None), (3, "link:abc"), (5, "link:successor"), (7, None)]
        for row in pulses[1:3]:
            assert row["payer_id"] == "b0" and row["paid_stamina"] == upkeep
            assert row["fraction_ppm"] == fraction
            if full:
                assert row["donor_restored"] == row["recipient_restored"] == 0
    assert context.combatants_by_id["b0"].stamina == 50 - 2 * upkeep


def assert_rejected_without_mutation(context, payload):
    before = unchanged_view(context)
    with pytest.raises(HpLinkValidationError):
        HpLinkState.from_local_dump(context, payload)
    assert unchanged_view(context) == before


@pytest.mark.parametrize("case", ["old_as_successor", "successor_as_old", "erase_old_link",
                                 "wrong_controller", "wrong_payer", "wrong_payment"])
def test_conserving_pulse_rewrites_cannot_change_historical_link_or_payment(case):
    context = successor_context()
    payload = json_dump(context)
    pulses = {row["tick"]: row for row in payload["diagnostics"] if row["kind"] == "pulse"}
    row = pulses[3]
    if case == "old_as_successor":
        row["link_id"] = "link:successor"
    elif case == "successor_as_old":
        pulses[5]["link_id"] = "link:abc"
    elif case == "erase_old_link":
        row.update(link_id=None, controller_id=None, recipient_id=None, fraction_ppm=0,
                   donor_raw=20, donor_restored=20, donor_overheal=0,
                   recipient_raw=0, recipient_restored=0, recipient_overheal=0,
                   payer_id=None, paid_stamina=0)
    elif case == "wrong_controller":
        row["controller_id"] = "c0"
    elif case == "wrong_payer":
        row["payer_id"] = "a0"
    else:
        row["paid_stamina"] = 0
    for pulse in pulses.values():
        assert pulse["source_raw"] == pulse["donor_raw"] + pulse["recipient_raw"]
        assert pulse["donor_raw"] == pulse["donor_restored"] + pulse["donor_overheal"]
        assert pulse["recipient_raw"] == pulse["recipient_restored"] + pulse["recipient_overheal"]
    assert_rejected_without_mutation(context, payload)


@pytest.mark.parametrize("fraction,upkeep,full", [(0, 5, False), (600000, 0, False), (0, 0, True)])
def test_zero_amounts_do_not_authorize_erasing_a_paid_link(fraction, upkeep, full):
    context = paid_context(initial=fixture_initial_state(hp_a=100 if full else 40,
                                                        hp_c=100 if full else 40),
        fixture=fixture_commands(expiry=8, interval=2, fraction=fraction, upkeep=upkeep))
    payload = json_dump(context)
    row = next(row for row in payload["diagnostics"] if row["kind"] == "pulse")
    row.update(link_id=None, controller_id=None, recipient_id=None, fraction_ppm=0,
        donor_raw=20, donor_restored=0 if full else 20, donor_overheal=20 if full else 0,
        recipient_raw=0, recipient_restored=0, recipient_overheal=0, payer_id=None, paid_stamina=0)
    assert_rejected_without_mutation(context, payload)


def rewrite_scalar(value, old, new):
    if isinstance(value, dict):
        return {key: rewrite_scalar(child, old, new) for key, child in value.items()}
    if isinstance(value, list):
        return [rewrite_scalar(child, old, new) for child in value]
    return new if type(value) is type(old) and value == old else value


@pytest.mark.parametrize("case", ["unknown_owner", "unknown_recipient", "forged_origin",
    "incompatible_owner", "mismatched_provenance", "live_ghost", "unsupported_version"])
@pytest.mark.parametrize("diagnostics", [True, False])
def test_restore_authorization_comes_from_encounter_identity_not_payload_or_live_injection(case, diagnostics):
    context, _ = scenario("explicit_cancel", diagnostics=diagnostics)
    payload = json_dump(context)
    if case in {"unknown_owner", "live_ghost"}:
        payload = rewrite_scalar(payload, "a0", "never_encountered")
        if case == "live_ghost":
            original = context.combatants_by_id["a0"]
            context.combatants_by_id["never_encountered"] = replace(original,
                snapshot=original.snapshot.model_copy(update={"combatant_id": "never_encountered"}))
    elif case == "unknown_recipient":
        payload = rewrite_scalar(payload, "c0", "never_encountered")
    elif case == "forged_origin":
        payload = rewrite_scalar(payload, 1001, 99999)
    elif case == "incompatible_owner":
        payload = rewrite_scalar(payload, "a0", "e0")
    elif case == "mismatched_provenance":
        payload["links"][0]["source_spec"]["budget_hp"] = 21
    else:
        payload["version"] = "unsupported_hp_link_local_state"
    assert_rejected_without_mutation(context, payload)


@pytest.mark.parametrize("case", ["remove_receipt", "remove_tombstone", "late_tombstone", "lost_payment"])
@pytest.mark.parametrize("diagnostics", [True, False])
def test_structural_cancellation_and_payment_contradictions_reject_even_without_diagnostics(case, diagnostics):
    context, _ = scenario("explicit_cancel", diagnostics=diagnostics)
    payload = json_dump(context)
    link = payload["links"][0]
    if case == "remove_receipt":
        payload["applied_operations"] = [row for row in payload["applied_operations"]
                                         if row["operation"]["kind"] != "CancelRedirect"]
        last = payload["applied_operations"][-1]
        payload["last_operation_key"] = [last["tick"], last["sequence"], last["operation_id"]]
    elif case == "remove_tombstone":
        link.update(status="active", cancelled_at_tick=None, cancellation_reason=None)
    elif case == "late_tombstone":
        link["cancelled_at_tick"] = 3
    else:
        link["last_paid_tick"] = link["last_resolved_tick"] = None
    assert_rejected_without_mutation(context, payload)


def sort_receipts(payload):
    for key in ("commands", "applied_operations"):
        payload[key].sort(key=lambda row: (row["tick"], row["sequence"], row["operation_id"]))
    last = payload["applied_operations"][-1]
    payload["last_operation_key"] = [last["tick"], last["sequence"], last["operation_id"]]


def change_link_spec(value, link_id, **changes):
    if isinstance(value, dict):
        if value.get("link_id") == link_id and "activation_tick" in value:
            value.update(changes)
        for child in value.values():
            change_link_spec(child, link_id, **changes)
    elif isinstance(value, list):
        for child in value:
            change_link_spec(child, link_id, **changes)


@pytest.mark.parametrize("case", ["create_before_explicit_cancel", "create_at_automatic_expiry"])
@pytest.mark.parametrize("diagnostics", [True, False])
def test_successor_creation_requires_the_previous_link_to_have_ended_in_command_order(case, diagnostics):
    context = successor_context(diagnostics=diagnostics)
    payload = json_dump(context)
    if case == "create_before_explicit_cancel":
        for key in ("commands", "applied_operations"):
            for command in payload[key]:
                if command["tick"] == 4:
                    command["sequence"] = 1 - command["sequence"]
    else:
        change_link_spec(payload, "link:abc", expiry_tick=4)
        for key in ("commands", "applied_operations"):
            payload[key] = [command for command in payload[key]
                            if command["operation_id"] != "cancel:delayed"]
        payload["links"][0]["cancellation_reason"] = "link_expired"
        for row in payload["diagnostics"]:
            if row["kind"] == "link_cancelled" and row["link_id"] == "link:abc":
                row["cancellation_reason"] = "link_expired"
    sort_receipts(payload)
    assert_rejected_without_mutation(context, payload)


def test_trace_disabled_historical_overlap_rejects_even_without_a_pulse_during_overlap():
    base = fixture_commands(expiry=9, interval=5, diagnostics=False)
    successor = replace(base.commands[1].operation.spec, link_id="link:successor", activation_tick=3)
    fixture = HpLinkFixture(base.commands + (
        HpLinkCommand("cancel:overlap", 3, 0, CancelRedirect("link:abc")),
        HpLinkCommand("create:overlap", 3, 1, CreateRedirect(successor))), diagnostics_enabled=False)
    context = held_context()
    install_fixture(context, fixture)
    for tick in range(7):
        advance(context, tick)
    original = json_dump(context)
    assert HpLinkState.from_local_dump(context, original).local_dump() == original
    payload = deepcopy(original)
    change_link_spec(payload, "link:successor", activation_tick=2)
    for key in ("commands", "applied_operations"):
        for command in payload[key]:
            if command["operation_id"] == "create:overlap":
                command["tick"] = 2
    sort_receipts(payload)
    assert payload["diagnostics"] == []
    assert [link["last_paid_tick"] for link in payload["links"]] == [1, 6]
    assert_rejected_without_mutation(context, payload)


@pytest.mark.parametrize("diagnostics", [True, False])
def test_source_can_end_after_creation_at_same_boundary_but_cannot_authorize_later_creation(diagnostics):
    base = fixture_commands(expiry=8, interval=2, diagnostics=diagnostics)
    fixture = HpLinkFixture(base.commands + (
        HpLinkCommand("end:at_creation", 0, 2, EndSource("source:a")),),
        diagnostics_enabled=diagnostics)
    context = held_context()
    install_fixture(context, fixture)
    advance(context, 0)
    payload = json_dump(context)
    before = unchanged_view(context)
    assert HpLinkState.from_local_dump(context, payload).local_dump() == payload
    assert unchanged_view(context) == before
    for key in ("commands", "applied_operations"):
        for command in payload[key]:
            if command["sequence"] in (1, 2):
                command["sequence"] = 3 - command["sequence"]
    sort_receipts(payload)
    assert_rejected_without_mutation(context, payload)


@pytest.mark.parametrize("pending", ["cancel", "end_source", "successor"])
@pytest.mark.parametrize("diagnostics", [True, False])
def test_explicit_operations_at_next_unresolved_boundary_restore_without_replaying_effects(pending, diagnostics):
    context = paid_context(diagnostics=diagnostics)
    resources, events = resource_view(context), list(context.events)
    if pending == "end_source":
        apply_operation(context, EndSource("source:a"), key="pending:end", tick=2, sequence=0)
    else:
        apply_operation(context, CancelRedirect("link:abc"), key="pending:cancel", tick=2, sequence=0)
        if pending == "successor":
            spec = fixture_commands(expiry=8, interval=2).commands[1].operation.spec
            spec = replace(spec, link_id="link:pending_successor", activation_tick=2)
            apply_operation(context, CreateRedirect(spec), key="pending:create", tick=2, sequence=1)
    assert context.current_tick == 2 and context.hp_link_state.last_processed_tick == 1
    assert resource_view(context) == resources and context.events == events
    payload = json_dump(context)
    before = unchanged_view(context)
    restored = HpLinkState.from_local_dump(context, payload)
    assert restored.local_dump() == payload
    assert unchanged_view(context) == before
    context.hp_link_state = restored
    process_hp_links(context)
    assert resource_view(context) == resources and context.events == events
    at_boundary = unchanged_view(context)
    process_hp_links(context)
    assert unchanged_view(context) == at_boundary
    advance(context, 3)
    if pending == "end_source":
        assert resource_view(context) == resources
    elif pending == "cancel":
        assert context.combatants_by_id["a0"].hp == 68
        assert context.combatants_by_id["c0"].hp == 52
        assert context.combatants_by_id["b0"].stamina == 45
    else:
        assert context.combatants_by_id["a0"].hp == 56
        assert context.combatants_by_id["c0"].hp == 64
        assert context.combatants_by_id["b0"].stamina == 40
        assert restored.links["link:pending_successor"].last_paid_tick == 3
    assert restored.links["link:abc"].last_paid_tick == 1
    final_payload = json_dump(context)
    final_before = unchanged_view(context)
    assert HpLinkState.from_local_dump(context, final_payload).local_dump() == final_payload
    assert unchanged_view(context) == final_before


@pytest.mark.parametrize("case", ["injected_owner", "injected_ability", "enemy_changed_to_ally"])
def test_creation_cannot_grant_encounter_provenance_through_live_map_mutation(case):
    context = held_context()
    if case == "enemy_changed_to_ally":
        install_fixture(context, fixture_commands(expiry=8, interval=2, with_link=False))
        advance(context, 0)
        enemy = context.combatants_by_id["e0"]
        enemy.snapshot = enemy.snapshot.model_copy(update={"team_id": "a"})
        spec = fixture_commands(expiry=8, interval=2).commands[1].operation.spec
        operation = CreateRedirect(replace(spec, recipient_id="e0", activation_tick=1))
        tick = 1
    else:
        install_fixture(context, HpLinkFixture(()))
        original = context.combatants_by_id["a0"]
        if case == "injected_owner":
            context.combatants_by_id["injected_owner"] = replace(original,
                snapshot=original.snapshot.model_copy(update={"combatant_id": "injected_owner"}))
            owner_id, origin = "injected_owner", 1001
        else:
            forged = original.snapshot.skills[0].model_copy(update={"skill_instance_id": 99999})
            original.snapshot = original.snapshot.model_copy(update={"skills": original.snapshot.skills + [forged]})
            owner_id, origin = "a0", 99999
        operation = CreateSource(HpSourceSpec("source:unauthorized", owner_id, origin, 20, 0, 1, 8, 2))
        tick = 0
    before = unchanged_view(context)
    with pytest.raises(HpLinkValidationError):
        apply_operation(context, operation, key="create:unauthorized", tick=tick)
    assert unchanged_view(context) == before
