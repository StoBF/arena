from math import hypot
from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.footprint_navigation import blocked


def test_replanning_relay_progress_does_not_reverse_to_start_cell():
    arena = ArenaRuntime(load_arena_definition("relay_station_v1"))
    goal = {"x": 775, "z": -866}
    current = {"x": -1300, "z": -300}
    trace = []
    for _ in range(8):
        path = arena.find_path(current, goal, movement_profile={"occupancy_radius_cm": 60, "tags": []})
        assert path.found and len(path.waypoints) > 1
        waypoint = path.waypoints[1].position_cm
        dx, dz = waypoint["x"] - current["x"], waypoint["z"] - current["z"]
        distance = hypot(dx, dz)
        step = min(49, distance)
        following = {"x": round(current["x"] + dx * step / distance),
                     "z": round(current["z"] + dz * step / distance)}
        assert blocked(arena, current, following, 60) is None
        trace.append(following)
        current = following
    assert trace[0] == {"x": -1265, "z": -335}
    assert trace[1] != {"x": -1300, "z": -300}
    assert len({(p["x"], p["z"]) for p in trace}) >= 6


def test_weighted_or_hazard_map_preserves_start_grid_center():
    from app.services.combat_v2.arena.arena_schema import ArenaTerrainZone, ArenaHazardZone
    definition = load_arena_definition("relay_station_v1")
    bounds = dict(id="synthetic_zone", shape="rect", min_x=-1600, max_x=-1500,
                  min_z=-100, max_z=0, tags=[])
    terrain = ArenaTerrainZone(**bounds, movement_cost_multiplier=2.0)
    hazard = ArenaHazardZone(**bounds, hazard_type="synthetic", damage=1)
    for updates in ({"terrain_zones": [terrain]}, {"hazard_zones": [hazard]}):
        arena = ArenaRuntime(definition.model_copy(update=updates))
        path = arena.find_path({"x": -1265, "z": -335}, {"x": 775, "z": -866},
                               movement_profile={"occupancy_radius_cm": 60, "tags": []})
        assert path.found
        assert path.waypoints[1].position_cm == {"x": -1300, "z": -300}
