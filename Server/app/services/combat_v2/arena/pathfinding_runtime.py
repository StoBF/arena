"""Deterministic grid A* pathfinding for Arena V2."""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any, Mapping

from app.services.combat_v2.arena.terrain_runtime import normalize_point


@dataclass(frozen=True, order=True, slots=True)
class GridCoord:
    x: int
    z: int


@dataclass(frozen=True, slots=True)
class PathWaypoint:
    index: int
    position_cm: dict[str, int]
    grid_cell: GridCoord


@dataclass(frozen=True, slots=True)
class PathResult:
    found: bool
    waypoints: list[PathWaypoint] = field(default_factory=list)
    total_cost: int = 0
    start_cell: GridCoord | None = None
    goal_cell: GridCoord | None = None
    fallback_used: bool = False
    failure_reason: str | None = None


@dataclass(frozen=True, slots=True)
class PathfindingOptions:
    avoid_hazards: bool = True
    hazard_cost_weight: int = 100
    allow_diagonal: bool = True
    max_nearest_goal_search_radius_cells: int = 6


class ArenaPathfinder:
    """Deterministic square-grid pathfinder over an ArenaRuntime."""

    cell_size_cm = 100

    def __init__(self, arena_runtime: Any, *, cell_size_cm: int = 100) -> None:
        self.arena_runtime = arena_runtime
        self.cell_size_cm = max(1, int(cell_size_cm))
        bounds = arena_runtime.get_bounds()
        self.min_x = int(bounds.min_x)
        self.max_x = int(bounds.max_x)
        self.min_z = int(bounds.min_z)
        self.max_z = int(bounds.max_z)
        self.width_cells = ((self.max_x - self.min_x) // self.cell_size_cm) + 1
        self.depth_cells = ((self.max_z - self.min_z) // self.cell_size_cm) + 1

    def world_to_cell(self, point: Any) -> GridCoord:
        x_cm, z_cm = normalize_point(point)
        x_index = int(round((x_cm - self.min_x) / float(self.cell_size_cm)))
        z_index = int(round((z_cm - self.min_z) / float(self.cell_size_cm)))
        return GridCoord(
            x=max(0, min(self.width_cells - 1, x_index)),
            z=max(0, min(self.depth_cells - 1, z_index)),
        )

    def cell_to_world(self, cell: GridCoord) -> dict[str, int]:
        return {
            "x": self.min_x + int(cell.x) * self.cell_size_cm,
            "z": self.min_z + int(cell.z) * self.cell_size_cm,
        }

    def is_cell_passable(self, cell: GridCoord, movement_profile: Mapping[str, Any] | None = None) -> bool:
        if not self._cell_in_grid(cell):
            return False
        return bool(self.arena_runtime.is_passable(self.cell_to_world(cell), movement_profile).passable)

    def nearest_passable_cell(
        self,
        cell: GridCoord,
        *,
        radius_cells: int,
        movement_profile: Mapping[str, Any] | None = None,
    ) -> GridCoord | None:
        if self.is_cell_passable(cell, movement_profile):
            return cell
        max_radius = max(0, int(radius_cells))
        for radius in range(1, max_radius + 1):
            candidates: list[GridCoord] = []
            for dz in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    if max(abs(dx), abs(dz)) != radius:
                        continue
                    candidate = GridCoord(cell.x + dx, cell.z + dz)
                    if self._cell_in_grid(candidate):
                        candidates.append(candidate)
            for candidate in sorted(candidates, key=lambda item: (item.z, item.x)):
                if self.is_cell_passable(candidate, movement_profile):
                    return candidate
        return None

    def find_path(
        self,
        start: Any,
        goal: Any,
        *,
        movement_profile: Mapping[str, Any] | None = None,
        options: PathfindingOptions | None = None,
    ) -> PathResult:
        resolved_options = options or PathfindingOptions()
        raw_start = self.world_to_cell(start)
        raw_goal = self.world_to_cell(goal)
        start_cell = self.nearest_passable_cell(
            raw_start,
            radius_cells=resolved_options.max_nearest_goal_search_radius_cells,
            movement_profile=movement_profile,
        )
        if start_cell is None:
            return PathResult(
                found=False,
                start_cell=raw_start,
                goal_cell=raw_goal,
                failure_reason="no_passable_start_cell",
            )
        goal_cell = self.nearest_passable_cell(
            raw_goal,
            radius_cells=resolved_options.max_nearest_goal_search_radius_cells,
            movement_profile=movement_profile,
        )
        if goal_cell is None:
            return PathResult(
                found=False,
                start_cell=start_cell,
                goal_cell=raw_goal,
                fallback_used=start_cell != raw_start,
                failure_reason="no_passable_goal_cell",
            )
        if start_cell == goal_cell:
            return PathResult(
                found=True,
                waypoints=[self._waypoint(0, start_cell)],
                total_cost=0,
                start_cell=start_cell,
                goal_cell=goal_cell,
                fallback_used=start_cell != raw_start or goal_cell != raw_goal,
            )

        came_from: dict[GridCoord, GridCoord] = {}
        g_cost: dict[GridCoord, int] = {start_cell: 0}
        open_heap: list[tuple[int, int, int, int, int, int, GridCoord]] = []
        insertion_index = 0
        heapq.heappush(open_heap, self._priority_tuple(start_cell, goal_cell, 0, 0, insertion_index))
        closed: set[GridCoord] = set()

        while open_heap:
            _, _, _, _, _, _, current = heapq.heappop(open_heap)
            if current in closed:
                continue
            if current == goal_cell:
                return self._build_result(
                    start_cell=start_cell,
                    raw_start=raw_start,
                    goal_cell=goal_cell,
                    raw_goal=raw_goal,
                    came_from=came_from,
                    total_cost=g_cost[current],
                )
            closed.add(current)
            for neighbor, base_cost in self._neighbors(current, resolved_options):
                if neighbor in closed or not self.is_cell_passable(neighbor, movement_profile):
                    continue
                terrain_cost = self._terrain_cost_for_cell(neighbor, movement_profile)
                hazard_cost = self._hazard_cost_for_cell(neighbor, resolved_options, movement_profile)
                step_cost = int(round(float(base_cost) * terrain_cost)) + hazard_cost
                tentative = g_cost[current] + max(1, step_cost)
                if tentative >= g_cost.get(neighbor, 1_000_000_000):
                    continue
                came_from[neighbor] = current
                g_cost[neighbor] = tentative
                insertion_index += 1
                heapq.heappush(
                    open_heap,
                    self._priority_tuple(
                        neighbor,
                        goal_cell,
                        tentative,
                        hazard_cost,
                        insertion_index,
                    ),
                )

        return PathResult(
            found=False,
            start_cell=start_cell,
            goal_cell=goal_cell,
            fallback_used=start_cell != raw_start or goal_cell != raw_goal,
            failure_reason="path_not_found",
        )

    def _build_result(
        self,
        *,
        start_cell: GridCoord,
        raw_start: GridCoord,
        goal_cell: GridCoord,
        raw_goal: GridCoord,
        came_from: dict[GridCoord, GridCoord],
        total_cost: int,
    ) -> PathResult:
        cells = [goal_cell]
        current = goal_cell
        while current != start_cell:
            current = came_from[current]
            cells.append(current)
        cells.reverse()
        return PathResult(
            found=True,
            waypoints=[self._waypoint(index, cell) for index, cell in enumerate(cells)],
            total_cost=int(total_cost),
            start_cell=start_cell,
            goal_cell=goal_cell,
            fallback_used=start_cell != raw_start or goal_cell != raw_goal,
        )

    def _waypoint(self, index: int, cell: GridCoord) -> PathWaypoint:
        return PathWaypoint(index=int(index), position_cm=self.cell_to_world(cell), grid_cell=cell)

    def _priority_tuple(
        self,
        cell: GridCoord,
        goal: GridCoord,
        g_cost: int,
        hazard_cost: int,
        insertion_index: int,
    ) -> tuple[int, int, int, int, int, int, GridCoord]:
        h_cost = self._heuristic(cell, goal)
        f_cost = int(g_cost) + h_cost
        return (f_cost, h_cost, int(hazard_cost), cell.z, cell.x, insertion_index, cell)

    def _heuristic(self, cell: GridCoord, goal: GridCoord) -> int:
        dx = abs(cell.x - goal.x)
        dz = abs(cell.z - goal.z)
        diagonal = min(dx, dz)
        cardinal = max(dx, dz) - diagonal
        return diagonal * 141 + cardinal * 100

    def _neighbors(self, cell: GridCoord, options: PathfindingOptions) -> list[tuple[GridCoord, int]]:
        cardinal = [
            (0, -1, 100),
            (1, 0, 100),
            (0, 1, 100),
            (-1, 0, 100),
        ]
        diagonal = [
            (1, -1, 141),
            (1, 1, 141),
            (-1, 1, 141),
            (-1, -1, 141),
        ]
        offsets = cardinal + (diagonal if options.allow_diagonal else [])
        out: list[tuple[GridCoord, int]] = []
        for dx, dz, cost in offsets:
            candidate = GridCoord(cell.x + dx, cell.z + dz)
            if self._cell_in_grid(candidate):
                out.append((candidate, cost))
        return out

    def _terrain_cost_for_cell(self, cell: GridCoord, movement_profile: Mapping[str, Any] | None) -> float:
        return float(self.arena_runtime.is_passable(self.cell_to_world(cell), movement_profile).movement_cost_multiplier)

    def _hazard_cost_for_cell(
        self,
        cell: GridCoord,
        options: PathfindingOptions,
        movement_profile: Mapping[str, Any] | None,
    ) -> int:
        if not options.avoid_hazards:
            return 0
        passability = self.arena_runtime.is_passable(self.cell_to_world(cell), movement_profile)
        hazard_risk = float(passability.hazard_risk)
        tags = _profile_tags(movement_profile)
        if hazard_risk > 0.0 and tags.intersection({"hazard_immune", "environment_immune", "flying"}):
            hazard_risk = 0.0
        elif hazard_risk > 0.0 and "fire" in passability.terrain_tags and tags.intersection({"fire_immune", "immune.fire"}):
            hazard_risk = 0.0
        return int(round(hazard_risk * float(options.hazard_cost_weight)))

    def _cell_in_grid(self, cell: GridCoord) -> bool:
        return 0 <= int(cell.x) < self.width_cells and 0 <= int(cell.z) < self.depth_cells


__all__ = [
    "ArenaPathfinder",
    "GridCoord",
    "PathResult",
    "PathWaypoint",
    "PathfindingOptions",
]


def _profile_tags(movement_profile: Mapping[str, Any] | None) -> set[str]:
    if movement_profile is None:
        return set()
    raw_tags = movement_profile.get("tags", ())
    if not isinstance(raw_tags, (list, tuple, set, frozenset)):
        return set()
    return {str(tag).strip().lower() for tag in raw_tags if str(tag).strip()}
