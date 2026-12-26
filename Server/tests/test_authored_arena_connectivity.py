"""Static, single-actor connectivity for authored arena fixtures.

This does not simulate crowding, combat decisions, or a recorded battle. 60 cm
is the currently emitted hero and Warden occupancy radius, independent of mesh.
"""
from itertools import combinations

import pytest

from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.footprint_navigation import blocked


RADIUS_CM = 60


def point(x, z):
    return {"x": x, "z": z}


def route(arena, start, goal):
    """Assert the actual planner's every segment, including exact anchors."""
    profile = {"occupancy_radius_cm": RADIUS_CM}
    assert blocked(arena, start, start, RADIUS_CM) is None, (start, "unsafe start")
    assert blocked(arena, goal, goal, RADIUS_CM) is None, (goal, "unsafe goal")
    result = arena.find_path(start, goal, movement_profile=profile)
    assert result.found, (start, goal, result.failure_reason)
    points = [start] + [w.position_cm for w in result.waypoints] + [goal]
    for begin, end in zip(points, points[1:]):
        assert blocked(arena, begin, end, RADIUS_CM) is None, (begin, end)
    return [(p["x"], p["z"]) for p in points]


@pytest.mark.parametrize("arena_id,a_count,b_count", [
    ("signal_ring_v1", 1, 1),
    ("relay_station_v1", 5, 5),
    ("vault_warden_lair_v1", 5, 1),
])
def test_all_spawns_reach_open_center_and_are_clear(arena_id, a_count, b_count):
    arena = ArenaRuntime(load_arena_definition(arena_id))
    spawns = [arena.get_spawn_position(team, i, count).position_cm
              for team, count in (("a", a_count), ("b", b_count)) for i in range(count)]
    for first, second in combinations(spawns, 2):
        dx, dz = first["x"] - second["x"], first["z"] - second["z"]
        assert dx * dx + dz * dz >= (2 * RADIUS_CM) ** 2
    for spawn in spawns:
        route(arena, spawn, point(0, 0))
        route(arena, point(0, 0), spawn)


def test_signal_obstacles_have_ordinary_walking_routes_in_both_directions():
    arena = ArenaRuntime(load_arena_definition("signal_ring_v1"))
    for first, second in ((point(-250, -520), point(-250, -200)),
                          (point(250, 520), point(250, 200))):
        assert blocked(arena, first, second, RADIUS_CM)
        route(arena, first, second)
        route(arena, second, first)


@pytest.mark.parametrize("sign", [-1, 1])
def test_relay_both_flanks_have_connected_passages(sign):
    arena = ArenaRuntime(load_arena_definition("relay_station_v1"))
    # A sequence through the outer side of the relay fixture; test every
    # segment with the real planner and full-radius collision geometry.
    points = [point(-1100, sign * 1000), point(-300, sign * 1100),
              point(300, sign * 1100), point(1100, sign * 1000)]
    for first, second in zip(points, points[1:]):
        route(arena, first, second)
        route(arena, second, first)


@pytest.mark.parametrize("x,z", [(-1000, -900), (-1000, 900), (1000, -900), (1000, 900)])
def test_lair_side_pockets_reachable_with_warden_radius(x, z):
    arena = ArenaRuntime(load_arena_definition("vault_warden_lair_v1"))
    boss = arena.get_spawn_position("b", 0, 1).position_cm
    pocket = point(x, z)
    route(arena, boss, pocket)
    route(arena, pocket, boss)

@pytest.mark.parametrize("sign", [-1, 1])
def test_relay_inner_cross_passage_allows_opposing_hero_footprints(sign):
    # Two parallel 60-cm-radius trajectories occupy distinct lanes. This is
    # a geometric witness, not a claim that the combat AI will choose them.
    from types import SimpleNamespace
    from app.services.combat_v2.footprint_navigation import blocked_by_actors

    arena = ArenaRuntime(load_arena_definition("relay_station_v1"))
    a0, a1 = point(-400, sign * 600), point(400, sign * 600)
    b0, b1 = point(400, sign * 450), point(-400, sign * 450)
    route(arena, a0, a1)
    route(arena, b0, b1)
    def actor(p):
        return SimpleNamespace(hp=1, position_x_cm=p["x"], position_z_cm=p["z"],
                               snapshot=SimpleNamespace(occupancy_radius_cm=RADIUS_CM))
    for pos in range(-400, 401, 20):
        a, b = point(pos, sign * 600), point(-pos, sign * 450)
        context = SimpleNamespace(combatants_by_id={"a": actor(a), "b": actor(b)})
        anext, bnext = point(min(pos + 20, 400), a["z"]), point(max(-pos - 20, -400), b["z"])
        assert blocked_by_actors(context, a, anext, RADIUS_CM, "a") is None
        assert blocked_by_actors(context, b, bnext, RADIUS_CM, "b") is None
