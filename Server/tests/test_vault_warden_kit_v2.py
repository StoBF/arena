"""Tests for inert r2 primitives; these do not claim kernel integration."""
from dataclasses import asdict
from fractions import Fraction

import pytest

from app.services.combat_v2.vault_warden_kit_v2 import (
    ATTACKS, ActionState, EncounterState, build_boss_combatant, choose_action, eligible_in_geometry, prototype_vault_breaker, prototype_warden_specials,
    in_frontal_120, stamina_cost, timing,
)


def test_effective_tick_timing_uses_ceiling_at_actual_raid_rate():
    assert [tuple(timing(a, 10).values()) for a in ATTACKS.values()] == [
        (4, 1, 6, 0), (9, 1, 11, 70), (10, 2, 12, 110), (18, 2, 18, 160)]
    assert timing(ATTACKS["vault_breaker"], 20)["windup_ticks"] == 17
    with pytest.raises(ValueError):
        timing(ATTACKS["stone_fist"], 0)


def test_cost_uses_frozen_max_and_never_makes_special_free():
    assert [stamina_cost(a, 90, 4) for a in ATTACKS.values()] == [4, 9, 13, 16]
    assert stamina_cost(ATTACKS["fault_slam"], 1, 4) == 1


@pytest.mark.parametrize("direction,point,expected", [
    ((1, 0), (1, 0), True), ((1, 0), (1, 1), True),
    ((1, 0), (1, 2), False), ((1, 0), (0, 1), False),
    ((1, 0), (-1, 0), False), ((0, 0), (1, 0), False),
    ((1, 0), (0, 0), False), ((0, 1), (1, 1), True),
])
def test_frontal_arc_without_fabricated_direction(direction, point, expected):
    assert in_frontal_120(direction, point) is expected


def test_locked_geometry_boundaries_and_centre_distance():
    args = dict(origin=(0, 0), facing=(1, 0), basic_reach_cm=100)
    sweep, slam = ATTACKS["stone_sweep"], ATTACKS["fault_slam"]
    assert eligible_in_geometry(sweep, point=(125, 0), **args)
    assert not eligible_in_geometry(sweep, point=(126, 0), **args)
    assert not eligible_in_geometry(sweep, point=(-50, 0), **args)
    assert eligible_in_geometry(slam, point=(-200, 0), **args)
    assert not eligible_in_geometry(slam, point=(-201, 0), **args)
    assert eligible_in_geometry(sweep, point=(0, 0), **args)
    assert eligible_in_geometry(ATTACKS["stone_fist"], point=(100, 10), **args)
    assert eligible_in_geometry(sweep, origin=(0, 0), facing=(866025, 500000), facing_deg=30,
                                point=(0, 100), basic_reach_cm=100)


def test_phase_transition_crosses_both_once_no_reversal_or_death_transition():
    state = EncounterState()
    assert state.advance_phase(30, 100) == [1, 2]
    assert state.advance_phase(100, 100) == []
    assert state.phase == 2
    assert EncounterState().advance_phase(0, 100) == []


def test_exposure_is_nonstacking_fixed_window_and_torso_only():
    state = EncounterState()
    state.expose_after_impact(10, 10)
    assert (state.exposure_start_tick, state.exposure_end_tick) == (10, 25)
    state.advance_phase(30, 100)
    assert state.exposure_end_tick == 25
    args = dict(facing=(1, 0), incoming=(1, 0), directional_direct=True)
    assert state.incoming_multiplier(24, zone="TORSO", **args) == Fraction(6, 5)
    assert state.incoming_multiplier(24, zone="HEAD", **args) == 1
    assert state.incoming_multiplier(25, zone="TORSO", **args) == Fraction(95, 100)
    assert state.incoming_multiplier(25, zone="TORSO", **{**args, "directional_direct": False}) == 1
    state.expose_after_impact(30, 10)
    assert state.exposure_end_tick == 50
    state.advance_phase(0, 100)
    assert not state.exposed(30)


