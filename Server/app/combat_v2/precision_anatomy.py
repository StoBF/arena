"""Isolated legacy-equivalence contracts; no combat writer or death authority.

Functions consume private operation inputs, not replay presentation. Their
certificates qualify individual arithmetic stages only. Callers must not promote
a complete contact until hit selection, impact, geometry and all prior state
transitions are also qualified. No existing profile dispatches here implicitly.
"""
from fractions import Fraction as F

from app.services.combat_v2 import precision_binary64 as B
from app.services.combat_v2.precision_numeric import PrecisionError, SAFE_INTEGER, integer
from app.services.combat_v2.anatomy_policy import FAMILIES, ZONES

POLICY = "legacy_binary64_anatomy_audit_v1"
# Frozen values, intentionally independent of mutable production tuning modules.
COEFFICIENTS = {
    "damage_scale": 100.0, "impact_scale": 2.0, "impact_cap": 6.0,
    "knockdown_pressure": 2.0, "single_hit_cap": 30.0, "zone_cap": 100.0,
    "thresholds": (30.0, 55.0, 85.0),
    "defense": {"hit": 1.0, "block": 0.5, "perfect_block": 0.2},
    "penalty": {"MINOR": 0.04, "MODERATE": 0.08, "SEVERE": 0.12},
    "regen": {"idle": 0.9, "guard": 0.5, "retreat_distance_gain": 0.2},
}


def finite(value, stage):
    v = B.source(value, stage)
    if abs(v) > SAFE_INTEGER:
        raise PrecisionError("UNSUPPORTED_NUMERIC_DOMAIN", stage)
    return v


def clamp(v, low, high):
    return max(F(low), min(F(high), v))


def pressure(*, damage, max_hp, zone, impact_ratio=0, knockdown=False,
             outcome="hit", armor=1, armor_impact=1, dealt=1, received=1,
             resistance=0):
    """Exact operation-by-operation model of trauma_pressure.pressure.

    All external scalar inputs are finite int/binary64/Decimal, abs <= 2^53-1;
    damage/max_hp are strict integers, maximum positive. Unknown locations are
    rejected rather than assigned. Rounded impact_ratio is an existing runtime
    handoff, but this function alone does not qualify its upstream computation.
    """
    integer(damage, "trauma.damage")
    integer(max_hp, "trauma.max_hp")
    if max_hp == 0 or zone not in ZONES or type(knockdown) is not bool:
        raise PrecisionError("INVALID_PHYSICAL_INPUT", "trauma.identity")
    values = [finite(v, "trauma.source") for v in
              (impact_ratio, armor, armor_impact, dealt, received, resistance)]
    impact_ratio, armor, armor_impact, dealt, received, resistance = values
    eligible = damage > 0 and outcome in COEFFICIENTS["defense"]
    damage_part = B.div(B.mul(F(100), F(damage)), F(max_hp)) if eligible else F(0)
    impact_part = min(F(6), B.add(B.mul(F(2), max(F(0), impact_ratio)), F(2 * knockdown))) if eligible else F(0)
    armor_factor = B.sqrt(B.div(clamp(armor, F(1, 2), 1), clamp(armor_impact, 1, 2)))
    defense_factor = B.source(COEFFICIENTS["defense"].get(outcome, 0.0))
    perk_factor = B.mul(B.mul(clamp(dealt, 0, 2), clamp(received, 0, 2)), B.sub(F(1), clamp(resistance, 0, 1)))
    # Ordinary zone trauma factors are all exactly 1. Fatality weights are absent.
    added = B.mul(B.mul(B.mul(B.add(damage_part, impact_part), armor_factor), defense_factor), perk_factor)
    return dict(trauma_added=B.quantize(min(F(30), added)),
                trauma_damage_component=B.quantize(damage_part),
                trauma_impact_component=B.quantize(impact_part),
                trauma_zone_multiplier=F(1), trauma_armor_modifier=B.quantize(armor_factor),
                trauma_defense_modifier=defense_factor, trauma_perk_modifier=B.quantize(perk_factor))


