"""Baseline Combat V2 stat-coupling behavior (Phase A/B)."""

from __future__ import annotations

import math
from typing import Any

from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.decision_runtime import classify_skill
from app.services.combat_v2.interrupt_runtime import interrupt_reason_for_cast
from app.services.combat_v2.runtime_models import CombatantRuntime, CombatantSnapshot, CompiledSkill
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.skill_runtime import SkillActionSelection, can_cast_skill, start_skill_cast
from app.services.combat_v2.stat_coupling import (
    compute_attack_power,
    compute_basic_attack_interval_ticks,
    compute_move_speed_cm_per_tick,
    effective_cast_time_ticks,
    effective_projectile_speed_cm_per_tick,
    mitigate_periodic_damage,
    periodic_true_damage_from_payload,
)
from app.services.combat_v2.simulation_kernel import run_battle


def _effect(
    *,
    effect_type: str = "damage",
    magnitude: float = 10.0,
    effect_target: str = "health",
    duration_ticks: int = 0,
    tick_interval_ticks: int | None = None,
    payload: dict[str, Any] | None = None,
) -> Any:
    from app.services.combat_v2.runtime_models import CompiledEffect

    return CompiledEffect(
        effect_row_id=1,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=magnitude,
        duration_ticks=duration_ticks,
        tick_interval_ticks=tick_interval_ticks,
        stack_policy="refresh",
        payload=dict(payload or {}),
    )


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    base_power: int,
    cast_time_ticks: int = 10,
    requires_vision: bool = True,
    range_cm: int = 9000,
    metadata: dict[str, Any] | None = None,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=skill_code,
        name=skill_code.title(),
        family="combat",
        slot_index=0,
        source_type="stat_coupling_test",
        target_type="SINGLE",
        target_team="ENEMY",
        cast_type="CAST",
        cast_time_ticks=cast_time_ticks,
        cooldown_ticks=99,
        stamina_cost=1,
        range_cm=range_cm,
        radius_cm=0,
        requires_vision=requires_vision,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=base_power,
        effects=[_effect(magnitude=float(base_power))],
        metadata=dict(metadata or {}),
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    initiative: int = 0,
    speed_base: int = 10,
    agility_base: int = 10,
    willpower_base: int = 5,
    vision_base: int = 10,
    vision_range_cm: int = 0,
    spawn_x_cm: int = 0,
    spawn_z_cm: int = 0,
    basic_attack_interval_ticks: int = 8,
    skills: list[CompiledSkill] | None = None,
    armor_efficiency: float = 0.2,
    defense_base: int = 30,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=0,
        display_name=combatant_id,
        primary_role="STRIKER",
        secondary_role=None,
        health_base=100,
        stamina_base=100,
        defense_base=defense_base,
        vision_base=vision_base,
        speed_base=speed_base,
        agility_base=agility_base,
        luck_base=5,
        willpower_base=willpower_base,
        equipment_bonus={},
        perk_bonus={},
        max_hp=200,
        starting_hp=200,
        starting_stamina=100,
        accuracy=50,
        evasion=10,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=armor_efficiency,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        initiative=initiative,
        vision_range_cm=vision_range_cm,
        attack_power=20,
        move_speed_cm_per_tick=100,
        basic_attack_range_cm=9000,
        basic_attack_interval_ticks=basic_attack_interval_ticks,
        preferred_range_cm=9000,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=0 if team_id == "a" else 180,
        order_stance="attack",
        order_primary_action="basic_attack",
        order_primary_target=None,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive={},
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=list(skills or []),
    )


def _initial_state(
    *,
    participants: list[CombatantSnapshot],
    emit_effective_combat_stats: bool = False,
    battle_uuid: str = "stat-coupling-test",
) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_stat_coupling",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint="seedfingerprint01",
        team_a_user_ids=[p.user_id for p in participants if p.team_id == "a"],
        team_b_user_ids=[p.user_id for p in participants if p.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
        emit_effective_combat_stats=emit_effective_combat_stats,
    )


def test_basic_attack_interval_faster_with_higher_speed_agility() -> None:
    low = compute_basic_attack_interval_ticks(primary_role="STRIKER", speed_total=10, agility_total=10)
    high = compute_basic_attack_interval_ticks(primary_role="STRIKER", speed_total=40, agility_total=40)
    assert high < low


def test_basic_attack_interval_respects_min_max_caps() -> None:
    very_fast = compute_basic_attack_interval_ticks(primary_role="STRIKER", speed_total=500, agility_total=500)
    assert very_fast >= 6
    very_slow = compute_basic_attack_interval_ticks(primary_role="STRIKER", speed_total=0, agility_total=0)
    assert very_slow <= 22
    assert very_slow == 16


