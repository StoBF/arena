"""Presentation copies verified server values without authorizing raw packets."""
from __future__ import annotations

from copy import deepcopy
import json

import pytest

from app.services.combat_v2.hp_link_events import HpLinkEventCollector
from app.services.combat_v2.hp_link_presentation import (
    HP_LINK_PRESENTATION_VERSION, HpLinkPresentationCapture,
)
from app.services.combat_v2.hp_link_runtime import (
    HpLinkValidationError, install_fixture, process_hp_links, reject_experimental_result,
)
from scripts.run_hp_link_fixture import fixture_commands, fixture_initial_state, held_context
from scripts.run_hp_link_presentation import CASE_LABELS, build_case, presentation_cases


def view(context):
    return deepcopy({
        "actors": {cid: {"hp": actor.hp, "stamina": actor.stamina, "healing_done": actor.healing_done,
                         "position": (actor.position_x_cm, actor.position_z_cm),
                         "snapshot": actor.snapshot.model_dump(mode="json")}
                   for cid, actor in context.combatants_by_id.items()},
        "state": context.hp_link_state.local_dump(),
        "events": [event.model_dump(mode="json") for event in context.events],
        "rng": context.rng.getstate(), "seq": context.emitter.next_sequence,
    })


def projected(case_id, **kwargs):
    context, capture = build_case(case_id, **kwargs)
    before = view(context)
    result = capture.project(context, case_id=case_id, label=CASE_LABELS[case_id])
    assert view(context) == before
    assert result == json.loads(json.dumps(result, allow_nan=False))
    return context, capture, result


def pulses(packet):
    return [event for event in packet["events"] if event["transition"]["kind"] == "pulse"]


@pytest.mark.parametrize("case_id,expected", [
    ("standard_20_60_5", (8, 12, 0, 0, 5)),
    ("full_donor", (0, 12, 8, 0, 5)),
    ("recipient_missing_3", (8, 3, 0, 9, 5)),
    ("full_recipient", (8, 0, 0, 12, 5)),
    ("insufficient_upkeep", (20, 0, 0, 0, 0)),
    ("exact_upkeep", (8, 12, 0, 0, 5)),
    ("zero_fraction", (20, 0, 0, 0, 5)),
    ("zero_cost", (8, 12, 0, 0, 0)),
])
def test_actual_allocations_and_absolute_resources(case_id, expected):
    context, capture, packet = projected(case_id)
    event = pulses(packet)[0]
    row = event["transition"]
    assert tuple(row[key] for key in ("donor_restored", "recipient_restored", "donor_overheal",
                                      "recipient_overheal", "paid_stamina")) == expected
    initial = {actor["id"]: actor for actor in packet["initial_actors"]}
    after = {actor["id"]: actor for actor in event["actors_after"]}
    assert after["a0"]["hp"] - initial["a0"]["hp"] == expected[0]
    assert after["c0"]["hp"] - initial["c0"]["hp"] == expected[1]
    assert initial["b0"]["stamina"] - after["b0"]["stamina"] == expected[4]
    assert after["b0"]["hp"] == initial["b0"]["hp"]
    assert packet["start_tick"] == 0 < packet["events"][0]["tick"] == 10
    assert packet["end_tick"] == 80
    assert packet["projection_version"] == HP_LINK_PRESENTATION_VERSION
    assert capture.project(context, case_id=case_id, label=CASE_LABELS[case_id]) == packet


@pytest.mark.parametrize("case_id,actor_id,reason", [
    ("controller_missing", "b0", "controller_missing"),
    ("recipient_missing", "c0", "recipient_missing"),
    ("source_missing", "a0", "source_missing"),
])
def test_disappearance_is_explicit_observed_presence(case_id, actor_id, reason):
    context, _, packet = projected(case_id)
    terminal = next(event for event in packet["events"]
                    if event["transition"]["cancellation_reason"] == reason)
    assert terminal["tick"] == 40
    assert actor_id not in context.combatants_by_id
    assert next(actor for actor in terminal["actors_after"] if actor["id"] == actor_id)["present"] is False
    assert next(actor for actor in packet["initial_actors"] if actor["id"] == actor_id)["present"] is True