def verify_pressure(actual, **inputs):
    expected = pressure(**inputs)
    if set(actual) != set(expected):
        raise PrecisionError("NUMERIC_STAGE_MISMATCH", "trauma.result_fields")
    for key, value in expected.items():
        B.check(actual[key], value, "trauma." + key)
    return {"policy": POLICY, "classification": "EQUIVALENT_LEGACY",
            "stage": "trauma_pressure", "whole_combat_proven": False,
            "direct_contact_qualified": False}


def accumulate(before, added):
    """Private six-place state -> private six-place state; preserve legacy addition."""
    prior_micro = B.encoded_micro(before)
    current_micro = B.encoded_micro(added, maximum=30_000_000)
    after = B.quantize(min(F(100), B.add(B.source(before), B.source(added))))
    after_micro = B.encoded_micro(float(after))
    return dict(prior_micro=prior_micro, current_micro=current_micro,
                after_micro=after_micro, retained_micro=after_micro-prior_micro)


def injury_level(after, threshold_factor=1):
    B.encoded_micro(after)
    factor = clamp(finite(threshold_factor, "injury.threshold"), F(1, 2), 2)
    # Comparison uses original private binary64 state, never a displayed label.
    return sum(B.source(after) >= B.mul(F(t), factor) for t in (30, 55, 85))


def penalty(severity, resistance=0):
    if severity is not None and severity not in COEFFICIENTS["penalty"]:
        raise PrecisionError("INVALID_PHYSICAL_INPUT", "injury.severity")
    r = clamp(finite(resistance, "injury.resistance"), 0, 1)
    return B.mul(B.source(COEFFICIENTS["penalty"].get(severity, 0)), B.sub(F(1), r))


def stamina_step(*, current, maximum, amount, restore, injury_penalty=0):
    """Exact binary64 fractional resource contract, with non-vanishing guards.

    This models a single operation, not regen eligibility/timing or AI policy.
    A guard rejects a nonzero operation lost to rounding; it does not shrink the
    maximum or change the existing profile's behavior. Use only in isolated runs.
    """
    integer(maximum, "stamina.maximum")
    c, a, p = (finite(v, "stamina.source") for v in (current, amount, injury_penalty))
    if not 0 <= c <= maximum or a < 0 or not 0 <= p <= B.source(0.12) or type(restore) is not bool:
        raise PrecisionError("INVALID_PHYSICAL_INPUT", "stamina.state")
    a = B.mul(a, B.sub(F(1), p)) if restore else a
    after = min(F(maximum), B.add(c, a)) if restore else max(F(0), B.sub(c, a))
    if a > 0 and ((restore and c < maximum) or (not restore and c > 0)) and after == c:
        raise PrecisionError("VANISHING_RESOURCE_OPERATION", "stamina.recovery" if restore else "stamina.cost")
    return after


def posture(*, before, raw_power, variant_pressure, skill_multiplier=1,
            zone_multiplier=1, received_pct=0, perfect=False):
    integer(raw_power, "posture.raw")
    b, v, s, z, r = (finite(x, "posture.source") for x in
                     (before, variant_pressure, skill_multiplier, zone_multiplier, received_pct))
    if not 0 <= b <= 100 or v < 0 or z < 0 or type(perfect) is not bool:
        raise PrecisionError("INVALID_PHYSICAL_INPUT", "posture.state")
    pressure = B.mul(v, clamp(B.div(F(raw_power), F(10)), F(1, 2), 3))
    pressure = B.mul(B.mul(B.mul(pressure, max(F(0), s)), z), max(F(0), B.add(F(1), r)))
    pressure = B.quantize(B.mul(pressure, B.source(0.35) if perfect else F(1)))
    return pressure, B.quantize(max(F(0), B.sub(b, pressure)))