def test_seeded_selection_is_stable_and_normalizes_eligible():
    eligible = {key: True for key in ATTACKS}
    first = [choose_action("seed", i, 2, eligible, sweep_targets=2) for i in range(100)]
    assert first == [choose_action("seed", i, 2, eligible, sweep_targets=2) for i in range(100)]
    assert set(first) == set(ATTACKS)
    assert choose_action("seed", 0, 1, {"fault_slam": True}) == "fault_slam"
    assert choose_action("seed", 0, 1, {}) is None


def _start(state, key="vault_breaker", tick=0, stamina=90):
    return state.start(key=key, tick=tick, tick_rate=10, stamina=stamina,
                       max_stamina=90, basic_cost=4, intrinsic_damage=20,
                       reach_cm=100, origin=(0, 0), facing=(1, 0), target_id="hero")


def test_start_charges_once_cooldown_at_start_and_one_impact():
    state = ActionState()
    assert _start(state) == 81
    assert state.cooldowns["vault_breaker"] == 70
    assert state.special_ready_tick == 50
    assert state.active["impact_tick"] == 9
    with pytest.raises(ValueError):
        _start(state, tick=1)
    assert state.impact(9)["target_id"] == "hero"
    with pytest.raises(ValueError):
        state.impact(9)
    with pytest.raises(ValueError):
        state.finish(20)
    state.finish(21)
    with pytest.raises(ValueError):
        _start(state, key="stone_sweep", tick=49)
    assert _start(state, key="stone_sweep", tick=50) == 77


def test_interrupt_retains_committed_cost_cooldown_and_recovery():
    state = ActionState()
    assert _start(state) == 81
    assert state.interrupt(5)["resolved"] is False
    assert state.cooldowns["vault_breaker"] == 70
    with pytest.raises(ValueError):
        _start(state, tick=10)
    with pytest.raises(ValueError):
        state.impact(9)
    assert _start(state, key="stone_fist", tick=21) == 86


def test_checkpoint_roundtrip_is_json_compatible():
    import json
    state = ActionState()
    _start(state)
    restored = ActionState(**json.loads(json.dumps(asdict(state))))
    assert restored.impact(9) == state.impact(9)


def test_mass_uses_existing_reaction_hook_without_changing_stagger():
    from app.services.combat_v2.impact_runtime import apply_hit_reaction
    from app.services.combat_v2.runtime_models import CombatantSnapshot
    from app.services.mvp_raid_input import boss_combatant
    from tests.test_combat_v2_impact import impact_context

    original = boss_combatant()
    revised = build_boss_combatant()
    CombatantSnapshot.model_validate(revised)
    assert original["snapshot_diagnostics"]["content_revision"] == "mvp-vault-warden-r1"
    assert revised["snapshot_diagnostics"]["content_revision"] == "mvp-vault-warden-r2"
    assert "knockback_received_pct" not in original["passive_modifiers"]
    assert revised["passive_modifiers"]["knockback_received_pct"] == pytest.approx(-0.4)
    baseline, source1, target1 = impact_context(power=20)
    adapted, source2, target2 = impact_context(power=20)
    target2.snapshot = target2.snapshot.model_copy(update={"passive_modifiers": revised["passive_modifiers"]})
    before = apply_hit_reaction(context=baseline, source=source1, target=target1, attack_variant="hook")
    after = apply_hit_reaction(context=adapted, source=source2, target=target2, attack_variant="hook")
    assert before["requested_knockback_cm"] > 0
    assert abs(after["requested_knockback_cm"] - before["requested_knockback_cm"] * 0.6) <= 1
    assert after["hit_stagger_ticks"] == before["hit_stagger_ticks"]
    assert after["impact_ratio"] == before["impact_ratio"]


def _warden_context():
    from tests.test_combat_v2_impact import impact_context
    context, attacker, target = impact_context(power=20)
    attacker.snapshot = attacker.snapshot.model_copy(update={"snapshot_diagnostics": {
        "actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden",
        "content_revision": "mvp-vault-warden-r2"}})
    return context, attacker, target


