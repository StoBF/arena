"""Arena V2 Phase 4 perception and pre-contact search tests."""

from __future__ import annotations

from collections.abc import Iterable

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.arena.arena_loader import load_default_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.perception_runtime import PerceptionRuntime, build_perception_profile
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    spawn_x_cm: int,
    spawn_z_cm: int,
    vision_base: int = 10,
    agility_base: int = 10,
    attack_power: int = 1,
    basic_attack_range_cm: int = 700,
    max_hp: int = 500,
    role: str = "STRIKER",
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
        stamina_base=100,
        defense_base=0,
        vision_base=vision_base,
        speed_base=10,
        agility_base=agility_base,
        luck_base=5,
        willpower_base=5,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        starting_hp=max_hp,
        starting_stamina=100,
        accuracy=100,
        evasion=0,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=100,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=10,
        preferred_range_cm=basic_attack_range_cm,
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
        tag_codes=[],
        passive_modifiers={},
        skills=[],
    )


def _initial_state(
    *,
    battle_uuid: str,
    a_pos: tuple[int, int],
    b_pos: tuple[int, int],
    a_range: int = 700,
) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_arena_v2_phase4",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=f"seed-{battle_uuid}",
        team_a_user_ids=[201],
        team_b_user_ids=[202],
        team_directives={"a": {}, "b": {}},
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=101,
                user_id=201,
                spawn_x_cm=a_pos[0],
                spawn_z_cm=a_pos[1],
                basic_attack_range_cm=a_range,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=102,
                user_id=202,
                spawn_x_cm=b_pos[0],
                spawn_z_cm=b_pos[1],
                basic_attack_range_cm=700,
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


def test_vision_radius_formula_is_deterministic() -> None:
    snapshot = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        spawn_x_cm=-500,
        spawn_z_cm=400,
        vision_base=10,
        agility_base=10,
    )

    first = build_perception_profile(snapshot)
    second = build_perception_profile(snapshot)

    assert first.vision_radius_cm == second.vision_radius_cm == 1000
    assert first.fov_deg == 360
    assert first.close_awareness_radius_cm == 180


def test_enemy_outside_vision_radius_is_not_visible() -> None:
    context = SimulationContext.from_initial_state(
        _initial_state(battle_uuid="phase4-outside-vision", a_pos=(-1100, 800), b_pos=(1100, 800))
    )
    context.perception_runtime.update_all(context)

    assert "b0" not in context.perception_runtime.visible_enemy_ids_for(context.combatants_by_id["a0"])


def test_enemy_inside_radius_with_clear_los_becomes_visible() -> None:
    context = SimulationContext.from_initial_state(
        _initial_state(battle_uuid="phase4-clear-los", a_pos=(-300, 400), b_pos=(300, 400))
    )
    context.perception_runtime.update_all(context)

    assert "b0" in context.perception_runtime.visible_enemy_ids_for(context.combatants_by_id["a0"])


def test_vision_blocking_obstacle_prevents_visibility() -> None:
    context = SimulationContext.from_initial_state(
        _initial_state(battle_uuid="phase4-blocked-los", a_pos=(-500, 0), b_pos=(500, 0))
    )
    context.perception_runtime.update_all(context)

    assert "b0" not in context.perception_runtime.visible_enemy_ids_for(context.combatants_by_id["a0"])
    assert not ArenaRuntime(load_default_arena_definition()).has_line_of_sight({"x": -500, "z": 0}, {"x": 500, "z": 0})


def test_target_spotted_emitted_once_when_visibility_becomes_true() -> None:
    result = run_battle(
        _initial_state(battle_uuid="phase4-spotted-once", a_pos=(-300, 400), b_pos=(300, 400)),
        max_ticks=2,
    )
    spotted = _events_of_type(result.events, CombatV2EventType.TARGET_SPOTTED, actor_id="a0")

    assert len(spotted) == 1
    assert spotted[0].payload["target_id"] == "b0"
    assert spotted[0].payload["spotted_by"] == ["a0"]


