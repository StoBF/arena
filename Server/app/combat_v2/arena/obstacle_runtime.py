"""Blocking obstacle helpers for Arena V2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.combat_v2.arena.arena_schema import ArenaDefinition, ArenaObstacle, ArenaShape
from app.services.combat_v2.arena.terrain_runtime import normalize_point, point_in_shape


@dataclass(frozen=True, slots=True)
class BlockingHit:
    blocker_id: str
    blocker_tags: tuple[str, ...]
    reason: str = "blocking_obstacle"


def point_blocked_by_obstacle(arena_definition: ArenaDefinition, point: Any) -> BlockingHit | None:
    for obstacle in _blocking_obstacles(arena_definition):
        if point_in_shape(obstacle, point):
            return _hit_for_obstacle(obstacle)
    return None


def segment_intersects_blocking_obstacle(
    arena_definition: ArenaDefinition,
    from_point: Any,
    to_point: Any,
) -> list[BlockingHit]:
    return segment_intersects_tagged_obstacle(
        arena_definition,
        from_point,
        to_point,
        required_tag="blocking",
        reason="blocking_obstacle",
    )


def segment_intersects_tagged_obstacle(
    arena_definition: ArenaDefinition,
    from_point: Any,
    to_point: Any,
    *,
    required_tag: str,
    reason: str,
) -> list[BlockingHit]:
    start = normalize_point(from_point)
    end = normalize_point(to_point)
    hits: list[BlockingHit] = []
    for obstacle in _tagged_obstacles(arena_definition, required_tag):
        if segment_intersects_shape(start, end, obstacle):
            hits.append(_hit_for_obstacle(obstacle, reason=reason))
    return hits


def segment_intersects_shape(
    from_point: tuple[int, int],
    to_point: tuple[int, int],
    shape: ArenaShape,
) -> bool:
    from app.services.combat_v2.qualified_contract import active
    if active():
        from app.services.combat_v2.qualified_spatial import segment_intersects
        return segment_intersects(from_point,to_point,shape)
    if point_in_shape(shape, from_point) or point_in_shape(shape, to_point):
        return True
    if shape.shape == "rect":
        corners = [
            (int(shape.min_x), int(shape.min_z)),
            (int(shape.max_x), int(shape.min_z)),
            (int(shape.max_x), int(shape.max_z)),
            (int(shape.min_x), int(shape.max_z)),
        ]
        return _segment_intersects_edges(from_point, to_point, corners)
    if shape.shape == "circle":
        return _segment_circle_intersects(
            from_point,
            to_point,
            (int(shape.center_x), int(shape.center_z)),
            int(shape.radius),
        )
    if shape.shape == "polygon":
        return _segment_intersects_edges(from_point, to_point, [(int(x), int(z)) for x, z in shape.points or []])
    if shape.shape == "segment":
        radius = float(shape.thickness_cm or 0) * 0.5
        if _segments_intersect(
            from_point,
            to_point,
            (int(shape.x1), int(shape.z1)),
            (int(shape.x2), int(shape.z2)),
        ):
            return True
        return min(
            _distance_sq_point_to_segment(int(shape.x1), int(shape.z1), from_point, to_point),
            _distance_sq_point_to_segment(int(shape.x2), int(shape.z2), from_point, to_point),
            _distance_sq_point_to_segment(from_point[0], from_point[1], (int(shape.x1), int(shape.z1)), (int(shape.x2), int(shape.z2))),
            _distance_sq_point_to_segment(to_point[0], to_point[1], (int(shape.x1), int(shape.z1)), (int(shape.x2), int(shape.z2))),
        ) <= radius * radius
    return False


def _blocking_obstacles(arena_definition: ArenaDefinition) -> list[ArenaObstacle]:
    return _tagged_obstacles(arena_definition, "blocking")


def _tagged_obstacles(arena_definition: ArenaDefinition, required_tag: str) -> list[ArenaObstacle]:
    return sorted(
        [obstacle for obstacle in arena_definition.obstacles if required_tag in set(obstacle.tags)],
        key=lambda item: item.id,
    )


def _hit_for_obstacle(obstacle: ArenaObstacle, *, reason: str = "blocking_obstacle") -> BlockingHit:
    return BlockingHit(
        blocker_id=obstacle.id,
        blocker_tags=tuple(sorted(obstacle.tags)),
        reason=reason,
    )


def _segment_intersects_edges(
    from_point: tuple[int, int],
    to_point: tuple[int, int],
    polygon: list[tuple[int, int]],
) -> bool:
    if len(polygon) < 2:
        return False
    for index, edge_start in enumerate(polygon):
        edge_end = polygon[(index + 1) % len(polygon)]
        if _segments_intersect(from_point, to_point, edge_start, edge_end):
            return True
    return False


def _segment_circle_intersects(
    from_point: tuple[int, int],
    to_point: tuple[int, int],
    center: tuple[int, int],
    radius: int,
) -> bool:
    return _distance_sq_point_to_segment(center[0], center[1], from_point, to_point) <= float(radius * radius)


def _segments_intersect(
    a: tuple[int, int],
    b: tuple[int, int],
    c: tuple[int, int],
    d: tuple[int, int],
) -> bool:
    o1 = _orientation(a, b, c)
    o2 = _orientation(a, b, d)
    o3 = _orientation(c, d, a)
    o4 = _orientation(c, d, b)
    if o1 == 0 and _on_segment(a, c, b):
        return True
    if o2 == 0 and _on_segment(a, d, b):
        return True
    if o3 == 0 and _on_segment(c, a, d):
        return True
    if o4 == 0 and _on_segment(c, b, d):
        return True
    return o1 != o2 and o3 != o4


def _orientation(a: tuple[int, int], b: tuple[int, int], c: tuple[int, int]) -> int:
    value = (b[1] - a[1]) * (c[0] - b[0]) - (b[0] - a[0]) * (c[1] - b[1])
    if value == 0:
        return 0
    return 1 if value > 0 else 2


def _on_segment(a: tuple[int, int], b: tuple[int, int], c: tuple[int, int]) -> bool:
    return min(a[0], c[0]) <= b[0] <= max(a[0], c[0]) and min(a[1], c[1]) <= b[1] <= max(a[1], c[1])


def _distance_sq_point_to_segment(
    px: int,
    pz: int,
    a: tuple[int, int],
    b: tuple[int, int],
) -> float:
    dx = b[0] - a[0]
    dz = b[1] - a[1]
    length_sq = float((dx * dx) + (dz * dz))
    if length_sq <= 0.0:
        return float((px - a[0]) * (px - a[0]) + (pz - a[1]) * (pz - a[1]))
    t = ((px - a[0]) * dx + (pz - a[1]) * dz) / length_sq
    t = max(0.0, min(1.0, t))
    closest_x = a[0] + t * dx
    closest_z = a[1] + t * dz
    return (px - closest_x) ** 2 + (pz - closest_z) ** 2


__all__ = [
    "BlockingHit",
    "point_blocked_by_obstacle",
    "segment_intersects_blocking_obstacle",
    "segment_intersects_shape",
    "segment_intersects_tagged_obstacle",
]
