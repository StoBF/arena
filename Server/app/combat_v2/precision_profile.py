"""Precision profile validation; rejects ambiguous coefficient outcomes."""
from decimal import Decimal, localcontext
from fractions import Fraction as F

from app.services.combat_v2.precision_numeric import *


def validate_derived(effective, generation, derived):
    h,s,d,v,sp,a,l,w = (effective[k] for k in ("health","stamina","defense","vision","speed","agility","luck","willpower"))
    exact_ints = dict(max_hp=h+2*d+3*w+5*generation, initiative=3*sp+2*a+v+generation,
                     accuracy=(6*v+2*a+l+generation)//2, evasion=(6*a+2*sp+l+generation)//2)
    for key, value in exact_ints.items():
        public_integer(value, "derived."+key)
        if value != getattr(derived,key):
            raise PrecisionError("UNREPRESENTABLE_INTERMEDIATE", "derived."+key)
    expressions = {
        "critical_chance": ([(l,1.5),(v,.8),(a,.3),(generation,.1)],75),
        "critical_resistance": ([(w,1.2),(d,.8),(l,.3),(generation,.1)],75),
        "trauma_resistance": ([(w,2.0),(d,1.5),(h,.02),(generation,.2)],95),
        "recovery_speed": ([(s,.3),(w,.4),(h,.01),(generation,.1)],None),
    }
    for key,(terms,cap) in expressions.items():
        values=[]
        for decimal in (False,True):
            value=sum((F(n)*coefficient(c,decimal=decimal) for n,c in terms),F(0))
            values.append(min(F(cap),value) if cap is not None else value)
        rounded_consensus(values,getattr(derived,key),"derived."+key,digits=2)
    # Decimal.exp is correctly rounded; one representable neighbor on either
    # side bounds the result. Both interpretations must quantize identically.
    armor_values=[]
    for decimal in (False,True):
        exponent=(3*d+F(h)*coefficient(.05,decimal=decimal)+F(w)*coefficient(.5,decimal=decimal))*coefficient(.005,decimal=decimal)
        if exponent > 100:
            armor_values.extend((F(999999,1000000),F(1)))  # e^-100 < 10^-6.
        else:
            with localcontext() as ctx:
                ctx.prec=100
                x=Decimal(exponent.numerator)/Decimal(exponent.denominator)
                # Include division rounding before the decreasing exp function.
                lo=(-x.next_plus()).exp().next_minus()
                hi=(-x.next_minus()).exp().next_plus()
                armor_values.extend((1-F(hi),1-F(lo)))
    rounded_consensus(armor_values,derived.armor_efficiency,"derived.armor",digits=4)


def policy_record(totals):
    sources=list(totals.provenance)
    return dict(id=POLICY,version=1,source_modifiers=sources,source_checksum=checksum(sources))


def validate_stat(raw):
    from app.services.combat_v2.raid_profile_contract import validate_stat_contract,RAID_FULL
    from app.core.derived_stats import CoreStats,compute_derived
    contract=raw.get('hero_stat_contract',{})
    if set(contract)!={'profile','version','innate','equipment','perks','effective','derived','generation_level','numeric_policy'}:
        raise PrecisionError('STAT_CONTRACT_UNSUPPORTED','precision fields')
    policy=contract['numeric_policy']
    if (not isinstance(policy,dict) or set(policy)!={'id','version','source_modifiers','source_checksum'}
        or policy['id']!=POLICY or type(policy['version']) is not int or policy['version']!=1
        or not isinstance(policy['source_modifiers'],list) or checksum(policy['source_modifiers'])!=policy['source_checksum']):
        raise PrecisionError('NUMERIC_POLICY_UNSUPPORTED','provenance')
    legacy=dict(contract);legacy.pop('numeric_policy');legacy['profile']=RAID_FULL
    validate_stat_contract({**raw,'hero_stat_contract':legacy})
    from app.services.combat_v2.precision_perks import restore_provenance
    totals=restore_provenance(policy['source_modifiers'])
    if totals.snapshot_bonus_map()!=contract['perks']:
        raise PrecisionError('NUMERIC_POLICY_UNSUPPORTED','perk totals')
    for key,value in contract['effective'].items():
        expected=round(apply_exact(contract['innate'][key]+contract['equipment'][key],totals=totals,flat_keys=(key,),percent_keys=(key+'_pct',)))
        if value!=expected:
            raise PrecisionError('EFFECTIVE_STAT_MISMATCH','precision.'+key)
    runtime_derived={'accuracy':'accuracy','evasion':'evasion','initiative':'initiative',
        'critical_chance_pct':'critical_chance','critical_resistance_pct':'critical_resistance',
        'armor_efficiency':'armor_efficiency','trauma_resistance_pct':'trauma_resistance','recovery_speed':'recovery_speed'}
    for runtime_key,derived_key in runtime_derived.items():
        if type(raw.get(runtime_key)) not in (int,float) or raw[runtime_key]!=contract['derived'][derived_key]:
            raise PrecisionError('DERIVED_STAT_MISMATCH',runtime_key)
    from app.services.combat_v2.stat_coupling import compute_attack_power
    power=max(1,round(apply_exact(compute_attack_power(stamina_total=contract['effective']['stamina']),totals=totals,flat_keys=('attack',),percent_keys=('attack_pct',))))
    if type(raw.get('attack_power')) is not int or raw['attack_power']!=power:
        raise PrecisionError('EFFECTIVE_STAT_MISMATCH','attack_power')
    validate_derived(contract['effective'],contract['generation_level'],compute_derived(CoreStats(**contract['effective'],generation_level=contract['generation_level'])))
    public_tree(raw)


def validate_stamina_capacity(maximum):
    from app.services.combat_v2.stamina_runtime import RETREAT_REGEN_PER_TICK
    from app.services.combat_v2.trauma_config import MAX_INJURY_PENALTY
    # Operation-specific admission failure: an existing recovery quantum must
    # not disappear at this magnitude. This is not an attribute/ledger cap and
    # does not prove the remaining fractional resource arithmetic.
    quantum=RETREAT_REGEN_PER_TICK*(1-MAX_INJURY_PENALTY)
    if maximum and float(maximum)+quantum==float(maximum):
        raise PrecisionError('UNREPRESENTABLE_INTERMEDIATE','stamina.recovery_quantum')


def preflight(snapshot):
    """Mandatory paths, including the public contract, checked before any battle."""
    from app.services.combat_v2.precision_runtime import skill_power
    from types import SimpleNamespace
    public_tree(snapshot.model_dump(mode='json'))
    validate_stat(snapshot.model_dump(mode='json'))
    validate_stamina_capacity(snapshot.stamina_base)
    # Movement's cap is gameplay, not a numeric workaround. Prove both source
    # interpretations give the already computed integer at its rounding point.
    move=[min(80,max(15,round(18+F(snapshot.speed_base)*coefficient(1.8,decimal=d)+F(snapshot.agility_base)*coefficient(.8,decimal=d)))) for d in (False,True)]
    rounded_consensus(list(map(F,move)),snapshot.move_speed_cm_per_tick,'movement')
    for skill in snapshot.skills:
        # Magnitudes are already binary64 in compiled runtime: source checks in
        # the resolver prevent losing source integer information at compilation.
        for effect in skill.effects:
            if effect.effect_type not in ('damage','heal','buff','debuff','stun','root','silence','control'):
                raise PrecisionError('UNSUPPORTED_CAPABILITY','numeric effect path')
            if abs(effect.magnitude)>SAFE_INTEGER:
                raise PrecisionError('UNSUPPORTED_NUMERIC_DOMAIN','effect magnitude')
        fake=SimpleNamespace(snapshot=snapshot,active_effects=[])
        raw=skill_power(fake,skill)
        public_integer(raw,'skill.raw_power')
        # Raw, crit and ambush stages are public event fields even if the
        # target ultimately blocks or mitigates the attack.
        public_integer(round(F(raw)*F(3,2))*5,'skill.maximum_offensive_stage')
    public_integer(round(F(round(F(snapshot.attack_power)*F(3,2))*5)*F(11,10)),'basic.maximum_offensive_stage')
    return {'status':'SUPPORTED_BOUNDED','policy':POLICY,'dynamic_guards_required':True,
            'scope':'source_layers_and_guarded_damage','whole_combat_proven':False}
