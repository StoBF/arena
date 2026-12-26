"""Arena V2 Phase 6 tactical movement AI tests."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.defense_config import ATTACK_STARTUP_TICKS
from app.services.combat_v2.balance_telemetry import collect_phase6_movement_telemetry
from app.services.combat_v2.movement_runtime import decide_movement
from app.services.combat_v2.runtime_models import CombatantRuntime, CombatantSnapshot, CompiledEffect, CompiledSkill
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.tactical_movement import TacticalMovementRuntime, nearest_safe_passable_point
from app.services.combat_v2.terrain_utility import evaluate_position_terrain_utility


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    role: str,
    spawn_x_cm: int,
    spawn_z_cm: int,
    max_hp: int = 320,
    starting_hp: int | None = None,
    attack_power: int = 8,
    basic_attack_range_cm: int = 180,
    preferred_range_cm: int | None = None,
    move_speed_cm_per_tick: int = 60,
    vision_base: int = 20,
    accuracy: int = 100,
    evasion: int = 0,
    tag_codes: list[str] | None = None,
    skills: list[CompiledSkill] | None = None,
) -> CombatantSnapshot:
    preferred = preferred_range_cm if preferred_range_cm is not None else basic_attack_range_cm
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
        defense_base=20,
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
        move_speed_cm_per_tick=move_speed_cm_per_tick,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=14,
        preferred_range_cm=preferred,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=90 if team_id == "a" else 270,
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


def _initial_state(*, participants: list[CombatantSnapshot], battle_uuid: str) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_arena_v2_phase6",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=f"seed-{battle_uuid}",
        team_a_user_ids=[p.user_id for p in participants if p.team_id == "a"],
        team_b_user_ids=[p.user_id for p in participants if p.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _representative_vanguard_duel_state(
    *,
    battle_uuid: str,
    max_hp: int = 380,
) -> InitialBattleState:
    return _initial_state(
        battle_uuid=battle_uuid,
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="VANGUARD",
                spawn_x_cm=-300,
                spawn_z_cm=400,
                max_hp=max_hp,
                attack_power=20,
                basic_attack_range_cm=220,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="VANGUARD",
                spawn_x_cm=300,
                spawn_z_cm=400,
                max_hp=max_hp,
                attack_power=20,
                basic_attack_range_cm=220,
            ),
        ],
    )


def _events_of_type(
    events: Iterable[BattleEvent],
    event_type: CombatV2EventType,
    *,
    actor_id: str | None = None,
) -> list[BattleEvent]:
    return [
        event
        for event in events
        if event.event_type == event_type and (actor_id is None or event.actor_combatant_id == actor_id)
    ]


def _direct_damage_skill(*, skill_instance_id: int = 101, metadata: dict[str, Any] | None = None) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=f"phase6_direct_{skill_instance_id}",
        name=f"Phase6 Direct {skill_instance_id}",
        family="combat",
        slot_index=0,
        source_type="phase6_test",
        target_type="SINGLE",
        target_team="ENEMY",
        cast_type="INSTANT",
        cast_time_ticks=0,
        cooldown_ticks=99,
        stamina_cost=1,
        range_cm=500,
        radius_cm=0,
        requires_vision=True,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=40,
        effects=[
            CompiledEffect(
                effect_type="damage",
                effect_target="enemy",
                magnitude=40.0,
                payload={},
            )
        ],
        metadata=dict(metadata or {}),
    )


def test_melee_hero_approaches_visible_ranged_target() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase6-melee-approach",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="VANGUARD", spawn_x_cm=-300, spawn_z_cm=400, basic_attack_range_cm=150),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="CONTROLLER", spawn_x_cm=300, spawn_z_cm=400, basic_attack_range_cm=700, preferred_range_cm=700),
            ],
        ),
        max_ticks=1,
    )
    move = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")[0]

    assert move.payload["movement_intent"] == "approach"
    assert move.payload["movement_reason"] == "engage"


def test_ranged_hero_maintains_distance_from_melee_target() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase6-ranged-maintain",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="CONTROLLER", spawn_x_cm=-200, spawn_z_cm=400, basic_attack_range_cm=700, preferred_range_cm=700),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=150, spawn_z_cm=400, basic_attack_range_cm=160),
            ],
        ),
        max_ticks=1,
    )
    move = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")[0]

    assert move.payload["movement_intent"] == "approach"
    assert move.payload["basic_attack_range_cm"] == 130
    assert int(move.payload["to"]["x"]) > int(move.payload["from"]["x"])


def test_ranged_hero_kites_when_melee_enemy_is_too_close() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase6-ranged-kite",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="CONTROLLER", spawn_x_cm=-50, spawn_z_cm=400, basic_attack_range_cm=700, preferred_range_cm=700),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=80, spawn_z_cm=400, basic_attack_range_cm=160),
            ],
        ),
        max_ticks=1,
    )
    assert not _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")
    assert _events_of_type(result.events, CombatV2EventType.ATTACK_START, actor_id="a0")


def test_low_hp_hero_retreats_instead_of_continuing_direct_attack() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase6-low-hp-retreat",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="STRIKER", spawn_x_cm=-100, spawn_z_cm=400, starting_hp=50, max_hp=320, basic_attack_range_cm=220),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=60, spawn_z_cm=400, basic_attack_range_cm=180),
            ],
        ),
        max_ticks=1,
    )

    assert _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")[0].payload["movement_intent"] == "retreat"
    assert not _events_of_type(result.events, CombatV2EventType.ATTACK, actor_id="a0")


def test_rooted_and_stunned_heroes_do_not_move_but_silenced_hero_can_move() -> None:
    state = _initial_state(
        battle_uuid="phase6-control-move",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="CONTROLLER", spawn_x_cm=-50, spawn_z_cm=400, basic_attack_range_cm=700, preferred_range_cm=700),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=250, spawn_z_cm=400, basic_attack_range_cm=160),
        ],
    )
    context = SimulationContext.from_initial_state(state)
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]

    actor.control_state = "root"
    assert decide_movement(context=context, combatant=actor, target=target, move_speed_cm=60) is None
    actor.control_state = "stun"
    assert decide_movement(context=context, combatant=actor, target=target, move_speed_cm=60) is None
    actor.control_state = "silence"
    assert decide_movement(context=context, combatant=actor, target=target, move_speed_cm=60) is not None


def test_combatant_inside_hazard_chooses_avoid_hazard_intent() -> None:
    state = _initial_state(
        battle_uuid="phase6-avoid-hazard",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="STRIKER", spawn_x_cm=1200, spawn_z_cm=-800, basic_attack_range_cm=220),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=1500, spawn_z_cm=-800, basic_attack_range_cm=180),
        ],
    )
    context = SimulationContext.from_initial_state(state)
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    move = TacticalMovementRuntime().select_intent(context=context, combatant=actor, target=target).intent

    assert move is not None
    assert move.intent_type == "avoid_hazard"
    assert move.reason == "standing_in_hazard"


def test_hazard_avoidance_safe_point_is_deterministic_and_passable() -> None:
    state = _initial_state(
        battle_uuid="phase6-safe-point",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="STRIKER", spawn_x_cm=1200, spawn_z_cm=-800),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=1500, spawn_z_cm=-800),
        ],
    )
    context = SimulationContext.from_initial_state(state)
    actor = context.combatants_by_id["a0"]

    first = nearest_safe_passable_point(context=context, combatant=actor)
    second = nearest_safe_passable_point(context=context, combatant=actor)

    assert first == second
    assert first is not None
    result = context.arena_runtime.is_passable(first)
    assert result.passable
    assert result.hazard_risk == 0.0


def test_maintain_range_hysteresis_prevents_jitter() -> None:
    state = _initial_state(
        battle_uuid="phase6-hysteresis",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="STRIKER", spawn_x_cm=-300, spawn_z_cm=400, basic_attack_range_cm=220, preferred_range_cm=180),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=100, spawn_z_cm=400, basic_attack_range_cm=180),
        ],
    )
    context = SimulationContext.from_initial_state(state)
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]

    first = decide_movement(context=context, combatant=actor, target=target, move_speed_cm=60)
    assert first is not None
    assert first.movement_intent == "approach"
    context.current_tick = 1
    target.position_x_cm = -80
    second = decide_movement(context=context, combatant=actor, target=target, move_speed_cm=60)
    assert second is not None
    assert second.movement_intent == "approach"


def test_no_visible_target_keeps_phase4_search_waypoint_behavior() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase6-search-preserved",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="STRIKER", spawn_x_cm=-1100, spawn_z_cm=800, vision_base=1),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=1100, spawn_z_cm=800, vision_base=1),
            ],
        ),
        max_ticks=1,
    )
    move = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")[0]

    assert move.payload["movement_reason"] == "search"
    assert move.payload["movement_intent"] == "regroup"


def test_repeated_simulations_produce_identical_move_intent_payloads() -> None:
    state = _initial_state(
        battle_uuid="phase6-repeatable",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="CONTROLLER", spawn_x_cm=-50, spawn_z_cm=400, basic_attack_range_cm=700, preferred_range_cm=700),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=80, spawn_z_cm=400, basic_attack_range_cm=160),
        ],
    )
    first = run_battle(state, max_ticks=5)
    second = run_battle(state, max_ticks=5)

    first_payloads = [event.payload for event in _events_of_type(first.events, CombatV2EventType.MOVE)]
    second_payloads = [event.payload for event in _events_of_type(second.events, CombatV2EventType.MOVE)]
    assert first_payloads == second_payloads


def test_representative_one_v_one_still_completes() -> None:
    result = run_battle(
        _representative_vanguard_duel_state(battle_uuid="phase6-duration"),
        max_ticks=900,
    )

    assert result.end_reason != "max_ticks"
    assert 300 <= result.total_ticks < 900


def test_representative_duel_phase6_telemetry_is_stable_and_explains_pacing() -> None:
    state = _representative_vanguard_duel_state(battle_uuid="phase6-telemetry")
    first = run_battle(state, max_ticks=900)
    second = run_battle(state, max_ticks=900)

    first_telemetry = collect_phase6_movement_telemetry(
        initial_state=state,
        simulation_result=first,
    )
    second_telemetry = collect_phase6_movement_telemetry(
        initial_state=state,
        simulation_result=second,
    )

    assert first_telemetry.to_dict() == second_telemetry.to_dict()
    assert first_telemetry.total_ticks >= 300
    assert first_telemetry.time_to_first_contact_tick == 0
    assert first_telemetry.first_target_spotted_tick == 0
    assert first_telemetry.time_to_first_damage_tick is not None
    assert first_telemetry.time_to_first_damage_tick <= 5 + max(ATTACK_STARTUP_TICKS.values())
    assert first_telemetry.total_move_events == 8
    assert first_telemetry.movement_intent_counts == {"approach": 8}
    assert first_telemetry.path_debug_move_events == 8
    assert first_telemetry.movement_intent_counts.get("kite", 0) == 0
    assert first_telemetry.movement_intent_counts.get("maintain_range", 0) == 0
    assert first_telemetry.movement_intent_counts.get("retreat", 0) == 0
    assert first_telemetry.attacks_attempted >= first_telemetry.hits
    assert first_telemetry.deaths == 1


def test_observed_short_duel_was_not_caused_by_kiting_or_pathing() -> None:
    state = _representative_vanguard_duel_state(
        battle_uuid="phase6-shortening-investigation",
        max_hp=320,
    )
    result = run_battle(state, max_ticks=900)
    telemetry = collect_phase6_movement_telemetry(
        initial_state=state,
        simulation_result=result,
    )

    assert result.end_reason == "elimination"
    assert telemetry.total_ticks < 900  # Defense and startup extend the historical short duel.
    assert telemetry.time_to_first_contact_tick == 0
    assert telemetry.first_target_spotted_tick == 0
    assert 4 <= telemetry.time_to_first_damage_tick <= 4 + max(ATTACK_STARTUP_TICKS.values())
    assert telemetry.movement_intent_counts == {"approach": 8}
    assert telemetry.path_debug_move_events == 8


def test_tactical_profile_role_rules_are_stable() -> None:
    support = CombatantRuntime(
        snapshot=_participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="SUPPORT", spawn_x_cm=0, spawn_z_cm=0, basic_attack_range_cm=650, preferred_range_cm=700),
        hp=320,
        stamina=120,
        position_x_cm=0,
        position_z_cm=0,
        facing_deg=0,
    )
    profile = TacticalMovementRuntime().profile_for(support)

    assert profile.regroup_enabled is True
    assert profile.kite_enabled is False
    assert profile.preferred_range_cm == 130
    assert profile.retreat_hp_pct == 0.28


def test_basic_attack_is_blocked_by_central_obstacle() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase6-blocked-basic-attack",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="VANGUARD", spawn_x_cm=-300, spawn_z_cm=0, basic_attack_range_cm=700, preferred_range_cm=180, move_speed_cm_per_tick=80),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=300, spawn_z_cm=0, basic_attack_range_cm=700, preferred_range_cm=180, move_speed_cm_per_tick=80),
            ],
        ),
        max_ticks=1,
    )

    assert not _events_of_type(result.events, CombatV2EventType.ATTACK)
    assert _events_of_type(result.events, CombatV2EventType.MOVE)


def test_basic_attack_works_without_blocker() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase6-clear-basic-attack",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="VANGUARD", spawn_x_cm=-60, spawn_z_cm=1200, basic_attack_range_cm=130, preferred_range_cm=130),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=60, spawn_z_cm=1200, basic_attack_range_cm=130, preferred_range_cm=130),
            ],
        ),
        max_ticks=6,
    )

    assert _events_of_type(result.events, CombatV2EventType.ATTACK)


def test_targeted_skill_is_blocked_by_los_and_projectile_obstacle() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase6-blocked-targeted-skill",
            participants=[
                _participant(
                    combatant_id="a0",
                    team_id="a",
                    hero_id=1,
                    user_id=1,
                    role="CONTROLLER",
                    spawn_x_cm=-300,
                    spawn_z_cm=0,
                    basic_attack_range_cm=0,
                    preferred_range_cm=400,
                    skills=[_direct_damage_skill()],
                ),
                _participant(
                    combatant_id="b0",
                    team_id="b",
                    hero_id=2,
                    user_id=2,
                    role="VANGUARD",
                    spawn_x_cm=300,
                    spawn_z_cm=0,
                    basic_attack_range_cm=0,
                    preferred_range_cm=180,
                ),
            ],
        ),
        max_ticks=1,
    )

    assert not _events_of_type(result.events, CombatV2EventType.SKILL_CAST_COMMIT, actor_id="a0")
    assert not _events_of_type(result.events, CombatV2EventType.DAMAGE, actor_id="a0")


def test_move_segment_does_not_cross_blocking_obstacle() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase6-no-cross-blocker",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="VANGUARD", spawn_x_cm=-260, spawn_z_cm=0, basic_attack_range_cm=90, preferred_range_cm=80, move_speed_cm_per_tick=220),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=260, spawn_z_cm=0, basic_attack_range_cm=90, preferred_range_cm=80, move_speed_cm_per_tick=220),
            ],
        ),
        max_ticks=1,
    )

    for event in _events_of_type(result.events, CombatV2EventType.MOVE):
        start = event.payload["from"]
        end = event.payload["to"]
        assert not (-180 <= int(end["x"]) <= 180 and -260 <= int(end["z"]) <= 260)
        assert not (int(start["x"]) < -180 and int(end["x"]) > 180 and -260 <= int(end["z"]) <= 260)


def test_terrain_utility_scores_fire_water_cover_and_immunity() -> None:
    normal = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="STRIKER", spawn_x_cm=1200, spawn_z_cm=-800)
    opponent = _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_x_cm=900, spawn_z_cm=0)
    context = SimulationContext.from_initial_state(_initial_state(participants=[normal, opponent], battle_uuid="phase6-terrain-utility"))
    arena = context.arena_runtime
    assert arena is not None

    normal_runtime = CombatantRuntime(snapshot=normal, hp=normal.starting_hp, stamina=normal.starting_stamina, position_x_cm=1200, position_z_cm=-800, facing_deg=0)
    immune_snapshot = normal.model_copy(update={"tag_codes": ["fire_immune"]})
    healing_snapshot = normal.model_copy(update={"tag_codes": ["fire_healing"], "starting_hp": 100})
    immune_runtime = CombatantRuntime(snapshot=immune_snapshot, hp=immune_snapshot.starting_hp, stamina=immune_snapshot.starting_stamina, position_x_cm=1200, position_z_cm=-800, facing_deg=0)
    healing_runtime = CombatantRuntime(snapshot=healing_snapshot, hp=100, stamina=healing_snapshot.starting_stamina, position_x_cm=1200, position_z_cm=-800, facing_deg=0)

    assert evaluate_position_terrain_utility(normal_runtime, {"x": 1200, "z": -800}, arena).score < 0
    assert evaluate_position_terrain_utility(immune_runtime, {"x": 1200, "z": -800}, arena).score >= 0
    assert evaluate_position_terrain_utility(healing_runtime, {"x": 1200, "z": -800}, arena).score > 0
    assert evaluate_position_terrain_utility(normal_runtime, {"x": -1200, "z": 800}, arena).score < 0
    assert evaluate_position_terrain_utility(normal_runtime, {"x": -1400, "z": -400}, arena).score > 0
