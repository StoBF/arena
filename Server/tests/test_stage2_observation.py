"""Canonical kernel tests, no scripted rolls, no database writes or fake outcomes."""
import json
from pathlib import Path

import pytest

from app.services.combat_v2.guard_runtime import choose_active_defense, exit_guard
from app.services.combat_v2.observation import CombatObservation, OBSERVATION_SCHEMA, MAX_BYTES, observation_view
from app.services.combat_v2.phase8d_realistic_fixture import build_phase8d_realistic_1v1_initial_state
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel


def defense(seed=16, *, posture=30, stamina=100, first=1, interrupt=False, enabled=True, reaction_input=None):
    """Real basic windup and defense hooks on an isolated contact; no AI override."""
    initial = build_phase8d_realistic_1v1_initial_state(
        battle_uuid="observation", seed_fingerprint=f"observation-{seed}")
    a, b = initial.participants
    a = a.model_copy(update={"spawn_x_cm": -300, "spawn_z_cm": -500, "accuracy": 90})
    b = b.model_copy(update={"spawn_x_cm": -200, "spawn_z_cm": -500, "evasion": 90,
                             "vision_base": 10, "agility_base": 19, "defense_base": 3})
    if reaction_input is not None:
        b = b.model_copy(update={"vision_base": 10, "agility_base": reaction_input - 10,
                                 "equipment_bonus": {}, "perk_bonus": {}})
    context = SimulationContext.from_initial_state(initial.model_copy(update={"participants": [a, b]}))
    actor, target = (context.combatants_by_id[p.combatant_id] for p in (a, b))
    target.posture_current = posture
    target.stamina = stamina
    if enabled:
        context.observation = CombatObservation()
        context.observation.reset(initial.battle_uuid)
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(context=context, attacker=actor, target=target, schedule_startup=True)
    assert actor.attack_active_tick == 4
    for tick in range(first, 5):
        context.current_tick = tick
        context.perception_runtime.update_all(context)
        choose_active_defense(context=context, actor=target)
        if interrupt and tick == 3:
            exit_guard(context=context, actor=target, reason="interrupted")
        kernel._advance_basic_attack(context=context, attacker=actor)
    return context


@pytest.mark.parametrize("total,delay", [(19,3), (20,2)])
def test_actual_guard_threshold_uses_combined_vision_and_agility(total, delay):
    observed = defense(reaction_input=total)
    assert observed.observation.export()["records"][0]["delay_ticks"] == delay
    assert observed.events == defense(reaction_input=total, enabled=False).events


@pytest.mark.parametrize("seed,expected,credit", [
    (16, "DODGE", "active_dodge"), (58, "DAMAGE", None), (60, "DODGE", None),
])
def test_confirmed_avoidance_and_credit_are_not_spending(seed, expected, credit):
    ctx = defense(seed)
    same = defense(seed, enabled=False)
    assert same.events == ctx.events
    assert same.rng.getstate() == ctx.rng.getstate()
    trace = ctx.observation.export()
    assert trace["schema"] == OBSERVATION_SCHEMA and not trace["truncated"]
    row, = trace["records"]
    if seed != 60:
        assert row["intent"]["action"] == "active_dodge" and row["start"]["cost"] == 6
        assert row["signal"]["seq"] < row["start"]["seq"] < row["outcome"]["seq"]
        assert row["opportunity"]["active_dodge"] and row["opportunity"]["tick"] == 3
    else:
        assert not row["start"] and row["refusal"]["reason"] == "no_guard"
    assert row["outcome"]["event"] == expected and row["outcome"]["credited_to"] == credit


@pytest.mark.parametrize("args,reason", [({"stamina": 9}, "insufficient_stamina"), ({"first": 4}, "late_reaction")])
def test_no_implicit_dodge_when_budget_or_observation_insufficient(args, reason):
    row, = defense(**args).observation.export()["records"]
    assert row["refusal"]["reason"] == reason
    assert row["start"] is None and row["outcome"]["credited_to"] is None


def test_guard_and_interrupted_guard_have_different_evidence():
    guard, = defense(58, posture=100).observation.export()["records"]
    assert guard["start"]["cost"] == 3 and guard["intent"]["action"] == "active_guard"
    assert guard["outcome"]["resolution"] == "block" and guard["outcome"]["credited_to"] == "active_guard"
    blocked, = defense(58, posture=100, interrupt=True).observation.export()["records"]
    assert blocked["interruption"]["reason"] == "interrupted"
    assert blocked["outcome"]["credited_to"] is None


def test_view_does_not_peek_at_hidden_input_or_known_target_during_grace():
    ctx = defense(16)
    a, b = (ctx.combatants_by_id[k] for k in ("a-0-hero-11", "b-0-hero-19"))
    tick = ctx.current_tick + 1
    assert ctx.perception_runtime.seen_this_tick(b, tick) == set()
    before = observation_view(b, tick, seen_now=set())
    assert before["known"] and not before["known"][0]["visible_now"]
    a.pending_basic_attack = {"target_id": b.snapshot.combatant_id, "attack_variant": "hook"}
    a.chain_depth += 1
    a.position_x_cm += 900
    a.stamina = 0
    ctx.rng.random()
    assert observation_view(b, tick, seen_now=set()) == before
    serialized = json.dumps(before)
    assert not any(key in serialized for key in ("seed", "roll", "combo", "queue", "outcome", "pending", "chain"))


def test_observation_is_bounded_and_preserves_a_complete_kernel_run():
    initial = build_phase8d_realistic_1v1_initial_state()
    kernel = CombatV2SimulationKernel()
    original = kernel.run_battle(initial)
    kernel.observation = CombatObservation(max_records=1)
    observed = kernel.run_battle(initial)
    assert original.model_dump(mode="json") == observed.model_dump(mode="json")
    trace = kernel.observation.export()
    assert trace["truncated"] and len(trace["records"]) == 1
    assert len(json.dumps(trace, allow_nan=False).encode()) <= MAX_BYTES
    trace["records"][0]["view"].clear()
    assert kernel.observation.export()["records"][0]["view"]


def test_pre_hook_package_remains_readable_and_deterministic():
    from app.schemas.combat_v2_replay import ReplayManifest, ReplayCheckpoint
    from app.schemas.combat_v2_events import BattleEvent
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    package = Path(__file__).resolve().parents[2] / "artifacts/stage2-20261218/old-kernel.json"
    old = json.loads(package.read_text(encoding="utf-8"))
    manifest = ReplayManifest.model_validate(old["manifest"])
    initial = manifest.initial_state
    kernel = CombatV2SimulationKernel()
    kernel.observation = CombatObservation()
    result = kernel.run_battle(initial)
    assert result.events == [BattleEvent.model_validate(e) for e in old["events"]]
    service = CombatV2SimulationPersistenceService(None)
    checkpoints = service._build_checkpoints(initial_state=initial, simulation_result=result)
    assert checkpoints == [ReplayCheckpoint.model_validate(c) for c in old["checkpoints"]]
    rebuilt = service._build_completed_manifest(
        prepared_manifest=CombatV2RoomBridge(None)._build_prepared_manifest(initial),
        simulation_result=result, checkpoints=checkpoints)
    assert rebuilt == manifest