def test_real_basic_scheduler_freezes_power_and_alternates_single_strikes():
    from app.services.combat_v2.effect_runtime import current_attack_power
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    from app.schemas.combat_v2_events import CombatV2EventType as E
    context, attacker, target = _warden_context()
    kernel = CombatV2SimulationKernel()
    power = current_attack_power(attacker)
    kernel._resolve_basic_attack(context=context, attacker=attacker, target=target, schedule_startup=True)
    start = next(e for e in context.events if e.event_type == E.BASIC_ATTACK_START)
    assert (start.payload["startup_ticks"], start.payload["active_ticks"], start.payload["recovery_ticks"]) == (4, 1, 6)
    assert start.payload["animation_hint"] == "warden_punch_left"
    assert start.payload["warden_raw_power"] == round(power * Fraction(4, 5))
    attacker.snapshot = attacker.snapshot.model_copy(update={"attack_power": power + 100})
    context.current_tick = 4
    kernel._advance_basic_attack(context=context, attacker=attacker)
    hit = next(e for e in context.events if e.event_type == E.ATTACK)
    assert hit.payload["raw_power"] == round(power * Fraction(4, 5))
    assert len([e for e in context.events if e.event_type == E.ATTACK]) == 1
    # Existing recovery synchronizer normally does this before decisions.
    attacker.attack_phase = "none"
    context.current_tick = max(attacker.next_basic_attack_tick, attacker.attack_recovery_until_tick)
    kernel._resolve_basic_attack(context=context, attacker=attacker, target=target, schedule_startup=True)
    starts = [e for e in context.events if e.event_type == E.BASIC_ATTACK_START]
    assert starts[-1].payload["animation_hint"] == "warden_punch_right"


def test_r2_forces_windup_even_if_caller_omits_schedule_startup():
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    from app.schemas.combat_v2_events import CombatV2EventType as E
    context, attacker, target = _warden_context()
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(context=context, attacker=attacker, target=target)
    assert attacker.pending_basic_attack is not None
    assert attacker.attack_active_tick == 4
    assert not any(e.event_type == E.ATTACK for e in context.events)


def test_r2_cannot_use_instant_counter_path():
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    context, attacker, target = _warden_context()
    kernel = CombatV2SimulationKernel()
    attacker.ai_state = "guarding"
    assert not kernel._counter_state_can_react(attacker, current_tick=0)
    before = (attacker.stamina, attacker.anatomical_attack_index, len(context.events), target.hp)
    kernel._resolve_counter_attack(context=context, attacker=attacker, target=target)
    assert (attacker.stamina, attacker.anatomical_attack_index, len(context.events), target.hp) == before
    attacker.counter_window_active = True
    attacker.counter_window_expires_tick = 10
    attacker.counter_target_id = target.snapshot.combatant_id
    assert not kernel._try_execute_counter(context=context, attacker=attacker)
    assert attacker.attack_phase != "recovery"
    assert attacker.anatomical_attack_index == before[1]


def test_full_raid_simulation_has_deterministic_warden_punches():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from warden_balance_matrix import initial
    from app.services.combat_v2.simulation_kernel import run_battle
    from app.schemas.combat_v2_events import CombatV2EventType as E

    state, _ = initial(1, 101, "baseline")
    prototype = build_boss_combatant()
    boss = state.participants[-1].model_copy(update={
        "snapshot_diagnostics": prototype["snapshot_diagnostics"],
        "passive_modifiers": prototype["passive_modifiers"],
        "spawn_x_cm": -100, "spawn_z_cm": -500,
    })
    raider = state.participants[0].model_copy(update={"spawn_x_cm": -200, "spawn_z_cm": -500})
    state = state.model_copy(update={"participants": [raider, boss]})
    first = run_battle(state, max_ticks=35)
    second = run_battle(state, max_ticks=35)
    first_events = [e.model_dump(mode="json") for e in first.events]
    assert first_events == [e.model_dump(mode="json") for e in second.events]
    starts = [e for e in first.events if e.actor_combatant_id == boss.combatant_id and e.event_type == E.BASIC_ATTACK_START]
    assert starts
    assert all(e.payload["active_tick"] == e.tick + 4 for e in starts)
    assert all(e.payload["recovery_until_tick"] == e.tick + 11 for e in starts)
    assert all(b.tick - a.tick >= 11 for a, b in zip(starts, starts[1:]))
    assert all(e.payload["animation_hint"] == ("warden_punch_left" if index % 2 == 0 else "warden_punch_right")
               for index, e in enumerate(starts))
    assert not any(e.actor_combatant_id == boss.combatant_id and e.event_type == E.COUNTER_ATTACK for e in first.events)