def test_target_lost_emitted_after_grace_ticks() -> None:
    context = SimulationContext.from_initial_state(
        _initial_state(battle_uuid="phase4-target-lost", a_pos=(-300, 400), b_pos=(300, 400))
    )
    context.perception_runtime.update_all(context)
    context.combatants_by_id["b0"].position_x_cm = 1100
    context.combatants_by_id["b0"].position_z_cm = 800

    for tick in range(1, 11):
        context.current_tick = tick
        context.perception_runtime.update_all(context)

    lost = [
        event
        for event in _events_of_type(context.events, CombatV2EventType.TARGET_LOST)
        if event.payload["target_id"] == "b0"
    ]
    assert len(lost) == 1
    assert lost[0].payload["target_id"] == "b0"
    assert lost[0].payload["last_seen_position"] == {"x": 300, "z": 400}


def test_repeated_runs_produce_identical_perception_events() -> None:
    initial = _initial_state(battle_uuid="phase4-deterministic-events", a_pos=(-300, 400), b_pos=(300, 400))

    first = run_battle(initial, max_ticks=2)
    second = run_battle(initial, max_ticks=2)

    first_perception = [
        event.model_dump(mode="json")
        for event in first.events
        if event.event_type in {CombatV2EventType.TARGET_SPOTTED, CombatV2EventType.TARGET_LOST}
    ]
    second_perception = [
        event.model_dump(mode="json")
        for event in second.events
        if event.event_type in {CombatV2EventType.TARGET_SPOTTED, CombatV2EventType.TARGET_LOST}
    ]
    assert first_perception == second_perception


def test_combatant_with_no_visible_target_moves_to_search_waypoint() -> None:
    result = run_battle(
        _initial_state(battle_uuid="phase4-search-hidden", a_pos=(-500, 0), b_pos=(500, 0)),
        max_ticks=1,
    )
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")

    assert moves
    assert moves[0].payload["movement_reason"] == "search"
    assert moves[0].payload["desired_position"] == moves[0].payload["search_point"]
    assert ":" in str(moves[0].payload["search_point_id"])


def test_combatant_does_not_attack_hidden_target_before_spotted() -> None:
    result = run_battle(
        _initial_state(battle_uuid="phase4-no-hidden-attack", a_pos=(-500, 0), b_pos=(500, 0), a_range=1400),
        max_ticks=1,
    )

    assert _events_of_type(result.events, CombatV2EventType.ATTACK, actor_id="a0") == []
    assert _events_of_type(result.events, CombatV2EventType.TARGET_LOCKED, actor_id="a0") == []


def test_after_target_spotted_combatant_can_attack_normally() -> None:
    result = run_battle(
        _initial_state(battle_uuid="phase4-visible-attack", a_pos=(-60, 400), b_pos=(60, 400), a_range=130),
        max_ticks=6,  # Include the longest basic startup and its active tick.
    )

    assert _events_of_type(result.events, CombatV2EventType.TARGET_SPOTTED, actor_id="a0")
    assert _events_of_type(result.events, CombatV2EventType.ATTACK, actor_id="a0")


def test_after_target_lost_search_uses_last_known_position() -> None:
    context = SimulationContext.from_initial_state(
        _initial_state(battle_uuid="phase4-last-known", a_pos=(-300, 400), b_pos=(300, 400))
    )
    actor = context.combatants_by_id["a0"]
    context.perception_runtime.update_all(context)
    context.combatants_by_id["b0"].position_x_cm = 1100
    context.combatants_by_id["b0"].position_z_cm = 800
    context.current_tick = 10
    context.perception_runtime.update_all(context)

    assert context.perception_runtime.search_waypoint_for(context, actor) == {"x": 300, "z": 400}


def test_team_search_waypoint_assignment_is_deterministic() -> None:
    context = SimulationContext.from_initial_state(
        _initial_state(battle_uuid="phase4-search-waypoints", a_pos=(-500, 0), b_pos=(500, 0))
    )
    runtime = PerceptionRuntime()
    a0 = context.combatants_by_id["a0"]
    b0 = context.combatants_by_id["b0"]

    assert runtime.search_waypoint_for(context, a0) == runtime.search_waypoint_for(context, a0)
    assert runtime.search_waypoint_for(context, b0) == runtime.search_waypoint_for(context, b0)
