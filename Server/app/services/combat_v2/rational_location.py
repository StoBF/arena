"""Precision-v2 contact coefficients and exact existing hash threshold."""

from app.services.combat_v2.causal_trace import producer as causal_producer
import hashlib
from fractions import Fraction as F
from app.services.combat_v2 import hit_location_config as C
from app.services.combat_v2.rational_registry import coefficient as R
from app.services.combat_v2.rational_math import source as number
from app.services.combat_v2.rational_runtime import perk as _perk
from app.services.combat_v2.anatomy_policy import anatomical_side, coverage_matches

@causal_producer
def select_hit_location(*, context, source, target, variant: str) -> dict:
    """Independent hash domain: never reads or advances hit/crit RNG.

    Targeting metadata is reserved in configuration, intentionally not consumed.
    Each commitment has its own attack sequence; chain depth adds no bonus.
    """
    variant = str(variant).removeprefix("basic_")
    weights = dict(zip(C.ZONES, C.WEIGHTS.get(variant, C.DEFAULT_WEIGHTS)))
    if target.guard_active:
        weights["TORSO"] += C.GUARDED_TORSO_WEIGHT_BONUS
    key = (
        f"{context.seed_fingerprint}|{context.battle_uuid}|{context.current_tick}|"
        f"{source.snapshot.combatant_id}|{target.snapshot.combatant_id}|"
        f"{source.attack_start_seq}|{variant}|hit_location"
    )
    roll = F(int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big"), 2**64)
    cutoff = roll * sum(weights.values())
    zone = C.ZONES[-1]
    for candidate, weight in weights.items():
        cutoff -= weight
        if cutoff < 0:
            zone = candidate
            break
    damage,impact,posture,knockdown = {
        'HEAD':(R('zone.head_damage'),R('zone.head_impact'),F(1),R('zone.head_knockdown')),
        'TORSO':(F(1),F(1),F(1),F(1)),
        'ARMS':(R('zone.limb_damage'),R('zone.arm_impact'),R('zone.arm_posture'),F(1)),
        'LEGS':(R('zone.limb_damage'),F(1),F(1),R('zone.leg_knockdown'))}[zone]
    if zone == "HEAD":
        damage *= max(R('zone.head_min'), min(R('zone.head_max'), _perk(source, "head_damage_multiplier", 1)))
        impact *= max(R('zone.head_min'), min(R('zone.head_max'), _perk(source, "head_impact_multiplier", 1)))
    if zone in {"ARMS", "LEGS"}:
        hook = "arm_resistance" if zone == "ARMS" else "leg_resistance"
        damage *= 1 - max(0, min(R('zone.limb_resistance_cap'), _perk(target, hook)))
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
    armor = min((number(row.zone_armor_multiplier) for row in covered), default=1)
    if covered:
        armor = max(R('zone.armor_min'), armor - max(0, min(R('zone.limb_resistance_cap'), _perk(target, "zone_armor_bonus"))))
    impact_armor = max((number(row.zone_impact_resistance_multiplier) for row in covered), default=1)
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