def test_basic_attack_interval_role_still_matters() -> None:
    same_stats = dict(speed_total=20, agility_total=20)
    striker = compute_basic_attack_interval_ticks(primary_role="STRIKER", **same_stats)
    support = compute_basic_attack_interval_ticks(primary_role="SUPPORT", **same_stats)
    assert striker != support


def test_move_speed_scales_with_speed_and_agility() -> None:
    slow = compute_move_speed_cm_per_tick(speed_total=10, agility_total=10)
    fast = compute_move_speed_cm_per_tick(speed_total=40, agility_total=40)
    assert fast > slow


def test_faster_combatant_moves_farther_in_same_tick_window() -> None:
    slow = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=11,
        user_id=11,
        spawn_z_cm=-1000,
    ).model_copy(update={"move_speed_cm_per_tick": 24, "basic_attack_range_cm": 100, "preferred_range_cm": 100})
    fast = slow.model_copy(update={"move_speed_cm_per_tick": 52})
    target = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=12,
        user_id=12,
        spawn_z_cm=1000,
        skills=[],
    ).model_copy(update={"move_speed_cm_per_tick": 0, "basic_attack_range_cm": 100, "preferred_range_cm": 100})

    slow_result = run_battle(_initial_state(participants=[slow, target], battle_uuid="move-slow"), max_ticks=1)
    fast_result = run_battle(_initial_state(participants=[fast, target], battle_uuid="move-fast"), max_ticks=1)
    slow_move = [event for event in slow_result.events if event.event_type == CombatV2EventType.MOVE and event.actor_combatant_id == "a0"][0]
    fast_move = [event for event in fast_result.events if event.event_type == CombatV2EventType.MOVE and event.actor_combatant_id == "a0"][0]

    slow_distance = abs(int(slow_move.payload["to"]["z"]) - int(slow_move.payload["from"]["z"]))
    fast_distance = abs(int(fast_move.payload["to"]["z"]) - int(fast_move.payload["from"]["z"]))
    assert fast_distance > slow_distance


def test_faster_basic_attack_interval_yields_more_attacks_in_same_window() -> None:
    fast = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=21,
        user_id=21,
        basic_attack_interval_ticks=8,
        spawn_z_cm=-50,
    ).model_copy(update={"primary_role": "VANGUARD", "preferred_range_cm": 180, "basic_attack_range_cm": 220})
    slow = fast.model_copy(update={"basic_attack_interval_ticks": 18})
    target = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=22,
        user_id=22,
        spawn_z_cm=50,
        basic_attack_interval_ticks=99,
        skills=[],
    )

    fast_result = run_battle(_initial_state(participants=[fast, target], battle_uuid="attack-fast"), max_ticks=40)
    slow_result = run_battle(_initial_state(participants=[slow, target], battle_uuid="attack-slow"), max_ticks=40)
    fast_attempts = len([event for event in fast_result.events if event.event_type == CombatV2EventType.ATTACK_START and event.actor_combatant_id == "a0"])
    slow_attempts = len([event for event in slow_result.events if event.event_type == CombatV2EventType.ATTACK_START and event.actor_combatant_id == "a0"])
    assert fast_attempts > slow_attempts


def test_attack_power_from_stamina_is_compressed_but_monotonic() -> None:
    low = compute_attack_power(stamina_total=40)
    average = compute_attack_power(stamina_total=100)
    high = compute_attack_power(stamina_total=180)
    assert low < average < high
    assert average < 20


def test_periodic_mitigation_default_and_true_damage() -> None:
    snap = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        armor_efficiency=0.5,
        defense_base=30,
    )
    raw = 20
    mit = mitigate_periodic_damage(raw, target=snap, true_damage=False)
    assert mit < raw
    assert mit >= 1
    true_raw = mitigate_periodic_damage(raw, target=snap, true_damage=True)
    assert true_raw == raw


def test_periodic_true_damage_payload_flags() -> None:
    assert periodic_true_damage_from_payload({"true_damage": True}) is True
    assert periodic_true_damage_from_payload({"mitigation": "none"}) is True
    assert periodic_true_damage_from_payload({}) is False


def test_effective_cast_time_reduced_by_willpower_agility() -> None:
    low_stats = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        agility_base=5,
        willpower_base=5,
    )
    high_stats = low_stats.model_copy(update={"agility_base": 40, "willpower_base": 40})
    base_ticks = 12
    assert effective_cast_time_ticks(baseline_ticks=base_ticks, snapshot=high_stats) < effective_cast_time_ticks(
        baseline_ticks=base_ticks,
        snapshot=low_stats,
    )


def test_effective_cast_time_can_use_speed_agility_metadata() -> None:
    slow = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, speed_base=5, agility_base=5, willpower_base=80)
    fast = slow.model_copy(update={"speed_base": 40, "agility_base": 40, "willpower_base": 5})
    baseline = 12
    assert effective_cast_time_ticks(
        baseline_ticks=baseline,
        snapshot=fast,
        metadata={"cast_speed_stat": "speed_agility"},
    ) < effective_cast_time_ticks(
        baseline_ticks=baseline,
        snapshot=slow,
        metadata={"cast_speed_stat": "speed_agility"},
    )


