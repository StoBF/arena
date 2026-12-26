"""Deterministic hit and damage resolution for canonical Combat V2."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

import hashlib
from dataclasses import dataclass
from typing import Any, Literal

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stat_formulas import (
    AMBUSH_DAMAGE_MULTIPLIER,
    BACKPEDAL_DEFENSE_MULTIPLIER,
    BACKPEDAL_EVASION_MULTIPLIER,
    compute_damage_after_defense,
    compute_effective_crit_chance,
    compute_effective_mitigation_pct,
    compute_hit_chance,
)


HitOutcome = Literal["hit", "miss", "dodge", "block", "perfect_block", "parry"]

_CRIT_MULTIPLIER = 1.5
_AMBUSH_REUSE_GRACE_TICKS = 50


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
    ambush: bool = False
    ambush_multiplier: float = 1.0
    target_was_unaware: bool = False
    target_backpedaling: bool = False
    backpedal_defense_bonus_applied: bool = False
    backpedal_evasion_bonus_applied: bool = False

    hit_location: dict[str, Any] | None = None
    defense: dict[str, Any] | None = None
    warden_modifier: dict[str, Any] | None = None

    @property
    def hit(self) -> bool:
        return self.outcome in {"hit", "block", "perfect_block"}

    @property
    def missed(self) -> bool:
        return self.outcome == "miss"

    @property
    def dodged(self) -> bool:
        return self.outcome == "dodge"

    def payload(self) -> dict[str, Any]:
        """Return a JSON-serializable event payload fragment."""

        return {
            **(self.hit_location or {}),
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
            "ambush": bool(self.ambush),
            "ambush_multiplier": float(self.ambush_multiplier),
            "target_was_unaware": bool(self.target_was_unaware),
            "target_backpedaling": bool(self.target_backpedaling),
            "backpedal_defense_bonus_applied": bool(self.backpedal_defense_bonus_applied),
            "backpedal_evasion_bonus_applied": bool(self.backpedal_evasion_bonus_applied),
            **({"warden_modifier": dict(self.warden_modifier)} if self.warden_modifier is not None else {}),
        }


@causal_producer
def resolve_direct_damage(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    target: CombatantRuntime,
    raw_power: int,
    attack_type: str,
    skill_id: int | None = None,
    roll_namespace: str | None = None,
    hit_location_variant: str | None = None,
    incoming_direction: tuple[int, int] | None = None,
) -> DirectDamageResolution:
    """Resolve targeting first, then authoritative stamina/posture defense before HP application."""

    from app.services.combat_v2 import precision_runtime as precision
    precise = precision.active(context)
    from app.services.combat_v2 import rational_runtime as rr
    rational = rr.active(context)
    if precise:
        precision.public_integer(raw_power, 'direct.raw_power')
    normalized_raw_power = max(1, int(raw_power))
    accuracy = max(0, int(source.snapshot.accuracy))
    backpedal_bonus_active = _backpedal_bonus_active(target)
    evasion_multiplier = BACKPEDAL_EVASION_MULTIPLIER if backpedal_bonus_active else 1.0
    if context.current_tick < target.dodge_until_tick:
        from app.services.combat_v2.defense_config import DODGE_EVASION_MULTIPLIER
        evasion_multiplier *= DODGE_EVASION_MULTIPLIER
    defense_multiplier = BACKPEDAL_DEFENSE_MULTIPLIER if backpedal_bonus_active else 1.0
    if rational:
        evasion_multiplier = rr.C("direct.backpedal") if backpedal_bonus_active else rr.F(1)
        if context.current_tick < target.dodge_until_tick: evasion_multiplier *= rr.C("direct.dodge_evasion")
    evasion = max(0, round(target.snapshot.evasion * evasion_multiplier)) if rational else max(0, int(round(float(target.snapshot.evasion) * evasion_multiplier)))
    hit_chance = compute_hit_chance(
        source.snapshot,
        target.snapshot,
        target_evasion_multiplier=evasion_multiplier,
    )
    avoidance_chance = round(max(0.0, 1.0 - float(hit_chance)), 6)
    dodge_chance, miss_chance = _avoidance_chances(
        accuracy=accuracy,
        evasion=evasion,
        avoidance_chance=avoidance_chance,
    )
    if rational:
        hit_chance = rr.hit_chance(source.snapshot,target.snapshot,evasion_multiplier)
        avoidance_chance = 1-hit_chance
        dodge_share = rr.clamp(rr.F(evasion,max(1,accuracy+evasion)),rr.C("probability.dodge_min"),rr.C("probability.dodge_max"))
        dodge_chance = rr.quantize(avoidance_chance*dodge_share)
        miss_chance = rr.quantize(avoidance_chance-avoidance_chance*dodge_share)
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
            target_backpedaling=bool(target.is_backpedaling),
            backpedal_defense_bonus_applied=False,
            backpedal_evasion_bonus_applied=backpedal_bonus_active,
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
            target_backpedaling=bool(target.is_backpedaling),
            backpedal_defense_bonus_applied=False,
            backpedal_evasion_bonus_applied=backpedal_bonus_active,
        )

    location = None
    if hit_location_variant is not None:
        from app.services.combat_v2.hit_location_runtime import select_hit_location
        location = select_hit_location(context=context, source=source, target=target, variant=hit_location_variant)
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
    if precise and is_critical:
        damage_after_crit = precision.scale(context,normalized_raw_power,_CRIT_MULTIPLIER,stage='direct.crit')
    ambush = _ambush_allowed(context=context, source=source, target=target, attack_type=attack_type)
    damage_before_mitigation = (
        int(round(float(damage_after_crit) * AMBUSH_DAMAGE_MULTIPLIER))
        if ambush
        else damage_after_crit
    )
    if precise and ambush:
        damage_before_mitigation = precision.scale(context,damage_after_crit,AMBUSH_DAMAGE_MULTIPLIER,stage='direct.ambush')
    if location is not None:
        damage_before_mitigation = (precision.scale(context,damage_before_mitigation,location['zone_damage_multiplier'],stage='direct.zone',minimum=1)
            if precise else max(1, int(round(damage_before_mitigation * location["zone_damage_multiplier"]))))
    armor_efficiency = compute_effective_mitigation_pct(
        target_snapshot=target.snapshot,
        defense_multiplier=defense_multiplier,
    )
    final_damage = compute_damage_after_defense(
        damage_before_mitigation,
        source.snapshot,
        target.snapshot,
        target_defense_multiplier=defense_multiplier,
    )
    if precise:
        if rational:
            armor_efficiency = rr.mitigation(target.snapshot,defense_multiplier)
        else:
            precision.mitigation(target.snapshot,defense_multiplier,armor_efficiency)
        final_damage = precision.after_mitigation(context,damage_before_mitigation,armor_efficiency)
    if location is not None:
        covered_damage = (precision.scale(context,final_damage,location['zone_armor_multiplier'],stage='direct.coverage',minimum=1)
            if precise else max(1, int(round(final_damage * location["zone_armor_multiplier"]))))
        location["zone_armor_mitigated_damage"] = max(0, final_damage - covered_damage)
        final_damage = covered_damage
    # Basic/counter hits have an authoritative attacker-to-victim direction.
    # Other callers opt in only when their single-target geometry supplies one.
    if incoming_direction is None and attack_type in ("basic", "counter"):
        incoming_direction = (source.position_x_cm - target.position_x_cm, source.position_z_cm - target.position_z_cm)
    from app.services.combat_v2.vault_warden_defense_v2 import multiplier as warden_multiplier, scale_damage
    factor, reason = warden_multiplier(target, int(context.current_tick),
        zone=(location or {}).get("hit_zone"), incoming_direction=incoming_direction)
    warden_modifier = None
    if reason is not None:
        before_warden = int(final_damage)
        final_damage = scale_damage(before_warden, factor, precise=precise)
        warden_modifier = {"reason": reason, "numerator": factor.numerator,
            "denominator": factor.denominator, "damage_before": before_warden, "damage_after": int(final_damage)}
    damage_after_armor = int(final_damage)
    defense_block = 0
    mitigated_amount = max(0, damage_before_mitigation - final_damage)

    resolution = DirectDamageResolution(
        hit_location=location,
        warden_modifier=warden_modifier,
        outcome="hit",
        raw_power=normalized_raw_power,
        final_damage=final_damage,
        is_critical=is_critical,
        critical_multiplier=_CRIT_MULTIPLIER,
        damage_after_crit=damage_before_mitigation,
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
        ambush=ambush,
        ambush_multiplier=AMBUSH_DAMAGE_MULTIPLIER if ambush else 1.0,
        target_was_unaware=ambush,
        target_backpedaling=bool(target.is_backpedaling),
        backpedal_defense_bonus_applied=backpedal_bonus_active,
        backpedal_evasion_bonus_applied=backpedal_bonus_active,
    )

    from app.services.combat_v2.guard_runtime import resolve_defense
    result = resolve_defense(context=context, source=source, target=target, resolution=resolution,
        attack_type=attack_type, skill_id=skill_id)
    if precise and result.hit:
        precision.pre_contact(context,source,target,result.final_damage,raw=result.raw_power,
            zone=(result.hit_location or {}).get('hit_zone'),ability=skill_id,kind=attack_type)
    return result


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


@causal_producer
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
    if resolution.hit_location is not None:
        target.last_hit_zone = resolution.hit_location["hit_zone"]
    # Legacy skill damage has no physical-impact declaration. Preserve its event
    # contract; skills opt into physical reactions through canonical metadata.
    impact_skill = next((item for item in source.snapshot.skills if item.skill_instance_id == skill_id), None)
    has_hit_reaction = resolution.hit and target.hp > 0 and (
        skill_id is None or (impact_skill is not None and "impact_multiplier" in impact_skill.metadata)
        or bool((resolution.defense or {}).get("guard_break")))
    impact = None
    was_downed = target.is_downed
    if has_hit_reaction:
        payload["has_hit_reaction"] = True
    payload["missed"] = bool(resolution.missed)
    payload["dodged"] = bool(resolution.dodged)
    payload["was_missed"] = bool(resolution.missed)
    payload["was_dodged"] = bool(resolution.dodged)
    if resolution.hit and resolution.ambush and context.perception_runtime is not None:
        context.perception_runtime.reveal_attacker_to_victim(
            context=context,
            victim=target,
            attacker=source,
            reason="revealed_by_ambush_damage",
        )
        target.ambush_cooldowns_until_tick[source.snapshot.combatant_id] = (
            int(context.current_tick) + _AMBUSH_REUSE_GRACE_TICKS
        )

    if resolution.hit:
        event_type = CombatV2EventType.DAMAGE
        cinematic_tags = list(hit_cinematic_tags or ["hit"])
        animation_hint = "hit_react"
        if int(resolution.final_damage) > 0:
            tid = str(source.snapshot.team_id).strip().lower()
            if tid in ("a", "b"):
                prev = int(context.team_damage_total.get(tid, 0))
                context.team_damage_total[tid] = prev + int(resolution.final_damage)
            if context.first_damage_tick_recorded is None:
                context.first_damage_tick_recorded = int(context.current_tick)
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
    if context.dodge_ledger is not None and attack_type == "basic":
        context.dodge_ledger.resolved(attack_seq=source.attack_start_seq,event=context.events[-1],
            source=source,target=target,resolution=resolution)
    if context.observation is not None and attack_type == "basic":
        from app.services.combat_v2.rational_math import active
        context.observation.resolved(attack_seq=source.attack_start_seq, event=context.events[-1],
            source=source, target=target, resolution=resolution, rational=active(context))

    if resolution.hit:
        from app.services.combat_v2.vault_warden_defense_v2 import sync_after_damage
        sync_after_damage(context, target)

    if has_hit_reaction:
        from app.services.combat_v2.impact_runtime import apply_hit_reaction
        impact = apply_hit_reaction(context=context, source=source, target=target,
                           attack_variant=str(payload.get("attack_variant", "skill" if skill_id else "basic_cross")),
                           is_critical=resolution.is_critical, skill=impact_skill, defense=resolution.defense,
                           hit_location=resolution.hit_location)
    if resolution.hit_location is not None:
        from app.services.combat_v2.hit_location_runtime import apply_localized_effect
        apply_localized_effect(context=context, source=source, target=target, location=resolution.hit_location,
                               outcome=resolution.outcome, damage=resolution.final_damage)
        context.record_decision_trace(actor=source, target=target.snapshot.combatant_id,
            reason="hit_location_resolution", raw_payload={**resolution.hit_location, "attack_variant": payload.get("attack_variant", "skill")})
        from app.services.combat_v2.trauma_runtime import apply_trauma
        apply_trauma(context=context, source=source, target=target, resolution=resolution,
                     impact=impact, knocked_down=target.is_downed and not was_downed,
                     variant=str(payload.get("attack_variant", "skill")))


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
    animation_hint = str(payload.get("animation_hint") or "").strip()
    if not animation_hint:
        animation_hint = "projectile_cast" if source_kind == "projectile" else ("basic_attack" if attack_type == "basic" else "cast")

    hints: dict[str, Any] = {"animation_hint": animation_hint}
    if "attack_variant" in payload:
        hints["attack_variant"] = payload["attack_variant"]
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
    target_backpedaling: bool = False,
    backpedal_defense_bonus_applied: bool = False,
    backpedal_evasion_bonus_applied: bool = False,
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
        target_backpedaling=target_backpedaling,
        backpedal_defense_bonus_applied=backpedal_defense_bonus_applied,
        backpedal_evasion_bonus_applied=backpedal_evasion_bonus_applied,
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
    from app.services.combat_v2 import rational_runtime as rr
    if rr.active(source): return rr.crit_chance(source.snapshot,target.snapshot)
    return compute_effective_crit_chance(source.snapshot, target.snapshot)


def _backpedal_bonus_active(target: CombatantRuntime) -> bool:
    return bool(
        target.is_backpedaling
        and target.backpedal_bonus_active
        and not target.backpedal_blocked
        and target.state != "dead"
        and int(target.hp) > 0
    )


def _ambush_allowed(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    target: CombatantRuntime,
    attack_type: str,
) -> bool:
    if str(attack_type).strip().lower() in {"hazard", "environment", "periodic"}:
        return False
    if source.snapshot.team_id == target.snapshot.team_id:
        return False
    if context.perception_runtime is None:
        return False
    if context.perception_runtime.is_enemy_visible(actor=target, enemy=source):
        return False
    cooldown_until = int(target.ambush_cooldowns_until_tick.get(source.snapshot.combatant_id, -1))
    return int(context.current_tick) >= cooldown_until


@causal_producer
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
    from app.services.combat_v2 import rational_runtime as rr
    if rr.active(context): return rr.quantize(rr.F(value,1 << 64),12)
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