def _start_breaker():
    from app.services.combat_v2.skill_runtime import SkillActionSelection, classify_skill, start_skill_cast
    context, caster, target = _warden_context()
    caster.snapshot = prototype_vault_breaker(caster.snapshot)
    skill = caster.snapshot.skills[-1]
    classification = classify_skill(skill)
    assert classification is not None
    start_skill_cast(context=context, caster=caster,
        selection=SkillActionSelection(skill, classification, target.snapshot.combatant_id))
    return context, caster, target, skill


def test_experimental_breaker_cast_charges_on_start_and_freezes_power():
    from app.schemas.combat_v2_events import CombatV2EventType as E
    from app.services.combat_v2.skill_runtime import resolve_skill_commit
    context, caster, target, skill = _start_breaker()
    assert caster.stamina == 90
    assert caster.cooldowns_until_tick[skill.skill_instance_id] == 70
    assert caster.global_cooldown_until_tick == 50
    assert (caster.cast_commit_tick, caster.attack_recovery_until_tick) == (9, 21)
    assert caster.warden_action_state["raw_power"] == 25
    start = next(e for e in context.events if e.event_type == E.SKILL_CAST_START)
    assert start.payload["warden_action"] == "vault_breaker"
    assert start.payload["active_tick"] == 9
    caster.snapshot = caster.snapshot.model_copy(update={"attack_power": 120})
    context.current_tick = 9
    resolve_skill_commit(context=context, caster=caster)
    assert caster.stamina == 90
    assert len([e for e in context.events if e.event_type == E.COOLDOWN_STARTED]) == 1
    damage = [e for e in context.events if e.event_type in (E.DAMAGE, E.MISS, E.DODGE)]
    assert len(damage) == 1 and damage[0].payload["raw_power"] == 25


@pytest.mark.parametrize("reason", ["stun", "out_of_range", "dead_target"])
def test_experimental_breaker_failure_retains_cost_cooldown_and_recovery(reason):
    from app.services.combat_v2.skill_runtime import resolve_skill_commit
    from app.services.combat_v2.interrupt_runtime import interrupt_active_cast
    context, caster, target, skill = _start_breaker()
    if reason == "stun":
        context.current_tick = 3
        assert interrupt_active_cast(context=context, caster=caster, reason="stun")
    else:
        context.current_tick = 9
        if reason == "out_of_range":
            target.position_x_cm += 1000
        else:
            target.hp = 0
        assert not resolve_skill_commit(context=context, caster=caster).succeeded
    assert caster.stamina == 90
    assert caster.cooldowns_until_tick[skill.skill_instance_id] == 70
    assert caster.attack_recovery_until_tick == 21