def test_effective_cast_time_never_below_absolute_min_when_positive_baseline() -> None:
    snap = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, agility_base=99, willpower_base=99)
    assert effective_cast_time_ticks(baseline_ticks=3, snapshot=snap) >= 1


def test_projectile_speed_bonus_scales_with_stats() -> None:
    snap_low = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, agility_base=5, willpower_base=5)
    snap_high = snap_low.model_copy(update={"agility_base": 80, "willpower_base": 80})
    base = 40
    assert effective_projectile_speed_cm_per_tick(baseline_speed=base, snapshot=snap_high) > effective_projectile_speed_cm_per_tick(
        baseline_speed=base,
        snapshot=snap_low,
    )


def test_projectile_speed_can_use_willpower_only_metadata() -> None:
    low = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, agility_base=80, willpower_base=5)
    high = low.model_copy(update={"agility_base": 5, "willpower_base": 80})
    assert effective_projectile_speed_cm_per_tick(
        baseline_speed=40,
        snapshot=high,
        metadata={"projectile_speed_stat": "willpower"},
    ) > effective_projectile_speed_cm_per_tick(
        baseline_speed=40,
        snapshot=low,
        metadata={"projectile_speed_stat": "willpower"},
    )


def test_requires_vision_blocks_cast_when_out_of_range() -> None:
    sk = _skill(skill_instance_id=1, skill_code="snipe", base_power=10, requires_vision=True, range_cm=9000)
    caster_snap = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        spawn_z_cm=-1800,
        vision_range_cm=400,
        skills=[sk],
    )
    target_snap = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        spawn_z_cm=1800,
        skills=[],
    )
    caster = CombatantRuntime(snapshot=caster_snap, hp=200, stamina=100, position_x_cm=0, position_z_cm=-1800, facing_deg=0)
    target = CombatantRuntime(snapshot=target_snap, hp=200, stamina=100, position_x_cm=0, position_z_cm=1800, facing_deg=180)
    ctx = SimulationContext.from_initial_state(
        _initial_state(participants=[caster_snap, target_snap], battle_uuid="vision-block")
    )
    classification = classify_skill(sk)
    assert classification is not None
    assert (
        can_cast_skill(
            context=ctx,
            caster=caster,
            skill=sk,
            classification=classification,
            target=target,
        )
        is False
    )


def test_requires_vision_allows_cast_when_in_range() -> None:
    sk = _skill(skill_instance_id=2, skill_code="poke", base_power=10, requires_vision=True, range_cm=9000)
    caster_snap = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        spawn_z_cm=-100,
        vision_range_cm=9000,
        skills=[sk],
    )
    target_snap = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        spawn_z_cm=100,
        skills=[],
    )
    caster = CombatantRuntime(snapshot=caster_snap, hp=200, stamina=100, position_x_cm=0, position_z_cm=-100, facing_deg=0)
    target = CombatantRuntime(snapshot=target_snap, hp=200, stamina=100, position_x_cm=0, position_z_cm=100, facing_deg=180)
    ctx = SimulationContext.from_initial_state(
        _initial_state(participants=[caster_snap, target_snap], battle_uuid="vision-ok")
    )
    classification = classify_skill(sk)
    assert classification is not None
    assert can_cast_skill(
        context=ctx,
        caster=caster,
        skill=sk,
        classification=classification,
        target=target,
    )


def test_requires_vision_false_ignores_distance() -> None:
    sk = _skill(skill_instance_id=3, skill_code="blind", base_power=10, requires_vision=False, range_cm=9000)
    caster_snap = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        spawn_x_cm=1200,
        spawn_z_cm=-1800,
        vision_range_cm=50,
        skills=[sk],
    )
    target_snap = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        spawn_x_cm=1200,
        spawn_z_cm=1800,
        skills=[],
    )
    caster = CombatantRuntime(snapshot=caster_snap, hp=200, stamina=100, position_x_cm=1200, position_z_cm=-1800, facing_deg=0)
    target = CombatantRuntime(snapshot=target_snap, hp=200, stamina=100, position_x_cm=1200, position_z_cm=1800, facing_deg=180)
    ctx = SimulationContext.from_initial_state(
        _initial_state(participants=[caster_snap, target_snap], battle_uuid="vision-off")
    )
    classification = classify_skill(sk)
    assert classification is not None
    assert can_cast_skill(
        context=ctx,
        caster=caster,
        skill=sk,
        classification=classification,
        target=target,
    )


