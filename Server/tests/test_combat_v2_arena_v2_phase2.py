"""Arena V2 Phase 2 runtime query layer tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.database.models.battle_room import BattleRoomMode
from app.services.combat_v2.arena.arena_loader import load_default_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime, ArenaRuntimeError
from app.services.combat_v2.arena.arena_schema import ArenaDefinition
from app.services.combat_v2.arena.terrain_runtime import movement_cost_at
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder


_ARENA_PATH = Path(__file__).resolve().parents[1] / "data" / "combat_v2" / "arenas" / "arena_skirmish_v2.json"


def _runtime() -> ArenaRuntime:
    return ArenaRuntime(load_default_arena_definition())


def test_arena_runtime_loads_prototype_arena() -> None:
    runtime = _runtime()

    assert runtime.arena_definition.arena_id == "arena_skirmish_v2"
    assert runtime.get_bounds().min_x == -2400


def test_is_inside_bounds_returns_true_and_false() -> None:
    runtime = _runtime()

    assert runtime.is_inside_bounds({"x": 0, "z": 0})
    assert not runtime.is_inside_bounds({"x": 2500, "z": 0})


def test_point_outside_bounds_is_not_passable() -> None:
    result = _runtime().is_passable({"x": 2500, "z": 0})

    assert not result.passable
    assert result.reason == "outside_bounds"


def test_point_inside_blocking_obstacle_is_not_passable() -> None:
    result = _runtime().is_passable({"x": 0, "z": 0})

    assert not result.passable
    assert result.blocked_by == "central_ruin_pillar"
    assert result.reason == "blocking_obstacle"


def test_point_inside_water_zone_returns_membership_and_tags() -> None:
    runtime = _runtime()
    memberships = runtime.get_zone_memberships_at({"x": -1200, "z": 800})

    assert memberships.water_zone_ids == ("shallow_west_pool",)
    assert "terrain.water.shallow" in memberships.tags
    assert "water" in memberships.tags


def test_point_inside_fire_hazard_returns_membership_and_risk() -> None:
    runtime = _runtime()
    point = {"x": 1200, "z": -800}
    memberships = runtime.get_zone_memberships_at(point)
    passability = runtime.is_passable(point)

    assert memberships.hazard_zone_ids == ("small_fire_east_breach",)
    assert "hazard.fire" in memberships.tags
    assert passability.passable
    assert passability.hazard_risk > 0


def test_point_inside_elevation_zone_returns_membership() -> None:
    memberships = _runtime().get_zone_memberships_at({"x": 1000, "z": 1000})

    assert memberships.elevation_zone_ids == ("raised_south_platform",)
    assert "elevation.high" in memberships.tags


def test_movement_cost_is_deterministic_and_clamped() -> None:
    raw = json.loads(_ARENA_PATH.read_text(encoding="utf-8"))
    raw["terrain_zones"][0]["movement_cost_multiplier"] = 10.0
    raw["water_zones"][0]["movement_cost_multiplier"] = 10.0
    arena = ArenaDefinition.model_validate(raw)

    point = {"x": -1200, "z": 800}
    assert movement_cost_at(arena, point) == movement_cost_at(arena, point)
    assert movement_cost_at(arena, point) == 4.0


def test_segment_intersects_blocker_detects_central_obstacle() -> None:
    runtime = _runtime()
    hits = runtime.get_blockers_for_segment({"x": -500, "z": 0}, {"x": 500, "z": 0})

    assert runtime.segment_intersects_blocker({"x": -500, "z": 0}, {"x": 500, "z": 0})
    assert [hit.blocker_id for hit in hits] == ["central_ruin_pillar"]


def test_spawn_placement_is_deterministic_for_team_a_and_b_slot_zero() -> None:
    runtime = _runtime()

    team_a_first = runtime.get_spawn_position("a", 0, 1)
    team_a_second = runtime.get_spawn_position("team_a", 0, 1)
    team_b = runtime.get_spawn_position("b", 0, 1)

    assert team_a_first == team_a_second
    assert team_a_first.position_cm == {"x": -2100, "z": 0}
    assert team_a_first.facing_deg == 90
    assert team_b.position_cm == {"x": 2100, "z": 0}
    assert team_b.facing_deg == 270


def test_spawn_placement_for_five_slots_is_deterministic_and_passable() -> None:
    runtime = _runtime()

    placements = [runtime.get_spawn_position("a", slot_index, 5) for slot_index in range(5)]

    assert [placement.position_cm for placement in placements] == [
        {"x": -2100, "z": 0},
        {"x": -2100, "z": -180},
        {"x": -2100, "z": 180},
        {"x": -2100, "z": -360},
        {"x": -2100, "z": 360},
    ]
    assert all(runtime.is_passable(placement.position_cm).passable for placement in placements)


def test_unknown_spawn_team_fails_clearly() -> None:
    with pytest.raises(ArenaRuntimeError) as exc_info:
        _runtime().get_spawn_position("spectators", 0, 1)

    assert "Unsupported arena spawn team_id" in str(exc_info.value)


def test_combat_v2_spawn_assignment_uses_arena_runtime_positions() -> None:
    builder = CombatSnapshotBuilder(None)  # type: ignore[arg-type]
    runtime = _runtime()

    builder_spawn = builder._assign_spawn(BattleRoomMode.one_v_one, team_id="a", slot_index=0, team_size=1)
    runtime_spawn = runtime.get_spawn_position("a", 0, 1)

    assert (builder_spawn.x_cm, builder_spawn.z_cm, builder_spawn.facing_deg) == (
        runtime_spawn.position_cm["x"],
        runtime_spawn.position_cm["z"],
        runtime_spawn.facing_deg,
    )


def test_repeated_spawn_assignment_produces_identical_positions_and_facing() -> None:
    builder = CombatSnapshotBuilder(None)  # type: ignore[arg-type]

    first = [
        builder._assign_spawn(BattleRoomMode.five_v_five, team_id="b", slot_index=slot_index, team_size=5)
        for slot_index in range(5)
    ]
    second = [
        builder._assign_spawn(BattleRoomMode.five_v_five, team_id="b", slot_index=slot_index, team_size=5)
        for slot_index in range(5)
    ]

    assert first == second
