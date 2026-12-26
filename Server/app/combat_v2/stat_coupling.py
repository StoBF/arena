"""Deterministic Combat V2 baseline stat coupling (production).

All formulas are integer-first, capped, and stable across replays.
See ``Server/docs/runtime_contract_snapshot.md`` appendix *Combat V2 canonical stat coupling*.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2 import stat_formulas

# --- Move speed (speed + agility, conservative pacing) ----------------------
MOVE_SPEED_BASE_CM_PER_TICK = 18
MOVE_SPEED_MIN_CM_PER_TICK = stat_formulas.MOVE_SPEED_MIN_CM_PER_TICK
MOVE_SPEED_MAX_CM_PER_TICK = stat_formulas.MOVE_SPEED_MAX_CM_PER_TICK
BASIC_MELEE_ATTACK_RANGE_CM = stat_formulas.BASIC_MELEE_ATTACK_RANGE_CM
MELEE_ENGAGE_SAFETY_MARGIN_CM = stat_formulas.MELEE_ENGAGE_SAFETY_MARGIN_CM
MELEE_ENGAGE_DISTANCE_CM = stat_formulas.MELEE_ENGAGE_DISTANCE_CM


def compute_move_speed_cm_per_tick(*, speed_total: int, agility_total: int) -> int:
    """Return movement speed in cm/tick from speed+agility with conservative caps."""

    return stat_formulas.compute_move_speed_cm_per_tick(
        speed_total=int(speed_total),
        agility_total=int(agility_total),
    )


# --- Attack power (stamina-compressed to avoid overly short TTK) -----------
ATTACK_POWER_BASE = 2
ATTACK_POWER_STAMINA_DIVISOR = 12
ATTACK_POWER_MIN = 3
ATTACK_POWER_MAX = 48


def compute_attack_power(*, stamina_total: int) -> int:
    """Return base attack power from stamina with compressed scaling for healthier TTK."""

    return stat_formulas.compute_attack_power(stamina_total=int(stamina_total))


# --- Basic attack interval (role baseline + speed/agility) -----------------
_ROLE_ATTACK_INTERVAL_TICKS: dict[str, int] = {
    "VANGUARD": 18,
    "STRIKER": 16,
    "CONTROLLER": 18,
    "SUPPORT": 19,
    "TRANSFER": 17,
}
BASIC_ATTACK_INTERVAL_MIN_TICKS = stat_formulas.BASIC_ATTACK_INTERVAL_MIN_TICKS
BASIC_ATTACK_INTERVAL_MAX_TICKS = stat_formulas.BASIC_ATTACK_INTERVAL_MAX_TICKS
BASIC_ATTACK_STAT_DIVISOR = 12


def compute_basic_attack_interval_ticks(
    *,
    primary_role: str,
    speed_total: int,
    agility_total: int,
) -> int:
    """Return ticks between basic attacks (higher stats → lower interval, within caps)."""

    return stat_formulas.compute_basic_attack_interval_ticks(
        primary_role=primary_role,
        speed_total=int(speed_total),
        agility_total=int(agility_total),
    )


# --- Cast time (metadata baseline − agility/willpower, hard floor) ----------
CAST_TIME_STAT_DIVISOR = 24
CAST_TIME_REDUCTION_CAP_TICKS = 3
CAST_TIME_ABSOLUTE_MIN_POSITIVE_TICKS = 1


def effective_cast_time_ticks(
    *,
    baseline_ticks: int,
    snapshot: CombatantSnapshot,
    metadata: Mapping[str, Any] | None = None,
) -> int:
    """Return cast length in ticks after stat reduction (instant stays instant)."""

    return stat_formulas.compute_cast_time_ticks(
        int(baseline_ticks),
        snapshot,
        skill_metadata=metadata,
    )


# --- Projectile travel speed (metadata baseline + agility/willpower cap) --
PROJECTILE_SPEED_STAT_DIVISOR = 40
PROJECTILE_SPEED_BONUS_CAP_CM = 4


def effective_projectile_speed_cm_per_tick(
    *,
    baseline_speed: int,
    snapshot: CombatantSnapshot,
    metadata: Mapping[str, Any] | None = None,
) -> int:
    """Return effective projectile speed (cm/tick) with capped stat bonus."""

    resolved_metadata = dict(metadata or {})
    if metadata is None:
        resolved_metadata["projectile_speed_stat_scaling"] = True
    return stat_formulas.compute_projectile_speed_cm_per_tick(
        int(baseline_speed),
        snapshot,
        skill_metadata=resolved_metadata,
    )


# --- Periodic DoT mitigation -------------------------------------------------
_MAX_ARMOR_EFFICIENCY = 0.9
PERIODIC_ARMOR_EFFICIENCY_WEIGHT = 0.55
PERIODIC_DEFENSE_DIVISOR = 3


def periodic_true_damage_from_payload(payload: Mapping[str, Any]) -> bool:
    """Return whether periodic damage bypasses mitigation (explicit opt-in only)."""

    if bool(payload.get("true_damage")) or bool(payload.get("true_damage_periodic")):
        return True
    mitigation = payload.get("mitigation")
    if isinstance(mitigation, str) and mitigation.strip().lower() in {"none", "true_damage", "true"}:
        return True
    return False


def mitigate_periodic_damage(
    raw_amount: int,
    *,
    target: CombatantSnapshot,
    true_damage: bool,
) -> int:
    """Apply capped armor/defense mitigation to periodic damage (deterministic, min 1)."""

    raw = max(1, int(round(float(raw_amount))))
    if true_damage:
        return raw
    armor = max(0.0, min(_MAX_ARMOR_EFFICIENCY, float(target.armor_efficiency)))
    factor = 1.0 - armor * PERIODIC_ARMOR_EFFICIENCY_WEIGHT
    after_armor = max(0, int(round(float(raw) * factor)))
    defense_block = max(0, int(target.defense_base) // PERIODIC_DEFENSE_DIVISOR)
    return max(1, after_armor - defense_block)


# --- Vision range (build-time snapshot field) ------------------------------
VISION_RANGE_CM_PER_VISION_POINT = 55
VISION_RANGE_CM_FLOOR = 150


def compute_vision_range_cm(*, vision_base: int, vision_bonus: int) -> int:
    """Return maximum sight radius in cm for requires_vision checks."""

    total_vision = max(0, int(vision_base)) + max(0, int(vision_bonus))
    return max(VISION_RANGE_CM_FLOOR, total_vision * VISION_RANGE_CM_PER_VISION_POINT)


def distance_cm_between_snapshots(a: CombatantSnapshot, b: CombatantSnapshot) -> int:
    """Planar distance using spawn positions (combat uses runtime positions separately)."""

    return _distance_cm_points(
        int(a.spawn_x_cm),
        int(a.spawn_z_cm),
        int(b.spawn_x_cm),
        int(b.spawn_z_cm),
    )


def distance_cm_runtime(
    *,
    ax_cm: int,
    az_cm: int,
    bx_cm: int,
    bz_cm: int,
) -> int:
    return _distance_cm_points(int(ax_cm), int(az_cm), int(bx_cm), int(bz_cm))


def _distance_cm_points(x0: int, z0: int, x1: int, z1: int) -> int:
    dx = int(x1) - int(x0)
    dz = int(z1) - int(z0)
    return int(round(math.sqrt(float(dx * dx + dz * dz))))


def caster_has_line_of_sight(
    *,
    caster_x_cm: int,
    caster_z_cm: int,
    target_x_cm: int,
    target_z_cm: int,
    vision_range_cm: int,
) -> bool:
    """Deterministic vision check: in-range on distance only (no occlusion)."""

    dist = distance_cm_runtime(
        ax_cm=caster_x_cm,
        az_cm=caster_z_cm,
        bx_cm=target_x_cm,
        bz_cm=target_z_cm,
    )
    return dist <= max(0, int(vision_range_cm))


def effective_combat_stats_payload(*, snapshot: CombatantSnapshot) -> dict[str, Any]:
    """Structured payload fragment for EFFECTIVE_COMBAT_STATS (debug / telemetry)."""

    return {
        "combatant_id": snapshot.combatant_id,
        "hero_id": int(snapshot.hero_id),
        "max_hp": int(snapshot.max_hp),
        "attack_power": int(snapshot.attack_power),
        "move_speed_cm_per_tick": int(snapshot.move_speed_cm_per_tick),
        "basic_attack_range_cm": int(snapshot.basic_attack_range_cm),
        "melee_engage_distance_cm": int(MELEE_ENGAGE_DISTANCE_CM),
        "preferred_range_cm": int(snapshot.preferred_range_cm),
        "basic_attack_interval_ticks": int(snapshot.basic_attack_interval_ticks),
        "accuracy": int(snapshot.accuracy),
        "evasion": int(snapshot.evasion),
        "armor_efficiency": float(snapshot.armor_efficiency),
        "defense_base": int(snapshot.defense_base),
        "critical_chance_pct": float(snapshot.critical_chance_pct),
        "critical_resistance_pct": float(snapshot.critical_resistance_pct),
        "vision_base": int(snapshot.vision_base),
        "vision_range_cm": int(snapshot.vision_range_cm),
        "initiative": int(snapshot.initiative),
    }


__all__ = [
    "BASIC_ATTACK_INTERVAL_MAX_TICKS",
    "BASIC_ATTACK_INTERVAL_MIN_TICKS",
    "BASIC_MELEE_ATTACK_RANGE_CM",
    "MELEE_ENGAGE_DISTANCE_CM",
    "MELEE_ENGAGE_SAFETY_MARGIN_CM",
    "caster_has_line_of_sight",
    "compute_attack_power",
    "compute_basic_attack_interval_ticks",
    "compute_move_speed_cm_per_tick",
    "compute_vision_range_cm",
    "distance_cm_between_snapshots",
    "distance_cm_runtime",
    "effective_cast_time_ticks",
    "effective_combat_stats_payload",
    "effective_projectile_speed_cm_per_tick",
    "mitigate_periodic_damage",
    "periodic_true_damage_from_payload",
]


def _timing_stat_total(
    *,
    snapshot: CombatantSnapshot,
    selector: Any,
    default_selector: str,
) -> int:
    mode = str(selector or default_selector).strip().lower()
    if mode in {"agi", "agility"}:
        return _stat_total(snapshot, "agility")
    if mode in {"wil", "willpower"}:
        return _stat_total(snapshot, "willpower")
    if mode in {"spd", "speed"}:
        return _stat_total(snapshot, "speed")
    if mode in {"speed_agility", "speed+agility", "physical"}:
        return _stat_total(snapshot, "speed") + _stat_total(snapshot, "agility")
    if mode in {"agility_willpower", "agility+willpower", "hybrid"}:
        return _stat_total(snapshot, "agility") + _stat_total(snapshot, "willpower")
    if mode in {"speed_willpower", "speed+willpower"}:
        return _stat_total(snapshot, "speed") + _stat_total(snapshot, "willpower")
    return _stat_total(snapshot, "agility") + _stat_total(snapshot, "willpower")


def _stat_total(snapshot: CombatantSnapshot, stat_name: str) -> int:
    base = int(getattr(snapshot, f"{stat_name}_base", 0) or 0)
    bonus = int(snapshot.equipment_bonus.get(stat_name, 0) or 0)
    return max(0, base + bonus)
