"""Arena V2 Phase 8 deterministic search, ambush, backpedal, and projectile legality tests."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.damage_resolution import emit_damage_resolution_event, resolve_direct_damage
from app.services.combat_v2.projectile_runtime import (
    build_projectile_profile,
    resolve_due_projectiles,
    spawn_projectile,
)
from app.services.combat_v2.runtime_models import CombatantSnapshot, CompiledEffect, CompiledSkill
from app.services.combat_v2.search_runtime import select_search_point
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.stat_formulas import BASIC_MELEE_ATTACK_RANGE_CM


def _effect(*, effect_type: str = "damage", magnitude: float = 20.0) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=1,
        effect_type=effect_type,
        effect_target="health",
        magnitude=magnitude,
        duration_ticks=0,
        tick_interval_ticks=None,
        stack_policy="refresh",
        payload={},
    )


def _skill(
    *,
    skill_instance_id: int = 101,
    skill_code: str = "phase8_firebolt",
    metadata: dict[str, Any] | None = None,
    target_type: str = "SINGLE",
    radius_cm: int = 0,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=skill_code,
        name=skill_code,
        family="combat",
        slot_index=0,
        source_type="phase8_test",
        target_type=target_type,
        target_team="ENEMY",
        cast_type="INSTANT",
        cast_time_ticks=0,
        cooldown_ticks=99,
        stamina_cost=1,
        range_cm=1200,
        radius_cm=radius_cm,
        requires_vision=True,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=20,
        effects=[_effect(magnitude=20.0)],
        metadata=dict(metadata or {}),
    )


def _projectile_skill(*, speed: int = 50, metadata: dict[str, Any] | None = None, target_type: str = "SINGLE", radius_cm: int = 0) -> CompiledSkill:
    merged = {
        "uses_projectile": True,
        "projectile_speed_cm_per_tick": int(speed),
        "projectile_spawn_offset_cm": 0,
    }
    merged.update(dict(metadata or {}))
    if target_type == "AOE":
        merged.setdefault("aoe_shape", "circle")
        merged.setdefault("aoe_radius_cm", int(radius_cm))
    return _skill(metadata=merged, target_type=target_type, radius_cm=radius_cm)


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    role: str = "STRIKER",
    spawn_x_cm: int,
    spawn_z_cm: int,
    max_hp: int = 200,
    starting_hp: int | None = None,
    attack_power: int = 20,
    defense_base: int = 0,
    accuracy: int = 150,
    evasion: int = 0,
    skills: list[CompiledSkill] | None = None,
    basic_attack_range_cm: int = BASIC_MELEE_ATTACK_RANGE_CM,
    preferred_range_cm: int | None = None,
    vision_base: int = 10,
    tag_codes: list[str] | None = None,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=0,
        display_name=combatant_id,
        primary_role=role,
        secondary_role=None,
        health_base=max_hp,
        stamina_base=120,
        defense_base=defense_base,
        vision_base=vision_base,
        speed_base=20,
        agility_base=20,
        luck_base=5,
        willpower_base=10,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        starting_hp=max_hp if starting_hp is None else starting_hp,
        starting_stamina=120,
        accuracy=accuracy,
        evasion=evasion,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=60,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=8,
        preferred_range_cm=preferred_range_cm if preferred_range_cm is not None else basic_attack_range_cm,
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
        tag_codes=list(tag_codes or []),
        passive_modifiers={},
        skills=list(skills or []),
    )


def _initial_state(*, battle_uuid: str, participants: list[CombatantSnapshot]) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_arena_v2_phase8",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=f"seed-{battle_uuid}",
        team_a_user_ids=[p.user_id for p in participants if p.team_id == "a"],
        team_b_user_ids=[p.user_id for p in participants if p.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _events_of_type(events: Iterable[BattleEvent], event_type: CombatV2EventType, *, actor_id: str | None = None) -> list[BattleEvent]:
    return [
        event
        for event in events
        if event.event_type == event_type and (actor_id is None or event.actor_combatant_id == actor_id)
    ]


def _hidden_context(seed: str = "ambush") -> tuple[SimulationContext, Any, Any]:
    state = _initial_state(
        battle_uuid=f"phase8-{seed}",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-300, spawn_z_cm=0, accuracy=200),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=300, spawn_z_cm=0, max_hp=500),
        ],
    )
    context = SimulationContext.from_initial_state(state)
    context.perception_runtime.update_all(context)
    return context, context.combatants_by_id["a0"], context.combatants_by_id["b0"]


def test_search_point_is_selected_passable_and_clear_of_blockers() -> None:
    context = SimulationContext.from_initial_state(
        _initial_state(
            battle_uuid="phase8-search-select",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-2100, spawn_z_cm=0, vision_base=1),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=2100, spawn_z_cm=0, vision_base=1),
            ],
        )
    )
    actor = context.combatants_by_id["a0"]
    selection = select_search_point(context=context, combatant=actor)

    assert context.arena_runtime is not None
    assert context.arena_runtime.is_passable(selection.point_cm).passable
    assert context.arena_runtime.distance_to_nearest_blocker(selection.point_cm) >= 120.0
    assert selection == select_search_point(context=context, combatant=actor)


def test_no_visible_target_emits_search_events_and_no_attack() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase8-search-no-attack",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-2100, spawn_z_cm=0, vision_base=1),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=2100, spawn_z_cm=0, vision_base=1),
            ],
        ),
        max_ticks=2,
    )

    assert _events_of_type(result.events, CombatV2EventType.SEARCH_POINT_SELECTED, actor_id="a0")
    assert not _events_of_type(result.events, CombatV2EventType.ATTACK, actor_id="a0")
    assert not _events_of_type(result.events, CombatV2EventType.DAMAGE, actor_id="a0")


def test_search_selects_next_point_after_current_point_is_reached() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase8-search-next",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-2100, spawn_z_cm=0, vision_base=1),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=2100, spawn_z_cm=0, vision_base=1),
            ],
        ),
        max_ticks=45,
    )
    selections = _events_of_type(result.events, CombatV2EventType.SEARCH_POINT_SELECTED, actor_id="a0")

    assert len(selections) >= 2
    assert selections[0].payload["search_point"] != selections[1].payload["search_point"]


def test_unseen_attacker_deals_ambush_damage_and_reveals_to_victim() -> None:
    for index in range(64):
        context, source, target = _hidden_context(f"ambush-{index}")
        resolution = resolve_direct_damage(
            context=context,
            source=source,
            target=target,
            raw_power=20,
            attack_type="basic",
        )
        if not resolution.hit:
            continue
        assert resolution.ambush is True
        assert resolution.ambush_multiplier == 5.0
        target.hp -= int(resolution.final_damage)
        emit_damage_resolution_event(
            context=context,
            source=source,
            target=target,
            resolution=resolution,
            attack_type="basic",
        )
        assert _events_of_type(context.events, CombatV2EventType.TARGET_REVEALED, actor_id="b0")
        second = resolve_direct_damage(
            context=context,
            source=source,
            target=target,
            raw_power=20,
            attack_type="basic",
            roll_namespace="second",
        )
        assert second.ambush is False
        return
    raise AssertionError("No deterministic ambush hit sample found.")


def test_backpedaling_applies_defense_and_evasion_flags() -> None:
    context, source, target = _hidden_context("backpedal-flags")
    target.is_backpedaling = True
    target.backpedal_bonus_active = True
    target.backpedal_blocked = False

    resolution = resolve_direct_damage(
        context=context,
        source=source,
        target=target,
        raw_power=20,
        attack_type="basic",
    )

    assert resolution.target_backpedaling is True
    assert resolution.backpedal_defense_bonus_applied is True
    assert resolution.backpedal_evasion_bonus_applied is True


def test_blocked_backpedal_cancels_bonus_flags() -> None:
    context, source, target = _hidden_context("backpedal-blocked")
    target.is_backpedaling = True
    target.backpedal_bonus_active = True
    target.backpedal_blocked = True

    resolution = resolve_direct_damage(
        context=context,
        source=source,
        target=target,
        raw_power=20,
        attack_type="basic",
    )

    assert resolution.target_backpedaling is True
    assert resolution.backpedal_defense_bonus_applied is False
    assert resolution.backpedal_evasion_bonus_applied is False


def test_melee_and_targeted_skill_do_not_apply_through_blocking_obstacle() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase8-blocked-melee-skill",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-300, spawn_z_cm=0, basic_attack_range_cm=700),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=300, spawn_z_cm=0, basic_attack_range_cm=700),
            ],
        ),
        max_ticks=1,
    )
    assert not _events_of_type(result.events, CombatV2EventType.ATTACK, actor_id="a0")
    assert not _events_of_type(result.events, CombatV2EventType.DAMAGE, actor_id="a0")

    skill_result = run_battle(
        _initial_state(
            battle_uuid="phase8-blocked-skill",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="CONTROLLER", spawn_x_cm=-300, spawn_z_cm=0, basic_attack_range_cm=0, skills=[_skill()]),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=300, spawn_z_cm=0, basic_attack_range_cm=0),
            ],
        ),
        max_ticks=1,
    )
    assert not _events_of_type(skill_result.events, CombatV2EventType.SKILL_CAST_COMMIT, actor_id="a0")
    assert not _events_of_type(skill_result.events, CombatV2EventType.DAMAGE, actor_id="a0")


def test_projectile_targets_captured_point_and_misses_moved_single_target() -> None:
    skill = _projectile_skill(speed=50, metadata={"projectile_hit_radius_cm": 60})
    context = SimulationContext.from_initial_state(
        _initial_state(
            battle_uuid="phase8-projectile-point-miss",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-300, spawn_z_cm=1200, skills=[skill], basic_attack_range_cm=0),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=300, spawn_z_cm=1200, basic_attack_range_cm=0),
            ],
        )
    )
    source = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    profile = build_projectile_profile(skill)
    assert profile is not None
    projectile = spawn_projectile(context=context, caster=source, primary_target=target, skill=skill, skill_kind="offensive_single_target", profile=profile)
    target.position_x_cm += 300
    context.current_tick = int(projectile.impact_tick)
    result = resolve_due_projectiles(context=context, projectiles=[projectile])[0]

    assert result.affected_target_ids == []
    assert _events_of_type(context.events, CombatV2EventType.PROJECTILE_IMPACT, actor_id="a0")
    assert not _events_of_type(context.events, CombatV2EventType.DAMAGE, actor_id="a0")


def test_projectile_blocked_by_projectile_obstacle_does_not_damage_target() -> None:
    skill = _projectile_skill(speed=500)
    context = SimulationContext.from_initial_state(
        _initial_state(
            battle_uuid="phase8-projectile-blocked",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-300, spawn_z_cm=0, skills=[skill], basic_attack_range_cm=0),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=300, spawn_z_cm=0, basic_attack_range_cm=0),
            ],
        )
    )
    source = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    profile = build_projectile_profile(skill)
    assert profile is not None
    projectile = spawn_projectile(context=context, caster=source, primary_target=target, skill=skill, skill_kind="offensive_single_target", profile=profile)
    context.current_tick = int(projectile.impact_tick)
    result = resolve_due_projectiles(context=context, projectiles=[projectile])[0]
    blocked_event = _events_of_type(context.events, CombatV2EventType.PROJECTILE_BLOCKED, actor_id="a0")[0]

    assert projectile.blocked_by_obstacle_id == "central_ruin_pillar"
    assert projectile.impact_x_cm < target.position_x_cm
    assert projectile.target_x_cm == target.position_x_cm
    assert projectile.target_z_cm == target.position_z_cm
    assert blocked_event.payload["target_point"] == {"x": target.position_x_cm, "z": target.position_z_cm}
    assert blocked_event.payload["impact_position"]["x"] < target.position_x_cm
    assert result.affected_target_ids == []
    assert not _events_of_type(context.events, CombatV2EventType.DAMAGE, actor_id="a0")


def test_phase8_event_stream_is_deterministic() -> None:
    state = _initial_state(
        battle_uuid="phase8-deterministic",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-2100, spawn_z_cm=0, vision_base=1),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=2100, spawn_z_cm=0, vision_base=1),
        ],
    )
    first = run_battle(state, max_ticks=20)
    second = run_battle(state, max_ticks=20)

    assert [(event.event_type, event.actor_combatant_id, event.payload) for event in first.events] == [
        (event.event_type, event.actor_combatant_id, event.payload) for event in second.events
    ]
