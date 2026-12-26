"""Terrain and zone membership helpers for Arena V2."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer
from fractions import Fraction as F
from app.services.combat_v2.tactical_contract import active as tactical
from app.services.combat_v2.rational_math import source

from typing import Any, Iterable, Mapping

from app.services.combat_v2.arena.arena_schema import (
    ArenaDefinition,
    ArenaShape,
)


MIN_MOVEMENT_COST_MULTIPLIER = 0.25
MAX_MOVEMENT_COST_MULTIPLIER = 4.0


def normalize_point(point: Any) -> tuple[int, int]:
    """Normalize supported point-like inputs to integer (x_cm, z_cm)."""
    from app.services.combat_v2.qualified_contract import active
    if active():
        from app.services.combat_v2.qualified_spatial import normalize
        return normalize(point)

    if isinstance(point, Mapping):
        x_value = point.get("x", point.get("x_cm", point.get("position_x_cm")))
        z_value = point.get("z", point.get("z_cm", point.get("position_z_cm")))
        if x_value is None or z_value is None:
            raise ValueError("arena point dict must include x/z, x_cm/z_cm, or position_x_cm/position_z_cm")
        return int(round(float(x_value))), int(round(float(z_value)))
    if isinstance(point, (tuple, list)) and len(point) >= 2:
        return int(round(float(point[0]))), int(round(float(point[1])))
    x_value = getattr(point, "x", getattr(point, "x_cm", None))
    z_value = getattr(point, "z", getattr(point, "z_cm", None))
    if x_value is None or z_value is None:
        raise ValueError(f"unsupported arena point value: {point!r}")
    return int(round(float(x_value))), int(round(float(z_value)))


def point_in_shape(shape: ArenaShape, point: Any) -> bool:
    from app.services.combat_v2.qualified_contract import active
    if active():
        from app.services.combat_v2.qualified_spatial import contains
        return contains(shape,point)
    x_cm, z_cm = normalize_point(point)
    if shape.shape == "rect":
        return int(shape.min_x) <= x_cm <= int(shape.max_x) and int(shape.min_z) <= z_cm <= int(shape.max_z)
    if shape.shape == "circle":
        dx = x_cm - int(shape.center_x)
        dz = z_cm - int(shape.center_z)
        return (dx * dx) + (dz * dz) <= int(shape.radius) * int(shape.radius)
    if shape.shape == "polygon":
        return _point_in_polygon(x_cm, z_cm, shape.points or [])
    if shape.shape == "segment":
        return _distance_sq_to_segment(
            x_cm,
            z_cm,
            int(shape.x1),
            int(shape.z1),
            int(shape.x2),
            int(shape.z2),
        ) <= (float(shape.thickness_cm or 0) * 0.5) ** 2
    return False


def zones_containing_point(arena_definition: ArenaDefinition, point: Any) -> dict[str, list[ArenaShape]]:
    """Return supported non-obstacle zones containing point, sorted by zone id."""

    return {
        "terrain_zones": _containing(arena_definition.terrain_zones, point),
        "cover_zones": _containing(arena_definition.cover_zones, point),
        "elevation_zones": _containing(arena_definition.elevation_zones, point),
        "water_zones": _containing(arena_definition.water_zones, point),
        "hazard_zones": _containing(arena_definition.hazard_zones, point),
    }


def environment_tags_at(arena_definition: ArenaDefinition, point: Any) -> list[str]:
    tags: set[str] = set()
    memberships = zones_containing_point(arena_definition, point)
    for zones in memberships.values():
        for zone in zones:
            tags.update(str(tag) for tag in zone.tags)
    return sorted(tags)


@causal_producer
def movement_cost_at(
    arena_definition: ArenaDefinition,
    point: Any,
    movement_profile: Mapping[str, Any] | None = None,
) -> float:
    """Return deterministic movement cost multiplier for point.

    Hazards contribute risk but do not increase movement cost in Phase 2.
    """

    profile_tags = _profile_tags(movement_profile)
    cost = F(1) if tactical() else 1.0
    memberships = zones_containing_point(arena_definition, point)
    cost *= _combined_multiplier(memberships["terrain_zones"])
    water_multiplier = _combined_multiplier(memberships["water_zones"])
    if memberships["water_zones"] and profile_tags.intersection({"water_walking", "water.walking", "flying"}):
        water_multiplier = F(1) if tactical() else 1.0
    cost *= water_multiplier
    return _clamp(cost, MIN_MOVEMENT_COST_MULTIPLIER, MAX_MOVEMENT_COST_MULTIPLIER)


def _profile_tags(movement_profile: Mapping[str, Any] | None) -> set[str]:
    if movement_profile is None:
        return set()
    raw_tags = movement_profile.get("tags", ())
    if not isinstance(raw_tags, Iterable) or isinstance(raw_tags, (str, bytes)):
        return set()
    return {str(tag).strip().lower() for tag in raw_tags if str(tag).strip()}


@causal_producer
def hazard_risk_at(arena_definition: ArenaDefinition, point: Any) -> float:
    if tactical():
        risk=sum((source(getattr(h,'damage',0) or 0)/max(F(1),source(getattr(h,'tick_interval',1) or 1)) for h in _containing(arena_definition.hazard_zones,point)),F(0))
        return round(risk,6)
    risk = 0.0
    for hazard in _containing(arena_definition.hazard_zones, point):
        damage = float(getattr(hazard, "damage", 0) or 0)
        interval = max(1.0, float(getattr(hazard, "tick_interval", 1) or 1))
        risk += damage / interval
    return float(round(risk, 6))


def _containing(shapes: Iterable[ArenaShape], point: Any) -> list[ArenaShape]:
    return sorted(
        [shape for shape in shapes if point_in_shape(shape, point)],
        key=lambda item: item.id,
    )


def _combined_multiplier(zones: Iterable[ArenaShape]) -> float:
    if tactical():
        from app.services.combat_v2.precision_numeric import bounded
        multiplier=F(1)
        for zone in sorted(zones,key=lambda item:item.id):
            multiplier=bounded(multiplier*source(getattr(zone,'movement_cost_multiplier',1) or 1),'terrain.multiplier')
        return multiplier
    multiplier = 1.0
    for zone in sorted(zones, key=lambda item: item.id):
        multiplier *= float(getattr(zone, "movement_cost_multiplier", 1.0) or 1.0)
    return multiplier


def _point_in_polygon(x_cm: int, z_cm: int, points: list[tuple[int, int]]) -> bool:
    inside = False
    count = len(points)
    if count < 3:
        return False
    j = count - 1
    for i in range(count):
        xi, zi = int(points[i][0]), int(points[i][1])
        xj, zj = int(points[j][0]), int(points[j][1])
        if _point_on_segment(x_cm, z_cm, xi, zi, xj, zj):
            return True
        intersects = ((zi > z_cm) != (zj > z_cm)) and (
            x_cm < (xj - xi) * (z_cm - zi) / float(zj - zi) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def _point_on_segment(px: int, pz: int, ax: int, az: int, bx: int, bz: int) -> bool:
    cross = (px - ax) * (bz - az) - (pz - az) * (bx - ax)
    if cross != 0:
        return False
    return min(ax, bx) <= px <= max(ax, bx) and min(az, bz) <= pz <= max(az, bz)


def _distance_sq_to_segment(px: int, pz: int, ax: int, az: int, bx: int, bz: int) -> float:
    dx = bx - ax
    dz = bz - az
    length_sq = float((dx * dx) + (dz * dz))
    if length_sq <= 0.0:
        return float((px - ax) * (px - ax) + (pz - az) * (pz - az))
    t = ((px - ax) * dx + (pz - az) * dz) / length_sq
    t = _clamp(t, 0.0, 1.0)
    closest_x = ax + t * dx
    closest_z = az + t * dz
    return (px - closest_x) ** 2 + (pz - closest_z) ** 2


def _clamp(value: float, minimum: float, maximum: float) -> float:
    if tactical():return max(source(minimum),min(source(maximum),source(value)))
    return max(minimum, min(maximum, float(value)))


__all__ = [
    "MAX_MOVEMENT_COST_MULTIPLIER",
    "MIN_MOVEMENT_COST_MULTIPLIER",
    "environment_tags_at",
    "hazard_risk_at",
    "movement_cost_at",
    "normalize_point",
    "point_in_shape",
    "zones_containing_point",
]
