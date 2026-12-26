"""Impact contracts: mechanics, geometry, interruption and replay authority."""
import pytest

from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2.effect_runtime import can_basic_attack, can_move, can_start_skill_cast
from app.services.combat_v2.impact_runtime import apply_hit_reaction
from app.services.combat_v2.movement_runtime import decide_movement
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel, run_battle
from tests.test_combat_v2_movement_runtime import _initial_state, _participant
from tests.test_combat_v2_arena_collision_contract import _arena_with_wall
from tests.test_combat_v2_phase3a import _skill


def impact_context(power=10, defense=0):
    participants = [_participant(combatant_id=cid, team_id=team, hero_id=i, user_id=i,
                                role="SUPPORT", attack_power=power, max_hp=300,
                                spawn_x_cm=x, spawn_z_cm=-500).model_copy(update={"defense_base": defense})
                    for cid, team, i, x in [("a0", "a", 1, -300), ("b0", "b", 2, -200)]]
    state = _initial_state(battle_uuid="impact-contract", seed_fingerprint="impact-seed", participants=participants)
    context = SimulationContext.from_initial_state(state)
    return context, context.combatants_by_id["a0"], context.combatants_by_id["b0"]


def reaction(power=10, defense=0, variant="jab", source_mod=None, target_mod=None):
    context, source, target = impact_context(power, defense)
    source.snapshot = source.snapshot.model_copy(update={"passive_modifiers": source_mod or {}})
    target.snapshot = target.snapshot.model_copy(update={"perk_bonus": target_mod or {}})
    return apply_hit_reaction(context=context, source=source, target=target, attack_variant=variant)


@pytest.mark.parametrize("power,variant,kind,ticks", [(10, "jab", "none", 0), (13, "jab", "flinch", 0),
    (10, "cross", "stagger", 1), (10, "hook", "stagger_knockback", 2),
    (20, "hook", "stagger_knockback", 4), (10000, "hook", "stagger_knockback", 6)])
def test_reaction_thresholds_and_caps(power, variant, kind, ticks):
    payload = reaction(power, variant=variant)
    assert payload["reaction"] == kind
    assert payload["hit_stagger_ticks"] == ticks
    assert 0 <= payload["requested_knockback_cm"] <= 240


def test_hook_exceeds_jab_and_defense_reduces_knockback():
    hook = reaction(20, variant="hook")
    assert hook["requested_knockback_cm"] > reaction(20, variant="jab")["requested_knockback_cm"]
    assert hook["requested_knockback_cm"] > reaction(20, defense=20, variant="hook")["requested_knockback_cm"]


def test_offensive_and_defensive_modifier_trace():
    baseline = reaction(20, variant="hook")
    offense = reaction(20, variant="hook", source_mod={"impact_power_pct": 0.5})
    defense = reaction(20, variant="hook", target_mod={"impact_resistance_pct": 0.5})
    assert offense["impact_ratio"] > baseline["impact_ratio"] > defense["impact_ratio"]
    assert offense["impact_modifiers"]["power_multiplier"] == 1.5
    assert defense["impact_modifiers"]["resistance_multiplier"] == 1.5


@pytest.mark.parametrize("boundary", [False, True])
def test_knockback_clips_entire_segment(boundary):
    context, source, target = impact_context(100)
    context.arena_runtime = _arena_with_wall()
    source.position_x_cm, target.position_x_cm = (450, 550) if boundary else (-200, -100)
    source.position_z_cm = target.position_z_cm = 0
    payload = apply_hit_reaction(context=context, source=source, target=target, attack_variant="hook")
    assert payload["blocked_by"] is not None
    assert payload["applied_knockback_cm"] < payload["requested_knockback_cm"]
    assert context.arena_runtime.is_passable(payload["to_position"]).passable
    assert not context.arena_runtime.get_blockers_for_segment(payload["from_position"], payload["to_position"])
    assert target.position_x_cm <= 600 if boundary else target.position_x_cm < -50


def test_stagger_blocks_actions_and_preserves_hard_control():
    context, source, target = impact_context()
    apply_hit_reaction(context=context, source=source, target=target, attack_variant="cross")
    assert not can_basic_attack(target, 0) and not can_move(target, 0) and not can_start_skill_cast(target, 0)
    assert decide_movement(context=context, combatant=target, target=source, move_speed_cm=100) is None
    before = len(context.events)
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(context=context, attacker=target, target=source)
    assert len(context.events) == before
    target.retreat_mode_active = True
    assert not kernel._counter_state_can_react(target, current_tick=0)
    assert target.control_state == "none"
    assert can_basic_attack(target, 1) and can_move(target, 1) and can_start_skill_cast(target, 1)
    target.control_state = "root"
    assert not can_move(target, 1) and can_basic_attack(target, 1)


