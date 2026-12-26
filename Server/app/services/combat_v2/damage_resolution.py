"""Deterministic hit and damage resolution for canonical Combat V2."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Literal

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stat_formulas import (
    compute_damage_after_defense,
    compute_effective_crit_chance,
    compute_effective_mitigation_pct,
    compute_hit_chance,
)


HitOutcome = Literal["hit", "miss", "dodge"]

_CRIT_MULTIPLIER = 1.5


@dataclass(frozen=True, slots=True)
class DirectDamageResolution:
    """One deterministic direct-damage resolution result."""

    outcome: HitOutcome
    raw_power: int
    final_damage: int
    is_critical: bool
    critical_multiplier: float
    damage_after_crit: int
    armor_efficiency: float
    damage_after_armor: int
    defense_block: int
    mitigated_amount: int
    hit_roll: float
    crit_roll: float | None
    hit_chance: float
    miss_chance: float
    dodge_chance: float
    crit_chance: float
    accuracy: int
    evasion: int
    critical_chance_pct: float
    critical_resistance_pct: float

    @property
    def hit(self) -> bool:
        return self.outcome == "hit"

    @property
    def missed(self) -> bool:
        return self.outcome == "miss"

    @property
    def dodged(self) -> bool:
        return self.outcome == "dodge"

    def payload(self) -> dict[str, Any]:
        """Return a JSON-serializable event payload fragment."""

        return {
            "outcome": self.outcome,
            "raw_power": int(self.raw_power),
            "final_damage": int(self.final_damage),
            "amount": int(self.final_damage),
            "is_critical": bool(self.is_critical),
            "is_crit": bool(self.is_critical),
            "was_missed": bool(self.missed),
            "was_dodged": bool(self.dodged),
            "critical_multiplier": float(self.critical_multiplier),
            "damage_after_crit": int(self.damage_after_crit),
            "armor_efficiency": float(self.armor_efficiency),
            "damage_after_armor": int(self.damage_after_armor),
            "defense_block": int(self.defense_block),
            "mitigated_amount": int(self.mitigated_amount),
            "hit_roll": float(self.hit_roll),
            "crit_roll": self.crit_roll,
            "hit_chance": float(self.hit_chance),
            "miss_chance": float(self.miss_chance),
            "dodge_chance": float(self.dodge_chance),
            "crit_chance": float(self.crit_chance),
            "accuracy": int(self.accuracy),
            "evasion": int(self.evasion),
            "critical_chance_pct": float(self.critical_chance_pct),
            "critical_resistance_pct": float(self.critical_resistance_pct),
        }


def resolve_direct_damage(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    target: CombatantRuntime,
    raw_power: int,
    attack_type: str,
    skill_id: int | None = None,
    roll_namespace: str | None = None,
) -> DirectDamageResolution:
    """Resolve one authoritative direct-damage attempt without mutating combatants."""

    normalized_raw_power = max(1, int(raw_power))
    accuracy = max(0, int(source.snapshot.accuracy))
    evasion = max(0, int(target.snapshot.evasion))
    hit_chance = compute_hit_chance(source.snapshot, target.snapshot)
    avoidance_chance = round(max(0.0, 1.0 - float(hit_chance)), 6)
    dodge_chance, miss_chance = _avoidance_chances(
        accuracy=accuracy,
        evasion=evasion,
        avoidance_chance=avoidance_chance,
    )
    hit_roll = _deterministic_roll(
        context=context,
        source=source,
        target=target,
        skill_id=skill_id,
        attack_type=attack_type,
        roll_namespace=roll_namespace,
        roll_kind="hit",
    )

    if hit_roll >= hit_chance and hit_roll < hit_chance + dodge_chance:
        return _avoided_result(
            outcome="dodge",
            raw_power=normalized_raw_power,
            accuracy=accuracy,
            evasion=evasion,
            hit_roll=hit_roll,
            hit_chance=hit_chance,
            miss_chance=miss_chance,
            dodge_chance=dodge_chance,
            crit_chance=_crit_chance(source=source, target=target),
            source=source,
            target=target,
        )
    if hit_roll >= hit_chance:
        return _avoided_result(
            outcome="miss",
            raw_power=normalized_raw_power,
            accuracy=accuracy,
            evasion=evasion,
            hit_roll=hit_roll,
            hit_chance=hit_chance,
            miss_chance=miss_chance,
            dodge_chance=dodge_chance,
            crit_chance=_crit_chance(source=source, target=target),
            source=source,
            target=target,
        )

    crit_chance = _crit_chance(source=source, target=target)
    crit_roll = _deterministic_roll(
        context=context,
        source=source,
        target=target,
        skill_id=skill_id,
        attack_type=attack_type,
        roll_namespace=roll_namespace,
        roll_kind="crit",
    )
    is_critical = bool(crit_roll < crit_chance)
    damage_after_crit = (
        int(round(float(normalized_raw_power) * _CRIT_MULTIPLIER))
        if is_critical
        else normalized_raw_power
    )
    armor_efficiency = compute_effective_mitigation_pct(target_snapshot=target.snapshot)
    final_damage = compute_damage_after_defense(
        damage_after_crit,
        source.snapshot,
        target.snapshot,
    )
    damage_after_armor = int(final_damage)
    defense_block = 0
    mitigated_amount = max(0, damage_after_crit - final_damage)

    return DirectDamageResolution(
        outcome="hit",
        raw_power=normalized_raw_power,
        final_damage=final_damage,
        is_critical=is_critical,
        critical_multiplier=_CRIT_MULTIPLIER,
        damage_after_crit=damage_after_crit,
        armor_efficiency=armor_efficiency,
        damage_after_armor=damage_after_armor,
        defense_block=defense_block,
        mitigated_amount=mitigated_amount,
        hit_roll=hit_roll,
        crit_roll=crit_roll,
        hit_chance=hit_chance,
        miss_chance=miss_chance,
        dodge_chance=dodge_chance,
        crit_chance=crit_chance,
        accuracy=accuracy,
        evasion=evasion,
        critical_chance_pct=float(source.snapshot.critical_chance_pct),
        critical_resistance_pct=float(target.snapshot.critical_resistance_pct),
    )


def emit_attack_start_events(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    target: CombatantRuntime,
    attack_type: str,
    skill_id: int | None = None,
    skill_code: str | None = None,
    source_kind: str | None = None,
    emit_basic_attack_start: bool = False,
    extra_payload: dict[str, Any] | None = None,
) -> None:
    """Emit start events for client-side windup/replay synchronization."""

    payload = _base_attack_payload(
        attack_type=attack_type,
        target=target,
        skill_id=skill_id,
        skill_code=skill_code,
        source_kind=source_kind,
        extra_payload=extra_payload,
    )
    presentation_hints = _attack_start_presentation_hints(
        attack_type=attack_type,
        source_kind=source_kind,
        payload=payload,
    )
    if emit_basic_attack_start:
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.BASIC_ATTACK_START,
            actor=source,
            targets=[target],
            payload=dict(payload),
            importance=18,
            cinematic_tags=["basic_attack_start"],
            presentation_hints=dict(presentation_hints),
        )
    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.ATTACK_START,
        actor=source,
        targets=[target],
        payload=dict(payload),
        importance=18,
        cinematic_tags=["attack_start"],
        presentation_hints=dict(presentation_hints),
    )


def emit_damage_resolution_event(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    target: CombatantRuntime,
    resolution: DirectDamageResolution,
    attack_type: str,
    skill_id: int | None = None,
    skill_code: str | None = None,
    source_kind: str | None = None,
    extra_payload: dict[str, Any] | None = None,
    importance: int = 30,
    hit_cinematic_tags: list[str] | None = None,
) -> None:
    """Emit DAMAGE, MISS, or DODGE for an already-resolved direct hit attempt."""

    payload = _base_attack_payload(
        attack_type=attack_type,
        target=target,
        skill_id=skill_id,
        skill_code=skill_code,
        source_kind=source_kind,
        extra_payload=extra_payload,
    )
    payload.update(resolution.payload())
    payload["remaining_hp"] = int(target.hp)
    payload["missed"] = bool(resolution.missed)
    payload["dodged"] = bool(resolution.dodged)
    payload["was_missed"] = bool(resolution.missed)
    payload["was_dodged"] = bool(resolution.dodged)

    if resolution.hit:
        event_type = CombatV2EventType.DAMAGE
        cinematic_tags = list(hit_cinematic_tags or ["hit"])
        animation_hint = "hit_react"
    elif resolution.dodged:
        event_type = CombatV2EventType.DODGE
        cinematic_tags = ["dodge"]
        animation_hint = "idle"
    else:
        event_type = CombatV2EventType.MISS
        cinematic_tags = ["miss"]
        animation_hint = "idle"

    presentation_hints = {
        "animation_hint": animation_hint,
        "is_crit": bool(resolution.is_critical),
        "was_missed": bool(resolution.missed),
        "was_dodged": bool(resolution.dodged),
    }
    _copy_timing_hints(payload, presentation_hints)

    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=event_type,
        actor=source,
        targets=[target],
        position_x_cm=int(target.position_x_cm),
        position_z_cm=int(target.position_z_cm),
        facing_deg=int(target.facing_deg),
        payload=payload,
        importance=importance if resolution.hit else max(12, importance - 10),
        cinematic_tags=cinematic_tags,
        presentation_hints=presentation_hints,
    )


def _base_attack_payload(
    *,
    attack_type: str,
    target: CombatantRuntime,
    skill_id: int | None,
    skill_code: str | None,
    source_kind: str | None,
    extra_payload: dict[str, Any] | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "attack_type": attack_type,
        "target_id": target.snapshot.combatant_id,
    }
    if skill_id is not None:
        payload["skill_id"] = int(skill_id)
    if skill_code:
        payload["skill_code"] = skill_code
    if source_kind:
        payload["source_kind"] = source_kind
    payload.update(dict(extra_payload or {}))
    return payload


def _copy_timing_hints(source: dict[str, Any], destination: dict[str, Any]) -> None:
    for key in (
        "effective_attack_interval_ticks",
        "cast_time_ticks",
        "cast_duration_ms",
        "projectile_speed_cm_per_tick",
        "projectile_travel_ticks",
        "projectile_travel_ms",
    ):
        if key in source:
            destination[key] = source[key]


def _attack_start_presentation_hints(
    *,
    attack_type: str,
    source_kind: str | None,
    payload: dict[str, Any],
) -> dict[str, Any]:
    animation_hint = "basic_attack" if attack_type == "basic" else "cast"
    if source_kind == "projectile":
        animation_hint = "projectile_cast"

    hints: dict[str, Any] = {"animation_hint": animation_hint}
    if "effective_attack_interval_ticks" in payload:
        hints["effective_attack_interval_ticks"] = int(payload["effective_attack_interval_ticks"])
    elif "attack_interval_ticks" in payload:
        hints["effective_attack_interval_ticks"] = int(payload["attack_interval_ticks"])
    if "cast_time_ticks" in payload:
        hints["cast_time_ticks"] = int(payload["cast_time_ticks"])
    if "projectile_speed_cm_per_tick" in payload:
        hints["projectile_speed_cm_per_tick"] = int(payload["projectile_speed_cm_per_tick"])
    return hints


def _avoided_result(
    *,
    outcome: Literal["miss", "dodge"],
    raw_power: int,
    accuracy: int,
    evasion: int,
    hit_roll: float,
    hit_chance: float,
    miss_chance: float,
    dodge_chance: float,
    crit_chance: float,
    source: CombatantRuntime,
    target: CombatantRuntime,
) -> DirectDamageResolution:
    return DirectDamageResolution(
        outcome=outcome,
        raw_power=raw_power,
        final_damage=0,
        is_critical=False,
        critical_multiplier=_CRIT_MULTIPLIER,
        damage_after_crit=raw_power,
        armor_efficiency=compute_effective_mitigation_pct(target_snapshot=target.snapshot),
        damage_after_armor=0,
        defense_block=max(0, int(target.snapshot.defense_base) // 2),
        mitigated_amount=0,
        hit_roll=hit_roll,
        crit_roll=None,
        hit_chance=hit_chance,
        miss_chance=miss_chance,
        dodge_chance=dodge_chance,
        crit_chance=crit_chance,
        accuracy=accuracy,
        evasion=evasion,
        critical_chance_pct=float(source.snapshot.critical_chance_pct),
        critical_resistance_pct=float(target.snapshot.critical_resistance_pct),
    )


def _avoidance_chances(*, accuracy: int, evasion: int, avoidance_chance: float) -> tuple[float, float]:
    if avoidance_chance <= 0.0:
        return 0.0, 0.0
    dodge_share = _clamp(
        float(evasion) / float(max(1, int(accuracy) + int(evasion))),
        0.25,
        0.75,
    )
    dodge_chance = avoidance_chance * dodge_share
    miss_chance = avoidance_chance - dodge_chance
    return round(dodge_chance, 6), round(miss_chance, 6)


def _crit_chance(*, source: CombatantRuntime, target: CombatantRuntime) -> float:
    return compute_effective_crit_chance(source.snapshot, target.snapshot)


def _deterministic_roll(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    target: CombatantRuntime,
    skill_id: int | None,
    attack_type: str,
    roll_namespace: str | None,
    roll_kind: str,
) -> float:
    seed_fingerprint = getattr(context, "seed_fingerprint", "")
    parts = (
        str(seed_fingerprint),
        str(context.battle_uuid),
        str(int(context.current_tick)),
        source.snapshot.combatant_id,
        target.snapshot.combatant_id,
        str(skill_id if skill_id is not None else "basic"),
        str(attack_type),
        str(roll_namespace or ""),
        str(roll_kind),
    )
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).digest()
    value = int.from_bytes(digest[:8], byteorder="big", signed=False)
    return round(float(value) / float(1 << 64), 12)


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


__all__ = [
    "DirectDamageResolution",
    "HitOutcome",
    "emit_attack_start_events",
    "emit_damage_resolution_event",
    "resolve_direct_damage",
]
