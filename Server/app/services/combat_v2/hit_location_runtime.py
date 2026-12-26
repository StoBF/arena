"""Server-only contact selection, explicit armor coverage and bounded soft effects."""
from __future__ import annotations

import hashlib
import math
from typing import Any

from app.services.combat_v2 import hit_location_config as C
from app.services.combat_v2.anatomy_policy import ZONES, FAMILIES, anatomical_side, coverage_matches


def _number(value: Any, default: float = 1.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def equipment_coverage(equipment):
    """Opt-in item metadata, using canonical slots; legacy items add no coverage."""
    from app.services.combat_v2.runtime_models import ZoneArmorCoverage

    rows = []
    metadata_keys = ("coverage_zones", "zone_armor_multiplier", "zone_impact_resistance_multiplier")
    for equipped in equipment or []:
        item = getattr(equipped, "item", None)
        metadata = getattr(item, "combat_metadata", None)
        if not isinstance(metadata, dict) or not any(key in metadata for key in metadata_keys):
            continue
        slot = str(getattr(equipped, "slot", ""))
        raw = metadata.get("coverage_zones", C.SLOT_COVERAGE.get(slot, ()))
        zones = sorted({str(value).upper() for value in raw if str(value).upper() in (*C.ZONES, *ZONES)}) if isinstance(raw, (list, tuple)) else []
        if not zones:
            continue
        rows.append(ZoneArmorCoverage(
            source=f"item:{getattr(item, 'id', 0)}:slot:{slot}",
            slot=slot,
            coverage_zones=zones,
            zone_armor_multiplier=max(C.MIN_ARMOR_MULTIPLIER, min(1.0, _number(metadata.get("zone_armor_multiplier", 1)))),
            zone_impact_resistance_multiplier=max(1.0, min(C.MAX_ARMOR_IMPACT_RESISTANCE, _number(metadata.get("zone_impact_resistance_multiplier", 1)))),
        ))
    return sorted(rows, key=lambda row: row.source)


def _perk(actor, key: str, default: float = 0.0) -> float:
    from app.services.combat_v2.rational_math import active
    if active(actor):
        from app.services.combat_v2.rational_runtime import perk
        return perk(actor,key,default)
    values = [actor.snapshot.perk_bonus.get(key), actor.snapshot.passive_modifiers.get(key)]
    present = [_number(value, default) for value in values if value is not None]
    return (math.prod(present) if default == 1.0 else sum(present)) if present else default


def select_hit_location(*, context, source, target, variant: str) -> dict:
    """Independent hash domain: never reads or advances hit/crit RNG.

    Targeting metadata is reserved in configuration, intentionally not consumed.
    Each commitment has its own attack sequence; chain depth adds no bonus.
    """
    from app.services.combat_v2.rational_math import active
    if active(context):
        from app.services.combat_v2.rational_location import select_hit_location as exact
        return exact(context=context,source=source,target=target,variant=variant)
    variant = str(variant).removeprefix("basic_")
    weights = dict(zip(C.ZONES, C.WEIGHTS.get(variant, C.DEFAULT_WEIGHTS)))
    if target.guard_active:
        weights["TORSO"] += C.GUARDED_TORSO_WEIGHT_BONUS
    key = (
        f"{context.seed_fingerprint}|{context.battle_uuid}|{context.current_tick}|"
        f"{source.snapshot.combatant_id}|{target.snapshot.combatant_id}|"
        f"{source.attack_start_seq}|{variant}|hit_location"
    )
    roll = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big") / 2**64
    cutoff = roll * sum(weights.values())
    zone = C.ZONES[-1]
    for candidate, weight in weights.items():
        cutoff -= weight
        if cutoff < 0:
            zone = candidate
            break
    damage, impact, posture, knockdown = C.MODIFIERS[zone]
    if zone == "HEAD":
        damage *= max(C.MIN_HEAD_PERK_MULTIPLIER, min(C.MAX_HEAD_PERK_MULTIPLIER, _perk(source, "head_damage_multiplier", 1)))
        impact *= max(C.MIN_HEAD_PERK_MULTIPLIER, min(C.MAX_HEAD_PERK_MULTIPLIER, _perk(source, "head_impact_multiplier", 1)))
    if zone in {"ARMS", "LEGS"}:
        hook = "arm_resistance" if zone == "ARMS" else "leg_resistance"
        damage *= 1 - max(0.0, min(C.MAX_LIMB_RESISTANCE, _perk(target, hook)))
    family = zone
    side_metadata = {}
    if target.snapshot.anatomy_version == 2:
        side_metadata["hit_zone_family"] = family
        if family in ("ARMS", "LEGS"):
            zone, digest = anatomical_side(seed=context.seed_fingerprint, battle_uuid=context.battle_uuid,
                tick=context.current_tick, source_id=source.snapshot.combatant_id,
                target_id=target.snapshot.combatant_id, attack_index=source.anatomical_attack_index,
                variant=variant, family=family)
            side_metadata.update(hit_side_domain="anatomical_side_v1", hit_side_digest=digest,
                                 anatomical_attack_index=source.anatomical_attack_index)
    covered = [row for row in target.snapshot.equipment_coverage if coverage_matches(row.coverage_zones, zone)]
    armor = min((row.zone_armor_multiplier for row in covered), default=1.0)
    if covered:
        armor = max(C.MIN_ARMOR_MULTIPLIER, armor - max(0.0, min(C.MAX_ZONE_ARMOR_BONUS, _perk(target, "zone_armor_bonus"))))
    impact_armor = max((row.zone_impact_resistance_multiplier for row in covered), default=1.0)
    protected = armor <= C.PROTECTED_DAMAGE_MULTIPLIER or impact_armor >= C.PROTECTED_IMPACT_RESISTANCE
    armor_applied = bool(covered and (armor < 1 or impact_armor > 1))
    return dict(
        hit_zone=zone, hit_zone_roll=roll, hit_zone_weights=weights, **side_metadata,
        zone_damage_multiplier=damage, zone_impact_multiplier=impact,
        zone_posture_multiplier=posture, zone_knockdown_modifier=knockdown,
        zone_armor_applied=armor_applied, zone_armor_multiplier=armor,
        zone_armor_impact_resistance_multiplier=impact_armor,
        zone_armor_source=[row.source for row in covered],
        zone_protection="protected" if protected else "lightly_protected" if armor_applied else "unarmored",
        localized_effect_candidate=C.LOCALIZED_EFFECTS.get(family),
        localized_effect_applied=False, localized_effect_rejected_reason=None, localized_effect=None,
    )


def apply_localized_effect(*, context, source, target, location: dict, outcome: str, damage: int) -> None:
    """Apply after impact: fixed expiry, no refresh, mandatory reapplication gap.

    DAMAGE/HIT_REACTION describe contact before this step. DEBUFF_APPLIED and the
    final hit_location_resolution trace carry the actual secondary-effect result.
    """
    from app.schemas.combat_v2_events import CombatV2EventType as E
    from app.services.combat_v2.effect_runtime import _emit_effect_event, _sort_active_effects
    from app.services.combat_v2.runtime_models import ActiveEffectRuntime

    anatomical_zone = location["hit_zone"]
    zone = FAMILIES[anatomical_zone]
    candidate = location["localized_effect_candidate"]
    tick = context.current_tick
    reason = None
    if not candidate:
        reason = "no_secondary_effect"
    elif outcome != "hit" or damage <= 0:
        reason = "defended_or_no_damage"
    elif target.hp <= 0 or target.state == "dead":
        reason = "dead"
    elif target.is_downed:
        reason = "downed"
    elif tick < target.localized_effect_cooldowns.get(zone, 0):
        reason = "cooldown"
    resistance = max(0.0, min(1.0, _perk(target, "localized_effect_resistance")))
    magnitude = C.LOCALIZED_MAGNITUDE * (1 - resistance)
    from app.services.combat_v2.rational_math import active, clamp
    if active(context):
        from app.services.combat_v2.rational_registry import coefficient
        magnitude = coefficient('zone.localized') * (1-clamp(_perk(target,"localized_effect_resistance"),0,1))
    if reason is None and magnitude <= 0:
        reason = "resisted"
    if reason:
        location["localized_effect_rejected_reason"] = reason
        return
    payload = {"localized_effect": candidate, "hit_zone": anatomical_zone}
    stat = None
    delta = 0
    if zone == "LEGS":
        stat = "move_speed_cm_per_tick"
        base_speed = target.snapshot.move_speed_cm_per_tick
        delta = -min(max(0, base_speed - 1), max(1, int(round(base_speed * magnitude))))
    elif zone == "ARMS":
        payload["guard_posture_received_pct"] = magnitude
    elif zone == "HEAD":
        payload["stagger_received_pct"] = magnitude
    effect = ActiveEffectRuntime(
        effect_instance_id=f"localized:{target.snapshot.combatant_id}:{zone}",
        source_combatant_id=source.snapshot.combatant_id,
        target_combatant_id=target.snapshot.combatant_id,
        source_skill_instance_id=None, effect_type="debuff", effect_target=zone.lower(),
        effect_category="debuff", magnitude=delta, stack_count=1,
        applied_at_tick=tick, expires_at_tick=tick + C.LOCALIZED_DURATION_TICKS,
        stat_key=stat, payload=payload,
    )
    target.active_effects.append(effect)
    _sort_active_effects(target)
    target.localized_effect_cooldowns[zone] = tick + C.LOCALIZED_COOLDOWN_TICKS
    location.update(localized_effect_applied=True, localized_effect=candidate)
    _emit_effect_event(context=context, event_type=E.DEBUFF_APPLIED, actor=source,
                       target=target, active_effect=effect, skill=None)