def test_repeated_hits_cannot_extend_stagger_or_displace_during_immunity():
    context, source, target = impact_context(20)
    first = apply_hit_reaction(context=context, source=source, target=target, attack_variant="hook")
    end = target.hit_stagger_until_tick
    for tick in range(1, end + 3):
        context.current_tick = tick
        payload = apply_hit_reaction(context=context, source=source, target=target, attack_variant="hook")
        assert payload["reaction"] == "flinch"
        assert payload["hit_stagger_ticks"] == payload["applied_knockback_cm"] == 0
        assert target.hit_stagger_until_tick == end
    context.current_tick = end + 3
    assert apply_hit_reaction(context=context, source=source, target=target, attack_variant="hook")["hit_stagger_ticks"] > 0
    assert first["hit_stagger_ticks"] <= 6


@pytest.mark.parametrize("power,interruptible,expected", [(10, True, False), (20, True, True), (20, False, False)])
def test_cast_interrupt_threshold_and_interruptibility(power, interruptible, expected):
    context, source, target = impact_context(power)
    skill = _skill(skill_instance_id=1, skill_code="test_cast", cast_time_ticks=20).model_copy(
        update={"interruptible": interruptible})
    target.snapshot = target.snapshot.model_copy(update={"skills": [skill]})
    target.current_cast_skill_id = 1
    target.state = "casting"
    target.cast_commit_tick = 20
    payload = apply_hit_reaction(context=context, source=source, target=target, attack_variant="hook")
    assert payload["interrupts_cast"] is expected
    assert (target.current_cast_skill_id is None) is expected
    assert len([e for e in context.events if e.event_type == E.SKILL_INTERRUPTED]) == int(expected)


def test_skill_metadata_and_damage_independence():
    context, source, target = impact_context()
    skill = _skill(skill_instance_id=1, skill_code="test_impact", metadata={"impact_multiplier": 2.0})
    payload = apply_hit_reaction(context=context, source=source, target=target, skill=skill, attack_variant="skill")
    assert payload["impact_power"] == 20
    assert target.hp == 300
    assert payload["impact_modifiers"]["skill_multiplier"] == 2


def test_modifier_hooks_bound_stagger_and_knockback():
    payload = reaction(20, variant="hook", source_mod={"stagger_duration_pct": 100, "knockback_pct": 100})
    assert payload["hit_stagger_ticks"] == 6
    assert payload["requested_knockback_cm"] == 240
    reduced = reaction(20, variant="hook", target_mod={"knockback_received_pct": -0.5, "stagger_received_pct": -0.5})
    assert reduced["hit_stagger_ticks"] == 2
    assert reduced["requested_knockback_cm"] == 72


def test_active_attack_buff_contributes_to_impact():
    from app.services.combat_v2.effect_runtime import apply_supported_effects
    from tests.test_combat_v2_phase3a import _effect
    context, source, target = impact_context()
    skill = _skill(skill_instance_id=1, skill_code="test_buff", effects=[
        _effect(effect_type="buff", effect_target="attack_power", magnitude=10).model_copy(update={"duration_ticks": 10})])
    applied = apply_supported_effects(context=context, source=source, target=source, skill=skill)
    assert applied
    payload = apply_hit_reaction(context=context, source=source, target=target, attack_variant="hook")
    assert payload["impact_power"] == 23


def test_miss_and_dodge_have_no_hit_reaction():
    from dataclasses import replace
    from app.services.combat_v2.damage_resolution import resolve_direct_damage, emit_damage_resolution_event
    for outcome in ("miss", "dodge"):
        context, source, target = impact_context()
        resolution = resolve_direct_damage(context=context, source=source, target=target, raw_power=10, attack_type="basic")
        emit_damage_resolution_event(context=context, source=source, target=target,
                                     resolution=replace(resolution, outcome=outcome, final_damage=0), attack_type="basic")
        assert not any(e.event_type in {E.HIT_REACTION, E.MOVE} for e in context.events)


def test_impact_metadata_survives_strict_compilation_validation():
    from app.services.combat_v2.skill_metadata_schema import normalize_skill_metadata
    metadata, warnings = normalize_skill_metadata({"impact_multiplier": 1.8}, strict=True)
    assert metadata["impact_multiplier"] == 1.8 and not warnings


