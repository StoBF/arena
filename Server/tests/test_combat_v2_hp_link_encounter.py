"""A1.5 authentic recording and presentation-only action policy contracts.

The main recording runs the unheld real kernel. Narrow lifecycle probes invoke
existing runtime transitions; they never emit invented server action events.
"""
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
import json

import pytest

from app.services.combat_v2.hp_link_encounter_capture import (
    EncounterCaptureKernel, project_actions, validate_encounter_contract,
)
from app.services.combat_v2.hp_link_events import HpLinkEventCollector
from app.services.combat_v2.hp_link_runtime import HpLinkValidationError, reject_experimental_result
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from scripts.run_hp_link_encounter import build_encounter, encounter_initial_state, encounter_fixture


@pytest.fixture(scope="module")
def recorded():
    return build_encounter()


def _snapshot(context):
    return deepcopy((context.rng.getstate(), context.emitter.next_sequence,
                     [event.model_dump(mode="json") for event in context.events],
                     {cid: asdict(actor) for cid, actor in context.combatants_by_id.items()},
                     context.hp_link_state.local_dump()))


def _serialized(result):
    # CombatV2DecisionTrace is an existing non-Pydantic class. Keep its full
    # supported serialization and marker; never drop trace parity to pass tests.
    payload = result.model_dump(mode="json", exclude={"decision_trace"})
    payload["decision_trace"] = result.decision_trace.to_dict() if result.decision_trace is not None else None
    payload["trace_fixture_experiment"] = getattr(result.decision_trace, "fixture_experiment", None)
    return payload


def test_one_authentic_encounter_contains_actual_actions_and_link(recorded):
    result, kernel, packet = recorded
    counts = Counter(event.event_type.value for event in result.events)
    assert all(counts[kind] > 0 for kind in (
        "MOVE", "ATTACK_START", "ATTACK", "DAMAGE", "HIT_REACTION",
        "ATTACK_CANCELLED", "KNOCKDOWN", "GET_UP_START", "GET_UP_COMPLETE"))
    assert packet["ordinary_events"] == [event.model_dump(mode="json") for event in result.events]
    assert packet["battle_uuid"] == result.battle_uuid == encounter_initial_state().battle_uuid
    assert packet["hp_link_contract_version"] == "hp_link_events_v1"
    assert packet["tick_rate"] == encounter_initial_state().tick_rate
    assert {row["id"] for row in packet["initial_actors"]} == {"a0", "b0", "c0", "e0"}
    assert len(packet["frames"]) == packet["end_tick"] + 1
    assert packet["frames"][-1]["boundary"] == "terminal"
    assert packet["frames"][-1]["ordinary_seq_after"] == len(result.events)
    assert all(event["battle_uuid"] == result.battle_uuid for event in packet["hp_link_events"])
    assert all(event["battle_uuid"] == result.battle_uuid for event in packet["actions"])
    assert validate_encounter_contract(kernel.capture, packet) == packet


def test_capture_on_off_preserves_every_authoritative_result_and_runtime_field(recorded):
    result, kernel, packet = recorded
    disabled, disabled_kernel, no_packet = build_encounter(capture_enabled=False)
    assert no_packet is None and disabled_kernel.capture is None
    assert _serialized(result) == _serialized(disabled)
    assert kernel.final_integrity == disabled_kernel.final_integrity
    ordinary = CombatV2SimulationKernel(max_ticks=81).run_battle(
        encounter_initial_state(), enable_decision_trace=True,
        hp_link_fixture=encounter_fixture(), hp_link_event_capture=HpLinkEventCollector())
    assert _serialized(result) == _serialized(ordinary)


def test_same_input_reproducibility_and_trace_off_equivalence(recorded):
    result, kernel, packet = recorded
    replay, replay_kernel, replay_packet = build_encounter()
    assert _serialized(result) == _serialized(replay)
    assert kernel.final_integrity == replay_kernel.final_integrity
    assert packet == replay_packet
    untraced, untraced_kernel, untraced_packet = build_encounter(trace=False)
    assert untraced.decision_trace is None
    assert packet == untraced_packet
    assert result.model_dump(mode="json", exclude={"decision_trace"}) == untraced.model_dump(mode="json", exclude={"decision_trace"})
    assert kernel.final_integrity == untraced_kernel.final_integrity


