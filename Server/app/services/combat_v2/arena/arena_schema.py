"""Immutable Arena V2 definition schema.

This module validates the canonical arena contract only. It intentionally does
not contain runtime navigation, perception, or combat decision logic.
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ShapeType = Literal["rect", "circle", "polygon", "segment"]
ArenaUnits = Literal["cm"]


class _FrozenArenaModel(BaseModel):
    """Shared immutable Arena V2 schema base."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class ArenaBounds(_FrozenArenaModel):
    min_x: int
    max_x: int
    min_z: int
    max_z: int

    @model_validator(mode="after")
    def _validate_bounds(self) -> "ArenaBounds":
        if self.min_x >= self.max_x:
            raise ValueError("bounds.min_x must be smaller than bounds.max_x")
        if self.min_z >= self.max_z:
            raise ValueError("bounds.min_z must be smaller than bounds.max_z")
        return self


class ArenaShape(_FrozenArenaModel):
    id: str = Field(min_length=1)
    shape: ShapeType
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    min_x: int | None = None
    max_x: int | None = None
    min_z: int | None = None
    max_z: int | None = None
    center_x: int | None = None
    center_z: int | None = None
    radius: int | None = Field(default=None, gt=0)
    points: list[tuple[int, int]] | None = None
    x1: int | None = None
    z1: int | None = None
    x2: int | None = None
    z2: int | None = None
    thickness_cm: int | None = Field(default=None, gt=0)

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        normalized = [str(item).strip() for item in value if str(item).strip()]
        if len(normalized) != len(set(normalized)):
            raise ValueError("shape tags must be unique after trimming")
        return normalized

    @model_validator(mode="after")
    def _validate_shape_fields(self) -> "ArenaShape":
        if self.shape == "rect":
            missing = [
                name
                for name in ("min_x", "max_x", "min_z", "max_z")
                if getattr(self, name) is None
            ]
            if missing:
                raise ValueError(f"rect shape {self.id!r} is missing required fields: {missing}")
            if int(self.min_x) >= int(self.max_x):
                raise ValueError(f"rect shape {self.id!r} requires min_x < max_x")
            if int(self.min_z) >= int(self.max_z):
                raise ValueError(f"rect shape {self.id!r} requires min_z < max_z")
        elif self.shape == "circle":
            missing = [
                name
                for name in ("center_x", "center_z", "radius")
                if getattr(self, name) is None
            ]
            if missing:
                raise ValueError(f"circle shape {self.id!r} is missing required fields: {missing}")
        elif self.shape == "polygon":
            if self.points is None or len(self.points) < 3:
                raise ValueError(f"polygon shape {self.id!r} requires at least three points")
        elif self.shape == "segment":
            missing = [
                name
                for name in ("x1", "z1", "x2", "z2", "thickness_cm")
                if getattr(self, name) is None
            ]
            if missing:
                raise ValueError(f"segment shape {self.id!r} is missing required fields: {missing}")
            if int(self.x1) == int(self.x2) and int(self.z1) == int(self.z2):
                raise ValueError(f"segment shape {self.id!r} must have distinct endpoints")
        return self

    def bounding_box(self) -> tuple[int, int, int, int]:
        """Return (min_x, max_x, min_z, max_z) for bounds validation."""

        if self.shape == "rect":
            return int(self.min_x), int(self.max_x), int(self.min_z), int(self.max_z)
        if self.shape == "circle":
            return (
                int(self.center_x) - int(self.radius),
                int(self.center_x) + int(self.radius),
                int(self.center_z) - int(self.radius),
                int(self.center_z) + int(self.radius),
            )
        if self.shape == "polygon":
            xs = [int(point[0]) for point in self.points or []]
            zs = [int(point[1]) for point in self.points or []]
            return min(xs), max(xs), min(zs), max(zs)
        half_thickness = int((int(self.thickness_cm or 0) + 1) // 2)
        return (
            min(int(self.x1), int(self.x2)) - half_thickness,
            max(int(self.x1), int(self.x2)) + half_thickness,
            min(int(self.z1), int(self.z2)) - half_thickness,
            max(int(self.z1), int(self.z2)) + half_thickness,
        )


class ArenaSpawnZone(ArenaShape):
    team: Literal["A", "B", "a", "b"]
    facing_deg: int = Field(ge=0, le=359)
    slot_order: str = Field(default="center_out", min_length=1)


class ArenaObstacle(ArenaShape):
    pass


class ArenaTerrainZone(ArenaShape):
    movement_cost_multiplier: float = Field(default=1.0, gt=0.0)

    @field_validator("movement_cost_multiplier")
    @classmethod
    def _finite_movement_cost(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("movement_cost_multiplier must be finite")
        return value


class ArenaCoverZone(ArenaShape):
    cover_type: str = Field(default="light", min_length=1)


class ArenaElevationZone(ArenaShape):
    elevation_cm: int = 0


class ArenaWaterZone(ArenaShape):
    depth_cm: int = Field(default=25, ge=0)
    movement_cost_multiplier: float = Field(default=1.35, gt=0.0)

    @field_validator("movement_cost_multiplier")
    @classmethod
    def _finite_movement_cost(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("movement_cost_multiplier must be finite")
        return value


class ArenaHazardZone(ArenaShape):
    hazard_type: str = Field(min_length=1)
    tick_interval: int = Field(default=5, ge=1)
    damage: int = Field(default=0, ge=0)
    damage_type: str = Field(default="environment", min_length=1)
    starts_on_enter: bool = False
    first_tick_delay: int | None = Field(default=None, ge=0)


class ArenaJumpableBarrier(ArenaShape):
    difficulty: int = Field(default=1, ge=1)
    stamina_cost: int = Field(default=0, ge=0)


class ArenaSearchWaypoint(ArenaShape):
    priority: int = 0
    radius_cm: int = Field(default=150, gt=0)
    team_preference: Literal["A", "B", "a", "b"] | None = None


class ArenaDefinition(_FrozenArenaModel):
    arena_id: str = Field(min_length=1)
    arena_version: Literal[1]
    checksum: str = Field(min_length=1)
    units: ArenaUnits
    bounds: ArenaBounds
    spawn_zones: list[ArenaSpawnZone] = Field(default_factory=list)
    obstacles: list[ArenaObstacle] = Field(default_factory=list)
    terrain_zones: list[ArenaTerrainZone] = Field(default_factory=list)
    cover_zones: list[ArenaCoverZone] = Field(default_factory=list)
    elevation_zones: list[ArenaElevationZone] = Field(default_factory=list)
    water_zones: list[ArenaWaterZone] = Field(default_factory=list)
    hazard_zones: list[ArenaHazardZone] = Field(default_factory=list)
    jumpable_barriers: list[ArenaJumpableBarrier] = Field(default_factory=list)
    search_waypoints: list[ArenaSearchWaypoint] = Field(default_factory=list)
    client_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("checksum")
    @classmethod
    def _validate_checksum_format(cls, value: str) -> str:
        text = value.strip()
        if not text.startswith("sha256:"):
            raise ValueError("checksum must use format sha256:<hash>")
        digest = text.removeprefix("sha256:")
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("checksum must contain a lowercase 64-character sha256 hex digest")
        return text

    @model_validator(mode="after")
    def _validate_definition(self) -> "ArenaDefinition":
        self._validate_unique_ids()
        self._validate_shapes_inside_bounds("spawn_zones", self.spawn_zones, required_inside=True)
        self._validate_shapes_inside_bounds("obstacles", self.obstacles, required_inside=True)
        self._validate_shapes_inside_bounds("terrain_zones", self.terrain_zones, required_inside=True)
        self._validate_shapes_inside_bounds("cover_zones", self.cover_zones, required_inside=True)
        self._validate_shapes_inside_bounds("elevation_zones", self.elevation_zones, required_inside=True)
        self._validate_shapes_inside_bounds("water_zones", self.water_zones, required_inside=True)
        self._validate_shapes_inside_bounds("hazard_zones", self.hazard_zones, required_inside=True)
        self._validate_shapes_inside_bounds("jumpable_barriers", self.jumpable_barriers, required_inside=True)
        self._validate_shapes_inside_bounds("search_waypoints", self.search_waypoints, required_inside=True)
        self._validate_spawn_blocker_separation()
        return self

    def _validate_spawn_blocker_separation(self) -> None:
        blockers = [obstacle for obstacle in self.obstacles if "blocking" in obstacle.tags]
        for spawn in self.spawn_zones:
            spawn_box = spawn.bounding_box()
            for blocker in blockers:
                blocker_box = blocker.bounding_box()
                if _boxes_overlap(spawn_box, blocker_box):
                    raise ValueError(
                        f"spawn_zones.{spawn.id} overlaps blocking obstacle {blocker.id!r}"
                    )

    def _validate_unique_ids(self) -> None:
        seen: set[str] = set()
        for group_name, shapes in self._shape_groups():
            for shape in shapes:
                if shape.id in seen:
                    raise ValueError(f"duplicate arena shape id {shape.id!r} in {group_name}")
                seen.add(shape.id)

    def _validate_shapes_inside_bounds(
        self,
        group_name: str,
        shapes: list[ArenaShape],
        *,
        required_inside: bool,
    ) -> None:
        if not required_inside:
            return
        for shape in shapes:
            min_x, max_x, min_z, max_z = shape.bounding_box()
            if (
                min_x < self.bounds.min_x
                or max_x > self.bounds.max_x
                or min_z < self.bounds.min_z
                or max_z > self.bounds.max_z
            ):
                raise ValueError(
                    f"{group_name}.{shape.id} is outside arena bounds "
                    f"({self.bounds.min_x},{self.bounds.max_x},{self.bounds.min_z},{self.bounds.max_z})"
                )

    def _shape_groups(self) -> list[tuple[str, list[ArenaShape]]]:
        return [
            ("spawn_zones", list(self.spawn_zones)),
            ("obstacles", list(self.obstacles)),
            ("terrain_zones", list(self.terrain_zones)),
            ("cover_zones", list(self.cover_zones)),
            ("elevation_zones", list(self.elevation_zones)),
            ("water_zones", list(self.water_zones)),
            ("hazard_zones", list(self.hazard_zones)),
            ("jumpable_barriers", list(self.jumpable_barriers)),
            ("search_waypoints", list(self.search_waypoints)),
        ]


def _boxes_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[0] <= b[1] and a[1] >= b[0] and a[2] <= b[3] and a[3] >= b[2]


__all__ = [
    "ArenaBounds",
    "ArenaCoverZone",
    "ArenaDefinition",
    "ArenaElevationZone",
    "ArenaHazardZone",
    "ArenaJumpableBarrier",
    "ArenaObstacle",
    "ArenaSearchWaypoint",
    "ArenaShape",
    "ArenaSpawnZone",
    "ArenaTerrainZone",
    "ArenaWaterZone",
]
