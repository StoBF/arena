"""Exact six-zone pressure, fixed-point trauma, and private fractional resources."""
from app.services.combat_v2.rational_math import *
from app.services.combat_v2.rational_runtime import perk
from app.services.combat_v2.anatomy_policy import ZONES, family_severity

def pressure(*,damage,max_hp,zone,impact_ratio=0,knockdown=False,outcome='hit',armor=1,armor_impact=1,dealt=1,received=1,resistance=0):
    if type(damage) is not int or type(max_hp) is not int or max_hp<=0 or zone not in ZONES:
        raise PrecisionError('INVALID_PHYSICAL_INPUT','trauma.source')
    damage_part=C('trauma.damage')*damage/max_hp
    impact_part=min(C('trauma.impact_cap'),C('trauma.impact')*max(0,source(impact_ratio))+C('trauma.knockdown')*bool(knockdown))
    square=clamp(armor,C('zone.armor_min'),1)/clamp(armor_impact,1,C('zone.armor_impact_max'))
    defense=C('trauma.'+outcome) if outcome in ('hit','block','perfect_block') else F(0)
    factor=clamp(dealt,0,2)*clamp(received,0,2)*(1-clamp(resistance,0,1))
    added=min(C('trauma.single_cap'),sqrt_product_quantized(square,(damage_part+impact_part)*defense*factor))
    return dict(trauma_added=added,trauma_damage_component=quantize(damage_part),trauma_impact_component=quantize(impact_part),
                trauma_zone_multiplier=F(1),trauma_armor_modifier=sqrt_product_quantized(square),trauma_defense_modifier=defense,trauma_perk_modifier=quantize(factor))

def injury_penalty(actor,zone):
    severity=family_severity(actor.injuries,zone)
    return (C('injury.'+severity) if severity else F(0))*(1-clamp(perk(actor,'injury_effect_resistance'),0,1))

def trauma_state(before,added,threshold_factor):
    prior=decoded(before) if type(before) is float else source(before)
    after=quantize(min(C('trauma.zone_cap'),prior+source(added)))
    thresholds=[C('trauma.'+k)*clamp(threshold_factor,F(1,2),2) for k in ('minor','moderate','severe')]
    return prior,after,thresholds,sum(after>=t for t in thresholds)

def stamina_step(actor,amount,reason,restore):
    maximum=F(actor.snapshot.stamina_base)
    before=source(actor.stamina,'stamina.current')
    if not 0<=before<=maximum:raise PrecisionError('INVALID_PHYSICAL_INPUT','stamina.range')
    # The recovery caller supplies the registered rational literal. A reason
    # label alone must never reinterpret a historical stored Float amount.
    value=source(amount,'stamina.amount')
    if value<0:raise PrecisionError('INVALID_PHYSICAL_INPUT','stamina.amount')
    if restore and reason in ('idle','guard','retreat_distance_gain'):value*=1-injury_penalty(actor,'TORSO')
    after=min(maximum,before+value) if restore else max(F(0),before-value)
    bounded(after,'stamina.result')
    return before,after