def test_diagnostics_off_preserves_combined_recording(recorded):
    result, _, packet = recorded
    quiet, _, quiet_packet = build_encounter(diagnostics=False)
    assert quiet_packet == packet
    assert [event.model_dump(mode="json") for event in quiet.events] == packet["ordinary_events"]
    assert quiet.final_combatant_states == result.final_combatant_states


def test_no_link_path_remains_the_ordinary_kernel():
    initial = encounter_initial_state()
    ordinary = CombatV2SimulationKernel(max_ticks=15).run_battle(initial, enable_decision_trace=True)
    observer_disabled = EncounterCaptureKernel(max_ticks=15, capture_enabled=False)
    captured = observer_disabled.run_battle(initial, enable_decision_trace=True)
    assert _serialized(captured) == _serialized(ordinary)
    assert observer_disabled.capture is None


def test_enabled_combined_capture_rejects_no_fixture_before_context(monkeypatch):
    from app.services.combat_v2.simulation_context import SimulationContext
    initial = encounter_initial_state()
    before = initial.model_dump(mode="json")
    kernel = EncounterCaptureKernel()
    def forbidden_context(*args, **kwargs):
        pytest.fail("invalid combined capture must reject before any battle context is created")
    monkeypatch.setattr(SimulationContext, "from_initial_state", forbidden_context)
    with pytest.raises(HpLinkValidationError, match="requires an explicit HP-link fixture"):
        kernel.run_battle(initial)
    assert kernel.capture is None and kernel.final_integrity is None
    assert initial.model_dump(mode="json") == before


def test_instances_aliases_repeated_clips_and_idempotent_projection(recorded):
    _, kernel, packet = recorded
    actions = packet["actions"]
    assert len({row["instance_id"] for row in actions}) == len(actions)
    attacks = [row for row in actions if row["action_type"] == "attack"]
    assert len(attacks) == sum(event["event_type"] in ("ATTACK_START", "COUNTER_ATTACK_START")
                               and event["payload"].get("attack_type", "basic") == "basic"
                               for event in packet["ordinary_events"])
    groups = Counter((row["actor_id"], row["animation_hint"]) for row in attacks)
    assert any(count >= 2 for count in groups.values())
    for row in attacks:
        assert row["instance_id"] == f"{packet['battle_uuid']}:action:{row['start_seq']}:{row['actor_id']}"
        assert packet["ordinary_events"][row["start_seq"]]["event_type"] in ("ATTACK_START", "COUNTER_ATTACK_START")
    context = kernel.capture._context
    before = _snapshot(context)
    assert kernel.capture.project() == kernel.capture.project() == packet
    assert _snapshot(context) == before


def test_movement_does_not_silently_complete_attack(recorded):
    _, _, packet = recorded
    overlaps = [(attack, move) for attack in packet["actions"] for move in packet["actions"]
                if attack["action_type"] == "attack" and move["action_type"] == "move"
                and attack["actor_id"] == move["actor_id"]
                and attack["start_tick"] < move["start_tick"] < attack["end_tick"]]
    assert overlaps
    for attack, move in overlaps:
        assert attack["end_event_seq"] != move["start_seq"]


def test_explicit_attack_cancellation_and_recording_completion(recorded):
    _, _, packet = recorded
    cancelled = [row for row in packet["actions"] if row["completion_reason"].startswith("attack_cancelled:")]
    assert cancelled
    for row in cancelled:
        terminal = packet["ordinary_events"][row["end_event_seq"]]
        assert terminal["event_type"] == "ATTACK_CANCELLED"
        assert terminal["actor_combatant_id"] == row["actor_id"]
        assert row["end_tick"] == terminal["tick"]
    last = next(row for row in reversed(packet["actions"]) if row["action_type"] == "attack")
    assert last["completion_reason"] == "battle_ended"
    assert last["authoritative_timing"]["recovery_until_tick"] > packet["end_tick"]
    assert last["end_tick"] == packet["end_tick"]