def test_team_and_independent_link_expiry_visible_history():
    _, _, packet = projected("team_changed")
    event = next(event for event in packet["events"]
                 if event["transition"]["cancellation_reason"] == "team_changed")
    assert next(actor for actor in event["actors_after"] if actor["id"] == "b0")["team_id"] == "b"
    _, _, packet = projected("link_expiry")
    assert next(event["tick"] for event in packet["events"]
                if event["transition"]["cancellation_reason"] == "link_expired") == 50
    assert pulses(packet)[-1]["transition"]["link_id"] is None


def test_mutual_sources_assign_each_actual_absolute_after_value():
    _, _, packet = projected("simultaneous_mutual")
    events = pulses(packet)
    assert len(events) == 6
    assert [event["transition"]["source_id"] for event in events[:2]] == ["source:a", "source:c"]
    first = {actor["id"]: actor for actor in events[0]["actors_after"]}
    second = {actor["id"]: actor for actor in events[1]["actors_after"]}
    assert (first["a0"]["hp"], first["c0"]["hp"], first["b0"]["stamina"]) == (48, 52, 45)
    assert (second["a0"]["hp"], second["c0"]["hp"], second["b0"]["stamina"]) == (60, 60, 40)


def test_successor_order_and_new_recipient_are_authoritative():
    _, _, packet = projected("successive_links")
    at_40 = [event for event in packet["events"] if event["tick"] == 40]
    assert [event["transition"]["kind"] for event in at_40] == ["link_cancelled", "link_created", "pulse"]
    assert at_40[-1]["transition"]["link_id"] == "link:acb"
    assert at_40[-1]["transition"]["recipient_id"] == "b0"
    assert next(actor for actor in at_40[-1]["actors_after"] if actor["id"] == "b0")["hp"] == 72


def test_diagnostics_policy_does_not_change_presentation():
    _, _, enabled = projected("standard_20_60_5")
    _, _, disabled = projected("standard_20_60_5", diagnostics=False)
    assert enabled == disabled


def test_projection_contains_no_internal_state_or_persistent_identity():
    bundle = presentation_cases()
    assert len(bundle["cases"]) == len(CASE_LABELS) == 15
    forbidden = {"local_state", "applied_operations", "commands", "hero_id", "user_id", "snapshot_checksum"}

    def check(value):
        assert type(value) is not float
        if isinstance(value, dict):
            assert not forbidden.intersection(value)
            for child in value.values():
                check(child)
        elif isinstance(value, list):
            for child in value:
                check(child)

    check(bundle)
    with pytest.raises(HpLinkValidationError):
        reject_experimental_result(bundle)
    for packet in bundle["cases"]:
        assert packet["complete_history"] is True and packet["event_count"] == len(packet["events"])
        ids = [actor["id"] for actor in packet["initial_actors"]]
        assert ids == ["a0", "b0", "c0"]
        assert all([actor["id"] for actor in event["actors_after"]] == ids for event in packet["events"])


def test_no_raw_detached_packet_projection_or_late_capture():
    context, capture = build_case("standard_20_60_5")
    raw = context.hp_link_event_capture.export(context)
    before = view(context)
    with pytest.raises(HpLinkValidationError):
        capture.project(raw, case_id="forged", label="Forged detached input")
    with pytest.raises(HpLinkValidationError):
        HpLinkPresentationCapture(context)
    assert view(context) == before


def test_corrupted_resource_ledger_is_revalidated_before_projection():
    context, capture = build_case("standard_20_60_5")
    index = next(index for index, event in enumerate(context.events) if event.event_type.value == "HEAL")
    event = context.events[index]
    payload = deepcopy(event.payload)
    payload["amount"] += 1
    context.events[index] = event.model_copy(update={"payload": payload})
    before = view(context)
    with pytest.raises(HpLinkValidationError):
        capture.project(context, case_id="bad_ledger", label="Bad ledger")
    assert view(context) == before


