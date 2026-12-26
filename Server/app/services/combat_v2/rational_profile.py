"""Strict precision-v2 reader and numeric contract. No default profile selection."""
from dataclasses import asdict
from decimal import Decimal, localcontext
from fractions import Fraction as F
from types import SimpleNamespace
from app.services.combat_v2.rational_registry import PROFILE, POLICY, CAPABILITY, REGISTRY_JSON, REGISTRY_CHECKSUM, coefficient as C
from app.services.combat_v2.rational_math import provenance, public, quantize
from app.services.combat_v2.precision_numeric import PrecisionError, checksum, public_tree, public_integer, apply_exact

SOURCE_FIELDS=('perk_bonus','passive_modifiers','equipment_coverage','skills')

def runtime_sources(raw):
    records=[]
    def walk(value,path):
        if hasattr(value,'model_dump'):
            value=value.model_dump(mode='json')
        if type(value) in (int,float,Decimal):records.append(dict(path=path,**provenance(value,path)))
        elif isinstance(value,dict):
            for key in sorted(value):walk(value[key],path+'.'+str(key))
        elif isinstance(value,(list,tuple)):
            for i,item in enumerate(value):walk(item,path+'.'+str(i))
    for field in SOURCE_FIELDS:walk(raw.get(field,{}),field)
    return records

def policy_record(totals, raw):
    sources=list(totals.provenance)
    runtime=runtime_sources(raw)
    return dict(id=POLICY,version=2,source_modifiers=sources,source_checksum=checksum(sources),
                registry_json=REGISTRY_JSON,registry_checksum=REGISTRY_CHECKSUM,
                runtime_sources=runtime,runtime_checksum=checksum(runtime))