def test_opted_in_skill_commit_emits_impact_and_stagger_blocks_new_cast():
    from app.services.combat_v2.skill_runtime import (
        SkillActionSelection, classify_skill, resolve_skill_commit, start_skill_cast,
    )
    from tests.test_combat_v2_phase3a import _effect
    context, source, target = impact_context()
    skill = _skill(skill_instance_id=1, skill_code="test_impact_skill", metadata={"impact_multiplier": 2.0},
                   effects=[_effect(effect_type="damage", magnitude=1)])
    source.snapshot = source.snapshot.model_copy(update={"skills": [skill]})
    selection = SkillActionSelection(skill=skill, classification=classify_skill(skill), target_id="b0")
    source.hit_stagger_until_tick = 1
    start_skill_cast(context=context, caster=source, selection=selection)
    assert source.current_cast_skill_id is None and not context.events
    context.current_tick = 1
    start_skill_cast(context=context, caster=source, selection=selection)
    result = resolve_skill_commit(context=context, caster=source)
    assert result.succeeded
    payload = next(e.payload for e in context.events if e.event_type == E.HIT_REACTION)
    assert payload["impact_power"] == 20
    assert payload["impact_modifiers"]["skill_multiplier"] == 2


def test_knockback_invalidated_retreat_can_reengage_after_recovery():
    from tests.test_combat_v2_regression_scenarios import _scenarios, _replay_metrics
    scenario = next(s for s in _scenarios() if s.name == "one_v_one_tank_vs_low_hp")
    result = run_battle(scenario.initial_state, max_ticks=300)
    assert any(e.event_type == E.HIT_REACTION and e.payload["applied_knockback_cm"] > 0 for e in result.events)
    assert result.end_reason == "elimination"
    assert _replay_metrics(result)["max_move_without_positive_damage_run"]["ticks"] < 300


def test_perk_modifier_compilation_preserves_impact_keys():
    from types import SimpleNamespace
    from app.services.combat_v2.perk_modifiers import build_perk_modifier_totals
    perk = SimpleNamespace(id=1, modifiers={"impact_power_pct": 0.5, "impact_resistance": 5})
    totals = build_perk_modifier_totals([SimpleNamespace(id=1, perk_id=1, perk=perk, level=1)], hero_id=1)
    assert not totals.warnings
    assert totals.snapshot_bonus_map() == {"impact_power_pct": 0.5, "impact_resistance": 5}


def test_forced_move_is_the_only_position_authority_and_replay_is_deterministic():
    records = []
    for _ in range(2):
        context, source, target = impact_context(20)
        payload = apply_hit_reaction(context=context, source=source, target=target, attack_variant="counter_punch")
        move = next(e for e in context.events if e.event_type == E.MOVE)
        assert move.actor_combatant_id == target.snapshot.combatant_id
        assert move.payload["movement_reason"] == "forced_knockback"
        assert move.payload["movement_intent"] == "forced"
        assert move.payload["to"] == payload["to_position"] == {"x": target.position_x_cm, "z": target.position_z_cm}
        records.append([e.model_dump(mode="json") for e in context.events])
    assert records[0] == records[1]


def test_lethal_hit_does_not_change_death_semantics():
    context, source, target = impact_context(20)
    target.hp = 0
    assert apply_hit_reaction(context=context, source=source, target=target) is None
    assert not context.events and target.hit_stagger_until_tick == 0


def test_coincident_positions_use_facing_deterministically():
    context, source, target = impact_context(20)
    target.position_x_cm = source.position_x_cm
    source.facing_deg = 90
    payload = apply_hit_reaction(context=context, source=source, target=target, attack_variant="hook")
    assert target.position_x_cm == source.position_x_cm
    assert payload["to_position"]["z"] > payload["from_position"]["z"]


def test_diagonal_integer_rounding_respects_knockback_cap():
    context, source, target = impact_context(1000)
    context.arena_runtime = None
    target.position_x_cm = source.position_x_cm + 137
    target.position_z_cm = source.position_z_cm + 198
    payload = apply_hit_reaction(context=context, source=source, target=target, attack_variant="hook")
    assert payload["requested_knockback_cm"] == 240
    assert payload["applied_knockback_cm"] <= 240
    assert (target.position_x_cm - payload["from_position"]["x"]) ** 2 + (target.position_z_cm - payload["from_position"]["z"]) ** 2 <= 240 ** 2


def test_real_battle_reactions_repeat_and_end_by_elimination():
    from tests.test_combat_v2_low_hp_liveness import _low_hp_support_duel_state
    state = _low_hp_support_duel_state(battle_uuid="impact-real-duel")
    first, second = run_battle(state), run_battle(state)
    assert first.end_reason == "elimination"
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert any(e.event_type == E.HIT_REACTION for e in first.events)