def test_new_server_attack_start_owns_pose_without_old_instance_resurrection(recorded):
    _, _, packet = recorded
    superseded = [row for row in packet["actions"] if row["completion_reason"] == "superseded_by_server_start"]
    assert superseded
    for row in superseded:
        replacement = packet["ordinary_events"][row["end_event_seq"]]
        assert replacement["event_type"] in ("ATTACK_START", "COUNTER_ATTACK_START")
        assert replacement["actor_combatant_id"] == row["actor_id"]
        assert row["end_tick"] == replacement["tick"]
        assert row["authoritative_timing"]["recovery_until_tick"] > row["end_tick"]


def test_hp_allocation_payment_and_same_tick_anchor_order(recorded):
    _, _, packet = recorded
    hp = packet["hp_link_events"]
    paid = [event for event in hp if event["transition"]["kind"] == "pulse" and event["transition"]["link_id"]]
    assert len(paid) == 6
    for event in paid:
        row = event["transition"]
        assert (row["source_raw"], row["donor_restored"], row["recipient_restored"], row["paid_stamina"]) == (20, 8, 12, 5)
        ledger = [item for item in packet["ordinary_events"] if item["tick"] == event["tick"]
                  and item["event_type"] == "STAMINA_SPENT" and item["payload"].get("reason") == "hp_link_upkeep"]
        assert len(ledger) == 1 and ledger[0]["actor_combatant_id"] == "b0"
    positions = {(row["kind"], row["index"]): index for index, row in enumerate(packet["ordering"])}
    for index, event in enumerate(hp):
        assert positions[("hp_link", index)] < positions[("ordinary", event["seq"])]
    at70 = [event["transition"]["kind"] for event in hp if event["tick"] == 70]
    assert at70 == ["link_cancelled", "pulse"]
    assert hp[-1]["tick"] == 80 and hp[-1]["transition"]["kind"] == "source_ended"


def test_snapshots_are_absolute_detached_and_projection_is_read_only(recorded):
    _, kernel, packet = recorded
    context = kernel.capture._context
    before = _snapshot(context)
    exported = validate_encounter_contract(kernel.capture, json.loads(json.dumps(packet)))
    exported["frames"][10]["actors"][0]["hp"] = 0
    exported["actions"][0]["instance_id"] = "forged"
    assert kernel.capture.project() == packet
    assert _snapshot(context) == before
    final = {row["id"]: row for row in packet["frames"][-1]["actors"]}
    for cid, actor in context.combatants_by_id.items():
        assert (final[cid]["hp"], final[cid]["stamina"]) == (actor.hp, actor.stamina)
        assert final[cid]["position_cm"] == [actor.position_x_cm, 0, actor.position_z_cm]


@pytest.mark.parametrize("change", [
    lambda p: p.update(contract_version="future"),
    lambda p: p.update(hp_link_contract_version="future"),
    lambda p: p.update(visual_policy_version="future"),
    lambda p: p.update(battle_uuid="forged"),
    lambda p: p.update(tick_rate=20),
    lambda p: p["actions"][0].update(instance_id="forged"),
    lambda p: p["actions"][0].update(battle_uuid="forged"),
    lambda p: p["actions"][0].update(start_tick=True),
    lambda p: p["actions"][0].update(actor_id="ghost"),
    lambda p: p["actions"][0].update(end_tick=999),
    lambda p: p["actions"].pop(),
    lambda p: p["ordinary_events"].append(deepcopy(p["ordinary_events"][-1])),
    lambda p: p["ordering"].reverse(),
    lambda p: p["frames"][0]["actors"][0].update(hp=1),
    lambda p: p["hp_link_events"][2]["transition"].update(paid_stamina=0),
    lambda p: p.update(local_state={}),
])
def test_forged_detached_payload_cannot_authorize_itself(recorded, change):
    _, kernel, packet = recorded
    before = _snapshot(kernel.capture._context)
    forged = deepcopy(packet)
    change(forged)
    with pytest.raises(HpLinkValidationError):
        validate_encounter_contract(kernel.capture, forged)
    assert _snapshot(kernel.capture._context) == before


