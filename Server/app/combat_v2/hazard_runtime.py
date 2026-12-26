"""Server-authoritative hazard damage ticks for Arena V2."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from dataclasses import dataclass

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.arena.arena_schema import ArenaHazardZone
from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext


DEFAULT_HAZARD_TICK_INTERVAL = 10


@dataclass(frozen=True, slots=True)
class HazardDamageResult:
    combatant_id: str
    zone_id: str
    amount: int
    killed: bool
    resisted: bool


def initialize_hazard_schedules(context: SimulationContext) -> None:
    """Schedule initial hazard ticks for combatants already standing in hazards."""

    for combatant in context.combatants_by_id.values():
        sync_hazard_schedules_for_combatant(
            context=context,
            combatant=combatant,
            entered_zone_ids=combatant.current_hazard_zone_ids,
            exited_zone_ids=(),
            current_tick=context.current_tick,
        )


def sync_hazard_schedules_for_combatant(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    entered_zone_ids: list[str] | tuple[str, ...],
    exited_zone_ids: list[str] | tuple[str, ...],
    current_tick: int,
) -> None:
    """Apply membership transitions to per-combatant hazard tick schedules."""

    for zone_id in sorted(str(zone_id) for zone_id in exited_zone_ids):
        combatant.hazard_next_tick_by_zone_id.pop(zone_id, None)
    for zone_id in sorted(str(zone_id) for zone_id in entered_zone_ids):
        zone = _hazard_zone(context, zone_id)
        if zone is None:
            continue
        combatant.hazard_next_tick_by_zone_id[zone_id] = int(current_tick) + _first_tick_delay(zone)


@causal_producer
def resolve_hazard_ticks(
    *,
    context: SimulationContext,
    current_tick: int,
) -> list[HazardDamageResult]:
    """Apply due hazard damage ticks and emit replay-safe HAZARD_DAMAGE events."""

    if context.arena_runtime is None or context.emitter is None:
        return []

    results: list[HazardDamageResult] = []
    for combatant_id in context.ordered_combatant_ids:
        combatant = context.combatants_by_id[combatant_id]
        if combatant.state == "dead" or int(combatant.hp) <= 0:
            continue
        active_hazards = set(str(zone_id) for zone_id in combatant.current_hazard_zone_ids)
        for zone_id in sorted(list(combatant.hazard_next_tick_by_zone_id)):
            if zone_id not in active_hazards:
                combatant.hazard_next_tick_by_zone_id.pop(zone_id, None)
                continue
            next_tick = int(combatant.hazard_next_tick_by_zone_id[zone_id])
            if int(current_tick) < next_tick:
                continue
            zone = _hazard_zone(context, zone_id)
            if zone is None:
                combatant.hazard_next_tick_by_zone_id.pop(zone_id, None)
                continue
            result = _apply_hazard_damage(
                context=context,
                combatant=combatant,
                zone=zone,
                current_tick=int(current_tick),
            )
            results.append(result)
            combatant.hazard_next_tick_by_zone_id[zone_id] = next_tick + _tick_interval(zone)
            if result.killed:
                break
    return results


@causal_producer
def _apply_hazard_damage(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    zone: ArenaHazardZone,
    current_tick: int,
) -> HazardDamageResult:
    resisted = _is_immune(combatant, zone)
    amount = 0 if resisted else max(0, int(zone.damage))
    from app.services.combat_v2 import precision_runtime as precision
    if precision.active(context):
        precision.pre_contact(context,None,combatant,amount,raw=amount,kind='environment',effect=zone.id)
    if amount > 0:
        combatant.hp = max(0, int(combatant.hp) - amount)
        combatant.damage_taken += amount
    killed = amount > 0 and int(combatant.hp) <= 0
    position = {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)}
    # W supplies the victim identity already required by the strict replay
    # payload contract. Earlier capability chains retain their original bytes.
    from app.services.combat_v2.efficient_contract import active as efficient_active
    identity_payload = {}
    trace = getattr(getattr(context, "precision_evidence", None), "producer_trace", None)
    if trace is not None and efficient_active(trace.initial):
        identity_payload["target_id"] = combatant.snapshot.combatant_id
    context.emitter.emit(
        tick=current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.HAZARD_DAMAGE,
        actor=combatant,
        position_x_cm=position["x"],
        position_z_cm=position["z"],
        facing_deg=int(combatant.facing_deg),
        payload={
            **identity_payload,
            "zone_id": zone.id,
            "hazard_type": str(zone.hazard_type),
            "damage_type": str(zone.damage_type),
            "amount": amount,
            "remaining_hp": int(combatant.hp),
            "position": position,
            "resisted": bool(resisted),
            "tags": sorted(str(tag) for tag in zone.tags),
        },
        importance=35 if amount > 0 else 8,
        cinematic_tags=["hazard_damage", str(zone.hazard_type)],
        presentation_hints={
            "animation_hint": "hit_react" if amount > 0 else "idle",
            "damage_type": str(zone.damage_type),
            "zone_id": zone.id,
        },
    )
    if amount > 0:
        from app.services.combat_v2.vault_warden_defense_v2 import sync_after_damage
        sync_after_damage(context, combatant)
    return HazardDamageResult(
        combatant_id=combatant.snapshot.combatant_id,
        zone_id=zone.id,
        amount=amount,
        killed=killed,
        resisted=resisted,
    )


def _hazard_zone(context: SimulationContext, zone_id: str) -> ArenaHazardZone | None:
    if context.arena_runtime is None:
        return None
    for zone in context.arena_runtime.arena_definition.hazard_zones:
        if zone.id == zone_id:
            return zone
    return None


def _tick_interval(zone: ArenaHazardZone) -> int:
    return max(1, int(zone.tick_interval or DEFAULT_HAZARD_TICK_INTERVAL))


def _first_tick_delay(zone: ArenaHazardZone) -> int:
    if bool(zone.starts_on_enter):
        return 0
    if zone.first_tick_delay is not None:
        return max(0, int(zone.first_tick_delay))
    return _tick_interval(zone)


def _is_immune(combatant: CombatantRuntime, zone: ArenaHazardZone) -> bool:
    tags = {str(tag).strip().lower() for tag in combatant.snapshot.tag_codes}
    hazard_type = str(zone.hazard_type).strip().lower()
    if tags.intersection({"hazard_immune", "environment_immune"}):
        return True
    if hazard_type and f"{hazard_type}_immune" in tags:
        return True
    if hazard_type and f"immune.{hazard_type}" in tags:
        return True
    return False


__all__ = [
    "HazardDamageResult",
    "initialize_hazard_schedules",
    "resolve_hazard_ticks",
    "sync_hazard_schedules_for_combatant",
]