def derived(effective, generation):
    h,s,d,v,sp,a,l,w=(effective[k] for k in ('health','stamina','defense','vision','speed','agility','luck','willpower'))
    result=dict(max_hp=h+2*d+3*w+5*generation,initiative=3*sp+2*a+v+generation,
                accuracy=(6*v+2*a+l+generation)//2,evasion=(6*a+2*sp+l+generation)//2)
    terms={
        'critical_chance':('crit',[(l,'l'),(v,'v'),(a,'a'),(generation,'g')],C('derived.crit_cap')),
        'critical_resistance':('res',[(w,'w'),(d,'d'),(l,'l'),(generation,'g')],C('derived.crit_cap')),
        'trauma_resistance':('trauma',[(w,'w'),(d,'d'),(h,'h'),(generation,'g')],C('derived.trauma_cap')),
        'recovery_speed':('recovery',[(s,'s'),(w,'w'),(h,'h'),(generation,'g')],None)}
    for key,(prefix,values,cap) in terms.items():
        exact=sum((n*C('derived.'+prefix+'_'+suffix) for n,suffix in values),F(0))
        result[key]=public(min(cap,exact) if cap is not None else exact,2)
    exponent=(d*C('derived.armor_d')+h*C('derived.armor_h')+w*C('derived.armor_w'))*C('derived.armor_scale')
    if exponent>100:armor=F(1)
    else:
        armor=None
        for precision in (100,200,400):
            with localcontext() as ctx:
                ctx.prec=precision
                x=Decimal(exponent.numerator)/Decimal(exponent.denominator)
                low=1-F((-x.next_minus()).exp().next_plus())
                high=1-F((-x.next_plus()).exp().next_minus())
                if quantize(low,4)==quantize(high,4):armor=quantize(low,4);break
        if armor is None:raise PrecisionError('UNREPRESENTABLE_INTERMEDIATE','derived.armor')
    result['armor_efficiency']=float(armor)
    public_tree(result)
    # Same dataclass as the historical resolver, solely a new arithmetic producer.
    from app.core.derived_stats import DerivedStats
    return DerivedStats(**result)

def move_speed(speed,agility):
    return round(max(C('movement.minimum'),min(C('movement.maximum'),C('movement.base')+speed*C('movement.speed')+agility*C('movement.agility'))))

def validate_stat(raw):
    from app.services.combat_v2.raid_profile_contract import PRIMARY
    from app.services.combat_v2.precision_perks import restore_provenance
    contract=raw.get('hero_stat_contract')
    fields={'profile','version','innate','equipment','perks','effective','derived','generation_level','numeric_policy'}
    if not isinstance(contract,dict) or set(contract)!=fields or contract['profile']!=PROFILE or type(contract['version']) is not int or contract['version']!=1:
        raise PrecisionError('STAT_CONTRACT_UNSUPPORTED','rational fields')
    policy=contract['numeric_policy']
    policy_fields={'id','version','source_modifiers','source_checksum','registry_json','registry_checksum','runtime_sources','runtime_checksum'}
    if (not isinstance(policy,dict) or set(policy)!=policy_fields or policy['id']!=POLICY
        or type(policy['version']) is not int or policy['version']!=2
        or policy['registry_json']!=REGISTRY_JSON or policy['registry_checksum']!=REGISTRY_CHECKSUM
        or not isinstance(policy['source_modifiers'],list) or checksum(policy['source_modifiers'])!=policy['source_checksum']
        or policy['runtime_sources']!=runtime_sources(raw) or checksum(policy['runtime_sources'])!=policy['runtime_checksum']):
        raise PrecisionError('NUMERIC_POLICY_UNSUPPORTED','rational provenance')
    totals=restore_provenance(policy['source_modifiers'])
    if totals.snapshot_bonus_map()!=contract['perks']:raise PrecisionError('NUMERIC_POLICY_UNSUPPORTED','perk provenance')
    for layer in ('innate','equipment','effective'):
        values=contract[layer]
        if not isinstance(values,dict) or set(values)!=set(PRIMARY):raise PrecisionError('STAT_CONTRACT_INCOMPLETE',layer)
        for key,value in values.items():
            public_integer(value,layer+'.'+key)
            if layer!='equipment' and value<0:raise PrecisionError('INVALID_PHYSICAL_INPUT',layer+'.'+key)
    generation=contract['generation_level']
    if type(generation) is not int or generation<1:raise PrecisionError('INVALID_PHYSICAL_INPUT','generation')
    for key,value in contract['effective'].items():
        expected=round(apply_exact(contract['innate'][key]+contract['equipment'][key],totals=totals,flat_keys=(key,),percent_keys=(key+'_pct',)))
        if value!=expected or type(raw.get(key+'_base')) is not int or raw[key+'_base']!=value:
            raise PrecisionError('EFFECTIVE_STAT_MISMATCH',key)
    if raw.get('equipment_bonus') or any(k in PRIMARY or k.removesuffix('_pct') in PRIMARY for k in raw.get('perk_bonus',{})):
        raise PrecisionError('DOUBLE_PRIMARY_BONUS','rational runtime')
    expected=asdict(derived(contract['effective'],generation))
    if contract['derived']!=expected:raise PrecisionError('DERIVED_STAT_MISMATCH','rational derived')
    for runtime,key in {'accuracy':'accuracy','evasion':'evasion','initiative':'initiative','critical_chance_pct':'critical_chance','critical_resistance_pct':'critical_resistance','armor_efficiency':'armor_efficiency','trauma_resistance_pct':'trauma_resistance','recovery_speed':'recovery_speed'}.items():
        if type(raw.get(runtime)) not in (int,float) or raw[runtime]!=expected[key]:raise PrecisionError('DERIVED_STAT_MISMATCH',runtime)
    from app.services.combat_v2.stat_coupling import compute_attack_power
    power=max(1,round(apply_exact(compute_attack_power(stamina_total=contract['effective']['stamina']),totals=totals,flat_keys=('attack',),percent_keys=('attack_pct',))))
    if type(raw.get('attack_power')) is not int or raw['attack_power']!=power:raise PrecisionError('EFFECTIVE_STAT_MISMATCH','attack_power')
    public_tree(raw)

def preflight(snapshot):
    validate_stat(snapshot.model_dump(mode='json'))
    if snapshot.move_speed_cm_per_tick!=move_speed(snapshot.speed_base,snapshot.agility_base):raise PrecisionError('DERIVED_STAT_MISMATCH','movement')
    from app.services.combat_v2.precision_runtime import skill_power
    for skill in snapshot.skills:
        for effect in skill.effects:
            if effect.effect_type not in ('damage','heal','buff','debuff','stun','root','silence','control'):
                raise PrecisionError('UNSUPPORTED_CAPABILITY','effect type')
        raw=skill_power(SimpleNamespace(snapshot=snapshot,active_effects=[]),skill)
        public_integer(raw,'skill.raw_power')
        public_integer(round(round(raw*C('direct.crit'))*C('direct.ambush')),'skill.maximum_offensive_stage')
    public_integer(round(round(round(snapshot.attack_power*C('direct.crit'))*C('direct.ambush'))*C('zone.head_damage')),'basic.maximum_offensive_stage')
    return dict(status='SUPPORTED_GUARDED_PARTIAL',policy=POLICY,whole_combat_proven=False)
