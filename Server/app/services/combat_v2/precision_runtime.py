"""New-profile guards at source and pre-HP boundaries; legacy paths are inert."""
from fractions import Fraction as F
from app.services.combat_v2.precision_numeric import *


def active(context):
    return getattr(context, 'combat_profile', None) in (PROFILE, 'raid_full_hero_v2_precision_v2')


def attack_power(actor):
    base=integer(actor.snapshot.attack_power,'attack.base')
    for effect in actor.active_effects:
        if effect.stat_key=='attack_power':
            number,_=source_number(effect.magnitude,'attack.buff')
            base+=round(number)
    return public_integer(max(1,base),'attack.buff_sum')


def skill_power(caster,skill):
    from app.services.combat_v2.skill_runtime import _SCALING_KEYS, _direct_effects
    effects=_direct_effects(skill.effects,effect_type='damage')
    base=max([skill.base_power,1]+[round(source_number(e.magnitude,'skill.effect')[0]) for e in effects])
    scaling=0
    for mapping in [skill.metadata]+[e.payload for e in effects]:
        found=False
        for key in _SCALING_KEYS:
            if key in mapping:
                scaling=mapping[key];found=True;break
        if found:break
    return exact_skill_power(attack_power(caster),base,scaling)


def scale(context, value, multiplier, *, stage, mode='round', minimum=None):
    """Exact agreed result or rejection; no arbitrary decimal policy selection."""
    from app.services.combat_v2.rational_math import active as rational
    if rational(context):
        from app.services.combat_v2.rational_runtime import scale as exact_scale
        return exact_scale(value,multiplier,stage,mode,minimum)
    public_integer(value,stage+'.input')
    candidates=[]
    for decimal in (False,True):
        product=bounded(F(value)*coefficient(multiplier,decimal=decimal),stage)
        result=product.numerator//product.denominator if mode=='floor' else round(product)
        if minimum is not None:result=max(minimum,result)
        candidates.append(result)
    if candidates[0]!=candidates[1]:
        raise PrecisionError('COEFFICIENT_CONTRACT_UNRESOLVED',stage)
    return public_integer(candidates[0],stage+'.result')


def mitigation(target, multiplier, actual):
    values=[]
    for decimal in (False,True):
        d=F(target.defense_base)*coefficient(multiplier,decimal=decimal)
        armor=min(coefficient(.85,decimal=decimal),coefficient(target.armor_efficiency,decimal=decimal))
        values.append(min(coefficient(.85,decimal=decimal),max(F(0),d/(d+120) + armor)))
    rounded_consensus(values,actual,'mitigation.coefficient',digits=6)


def after_mitigation(context, damage, mitigation_value):
    from app.services.combat_v2.rational_math import active as rational
    if rational(context):
        from app.services.combat_v2.rational_runtime import after_mitigation as exact
        return exact(damage,mitigation_value)
    public_integer(damage,'mitigation.input')
    results=[]
    for decimal in (False,True):
        p=F(damage)*(1-coefficient(mitigation_value,decimal=decimal))
        results.append(max(1,p.numerator//p.denominator))
    if results[0]!=results[1]:
        raise PrecisionError('COEFFICIENT_CONTRACT_UNRESOLVED','mitigation.floor')
    return public_integer(results[0],'mitigation.damage')


def periodic_amount(context,target,raw,true_damage,legacy):
    from app.services.combat_v2.rational_math import active as rational
    if rational(context):
        from app.services.combat_v2.rational_runtime import periodic
        return periodic(target,raw,true_damage)
    public_integer(raw,'periodic.raw')
    if true_damage:
        # No strict source capability currently proves this hook assignable.
        raise PrecisionError('UNSUPPORTED_CAPABILITY','periodic.true_damage')
    results=[]
    for decimal in (False,True):
        armor=min(coefficient(.9,decimal=decimal),max(F(0),coefficient(target.snapshot.armor_efficiency,decimal=decimal)))
        value=F(raw)*(1-armor*coefficient(.55,decimal=decimal))
        results.append(max(1,max(0,round(value))-target.snapshot.defense_base//3))
    if results[0]!=results[1]:
        raise PrecisionError('COEFFICIENT_CONTRACT_UNRESOLVED','periodic.mitigation')
    if legacy!=results[0]:
        raise PrecisionError('UNREPRESENTABLE_INTERMEDIATE','periodic.mitigation')
    return legacy


def pre_contact(context,source,target,damage,*,raw,zone=None,ability=None,kind='direct',effect=None):
    if not active(context):return
    public_integer(damage,'contact.damage');public_integer(raw,'contact.raw')
    integer(target.hp,'contact.pre_hp')
    if target.hp<=0:raise PrecisionError('INVALID_PHYSICAL_INPUT','contact.dead_target')
    for actor,field in ((target,'damage_taken'),(source,'damage_dealt')):
        if actor is not None:public_integer(getattr(actor,field)+damage,'counter.'+field)
    if source is not None:
        public_integer(context.team_damage_total.get(source.snapshot.team_id,0)+damage,'counter.team')
    # Private collector observes exact values before caller applies HP or trauma.
    if context.precision_evidence is not None:
        context.precision_evidence.capture(context,source,target,damage,raw=raw,zone=zone,ability=ability,kind=kind,effect=effect)


def validate_dynamic(context):
    """Finite/public counters and source buffs; not a claim of all AI math proof."""
    from app.services.combat_v2.qualified_contract import active as qualified
    if qualified(context):
        from app.services.combat_v2.qualified_runtime import validate
        validate(context)
    from app.services.combat_v2.rational_math import active as rational, source as exact
    for actor in context.combatants_by_id.values():
        if rational(context):
            stamina=exact(actor.stamina,'runtime.stamina')
            if not 0<=stamina<=actor.snapshot.stamina_base:
                raise PrecisionError('INVALID_PHYSICAL_INPUT','runtime.stamina.range')
            for effect in actor.active_effects:
                if type(effect.stack_count) is not int or effect.stack_count<1:
                    raise PrecisionError('INVALID_PHYSICAL_INPUT','runtime.stack_count')
                public_tree(effect.payload,'runtime.effect_payload')
        for field in ('hp','damage_taken','damage_dealt','healing_done'):
            public_integer(getattr(actor,field),'runtime.'+field)
        if not __import__('math').isfinite(actor.stamina) or abs(actor.stamina)>SAFE_INTEGER:
            raise PrecisionError('UNREPRESENTABLE_INTERMEDIATE','runtime.stamina')
        attack_power(actor)
        for effect in actor.active_effects:
            source_number(effect.magnitude,'runtime.effect')
            if abs(effect.magnitude)>SAFE_INTEGER:
                raise PrecisionError('UNSUPPORTED_NUMERIC_DOMAIN','runtime.effect')


def pre_heal(context,source,target,amount,raw):
    if not active(context):return
    public_integer(raw,'heal.raw');public_integer(amount,'heal.applied')
    public_integer(target.hp+amount,'heal.resulting_hp')
    if source is not None:public_integer(source.healing_done+amount,'counter.healing_done')