def test_initiative_orders_processing_ids() -> None:
    low = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, initiative=5)
    high = _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, initiative=50)
    ctx = SimulationContext.from_initial_state(_initial_state(participants=[low, high], battle_uuid="ini-order"))
    assert ctx.ordered_combatant_ids[0] == "b0"
    assert ctx.ordered_combatant_ids[1] == "a0"


def test_initiative_tiebreak_stable() -> None:
    a = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, initiative=10)
    b = _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, initiative=10)
    ctx = SimulationContext.from_initial_state(_initial_state(participants=[b, a], battle_uuid="ini-tie"))
    # Same initiative: team "a" before "b", then combatant_id.
    assert ctx.ordered_combatant_ids[0] == "a0"
    assert ctx.ordered_combatant_ids[1] == "b0"


def test_silence_does_not_interrupt_active_cast() -> None:
    snap = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, skills=[])
    c = CombatantRuntime(snapshot=snap, hp=200, stamina=100, position_x_cm=0, position_z_cm=0, facing_deg=0)
    c.state = "casting"
    c.current_cast_skill_id = 1
    c.control_state = "silence"
    assert interrupt_reason_for_cast(c) is None


def test_stun_interrupts_active_cast() -> None:
    snap = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, skills=[])
    c = CombatantRuntime(snapshot=snap, hp=200, stamina=100, position_x_cm=0, position_z_cm=0, facing_deg=0)
    c.state = "casting"
    c.current_cast_skill_id = 1
    c.control_state = "stun"
    assert interrupt_reason_for_cast(c) == "stun"


def test_effective_combat_stats_event_emitted_when_flagged() -> None:
    p = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1)
    q = _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2)
    initial = _initial_state(
        participants=[p, q],
        emit_effective_combat_stats=True,
        battle_uuid="telemetry-1",
    )
    result = run_battle(initial, max_ticks=1)
    types = [e.event_type for e in result.events]
    assert CombatV2EventType.EFFECTIVE_COMBAT_STATS in types
    stats_events = [e for e in result.events if e.event_type == CombatV2EventType.EFFECTIVE_COMBAT_STATS]
    assert len(stats_events) == 2
    assert all(e.payload.get("optional_telemetry") is True for e in stats_events)


def test_godot_facing_mapping_contract_server_degrees_to_yaw() -> None:
    """Mirror ReplayCombatant3D._apply_facing (Godot) vs simulation_kernel._update_facing_toward (Python)."""

    def server_facing_toward_target(*, sx: int, sz: int, tx: int, tz: int) -> int:
        dx = int(tx) - int(sx)
        dz = int(tz) - int(sz)
        if dx == 0 and dz == 0:
            return 0
        return int(round((math.degrees(math.atan2(dz, dx)) + 360.0) % 360.0))

    def godot_rotation_y_from_server_facing_deg(facing_deg: int) -> float:
        radians = math.radians(float(facing_deg))
        direction_x = math.cos(radians)
        direction_y = math.sin(radians)
        return math.atan2(-direction_x, -direction_y)

    deg = server_facing_toward_target(sx=0, sz=0, tx=100, tz=0)
    assert deg == 0
    yaw = godot_rotation_y_from_server_facing_deg(deg)
    assert math.isclose(yaw, math.atan2(-1.0, -0.0), rel_tol=0.0, abs_tol=1e-9)

    deg_n = server_facing_toward_target(sx=0, sz=0, tx=0, tz=100)
    assert deg_n == 90
    yaw_n = godot_rotation_y_from_server_facing_deg(deg_n)
    # Float noise on cos(pi/2) can flip atan2 branch between pi and -pi; both match Godot's yaw line.
    assert math.isclose(abs(yaw_n), math.pi, abs_tol=1e-6)


def test_cast_time_payload_uses_effective_ticks() -> None:
    sk = _skill(skill_instance_id=9, skill_code="slowcast", base_power=5, cast_time_ticks=20, requires_vision=False)
    a_snap = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        agility_base=40,
        willpower_base=40,
        skills=[sk],
    )
    b_snap = _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, skills=[])
    caster = CombatantRuntime(snapshot=a_snap, hp=200, stamina=100, position_x_cm=0, position_z_cm=0, facing_deg=0)
    ctx = SimulationContext.from_initial_state(_initial_state(participants=[a_snap, b_snap], battle_uuid="cast-payload"))
    classification = classify_skill(sk)
    assert classification is not None
    start_skill_cast(
        context=ctx,
        caster=caster,
        selection=SkillActionSelection(skill=sk, classification=classification, target_id="b0"),
    )
    start_ev = [e for e in ctx.events if e.event_type == CombatV2EventType.SKILL_CAST_START][0]
    eff = int(start_ev.payload["cast_time_ticks"])
    cat = int(start_ev.payload["catalog_cast_time_ticks"])
    assert eff <= cat
    assert eff == int(caster.cast_commit_tick or 0) - int(caster.cast_started_tick or 0)