def test_incomplete_boundary_observations_rejected():
    context, capture = build_case("standard_20_60_5")
    del capture._frames[35]
    before = view(context)
    with pytest.raises(HpLinkValidationError):
        capture.project(context, case_id="incomplete", label="Incomplete")
    assert view(context) == before


@pytest.mark.parametrize("invalid_stamina", [True, 10.5, float("nan"), float("inf")])
def test_presentation_refuses_nonintegral_or_corrupt_trusted_resources(invalid_stamina):
    context = held_context(fixture_initial_state())
    install_fixture(context, fixture_commands())
    HpLinkEventCollector().attach(context)
    context.combatants_by_id["b0"].stamina = invalid_stamina
    with pytest.raises(HpLinkValidationError):
        HpLinkPresentationCapture(context)


def test_observation_cannot_skip_or_repeat_boundaries():
    context = held_context(fixture_initial_state())
    install_fixture(context, fixture_commands())
    HpLinkEventCollector().attach(context)
    capture = HpLinkPresentationCapture(context)
    process_hp_links(context)
    capture.observe_boundary(context)
    before = view(context)
    with pytest.raises(HpLinkValidationError):
        capture.observe_boundary(context)
    assert view(context) == before


def test_partial_active_fixture_is_not_a_complete_presentation_history():
    context = held_context(fixture_initial_state())
    install_fixture(context, fixture_commands())
    HpLinkEventCollector().attach(context)
    capture = HpLinkPresentationCapture(context)
    for tick in range(2):
        context.current_tick = tick
        process_hp_links(context)
        capture.observe_boundary(context)
    with pytest.raises(HpLinkValidationError):
        capture.project(context, case_id="truncated", label="Truncated source")


@pytest.mark.parametrize("field", ["hp", "stamina", "position_x_cm"])
def test_unobserved_change_after_final_boundary_is_rejected(field):
    context, capture = build_case("standard_20_60_5")
    actor = context.combatants_by_id["a0"]
    setattr(actor, field, getattr(actor, field) - 1)
    before = view(context)
    with pytest.raises(HpLinkValidationError):
        capture.project(context, case_id="late_change", label="Unobserved change")
    assert view(context) == before


@pytest.mark.parametrize("kind", ["resource", "metadata"])
def test_observed_change_without_corresponding_event_is_rejected(kind):
    context = held_context(fixture_initial_state())
    install_fixture(context, fixture_commands(expiry=3))
    HpLinkEventCollector().attach(context)
    capture = HpLinkPresentationCapture(context)
    for tick in range(5):
        context.current_tick = tick
        if tick == 4:
            actor = context.combatants_by_id["a0"]
            if kind == "resource":
                actor.hp -= 1
            else:
                actor.position_x_cm += 1
        process_hp_links(context)
        capture.observe_boundary(context)
    before = view(context)
    with pytest.raises(HpLinkValidationError):
        capture.project(context, case_id="unexplained", label="Unexplained final-frame change")
    assert view(context) == before


def test_new_actor_after_capture_is_an_unsupported_roster_change():
    context = held_context(fixture_initial_state())
    install_fixture(context, fixture_commands())
    HpLinkEventCollector().attach(context)
    capture = HpLinkPresentationCapture(context)
    context.combatants_by_id["injected"] = context.combatants_by_id["a0"]
    process_hp_links(context)
    before = view(context)
    with pytest.raises(HpLinkValidationError, match="actors added"):
        capture.observe_boundary(context)
    assert capture._frames == {}
    assert view(context) == before


def test_late_new_actor_cannot_be_silently_omitted_by_projection():
    context, capture = build_case("standard_20_60_5")
    context.combatants_by_id["injected"] = context.combatants_by_id["a0"]
    before = view(context)
    with pytest.raises(HpLinkValidationError, match="actors added"):
        capture.project(context, case_id="late_actor", label="Late injected actor")
    assert view(context) == before