def test_experimental_breaker_runs_in_actual_raid_loop():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from warden_balance_matrix import initial
    from app.schemas.combat_v2_events import CombatV2EventType as E
    from app.services.combat_v2.simulation_kernel import run_battle
    state, _ = initial(1, 101, "baseline")
    raw = build_boss_combatant()
    boss = state.participants[-1].model_copy(update={"snapshot_diagnostics": raw["snapshot_diagnostics"],
        "passive_modifiers": raw["passive_modifiers"], "spawn_x_cm": -100, "spawn_z_cm": -500})
    boss = prototype_vault_breaker(boss)
    hero = state.participants[0].model_copy(update={"spawn_x_cm": -200, "spawn_z_cm": -500})
    state = state.model_copy(update={"participants": [hero, boss]})
    result = run_battle(state, max_ticks=25)
    starts = [e for e in result.events if e.event_type == E.SKILL_CAST_START and e.actor_combatant_id == boss.combatant_id]
    assert len(starts) == 1
    assert starts[0].payload["warden_action"] == "vault_breaker"
    assert starts[0].payload["active_tick"] == starts[0].tick + 9
    assert starts[0].payload["recovery_until_tick"] == starts[0].tick + 21
    assert len([e for e in result.events if e.event_type == E.COOLDOWN_STARTED and e.actor_combatant_id == boss.combatant_id]) == 1


@pytest.mark.parametrize("key", ["stone_sweep", "fault_slam"])
def test_experimental_area_empty_impact_still_exposes_without_second_packet(key):
    from app.services.combat_v2.skill_runtime import SkillActionSelection, classify_skill, start_skill_cast, resolve_skill_commit
    from app.schemas.combat_v2_events import CombatV2EventType as E
    context, caster, target = _warden_context()
    caster.snapshot = prototype_warden_specials(caster.snapshot)
    caster.facing_deg = 0
    skill = next(s for s in caster.snapshot.skills if s.skill_code == key)
    start_skill_cast(context=context, caster=caster,
        selection=SkillActionSelection(skill, classify_skill(skill), target.snapshot.combatant_id))
    target.position_x_cm = caster.position_x_cm - 1000
    context.current_tick = caster.cast_commit_tick
    result = resolve_skill_commit(context=context, caster=caster)
    assert result.succeeded and result.affected_target_ids == []
    assert not any(e.event_type == E.DAMAGE for e in context.events)
    assert caster.warden_exposure_start_tick == context.current_tick
    assert caster.warden_exposure_end_tick == context.current_tick + 15
    assert len([e for e in context.events if e.event_type == E.SKILL_CAST_COMMIT]) == 1


def test_experimental_sweep_facing_does_not_follow_target():
    from app.services.combat_v2.skill_runtime import SkillActionSelection, classify_skill, start_skill_cast, resolve_skill_commit
    context, caster, target = _warden_context()
    caster.snapshot = prototype_warden_specials(caster.snapshot)
    caster.facing_deg = 0
    skill = next(s for s in caster.snapshot.skills if s.skill_code == "stone_sweep")
    start_skill_cast(context=context, caster=caster,
        selection=SkillActionSelection(skill, classify_skill(skill), target.snapshot.combatant_id))
    target.position_x_cm = caster.position_x_cm - 50
    context.current_tick = caster.cast_commit_tick
    result = resolve_skill_commit(context=context, caster=caster)
    assert result.affected_target_ids == []
    assert caster.warden_action_state["direction"] == [1_000_000, 0]


def test_experimental_slam_interruption_does_not_expose():
    from app.services.combat_v2.skill_runtime import SkillActionSelection, classify_skill, start_skill_cast
    from app.services.combat_v2.interrupt_runtime import interrupt_active_cast
    context, caster, target = _warden_context()
    caster.snapshot = prototype_warden_specials(caster.snapshot)
    skill = next(s for s in caster.snapshot.skills if s.skill_code == "fault_slam")
    start_skill_cast(context=context, caster=caster,
        selection=SkillActionSelection(skill, classify_skill(skill), target.snapshot.combatant_id))
    context.current_tick = 3
    assert interrupt_active_cast(context=context, caster=caster, reason="stun")
    assert caster.warden_exposure_start_tick is None
    assert caster.warden_action_state["status"] == "interrupted"


