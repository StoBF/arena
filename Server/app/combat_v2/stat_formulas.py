"""Centralized deterministic Combat V2 stat formulas.

Arena V2 Phase 5 keeps pacing math in this module so movement, attack cadence,
hit checks, mitigation, cast timing, and projectile timing do not drift across
runtime call sites.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

from app.services.combat_v2.runtime_models import CombatantSnapshot


ROLE_BASIC_ATTACK_BASE_INTERVAL_TICKS: dict[str, int] = {
    "VANGUARD": 18,
    "STRIKER": 16,
    "CONTROLLER": 18,
    "SUPPORT": 19,
    "TRANSFER": 17,
}

MOVE_SPEED_MIN_CM_PER_TICK = 15
MOVE_SPEED_MAX_CM_PER_TICK = 80
BASIC_ATTACK_INTERVAL_MIN_TICKS = 6
BASIC_ATTACK_INTERVAL_MAX_TICKS = 22
BASIC_MELEE_ATTACK_RANGE_CM = 130
MELEE_ENGAGE_SAFETY_MARGIN_CM = 20
MELEE_ENGAGE_DISTANCE_CM = BASIC_MELEE_ATTACK_RANGE_CM - MELEE_ENGAGE_SAFETY_MARGIN_CM
AMBUSH_DAMAGE_MULTIPLIER = 5.0
BACKPEDAL_DEFENSE_MULTIPLIER = 2.0
BACKPEDAL_EVASION_MULTIPLIER = 2.0


def compute_move_speed_cm_per_tick(snapshot: CombatantSnapshot | None = None, **stats: Any) -> int:
    """Return stat-derived movement speed in cm/tick."""

    speed = _stat_total(snapshot, "speed") if snapshot is not None else _coerce_int(stats.get("speed_total"))
    agility = _stat_total(snapshot, "agility") if snapshot is not None else _coerce_int(stats.get("agility_total"))
    raw = 18.0 + (float(speed) * 1.8) + (float(agility) * 0.8)
    return _clamp_int(int(round(raw)), MOVE_SPEED_MIN_CM_PER_TICK, MOVE_SPEED_MAX_CM_PER_TICK)


def compute_basic_attack_interval_ticks(snapshot: CombatantSnapshot | None = None, **stats: Any) -> int:
    """Return ticks between basic attacks; lower is faster."""

    role = str(
        snapshot.primary_role if snapshot is not None else stats.get("primary_role", "VANGUARD")
    ).strip().upper()
    speed = _stat_total(snapshot, "speed") if snapshot is not None else _coerce_int(stats.get("speed_total"))
    agility = _stat_total(snapshot, "agility") if snapshot is not None else _coerce_int(stats.get("agility_total"))
    base_interval = int(ROLE_BASIC_ATTACK_BASE_INTERVAL_TICKS.get(role, 18))
    reduction = (max(0, int(speed)) + max(0, int(agility))) // 12
    return _clamp_int(base_interval - reduction, BASIC_ATTACK_INTERVAL_MIN_TICKS, BASIC_ATTACK_INTERVAL_MAX_TICKS)


def compute_hit_chance(
    attacker_snapshot: CombatantSnapshot,
    target_snapshot: CombatantSnapshot,
    skill_hit_bonus: float = 0.0,
    target_evasion_multiplier: float = 1.0,
) -> float:
    """Return direct-hit probability after accuracy/evasion."""
    from app.services.combat_v2 import rational_runtime as rr
    if rr.active(attacker_snapshot):
        return rr.hit_chance(attacker_snapshot,target_snapshot,target_evasion_multiplier,skill_hit_bonus)

    effective_evasion = float(target_snapshot.evasion) * max(0.0, float(target_evasion_multiplier))
    raw = (
        0.65
        + (float(attacker_snapshot.accuracy) - effective_evasion) / 200.0
        + float(skill_hit_bonus)
    )
    return round(_clamp_float(raw, 0.10, 0.95), 6)


def compute_damage_after_defense(
    raw_damage: int,
    attacker_snapshot: CombatantSnapshot,
    target_snapshot: CombatantSnapshot,
    armor_penetration_pct: float = 0.0,
    target_defense_multiplier: float = 1.0,
) -> int:
    """Return final direct damage after defense and armor mitigation."""

    del attacker_snapshot
    raw = max(1, int(raw_damage))
    mitigation = compute_effective_mitigation_pct(
        target_snapshot=target_snapshot,
        armor_penetration_pct=armor_penetration_pct,
        defense_multiplier=target_defense_multiplier,
    )
    return max(1, int(math.floor(float(raw) * (1.0 - mitigation))))


def compute_effective_mitigation_pct(
    *,
    target_snapshot: CombatantSnapshot,
    armor_penetration_pct: float = 0.0,
    defense_multiplier: float = 1.0,
) -> float:
    """Return capped mitigation from defense and armor efficiency."""

    defense = max(0.0, float(target_snapshot.defense_base) * max(0.0, float(defense_multiplier)))
    defense_mitigation = defense / (defense + 120.0) if defense > 0.0 else 0.0
    armor = _clamp_float(float(target_snapshot.armor_efficiency), 0.0, 0.85)
    penetration = _clamp_float(float(armor_penetration_pct), 0.0, 1.0)
    effective_armor = armor * (1.0 - penetration)
    return round(_clamp_float(defense_mitigation + effective_armor, 0.0, 0.85), 6)


def compute_effective_crit_chance(
    attacker_snapshot: CombatantSnapshot,
    target_snapshot: CombatantSnapshot,
    skill_crit_bonus: float = 0.0,
) -> float:
    """Return effective critical hit probability."""
    from app.services.combat_v2 import rational_runtime as rr
    if rr.active(attacker_snapshot):
        return rr.crit_chance(attacker_snapshot,target_snapshot,skill_crit_bonus)

    effective_pct = (
        float(attacker_snapshot.critical_chance_pct)
        - float(target_snapshot.critical_resistance_pct)
        + (float(skill_crit_bonus) * 100.0)
    )
    return round(_clamp_float(effective_pct / 100.0, 0.0, 0.95), 6)


def compute_projectile_speed_cm_per_tick(
    base_speed: int,
    attacker_snapshot: CombatantSnapshot,
    skill_metadata: Mapping[str, Any] | None = None,
) -> int:
    """Return effective projectile speed.

    Projectiles keep metadata baseline speed unless the skill explicitly opts
    into stat scaling through ``projectile_speed_stat_scaling`` or selects a
    stat source through ``projectile_speed_stat``.
    """

    base = max(1, int(base_speed))
    metadata = dict(skill_metadata or {})
    if not bool(metadata.get("projectile_speed_stat_scaling")) and "projectile_speed_stat" not in metadata:
        return base

    selector = str(metadata.get("projectile_speed_stat", "hybrid")).strip().lower()
    if selector in {"willpower", "wil"}:
        willpower = _stat_total(attacker_snapshot, "willpower")
        agility = 0
    elif selector in {"agility", "agi"}:
        willpower = 0
        agility = _stat_total(attacker_snapshot, "agility")
    elif selector in {"speed_agility", "speed+agility", "physical"}:
        willpower = 0
        agility = _stat_total(attacker_snapshot, "speed") + _stat_total(attacker_snapshot, "agility")
    else:
        willpower = _stat_total(attacker_snapshot, "willpower")
        agility = _stat_total(attacker_snapshot, "agility")

    from app.services.combat_v2 import rational_runtime as rr
    if rr.active(attacker_snapshot):
        factor=rr.clamp(1+willpower*rr.C('projectile.willpower')+agility*rr.C('projectile.agility'),rr.C('projectile.minimum'),rr.C('projectile.maximum'))
        return rr.rounded_integer(base*factor,'projectile.speed',minimum=1)
    modifier = _clamp_float(1.0 + float(willpower) * 0.01 + float(agility) * 0.005, 0.75, 1.75)
    return max(1, int(round(float(base) * modifier)))


def compute_cast_time_ticks(
    base_cast_ticks: int,
    attacker_snapshot: CombatantSnapshot,
    skill_metadata: Mapping[str, Any] | None = None,
) -> int:
    """Return cast time after agility/willpower reduction."""

    base = max(0, int(base_cast_ticks))
    if base == 0:
        return 0
    metadata = dict(skill_metadata or {})
    selector = str(metadata.get("cast_speed_stat", "hybrid")).strip().lower()
    if selector in {"speed_agility", "speed+agility", "physical"}:
        stat_total = _stat_total(attacker_snapshot, "speed") + _stat_total(attacker_snapshot, "agility")
    elif selector in {"willpower", "wil"}:
        stat_total = _stat_total(attacker_snapshot, "willpower")
    elif selector in {"agility", "agi"}:
        stat_total = _stat_total(attacker_snapshot, "agility")
    else:
        stat_total = _stat_total(attacker_snapshot, "agility") + _stat_total(attacker_snapshot, "willpower")
    reduction = min(base - 1, max(0, int(stat_total)) // 20)
    return max(1, base - reduction)


def compute_attack_power(*, stamina_total: int) -> int:
    """Return compressed basic attack power from stamina."""

    raw = 2 + (max(0, int(stamina_total)) // 12)
    return _clamp_int(raw, 3, 48)


def _stat_total(snapshot: CombatantSnapshot | None, stat_name: str) -> int:
    if snapshot is None:
        return 0
    base = int(getattr(snapshot, f"{stat_name}_base", 0) or 0)
    bonus = int(snapshot.equipment_bonus.get(stat_name, 0) or 0)
    return max(0, base + bonus)


def _coerce_int(raw: Any) -> int:
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError):
        return 0


def _clamp_int(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, int(value)))


def _clamp_float(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, float(value)))


__all__ = [
    "AMBUSH_DAMAGE_MULTIPLIER",
    "BACKPEDAL_DEFENSE_MULTIPLIER",
    "BACKPEDAL_EVASION_MULTIPLIER",
    "BASIC_ATTACK_INTERVAL_MAX_TICKS",
    "BASIC_ATTACK_INTERVAL_MIN_TICKS",
    "BASIC_MELEE_ATTACK_RANGE_CM",
    "MELEE_ENGAGE_DISTANCE_CM",
    "MELEE_ENGAGE_SAFETY_MARGIN_CM",
    "MOVE_SPEED_MAX_CM_PER_TICK",
    "MOVE_SPEED_MIN_CM_PER_TICK",
    "compute_attack_power",
    "compute_basic_attack_interval_ticks",
    "compute_cast_time_ticks",
    "compute_damage_after_defense",
    "compute_effective_crit_chance",
    "compute_effective_mitigation_pct",
    "compute_hit_chance",
    "compute_move_speed_cm_per_tick",
    "compute_projectile_speed_cm_per_tick",
]
