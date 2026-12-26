"""Versioned scalar runtime. Geometry and AI remain separately qualified."""
from fractions import Fraction as F
from app.services.combat_v2.rational_math import *
from app.services.combat_v2.rational_registry import coefficient as C

def scale(value,multiplier,stage,mode='round',minimum=None):
    # Normative stage IDs cannot be inferred from the spelling of a float.
    if stage=='direct.crit':factor=C('direct.crit')
    elif stage=='direct.ambush':factor=C('direct.ambush')
    elif stage=='guard.residual':
        factor=C('guard.perfect_residual' if minimum==0 else 'guard.block_residual')
    else:factor=source(multiplier,stage+'.source')
    public_integer(value,stage+'.input')
    return rounded_integer(F(value)*factor,stage,mode,minimum)

def mitigation(target,multiplier):
    d=F(target.defense_base)*source(multiplier)
    if d<0:raise PrecisionError('INVALID_PHYSICAL_INPUT','mitigation.defense')
    armor=decoded(target.armor_efficiency,4,'derived.armor')
    return quantize(clamp(d/(d+C('direct.defense_divisor'))+min(C('direct.armor_cap'),armor),0,C('direct.armor_cap')))

def after_mitigation(damage,value):
    return rounded_integer(F(damage)*(1-source(value)),'mitigation.damage','floor',1)

def periodic(target,raw,true_damage):
    if true_damage:raise PrecisionError('UNSUPPORTED_CAPABILITY','periodic.true_damage')
    armor=min(C('periodic.armor_cap'),max(F(0),decoded(target.snapshot.armor_efficiency,4)))
    return public_integer(max(1,round(raw*(1-armor*C('periodic.armor_weight')))-target.snapshot.defense_base//3),'periodic.damage')

def perk(actor,key,default=0):
    values=[source(v,'perk.'+key) for v in (actor.snapshot.perk_bonus.get(key),actor.snapshot.passive_modifiers.get(key)) if v is not None]
    result=F(default) if not values else F(1 if default==1 else 0)
    for value in values:result=bounded(result*value if default==1 else result+value,'perk.'+key)
    return result

def modifier(actor,key,tick):
    values=[source(actor.snapshot.perk_bonus.get(key,0)),source(actor.snapshot.passive_modifiers.get(key,0))]
    for effect in actor.active_effects:
        if type(effect.stack_count) is not int or effect.stack_count<1:raise PrecisionError('INVALID_PHYSICAL_INPUT','modifier.stack')
        value=source(effect.payload.get(key,0),'modifier.'+key)
        if effect.expires_at_tick>tick:values.append(bounded(value*effect.stack_count,'modifier.product'))
    if key in ('stagger_received_pct','guard_posture_received_pct'):
        from app.services.combat_v2.rational_anatomy import injury_penalty
        values.append(injury_penalty(actor,'HEAD' if key=='stagger_received_pct' else 'ARMS'))
    return bounded(sum(values,F(0)),'modifier.sum')

def hit_chance(attacker,target,evasion_multiplier=1,bonus=0):
    return quantize(clamp(C('probability.hit_base')+(F(attacker.accuracy)-target.evasion*source(evasion_multiplier))/C('probability.hit_divisor')+source(bonus),C('probability.hit_min'),C('probability.hit_max')))

def crit_chance(attacker,target,bonus=0):
    value=(decoded(attacker.critical_chance_pct,2)-decoded(target.critical_resistance_pct,2))/C('probability.percent')+source(bonus)
    return quantize(clamp(value,0,C('probability.crit_max')))

def public_tree(value):
    """Encode private rational values only at an existing presentation boundary.

    This is not fed back to authoritative state. Public float transport does not
    qualify the associated geometry or AI decision.
    """
    if type(value) is F:
        if abs(value)>SAFE_INTEGER:raise PrecisionError('UNSAFE_SERIALIZATION','rational.presentation')
        return float(value)
    if isinstance(value,dict):return {k:public_tree(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [public_tree(v) for v in value]
    return value

def technical_state(actor):
    """Cancelled replay projection; never re-evaluate the rejected buff/formula.

    Omit unavailable optional diagnostics instead of inventing effective values.
    HP/anatomy/position are the actual guarded state, not a rollback or recovery.
    """
    from app.services.combat_v2.precision_numeric import public_tree as validate
    result=dict(combatant_id=actor.snapshot.combatant_id,hero_id=actor.snapshot.hero_id,
        team_id=actor.snapshot.team_id,hp=actor.hp,stamina=public(source(actor.stamina),3),state=actor.state,
        position_x_cm=actor.position_x_cm,position_z_cm=actor.position_z_cm,facing_deg=actor.facing_deg,
        anatomy_version=2,zone_order=list(actor.snapshot.zone_order),zone_trauma=dict(actor.zone_trauma),injuries=dict(actor.injuries),
        damage_dealt=actor.damage_dealt,damage_taken=actor.damage_taken,healing_done=actor.healing_done,
        technical_numeric_state_unavailable=['effective_attack_power','active_effects'])
    validate(result,'technical_checkpoint')
    return result