def test_experimental_slam_keeps_existing_impact_stagger_but_caps_displacement():
    from app.services.combat_v2.impact_runtime import apply_hit_reaction
    from tests.test_combat_v2_impact import impact_context
    baseline, source1, target1 = impact_context(power=100)
    modified, source2, target2 = impact_context(power=100)
    source2.snapshot = prototype_warden_specials(source2.snapshot.model_copy(update={"snapshot_diagnostics": {
        "actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden", "content_revision": "mvp-vault-warden-r2"}}))
    slam = next(s for s in source2.snapshot.skills if s.skill_code == "fault_slam")
    ordinary = apply_hit_reaction(context=baseline, source=source1, target=target1, attack_variant="skill", skill=slam)
    capped = apply_hit_reaction(context=modified, source=source2, target=target2, attack_variant="skill", skill=slam)
    assert ordinary["requested_knockback_cm"] > 100
    assert capped["requested_knockback_cm"] == 100
    assert capped["hit_stagger_ticks"] == ordinary["hit_stagger_ticks"]


def test_special_recovery_blocks_actor_decisions_in_real_tick_loop():
    from app.services.combat_v2.skill_runtime import resolve_skill_commit
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    from app.schemas.combat_v2_events import CombatV2EventType as E
    context, caster, target, _ = _start_breaker()
    target.position_x_cm += 1000
    context.current_tick = 9
    resolve_skill_commit(context=context, caster=caster)
    original_position = (caster.position_x_cm, caster.position_z_cm)
    previous = len(context.events)
    context.current_tick = 10
    CombatV2SimulationKernel()._process_tick(context)
    assert (caster.position_x_cm, caster.position_z_cm) == original_position
    assert not any(e.actor_combatant_id == caster.snapshot.combatant_id and e.event_type in
                   (E.MOVE, E.BASIC_ATTACK_START, E.SKILL_CAST_START) for e in context.events[previous:])


def test_breaker_target_uses_frozen_range_after_later_buff():
    from app.services.combat_v2.skill_runtime import resolve_skill_commit
    context, caster, target, _ = _start_breaker()
    frozen = caster.warden_action_state["reach_cm"]
    caster.snapshot = caster.snapshot.model_copy(update={"basic_attack_range_cm": frozen + 50})
    target.position_x_cm = caster.position_x_cm + frozen + 1
    target.position_z_cm = caster.position_z_cm
    context.current_tick = caster.cast_commit_tick
    assert not resolve_skill_commit(context=context, caster=caster).succeeded


def test_specials_use_existing_melee_collision_not_projectile_collision():
    from app.services.combat_v2.skill_runtime import classify_skill, _skill_line_is_clear
    context, caster, target, skill = _start_breaker()
    class Arena:
        def has_melee_line_or_contact(self, source, destination):
            return False
        def has_projectile_line(self, source, destination):
            raise AssertionError("must use melee collision")
    context.arena_runtime = Arena()
    assert not _skill_line_is_clear(context=context, caster=caster, target=target,
                                    skill=skill, classification=classify_skill(skill))


def test_downed_or_late_special_never_creates_delayed_impact():
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    from app.schemas.combat_v2_events import CombatV2EventType as E
    context, caster, target, _ = _start_breaker()
    caster.is_downed = True
    caster.downed_until_tick = 100
    caster.knockdown_recovery_until_tick = 110
    context.current_tick = 3
    CombatV2SimulationKernel()._process_tick(context)
    assert caster.current_cast_skill_id is None
    assert caster.warden_action_state["status"] == "interrupted"
    assert any(e.event_type == E.SKILL_INTERRUPTED for e in context.events)
    assert not any(e.event_type == E.SKILL_CAST_COMMIT for e in context.events)