def test_public_result_guards_reject_combined_experiment(recorded):
    result, kernel, packet = recorded
    for value in (result, kernel.capture, packet):
        with pytest.raises((ValueError, HpLinkValidationError)):
            reject_experimental_result(value)


def _cast_reaction_probe(power, interruptible=True):
    from app.services.combat_v2.impact_runtime import apply_hit_reaction
    from app.services.combat_v2.skill_runtime import SkillActionSelection, classify_skill, start_skill_cast
    from tests.test_combat_v2_impact import impact_context
    from tests.test_combat_v2_phase3a import _effect, _skill
    context, source, caster = impact_context(power)
    skill = _skill(skill_instance_id=1, skill_code="existing_cast_probe", cast_type="CAST",
                   cast_time_ticks=20, range_cm=500,
                   effects=[_effect(effect_type="damage", magnitude=1)]).model_copy(
                       update={"interruptible": interruptible})
    caster.snapshot = caster.snapshot.model_copy(update={"skills": [skill]})
    start_skill_cast(context=context, caster=caster, selection=SkillActionSelection(
        skill=skill, classification=classify_skill(skill), target_id=source.snapshot.combatant_id))
    context.current_tick = 1
    impact = apply_hit_reaction(context=context, source=source, target=caster, attack_variant="hook")
    rows = project_actions([e.model_dump(mode="json") for e in context.events],
                           battle_uuid=context.battle_uuid, tick_rate=context.tick_rate, end_tick=25)
    return context, impact, rows


@pytest.mark.parametrize("power,interruptible,expected", [(10, True, False), (20, True, True), (20, False, False)])
def test_actual_hit_and_cast_interruption_are_distinct(power, interruptible, expected):
    context, impact, rows = _cast_reaction_probe(power, interruptible)
    cast = next(row for row in rows if row["action_type"] == "cast")
    hit = next(row for row in rows if row["action_type"] == "hit")
    assert impact["interrupts_cast"] is expected
    if expected:
        assert cast["end_tick"] == 1 and cast["completion_reason"] == "skill_interrupted:hit_impact"
        assert hit["interrupted_action_id"] == cast["instance_id"]
        assert context.combatants_by_id[cast["actor_id"]].current_cast_skill_id is None
    else:
        assert cast["end_tick"] == cast["authoritative_timing"]["cast_time_ticks"]
        assert cast["end_event_seq"] is None and hit["interrupted_action_id"] is None
        assert context.combatants_by_id[cast["actor_id"]].current_cast_skill_id is not None


def test_actual_knockdown_and_getup_lifecycle(recorded):
    _, _, packet = recorded
    down = [row for row in packet["actions"] if row["action_type"] == "knockdown"]
    up = [row for row in packet["actions"] if row["action_type"] == "get_up"]
    assert len(down) == len(up) == 3
    for row in up:
        assert row["completion_reason"] == "get_up_complete"
        event = packet["ordinary_events"][row["end_event_seq"]]
        assert event["event_type"] == "GET_UP_COMPLETE" and event["tick"] == row["end_tick"]


@pytest.mark.parametrize("delay", [0, 3])
def test_actual_cast_commit_and_end_preserve_single_cast_identity(delay):
    from app.services.combat_v2.skill_runtime import resolve_skill_commit
    context, _, _ = _cast_reaction_probe(10, False)
    caster = context.combatants_by_id["b0"]
    planned_commit = caster.cast_commit_tick
    context.current_tick = planned_commit + delay
    result = resolve_skill_commit(context=context, caster=caster)
    assert result.succeeded
    events = [event.model_dump(mode="json") for event in context.events]
    rows = project_actions(events, battle_uuid=context.battle_uuid, tick_rate=context.tick_rate, end_tick=30)
    casts = [row for row in rows if row["action_type"] == "cast"]
    releases = [row for row in rows if row["action_type"] == "release"]
    assert len(casts) == len(releases) == 1
    assert casts[0]["completion_reason"] == "cast_committed"
    assert casts[0]["end_tick"] == releases[0]["start_tick"] == context.current_tick
    assert casts[0]["authoritative_timing"]["cast_time_ticks"] == planned_commit
    assert releases[0]["timing_basis"] == "visual_policy"
    assert releases[0]["end_tick"] == context.current_tick + 4
    assert any(events[seq]["event_type"] == "SKILL_CAST_END" for seq in casts[0]["provenance_seqs"])


