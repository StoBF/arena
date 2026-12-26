"""Arena V2 pathing collision contract tests."""

from __future__ import annotations

from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.arena.arena_schema import (
    ArenaBounds,
    ArenaDefinition,
    ArenaJumpableBarrier,
    ArenaObstacle,
)


_PENDING_CHECKSUM = "sha256:" + ("0" * 64)


def _arena_with_wall() -> ArenaRuntime:
    definition = ArenaDefinition(
        arena_id="test_collision_wall",
        arena_version=1,
        checksum=_PENDING_CHECKSUM,
        units="cm",
        bounds=ArenaBounds(min_x=-600, max_x=600, min_z=-600, max_z=600),
        obstacles=[
            ArenaObstacle(
                id="central_wall",
                shape="rect",
                tags=["blocking", "vision_blocking", "projectile_blocking"],
                min_x=-50,
                max_x=50,
                min_z=-300,
                max_z=300,
            )
        ],
    )
    return ArenaRuntime(definition)


def _arena_with_jumpable_barrier_only() -> ArenaRuntime:
    definition = ArenaDefinition(
        arena_id="test_jumpable_barrier_only",
        arena_version=1,
        checksum=_PENDING_CHECKSUM,
        units="cm",
        bounds=ArenaBounds(min_x=-600, max_x=600, min_z=-600, max_z=600),
        jumpable_barriers=[
            ArenaJumpableBarrier(
                id="low_barrier",
                shape="segment",
                tags=["barrier.jumpable", "stone"],
                x1=-100,
                z1=0,
                x2=100,
                z2=0,
                thickness_cm=50,
                difficulty=1,
                stamina_cost=5,
            )
        ],
    )
    return ArenaRuntime(definition)


def test_path_waypoint_segments_do_not_cross_blocking_obstacle() -> None:
    arena = _arena_with_wall()

    path = arena.find_path({"x": -400, "z": 0}, {"x": 400, "z": 0})

    assert path.found is True
    assert len(path.waypoints) > 2
    for previous, current in zip(path.waypoints, path.waypoints[1:]):
        assert not arena.segment_intersects_blocker(previous.position_cm, current.position_cm)


def test_jumpable_barrier_is_not_a_blocking_obstacle_without_matching_obstacle_marker() -> None:
    arena = _arena_with_jumpable_barrier_only()

    assert arena.segment_intersects_blocker({"x": -200, "z": 0}, {"x": 200, "z": 0}) is False
    assert arena.find_path({"x": -200, "z": 0}, {"x": 200, "z": 0}).found is True