def impact(*, attack, power_flat, variant, skill, critical, power_pct,
           block, zone, armor_impact, defense, resistance_flat,
           resistance_pct, guarding):
    """Scalar impact core. Geometry, modifier provenance and immunity are separate."""
    integer(attack, "impact.attack")
    vals = [finite(v, "impact.source") for v in (power_flat, variant, skill,
            critical, power_pct, block, zone, armor_impact, defense,
            resistance_flat, resistance_pct, guarding)]
    flat, variant, skill, critical, pct, block, zone, armor, defense, flat_r, pct_r, guard = vals
    if armor <= 0:
        raise PrecisionError("INVALID_PHYSICAL_INPUT", "impact.armor_divisor")
    power = max(F(0), B.add(F(attack), flat))
    for factor in (variant, max(F(0), skill), critical, max(F(0), B.add(F(1), pct)), block):
        power = B.mul(power, factor)
    power = B.mul(power, B.div(zone, armor))
    resistance = max(F(1), B.mul(B.mul(B.add(B.add(F(10), defense), flat_r),
                                     max(F(0), B.add(F(1), pct_r))), guard))
    ratio = B.div(power, resistance)
    return dict(power=power, resistance=resistance, ratio=ratio)


def knockdown(*, ratio, variant, power_pct=0, skill_power=1,
              resistance_pct=0, defense_resistance=1, zone=1,
              threshold_bonus=0, threshold_reduction=0, skill_reduction=0,
              defense=0, duration_pct=0, get_up_pct=0):
    """Scalar pressure/threshold/timing, before life/immunity/geometry eligibility."""
    vals = [finite(v, "knockdown.source") for v in (ratio, variant, power_pct,
        skill_power, resistance_pct, defense_resistance, zone, threshold_bonus,
        threshold_reduction, skill_reduction, defense, duration_pct, get_up_pct)]
    ratio, variant, p, sp, r, dr, z, tb, tr, sr, defense, duration, getup = vals
    power = B.mul(max(F(0), B.add(F(1), p)), max(F(0), sp))
    resistance = B.mul(max(B.source(0.1), B.add(F(1), r)), dr)
    if resistance <= 0 or defense < 0:
        raise PrecisionError("INVALID_PHYSICAL_INPUT", "knockdown.divisor")
    threshold = max(B.source(0.1), B.sub(B.sub(B.add(B.source(2.1), tb), tr), sr))
    pressure = B.mul(B.div(B.mul(B.mul(ratio, variant), power), resistance), z)
    base = B.add(F(8), B.mul(max(F(0), B.sub(pressure, threshold)), F(2)))
    time = B.div(B.mul(base, max(F(0), B.add(F(1), duration))), B.add(F(1), B.div(defense, F(20))))
    ceil = lambda v: -(-v.numerator // v.denominator)
    total = max(6, min(12, ceil(time)))
    up = max(1, min(total-1, ceil(B.div(F(2), max(B.source(0.1), B.add(F(1), getup))))))
    down = max(1, total-2)
    total = max(6, min(12, down+up))
    return dict(pressure=pressure, threshold=threshold, numeric_qualifies=pressure >= threshold,
                recovery_ticks=total, get_up_ticks=up, downed_ticks=total-up)


def stacked_modifier(*, snapshot_value, passive_value, effects, tick, injury=0):
    """Validate at consumption; mirror ordered _modifier accumulation exactly.

    effects: (raw payload value, integer stack_count, integer expiry) triples.
    A malformed/nonfinite contribution may never disappear through filtering.
    Bounds are diagnostic admission failures, not gameplay clamps.
    """
    integer(tick, "modifier.tick")
    values=[finite(snapshot_value,"modifier.snapshot"),finite(passive_value,"modifier.passive")]
    for raw, count, expiry in effects:
        integer(count,"modifier.stack_count");integer(expiry,"modifier.expiry")
        if count < 1:raise PrecisionError("INVALID_PHYSICAL_INPUT","modifier.stack_count")
        value=finite(raw,"modifier.payload")
        if expiry <= tick:continue
        product=B.nearest(F(raw)*count) if type(raw) is int else B.mul(value,F(count))
        if abs(product)>SAFE_INTEGER:
            raise PrecisionError("UNSUPPORTED_NUMERIC_DOMAIN","modifier.product")
        values.append(product)
    values.append(finite(injury,"modifier.injury"))
    result=F(0)
    for value in values:
        result=B.add(result,value)
        if abs(result)>SAFE_INTEGER:
            raise PrecisionError("UNSUPPORTED_NUMERIC_DOMAIN","modifier.sum")
    return result