@pytest.mark.parametrize("first_attack_tick", [1, 25])
def test_actual_lethal_attack_emits_death_and_closes_cast(first_attack_tick):
    from app.services.combat_v2.simulation_context import SimulationContext
    from app.services.combat_v2.skill_runtime import SkillActionSelection, classify_skill, start_skill_cast
    from tests.test_combat_v2_impact import impact_context
    from tests.test_combat_v2_phase3a import _effect, _skill
    original, _, _ = impact_context(10000)
    # Both resource and ability inputs are prepared before the observed runtime.
    from tests.test_combat_v2_movement_runtime import _initial_state
    skill = _skill(skill_instance_id=1, skill_code="existing_death_cast_probe", cast_type="CAST",
                   cast_time_ticks=20, range_cm=500, effects=[_effect(effect_type="damage", magnitude=1)])
    participants = [actor.snapshot.model_copy(update={"starting_hp": 1, "skills": [skill]})
                    if cid == "b0" else actor.snapshot for cid, actor in original.combatants_by_id.items()]
    context = SimulationContext.from_initial_state(_initial_state(
        battle_uuid="death-action-contract", seed_fingerprint="death-action-seed", participants=participants))
    source, target = context.combatants_by_id["a0"], context.combatants_by_id["b0"]
    start_skill_cast(context=context, caster=target, selection=SkillActionSelection(
        skill=skill, classification=classify_skill(skill), target_id="a0"))
    planned_commit = target.cast_commit_tick
    kernel = CombatV2SimulationKernel()
    for tick in range(first_attack_tick, first_attack_tick + 19):
        context.current_tick = tick
        kernel._resolve_basic_attack(context=context, attacker=source, target=target)
        if target.hp == 0:
            break
    assert target.hp == 0 and target.state == "dead"
    events = [event.model_dump(mode="json") for event in context.events]
    rows = project_actions(events, battle_uuid=context.battle_uuid, tick_rate=context.tick_rate, end_tick=60)
    death = next(row for row in rows if row["action_type"] == "death")
    cast = next(row for row in rows if row["action_type"] == "cast")
    assert death["interrupted_action_id"] == cast["instance_id"]
    assert cast["completion_reason"] == "death"
    assert events[cast["end_event_seq"]]["event_type"] == "DEATH"
    assert cast["end_tick"] == death["start_tick"] == context.current_tick
    assert cast["authoritative_timing"]["cast_time_ticks"] == planned_commit
    if first_attack_tick == 25:
        assert cast["end_tick"] > planned_commit
    assert death["timing_basis"] == "visual_policy" and death["end_tick"] == 61


def test_actual_battle_end_closes_pending_cast_after_its_declared_deadline():
    context, _, _ = _cast_reaction_probe(10, False)
    caster = context.combatants_by_id["b0"]
    planned_commit = caster.cast_commit_tick
    assert caster.current_cast_skill_id is not None
    context.current_tick = planned_commit + 3
    context.terminal = True
    context.end_reason = "time_limit"
    context.current_phase = "ENDED"
    # Exercise the existing terminal producer, not a handcrafted event row.
    CombatV2SimulationKernel(max_ticks=context.current_tick)._emit_battle_ended(context)
    events = [event.model_dump(mode="json") for event in context.events]
    rows = project_actions(events, battle_uuid=context.battle_uuid, tick_rate=context.tick_rate,
                           end_tick=context.current_tick)
    cast = next(row for row in rows if row["action_type"] == "cast")
    assert cast["completion_reason"] == "battle_ended"
    assert cast["end_tick"] == context.current_tick
    assert cast["authoritative_timing"]["cast_time_ticks"] == planned_commit
    assert events[cast["end_event_seq"]]["event_type"] == "BATTLE_ENDED"


def test_capture_rejects_incomplete_terminal_link_history():
    with pytest.raises(HpLinkValidationError, match="terminal history"):
        build_encounter(max_ticks=15)
