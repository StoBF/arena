"""Swept-disc and radius-aware A* checks for the new arena contract."""
from types import SimpleNamespace

from app.services.combat_v2.arena.arena_loader import load_default_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.arena.arena_schema import ArenaBounds, ArenaObstacle
from app.services.combat_v2.footprint_navigation import blocked, legalize
from app.services.combat_v2.movement_legalize import legalize_movement_segment


def arena(obstacles=()):
    base = load_default_arena_definition()
    return ArenaRuntime(base.model_copy(update={"arena_id": "signal_ring_v1",
        "bounds": ArenaBounds(min_x=-1000, max_x=1000, min_z=-1000, max_z=1000),
        "obstacles": list(obstacles), "terrain_zones": [], "water_zones": [], "hazard_zones": []}))


def rect(identifier, min_x, max_x, min_z, max_z):
    return ArenaObstacle(id=identifier, shape="rect", tags=["blocking"],
                         min_x=min_x, max_x=max_x, min_z=min_z, max_z=max_z)


def test_full_sweep_rejects_high_speed_corner_and_boundary():
    a = arena([rect("block", -100, 100, -100, 100)])
    assert blocked(a, {"x": -500, "z": 140}, {"x": 500, "z": 140}, 60) == "block"
    assert blocked(a, {"x": -500, "z": 161}, {"x": 500, "z": 161}, 60) is None
    assert blocked(a, {"x": -500, "z": 500}, {"x": 500, "z": -500}, 60) == "block"
    assert blocked(a, {"x": 0, "z": 900}, {"x": 0, "z": 970}, 60) == "arena_bounds"
    x, z, reason = legalize(a, {"x": -500, "z": 0}, {"x": 800, "z": 0}, 60)
    assert reason == "block" and (x, z) == (-161, 0)
    assert blocked(a, {"x": -500, "z": 0}, {"x": x, "z": z}, 60) is None


def test_radius_specific_route_and_stable_astar():
    # Central gap is 200 cm wide, so a 60 cm hero fits; 120 cm boss does not.
    a = arena([rect("north", -100, 100, -1000, -100), rect("south", -100, 100, 100, 600)])
    start, goal = {"x": -600, "z": 0}, {"x": 600, "z": 0}
    hero = a.find_path(start, goal, movement_profile={"occupancy_radius_cm": 60})
    boss = a.find_path(start, goal, movement_profile={"occupancy_radius_cm": 120})
    assert hero.found and boss.found
    hs = [w.position_cm for w in hero.waypoints]
    bs = [w.position_cm for w in boss.waypoints]
    assert hs != bs and max(abs(p["z"]) for p in hs) < 400
    assert max(p["z"] for p in bs) >= 800
    assert all(blocked(a, x, y, 120) is None for x, y in zip(bs, bs[1:]))
    assert bs == [w.position_cm for w in a.find_path(start, goal, movement_profile={"occupancy_radius_cm": 120}).waypoints]


def test_unreachable_goal_and_no_teleport():
    a = arena([rect("wall", -100, 100, -1000, 1000)])
    start, end = {"x": -600, "z": 0}, {"x": 600, "z": 0}
    path = a.find_path(start, end, movement_profile={"occupancy_radius_cm": 60})
    assert not path.found and path.failure_reason == "path_not_found"
    x, z, reason = legalize_movement_segment(context=SimpleNamespace(arena_runtime=a),
        old_x=-600, old_z=0, new_x=600, new_z=0, radius_cm=60)
    assert (x, z, reason) == (-161, 0, "wall")


def test_circle_and_segment_clearance_are_not_box_approximation():
    circle = ArenaObstacle(id="disk", shape="circle", tags=["blocking"], center_x=0, center_z=0, radius=100)
    segment = ArenaObstacle(id="rail", shape="segment", tags=["blocking"], x1=400, z1=-100, x2=400, z2=100, thickness_cm=20)
    a = arena([circle, segment])
    assert blocked(a, {"x": -200, "z": 150}, {"x": 200, "z": 150}, 50) == "disk"
    assert blocked(a, {"x": -200, "z": 151}, {"x": 200, "z": 151}, 50) is None
    assert blocked(a, {"x": 300, "z": 0}, {"x": 500, "z": 0}, 50) == "rail"


def test_canonical_warden_60cm_cannot_fit_100cm_gap_and_routes_around():
    a = arena([rect("north", -100, 100, -1000, -50), rect("south", -100, 100, 50, 600)])
    start, goal = {"x": -600, "z": 0}, {"x": 600, "z": 0}
    assert blocked(a, start, goal, 60) is not None
    path = a.find_path(start, goal, movement_profile={"occupancy_radius_cm": 60})
    assert path.found
    points = [w.position_cm for w in path.waypoints]
    assert max(p["z"] for p in points) >= 700
    assert all(blocked(a, p, q, 60) is None for p, q in zip(points, points[1:]))