@pytest.mark.parametrize("key,expected", [("stone_sweep", ["a", "b"]), ("fault_slam", ["a", "b", "c"])])
def test_area_resolves_each_eligible_actor_once(key, expected):
    from app.services.combat_v2.simulation_context import SimulationContext
    from app.services.combat_v2.skill_runtime import SkillActionSelection, classify_skill, start_skill_cast, resolve_skill_commit
    from app.schemas.combat_v2_events import CombatV2EventType as E
    from tests.test_combat_v2_movement_runtime import _initial_state, _participant
    boss = _participant(combatant_id="boss", team_id="b", hero_id=9, user_id=9,
        role="VANGUARD", spawn_x_cm=0, spawn_z_cm=0, attack_power=20).model_copy(update={
            "snapshot_diagnostics": {"actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden", "content_revision": "mvp-vault-warden-r2"}})
    boss = prototype_warden_specials(boss)
    heroes = [_participant(combatant_id=cid, team_id="a", hero_id=index, user_id=index,
        role="STRIKER", spawn_x_cm=x, spawn_z_cm=z) for cid, index, x, z in
        [("a", 1, 100, 0), ("b", 2, 100, 50), ("c", 3, -100, 0)]]
    context = SimulationContext.from_initial_state(_initial_state(battle_uuid="warden-area", seed_fingerprint="fixed", participants=[boss, *heroes]))
    context.arena_runtime = None
    caster = context.combatants_by_id["boss"]
    caster.facing_deg = 0
    skill = next(s for s in caster.snapshot.skills if s.skill_code == key)
    start_skill_cast(context=context, caster=caster, selection=SkillActionSelection(skill, classify_skill(skill), "a"))
    geometry = caster.warden_action_state["geometry"]
    assert geometry["radius_cm"] == (150 if key == "stone_sweep" else 240)
    assert geometry["shape"] == ("cone" if key == "stone_sweep" else "circle")
    assert geometry["distance_convention"] == "round_to_even_center_cm"
    context.current_tick = caster.cast_commit_tick
    result = resolve_skill_commit(context=context, caster=caster)
    assert result.affected_target_ids == expected
    contacts = [e for e in context.events if e.event_type in (E.DAMAGE, E.MISS, E.DODGE)]
    assert sorted(e.target_ids[0] for e in contacts) == expected
    assert len({e.payload["action_id"] for e in contacts}) == 1
    assert all(e.tick == context.current_tick for e in contacts)


def test_warden_death_clears_pending_special_and_exposure_in_checkpoint():
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    context, caster, killer, _ = _start_breaker()
    caster.warden_exposure_start_tick, caster.warden_exposure_end_tick = 0, 15
    caster.hp = 0
    kernel = CombatV2SimulationKernel()
    kernel._handle_death(context=context, killer=killer, target=caster)
    snapshot = kernel._serialize_combatant_state(caster)
    assert snapshot["warden_action_state"] == {}
    assert snapshot["warden_exposure_start_tick"] is None
    assert snapshot["warden_exposure_end_tick"] is None


def test_real_selector_normalizes_over_available_skills_and_reserves_stamina():
    from app.services.combat_v2.vault_warden_kit_v2 import select_experimental_special
    context, caster, target = _warden_context()
    context.arena_runtime = None
    caster.snapshot = prototype_warden_specials(caster.snapshot)
    selections = set()
    for tick in range(200):
        context.current_tick = tick
        action = select_experimental_special(context, caster, target)
        selections.add(action.skill.skill_code if action else "stone_fist")
    assert selections == {"stone_fist", "vault_breaker", "stone_sweep", "fault_slam"}
    caster.stamina = 1
    for tick in range(20):
        context.current_tick = tick
        assert select_experimental_special(context, caster, target) is None
    caster.stamina = 100
    caster.global_cooldown_until_tick = 100
    context.current_tick = 1
    assert select_experimental_special(context, caster, target) is None


@pytest.mark.parametrize("interruption", ["stun", "death", "out_of_range"])
def test_real_basic_scheduler_cancels_before_contact(interruption):
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    from app.schemas.combat_v2_events import CombatV2EventType as E
    context, attacker, target = _warden_context()
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(context=context, attacker=attacker, target=target, schedule_startup=True)
    if interruption == "stun":
        attacker.control_state = "stun"
    elif interruption == "death":
        attacker.hp = 0
    else:
        target.position_x_cm += 1000
    context.current_tick = 4
    kernel._advance_basic_attack(context=context, attacker=attacker)
    assert any(e.event_type == E.ATTACK_CANCELLED for e in context.events)
    assert not any(e.event_type == E.ATTACK for e in context.events)
