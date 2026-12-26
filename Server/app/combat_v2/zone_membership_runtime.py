"""Deterministic terrain and arena zone membership tracking for Combat V2."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.arena.arena_schema import ArenaDefinition, ArenaShape
from app.services.combat_v2.arena.arena_runtime import ZoneMembershipResult
from app.services.combat_v2.hazard_runtime import sync_hazard_schedules_for_combatant
from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext


@dataclass(frozen=True, slots=True)
class _ZoneTypeSpec:
    zone_type: str
    runtime_field: str
    membership_field: str
    definition_field: str


_ZONE_TYPE_ORDER: tuple[_ZoneTypeSpec, ...] = (
    _ZoneTypeSpec("terrain", "current_terrain_zone_ids", "terrain_zone_ids", "terrain_zones"),
    _ZoneTypeSpec("water", "current_water_zone_ids", "water_zone_ids", "water_zones"),
    _ZoneTypeSpec("hazard", "current_hazard_zone_ids", "hazard_zone_ids", "hazard_zones"),
    _ZoneTypeSpec("elevation", "current_elevation_zone_ids", "elevation_zone_ids", "elevation_zones"),
    _ZoneTypeSpec("cover", "current_cover_zone_ids", "cover_zone_ids", "cover_zones"),
)


def initialize_zone_memberships(context: SimulationContext) -> None:
    """Populate current zone membership state without emitting replay events."""

    if context.arena_runtime is None:
        return
    for combatant in context.combatants_by_id.values():
        memberships = context.arena_runtime.get_zone_memberships_at(_position(combatant))
        _set_memberships(combatant, memberships)


def update_zone_memberships(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    current_tick: int | None = None,
) -> None:
    """Compare current position with stored memberships and emit transition events."""

    if context.arena_runtime is None or context.emitter is None:
        return
    memberships = context.arena_runtime.get_zone_memberships_at(_position(combatant))
    zone_tags = _zone_tags_by_id(context.arena_runtime.arena_definition)
    tick = int(context.current_tick if current_tick is None else current_tick)
    position = _position(combatant)

    entered: list[tuple[_ZoneTypeSpec, str]] = []
    exited: list[tuple[_ZoneTypeSpec, str]] = []
    hazard_entered: list[str] = []
    hazard_exited: list[str] = []
    for spec in _ZONE_TYPE_ORDER:
        previous = set(str(zone_id) for zone_id in getattr(combatant, spec.runtime_field))
        current = set(str(zone_id) for zone_id in getattr(memberships, spec.membership_field))
        entered_ids = sorted(current - previous)
        exited_ids = sorted(previous - current)
        entered.extend((spec, zone_id) for zone_id in entered_ids)
        exited.extend((spec, zone_id) for zone_id in exited_ids)
        if spec.zone_type == "hazard":
            hazard_entered = list(entered_ids)
            hazard_exited = list(exited_ids)

    for spec, zone_id in entered:
        _emit_zone_event(
            context=context,
            combatant=combatant,
            tick=tick,
            event_type=CombatV2EventType.TERRAIN_ENTERED,
            zone_type=spec.zone_type,
            zone_id=zone_id,
            tags=zone_tags.get(zone_id, ()),
            position=position,
        )
    for spec, zone_id in exited:
        _emit_zone_event(
            context=context,
            combatant=combatant,
            tick=tick,
            event_type=CombatV2EventType.TERRAIN_EXITED,
            zone_type=spec.zone_type,
            zone_id=zone_id,
            tags=zone_tags.get(zone_id, ()),
            position=position,
        )

    _set_memberships(combatant, memberships)
    sync_hazard_schedules_for_combatant(
        context=context,
        combatant=combatant,
        entered_zone_ids=hazard_entered,
        exited_zone_ids=hazard_exited,
        current_tick=tick,
    )


def _emit_zone_event(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    tick: int,
    event_type: CombatV2EventType,
    zone_type: str,
    zone_id: str,
    tags: Iterable[str],
    position: dict[str, int],
) -> None:
    context.emitter.emit(
        tick=tick,
        phase=context.current_phase,
        event_type=event_type,
        actor=combatant,
        position_x_cm=int(position["x"]),
        position_z_cm=int(position["z"]),
        facing_deg=int(combatant.facing_deg),
        payload={
            "zone_id": zone_id,
            "zone_type": zone_type,
            "tags": sorted(str(tag) for tag in tags),
            "position": {"x": int(position["x"]), "z": int(position["z"])},
        },
        importance=6,
        cinematic_tags=["terrain", zone_type],
        presentation_hints={"zone_type": zone_type, "zone_id": zone_id},
    )


def _set_memberships(combatant: CombatantRuntime, memberships: ZoneMembershipResult) -> None:
    for spec in _ZONE_TYPE_ORDER:
        setattr(
            combatant,
            spec.runtime_field,
            sorted(str(zone_id) for zone_id in getattr(memberships, spec.membership_field)),
        )


def _zone_tags_by_id(arena_definition: ArenaDefinition) -> dict[str, tuple[str, ...]]:
    tags: dict[str, tuple[str, ...]] = {}
    for spec in _ZONE_TYPE_ORDER:
        for zone in getattr(arena_definition, spec.definition_field):
            shape = zone if isinstance(zone, ArenaShape) else None
            if shape is not None:
                tags[str(shape.id)] = tuple(sorted(str(tag) for tag in shape.tags))
    return tags


def _position(combatant: CombatantRuntime) -> dict[str, int]:
    return {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)}


__all__ = [
    "initialize_zone_memberships",
    "update_zone_memberships",
]
