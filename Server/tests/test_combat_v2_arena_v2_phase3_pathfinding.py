"""Arena V2 Phase 3 deterministic pathfinding tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.arena.arena_loader import load_default_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.arena.arena_schema import ArenaDefinition
from app.services.combat_v2.arena.pathfinding_runtime import ArenaPathfinder, GridCoord, PathfindingOptions
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_kernel import run_battle


_ARENA_PATH = Path(__file__).resolve().parents[1] / "data" / "combat_v2" / "arenas" / "arena_skirmish_v2.json"


def _runtime(arena: ArenaDefinition | None = None) -> ArenaRuntime:
    return ArenaRuntime(arena or load_default_arena_definition())


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    spawn_x_cm: int,
    spawn_z_cm: int,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=0,
        display_name=combatant_id,
        primary_role="VANGUARD",
        secondary_role=None,
        health_base=200,
        stamina_base=100,
        defense_base=0,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=5,
        willpower_base=5,
        equipment_bonus={},
        perk_bonus={},
        max_hp=200,
        starting_hp=200,
        starting_stamina=100,
        accuracy=100,
        evasion=0,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=1,
        move_speed_cm_per_tick=100,
        basic_attack_range_cm=80,
        basic_attack_interval_ticks=10,
        preferred_range_cm=80,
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


def _initial_state(*, battle_uuid: str) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_arena_v2_phase3",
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
                spawn_x_cm=-500,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=102,
                user_id=202,
                spawn_x_cm=500,
                spawn_z_cm=0,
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


def test_grid_builds_deterministically() -> None:
    first = ArenaPathfinder(_runtime())
    second = ArenaPathfinder(_runtime())

    assert first.cell_size_cm == second.cell_size_cm == 100
    assert first.width_cells == second.width_cells
    assert first.depth_cells == second.depth_cells


def test_world_to_cell_and_cell_to_world_are_stable() -> None:
    pathfinder = ArenaPathfinder(_runtime())

    cell = pathfinder.world_to_cell({"x": -500, "z": 0})

    assert cell == GridCoord(x=19, z=18)
    assert pathfinder.cell_to_world(cell) == {"x": -500, "z": 0}


def test_path_around_central_blocking_obstacle_is_found() -> None:
    result = _runtime().find_path({"x": -500, "z": 0}, {"x": 500, "z": 0})

    assert result.found
    assert result.waypoints
    assert result.total_cost > 0
    assert result.start_cell == GridCoord(19, 18)
    assert result.goal_cell == GridCoord(29, 18)


def test_returned_path_does_not_include_blocked_cells() -> None:
    runtime = _runtime()
    result = runtime.find_path({"x": -500, "z": 0}, {"x": 500, "z": 0})

    assert result.found
    assert all(runtime.is_passable(waypoint.position_cm).passable for waypoint in result.waypoints)


def test_same_start_goal_produces_identical_waypoints() -> None:
    runtime = _runtime()

    first = runtime.find_path({"x": -500, "z": 0}, {"x": 500, "z": 0})
    second = runtime.find_path({"x": -500, "z": 0}, {"x": 500, "z": 0})

    assert [waypoint.position_cm for waypoint in first.waypoints] == [
        waypoint.position_cm for waypoint in second.waypoints
    ]
    assert first.total_cost == second.total_cost


def test_blocked_goal_snaps_to_nearest_passable_cell() -> None:
    result = _runtime().find_path({"x": -500, "z": 0}, {"x": 0, "z": 0})

    assert result.found
    assert result.fallback_used
    assert result.goal_cell != GridCoord(24, 18)


def test_blocked_start_snaps_to_nearest_passable_cell() -> None:
    result = _runtime().find_path({"x": 0, "z": 0}, {"x": 500, "z": 0})

    assert result.found
    assert result.fallback_used
    assert result.start_cell != GridCoord(24, 18)


def test_hazard_cost_changes_route_preference_if_safe_route_exists() -> None:
    runtime = _runtime()
    start = {"x": 900, "z": -1200}
    goal = {"x": 1500, "z": -400}

    avoid = runtime.find_path(
        start,
        goal,
        path_options=PathfindingOptions(avoid_hazards=True, hazard_cost_weight=1000),
    )
    ignore = runtime.find_path(
        start,
        goal,
        path_options=PathfindingOptions(avoid_hazards=False),
    )

    assert avoid.found and ignore.found
    assert [waypoint.position_cm for waypoint in avoid.waypoints] != [
        waypoint.position_cm for waypoint in ignore.waypoints
    ]


def test_no_path_returns_found_false_with_clear_reason() -> None:
    raw = json.loads(_ARENA_PATH.read_text(encoding="utf-8"))
    raw["obstacles"] = [
        {
            "id": "whole_arena_blocker",
            "shape": "rect",
            "tags": ["blocking"],
            "metadata": {},
            "min_x": -1200,
            "max_x": 1200,
            "min_z": -900,
            "max_z": 900,
        }
    ]
    arena = ArenaDefinition.model_validate(raw)

    result = _runtime(arena).find_path({"x": -500, "z": 0}, {"x": 500, "z": 0})

    assert not result.found
    assert result.failure_reason == "no_passable_start_cell"


def test_arena_runtime_find_path_delegates_correctly() -> None:
    runtime = _runtime()

    result = runtime.find_path({"x": -500, "z": 0}, {"x": 500, "z": 0})

    assert result.found
    assert result.waypoints[0].position_cm == {"x": -500, "z": 0}


def test_combatant_movement_uses_path_waypoint_when_direct_line_crosses_blocker() -> None:
    result = run_battle(_initial_state(battle_uuid="arena-v2-path-movement"), max_ticks=1)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")

    assert moves
    first_move = moves[0]
    assert first_move.payload.get("path_id")
    assert first_move.payload.get("path_next_waypoint_index") == 1
    assert first_move.payload["to"] != first_move.payload["desired_position"]


def test_move_events_do_not_pass_through_blocking_obstacle() -> None:
    runtime = _runtime()
    result = run_battle(_initial_state(battle_uuid="arena-v2-path-no-clip"), max_ticks=4)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE)

    assert moves
    for move in moves:
        assert not runtime.segment_intersects_blocker(move.payload["from"], move.payload["to"])


def test_repeated_simulation_produces_identical_path_move_sequence() -> None:
    initial = _initial_state(battle_uuid="arena-v2-path-deterministic")

    first = run_battle(initial, max_ticks=4)
    second = run_battle(initial, max_ticks=4)
    first_moves = _events_of_type(first.events, CombatV2EventType.MOVE)
    second_moves = _events_of_type(second.events, CombatV2EventType.MOVE)

    assert [event.model_dump(mode="json") for event in first_moves] == [
        event.model_dump(mode="json") for event in second_moves
    ]
