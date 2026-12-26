"""Arena V2 server-side query runtime."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping

from app.services.combat_v2.arena.arena_schema import ArenaBounds, ArenaDefinition, ArenaSpawnZone
from app.services.combat_v2.arena.obstacle_runtime import (
    BlockingHit,
    point_blocked_by_obstacle,
    segment_intersects_blocking_obstacle,
    segment_intersects_tagged_obstacle,
)
from app.services.combat_v2.arena.pathfinding_runtime import ArenaPathfinder, PathResult, PathfindingOptions
from app.services.combat_v2.arena.terrain_runtime import (
    environment_tags_at,
    hazard_risk_at,
    movement_cost_at,
    normalize_point,
    zones_containing_point,
)


ArenaPointLike = Any


class ArenaRuntimeError(RuntimeError):
    """Raised for invalid Arena V2 runtime queries or impossible placements."""


@dataclass(frozen=True, slots=True)
class PassabilityResult:
    passable: bool
    blocked_by: str | None = None
    reason: str | None = None
    required_tags: tuple[str, ...] = ()
    terrain_tags: tuple[str, ...] = ()
    movement_cost_multiplier: float = 1.0
    hazard_risk: float = 0.0


@dataclass(frozen=True, slots=True)
class SpawnPlacement:
    team_id: str
    slot_index: int
    position_cm: dict[str, int]
    facing_deg: int
    source_zone_id: str


@dataclass(frozen=True, slots=True)
class ZoneMembershipResult:
    terrain_zone_ids: tuple[str, ...] = ()
    water_zone_ids: tuple[str, ...] = ()
    hazard_zone_ids: tuple[str, ...] = ()
    elevation_zone_ids: tuple[str, ...] = ()
    cover_zone_ids: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()


class ArenaRuntime:
    """Deterministic query layer for one immutable arena definition."""

    def __init__(self, arena_definition: ArenaDefinition):
        self.arena_definition = arena_definition
        self._pathfinder: ArenaPathfinder | None = None

    def get_bounds(self) -> ArenaBounds:
        return self.arena_definition.bounds

    def is_inside_bounds(self, point: ArenaPointLike) -> bool:
        x_cm, z_cm = normalize_point(point)
        bounds = self.arena_definition.bounds
        return bounds.min_x <= x_cm <= bounds.max_x and bounds.min_z <= z_cm <= bounds.max_z

    def clamp_to_bounds(self, point: ArenaPointLike) -> dict[str, int]:
        x_cm, z_cm = normalize_point(point)
        bounds = self.arena_definition.bounds
        return {
            "x": max(bounds.min_x, min(bounds.max_x, x_cm)),
            "z": max(bounds.min_z, min(bounds.max_z, z_cm)),
        }

    def is_passable(
        self,
        point: ArenaPointLike,
        movement_profile: Mapping[str, Any] | None = None,
    ) -> PassabilityResult:
        from app.services.combat_v2.footprint_navigation import active, blocked
        radius = int((movement_profile or {}).get("occupancy_radius_cm", 0))
        if active(self) and radius and blocked(self, point, point, radius) is not None:
            return PassabilityResult(passable=False, reason="footprint_blocked",
                                     blocked_by=blocked(self, point, point, radius),
                                     terrain_tags=tuple(self.get_environment_tags_at(point)),
                                     movement_cost_multiplier=movement_cost_at(self.arena_definition, point, movement_profile),
                                     hazard_risk=hazard_risk_at(self.arena_definition, point))
        if not self.is_inside_bounds(point):
            return PassabilityResult(
                passable=False,
                reason="outside_bounds",
                terrain_tags=tuple(self.get_environment_tags_at(point)),
                movement_cost_multiplier=movement_cost_at(self.arena_definition, point, movement_profile),
                hazard_risk=hazard_risk_at(self.arena_definition, point),
            )
        blocking_hit = point_blocked_by_obstacle(self.arena_definition, point)
        if blocking_hit is not None:
            return PassabilityResult(
                passable=False,
                blocked_by=blocking_hit.blocker_id,
                reason=blocking_hit.reason,
                terrain_tags=tuple(self.get_environment_tags_at(point)),
                movement_cost_multiplier=movement_cost_at(self.arena_definition, point, movement_profile),
                hazard_risk=hazard_risk_at(self.arena_definition, point),
            )
        return PassabilityResult(
            passable=True,
            terrain_tags=tuple(self.get_environment_tags_at(point)),
            movement_cost_multiplier=movement_cost_at(self.arena_definition, point, movement_profile),
            hazard_risk=hazard_risk_at(self.arena_definition, point),
        )

    def get_environment_tags_at(self, point: ArenaPointLike) -> list[str]:
        return environment_tags_at(self.arena_definition, point)

    def get_zone_memberships_at(self, point: ArenaPointLike) -> ZoneMembershipResult:
        memberships = zones_containing_point(self.arena_definition, point)
        tags = set(environment_tags_at(self.arena_definition, point))
        return ZoneMembershipResult(
            terrain_zone_ids=tuple(zone.id for zone in memberships["terrain_zones"]),
            water_zone_ids=tuple(zone.id for zone in memberships["water_zones"]),
            hazard_zone_ids=tuple(zone.id for zone in memberships["hazard_zones"]),
            elevation_zone_ids=tuple(zone.id for zone in memberships["elevation_zones"]),
            cover_zone_ids=tuple(zone.id for zone in memberships["cover_zones"]),
            tags=tuple(sorted(tags)),
        )

    def get_search_waypoints(self, team_id: str | None = None) -> list[dict[str, Any]]:
        normalized_team = _normalize_team_id(team_id) if team_id is not None else None
        rows: list[dict[str, Any]] = []
        for waypoint in self.arena_definition.search_waypoints:
            preferred = _normalize_team_id(waypoint.team_preference) if waypoint.team_preference is not None else None
            if preferred is not None and normalized_team is not None and preferred != normalized_team:
                continue
            rows.append(
                {
                    "id": waypoint.id,
                    "x": int(waypoint.center_x or 0),
                    "z": int(waypoint.center_z or 0),
                    "priority": int(waypoint.priority),
                    "radius_cm": int(waypoint.radius_cm),
                    "tags": tuple(waypoint.tags),
                    "team_preference": preferred,
                }
            )
        rows.sort(key=lambda item: (-int(item["priority"]), str(item["id"])))
        return rows

    def get_spawn_position(self, team_id: str, slot_index: int, team_size: int) -> SpawnPlacement:
        normalized_team = _normalize_team_id(team_id)
        if slot_index < 0:
            raise ArenaRuntimeError(f"slot_index must be >= 0, got {slot_index}.")
        if team_size <= 0:
            raise ArenaRuntimeError(f"team_size must be positive, got {team_size}.")
        if slot_index >= team_size:
            raise ArenaRuntimeError(f"slot_index={slot_index} is outside team_size={team_size}.")

        zone = self._spawn_zone_for_team(normalized_team)
        position = self._position_for_spawn_slot(zone, slot_index, team_size)
        result = self.is_passable(position)
        if not result.passable:
            raise ArenaRuntimeError(
                f"Spawn placement for team={normalized_team} slot={slot_index} in zone={zone.id} is not passable: "
                f"{result.reason or result.blocked_by}."
            )
        return SpawnPlacement(
            team_id=normalized_team,
            slot_index=slot_index,
            position_cm=position,
            facing_deg=int(zone.facing_deg),
            source_zone_id=zone.id,
        )

    def segment_intersects_blocker(self, from_point: ArenaPointLike, to_point: ArenaPointLike) -> bool:
        return bool(self.get_blockers_for_segment(from_point, to_point))

    def get_blockers_for_segment(
        self,
        from_point: ArenaPointLike,
        to_point: ArenaPointLike,
    ) -> list[BlockingHit]:
        return segment_intersects_blocking_obstacle(self.arena_definition, from_point, to_point)

    def get_projectile_blockers_for_segment(
        self,
        from_point: ArenaPointLike,
        to_point: ArenaPointLike,
        *,
        use_vision_blocking_fallback: bool = True,
    ) -> list[BlockingHit]:
        hits = segment_intersects_tagged_obstacle(
            self.arena_definition,
            from_point,
            to_point,
            required_tag="projectile_blocking",
            reason="projectile_blocking_obstacle",
        )
        if hits or not use_vision_blocking_fallback:
            return hits
        return segment_intersects_tagged_obstacle(
            self.arena_definition,
            from_point,
            to_point,
            required_tag="vision_blocking",
            reason="vision_blocking_obstacle",
        )

    def distance_to_nearest_blocker(self, point: ArenaPointLike) -> float:
        """Return approximate cm distance from point to nearest blocking obstacle."""

        x_cm, z_cm = normalize_point(point)
        nearest: float | None = None
        blockers = [obstacle for obstacle in self.arena_definition.obstacles if "blocking" in set(obstacle.tags)]
        # Membership is a query against *all* blockers, so evaluating it once
        # preserves exact behavior and avoids an O(blockers?) nested scan.
        if blockers and point_blocked_by_obstacle(self.arena_definition, point) is not None:
            return 0.0
        for obstacle in blockers:
            min_x, max_x, min_z, max_z = obstacle.bounding_box()
            dx = max(int(min_x) - x_cm, 0, x_cm - int(max_x))
            dz = max(int(min_z) - z_cm, 0, z_cm - int(max_z))
            distance = math.sqrt(float((dx * dx) + (dz * dz)))
            nearest = distance if nearest is None else min(nearest, distance)
        return float("inf") if nearest is None else float(nearest)

    def has_line_of_sight(self, observer_position: ArenaPointLike, target_position: ArenaPointLike) -> bool:
        if not self.is_inside_bounds(observer_position) or not self.is_inside_bounds(target_position):
            return False
        return not segment_intersects_tagged_obstacle(
            self.arena_definition,
            observer_position,
            target_position,
            required_tag="vision_blocking",
            reason="vision_blocking_obstacle",
        )

    def has_melee_line_or_contact(self, attacker_position: ArenaPointLike, target_position: ArenaPointLike) -> bool:
        """Return whether a direct melee/basic contact line is not separated by a blocking obstacle."""

        if not self.is_inside_bounds(attacker_position) or not self.is_inside_bounds(target_position):
            return False
        # Compatibility guard for legacy/test snapshots that predate arena legality and may
        # spawn a combatant inside marker geometry. Runtime movement prevents entering
        # blockers, so do not let an invalid initial point suppress all combat forever.
        if not self.is_passable(attacker_position).passable or not self.is_passable(target_position).passable:
            return True
        return not segment_intersects_blocking_obstacle(
            self.arena_definition,
            attacker_position,
            target_position,
        )

    def has_projectile_line(
        self,
        source_position: ArenaPointLike,
        target_position: ArenaPointLike,
        *,
        use_vision_blocking_fallback: bool = True,
    ) -> bool:
        """Return whether a targeted projectile/direct line is clear enough for server-authoritative impact."""

        if not self.is_inside_bounds(source_position) or not self.is_inside_bounds(target_position):
            return False
        if not self.is_passable(source_position).passable or not self.is_passable(target_position).passable:
            return True
        projectile_hits = self.get_projectile_blockers_for_segment(
            source_position,
            target_position,
            use_vision_blocking_fallback=False,
        )
        if projectile_hits:
            return False
        if not use_vision_blocking_fallback:
            return True
        return self.has_line_of_sight(source_position, target_position)

    def find_path(
        self,
        start: ArenaPointLike,
        goal: ArenaPointLike,
        movement_profile: Mapping[str, Any] | None = None,
        path_options: PathfindingOptions | Mapping[str, Any] | None = None,
    ) -> PathResult:
        if self._pathfinder is None:
            self._pathfinder = ArenaPathfinder(self)
        if path_options is None:
            resolved_options = PathfindingOptions()
        elif isinstance(path_options, PathfindingOptions):
            resolved_options = path_options
        else:
            resolved_options = PathfindingOptions(**dict(path_options))
        return self._pathfinder.find_path(
            start,
            goal,
            movement_profile=movement_profile,
            options=resolved_options,
        )

    def _spawn_zone_for_team(self, normalized_team: str) -> ArenaSpawnZone:
        matches = [
            zone
            for zone in self.arena_definition.spawn_zones
            if _normalize_team_id(zone.team) == normalized_team
        ]
        matches.sort(key=lambda item: item.id)
        if not matches:
            raise ArenaRuntimeError(f"Arena {self.arena_definition.arena_id!r} has no spawn zone for team {normalized_team}.")
        return matches[0]

    def _position_for_spawn_slot(
        self,
        zone: ArenaSpawnZone,
        slot_index: int,
        team_size: int,
    ) -> dict[str, int]:
        min_x, max_x, min_z, max_z = zone.bounding_box()
        center_x = int(round((min_x + max_x) / 2.0))
        center_z = int(round((min_z + max_z) / 2.0))
        if team_size == 1:
            return {"x": center_x, "z": center_z}

        offsets = _center_out_offsets(team_size)
        spread_step = max(80, min(180, int((max_z - min_z) / max(1, team_size))))
        z_cm = center_z + offsets[slot_index] * spread_step
        x_cm = center_x
        return self.clamp_to_bounds({"x": x_cm, "z": max(min_z, min(max_z, z_cm))})


def _normalize_team_id(team_id: str) -> str:
    normalized = str(team_id).strip().lower()
    if normalized in {"a", "team_a", "teama", "0"}:
        return "a"
    if normalized in {"b", "team_b", "teamb", "1"}:
        return "b"
    raise ArenaRuntimeError(f"Unsupported arena spawn team_id={team_id!r}.")


def _center_out_offsets(team_size: int) -> list[int]:
    offsets = [0]
    distance = 1
    while len(offsets) < team_size:
        offsets.append(-distance)
        if len(offsets) >= team_size:
            break
        offsets.append(distance)
        distance += 1
    return offsets


__all__ = [
    "ArenaPointLike",
    "ArenaRuntime",
    "ArenaRuntimeError",
    "PassabilityResult",
    "PathResult",
    "PathfindingOptions",
    "SpawnPlacement",
    "ZoneMembershipResult",
]