def test_crowd_sequential_occupation_stops_before_other_actor():
    a = arena()
    def actor(x):
        return SimpleNamespace(hp=100, position_x_cm=x, position_z_cm=0,
                               snapshot=SimpleNamespace(occupancy_radius_cm=60))
    c = SimpleNamespace(arena_runtime=a, combatants_by_id={"moving": actor(-300), "other": actor(0)})
    x, z, reason = legalize_movement_segment(context=c, old_x=-300, old_z=0,
        new_x=300, new_z=0, radius_cm=60, actor_id="moving")
    assert (x, z, reason) == (-120, 0, "combatant_occupied")
    # Moving away from a touching actor remains legal.
    x, z, reason = legalize_movement_segment(context=c, old_x=-120, old_z=0,
        new_x=-250, new_z=0, radius_cm=60, actor_id="moving")
    assert (x, z, reason) == (-250, 0, None)


def test_invalid_origin_fails_closed_and_overlap_can_separate():
    a = arena([rect("wall", -100, 100, -100, 100)])
    assert legalize(a, {"x": 0, "z": 0}, {"x": 500, "z": 0}, 60) == (0, 0, "invalid_origin:wall")
    def actor(x):
        return SimpleNamespace(hp=100, position_x_cm=x, position_z_cm=0,
                               snapshot=SimpleNamespace(occupancy_radius_cm=60))
    empty = arena()
    c = SimpleNamespace(arena_runtime=empty, combatants_by_id={"moving": actor(-100), "other": actor(0)})
    assert legalize_movement_segment(context=c, old_x=-100, old_z=0, new_x=-150, new_z=0,
        radius_cm=60, actor_id="moving") == (-150, 0, None)
    assert legalize_movement_segment(context=c, old_x=-100, old_z=0, new_x=-50, new_z=0,
        radius_cm=60, actor_id="moving") == (-100, 0, "combatant_occupied")


def test_checksum_authored_jump_links_have_safe_arc_in_both_directions():
    from app.services.combat_v2.arena.arena_loader import load_arena_definition
    from app.services.combat_v2.traversal_preflight import validate_link_geometry
    a = ArenaRuntime(load_arena_definition("signal_ring_v1"))
    assert len(a.arena_definition.jumpable_barriers) == 2
    for link in a.arena_definition.jumpable_barriers:
        assert validate_link_geometry(a, link, 60) is None
        assert validate_link_geometry(a, link, 60, reverse=True) is None
    northwest = next(x for x in a.arena_definition.jumpable_barriers if x.id == "link_northwest")
    invalid_landing = northwest.model_copy(update={"z2": -340})
    assert validate_link_geometry(a, invalid_landing, 60) == "invalid_landing"
    too_low = northwest.model_copy(update={"tags": [t if not t.startswith("jump.arc_height_cm.")
        else "jump.arc_height_cm.40" for t in northwest.tags]})
    assert validate_link_geometry(a, too_low, 60) == "insufficient_arc_clearance"


def test_signal_exact_start_snap_has_legal_first_actionable_leg():
    from app.services.combat_v2.arena.arena_loader import load_arena_definition
    a = ArenaRuntime(load_arena_definition("signal_ring_v1"))
    start = {"x": -59, "z": -360}
    for goal in ({"x": 500, "z": -360}, {"x": -600, "z": -360}):
        path = a.find_path(start, goal, movement_profile={"occupancy_radius_cm": 60})
        assert path.found and len(path.waypoints) > 1
        points = [w.position_cm for w in path.waypoints]
        assert points[0] == start
        assert all(blocked(a, p, q, 60) is None for p, q in zip(points, points[1:]))


def test_authored_spawn_rejects_outside_and_actor_overlap():
    import pytest
    from app.services.combat_v2.footprint_navigation import validate_spawn_footprints
    a = arena([rect("wall", -100, 100, -100, 100)])
    def actor(x, z=0, radius=60):
        return SimpleNamespace(spawn_x_cm=x, spawn_z_cm=z, occupancy_radius_cm=radius)
    with pytest.raises(ValueError, match="Invalid authored arena spawn footprint"):
        validate_spawn_footprints(a, [actor(980)])
    with pytest.raises(ValueError, match="Invalid authored arena spawn footprint"):
        validate_spawn_footprints(a, [actor(0)])
    with pytest.raises(ValueError, match="Overlapping authored arena spawn footprints"):
        validate_spawn_footprints(a, [actor(-500), actor(-400)])
    with pytest.raises(ValueError, match="positive actor footprint"):
        validate_spawn_footprints(a, [actor(-500, radius=0)])
    validate_spawn_footprints(a, [actor(-500), actor(-380)])


def test_context_rejects_invalid_spawn_before_creating_roster():
    import pytest
    from app.services.combat_v2.arena.arena_loader import load_arena_definition
    from app.services.combat_v2.simulation_context import SimulationContext
    definition = load_arena_definition("signal_ring_v1")
    state = SimpleNamespace(combat_profile=None, arena_id=definition.arena_id,
        arena_version=definition.arena_version, arena_checksum=definition.checksum,
        participants=[SimpleNamespace(occupancy_radius_cm=60, spawn_x_cm=0, spawn_z_cm=700)])
    with pytest.raises(ValueError, match="Invalid authored arena spawn footprint"):
        SimulationContext.from_initial_state(state)


def test_new_pathfinder_accepts_canonical_point_like_forms():
    a = arena()
    path = a.find_path((-600, 0), (600, 0), movement_profile={"occupancy_radius_cm": 60})
    assert path.found and path.waypoints[0].position_cm == {"x": -600, "z": 0}
    assert path.waypoints[-1].position_cm == {"x": 600, "z": 0}
