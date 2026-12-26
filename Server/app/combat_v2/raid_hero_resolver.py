"""Explicit Raid E policy. Called only via the opt-in pure resolver."""
from dataclasses import asdict
import math
import json
from collections.abc import Mapping
from app.core.derived_stats import CoreStats, compute_derived
from app.core.item_stat_map import ITEM_BONUS_STAT_MAP
from app.domain.management_health import health_reference, PRIMARY
from app.services.combat_v2.raid_profile_contract import RAID_FULL, RaidAdmissionError
from app.services.combat_v2.perk_modifiers import build_perk_modifier_totals
from app.services.combat_v2.skill_compiler import compile_hero_skills
from app.services.combat_v2.skill_runtime import classify_skill
from app.services.combat_v2.stat_coupling import compute_attack_power, compute_move_speed_cm_per_tick, compute_basic_attack_interval_ticks, compute_vision_range_cm
from app.services.combat_v2.anatomy_policy import healthy_state
from app.services.combat_v2.runtime_models import CombatantSnapshot

MAX_SAFE = 2**53-1

def exact_runtime(value, field, *, signed=False):
    if type(value) is not int or not (-MAX_SAFE if signed else 0) <= value <= MAX_SAFE:
        raise RaidAdmissionError("NUMERIC_ENVELOPE", field)
    return value

def finite_tree(value, path="snapshot"):
    if isinstance(value, Mapping):
        for k,v in value.items(): finite_tree(v, path+"."+str(k))
    elif isinstance(value, (list,tuple)):
        for v in value: finite_tree(v,path)
    elif type(value) is int and abs(value)>MAX_SAFE or type(value) is float and (not math.isfinite(value) or abs(value)>MAX_SAFE):
        raise RaidAdmissionError("NUMERIC_ENVELOPE",path)

def _number(value, field, *, nonnegative=False):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value)>MAX_SAFE or (nonnegative and value<0):
        raise RaidAdmissionError("INVALID_CAPABILITY_NUMBER",field)

def _metadata_numbers(raw, specs):
    if raw is None or raw == "":return
    values=json.loads(raw) if isinstance(raw,str) else raw
    if not isinstance(values,Mapping):raise RaidAdmissionError("INVALID_CAPABILITY_METADATA","object required")
    for key,value in values.items():
        spec=specs.get(str(key).strip().lower())
        if spec is not None and spec.coerce in (int,float):
            _number(value,str(key))
            if spec.coerce is int and int(value)!=value:
                raise RaidAdmissionError("INVALID_CAPABILITY_INTEGER",str(key))

def _apply(base, *, totals, flat_keys=(), percent_keys=()):
    """Same coefficient order as legacy; reject unsafe intermediate arithmetic."""
    value=float(base)
    _number(value,"modifier.base")
    for key in flat_keys:
        value+=totals.flat(key)
        _number(value,"modifier."+key)
    for key in percent_keys:
        value*=totals.percent_factor(key)
        _number(value,"modifier."+key)
    return value

def required_abilities(hero, tick_rate, *, precision=False):
    from app.services.combat_v2.skill_metadata_schema import _SKILL_METADATA_SPECS, _EFFECT_SCALING_SPECS
    exact_runtime(tick_rate,"tick_rate")
    if tick_rate<1:raise RaidAdmissionError("INVALID_TICK_RATE","tick_rate")
    for name in ("skills", "perks", "equipment_items", "tags"):
        if getattr(hero,name,None) is None:
            raise RaidAdmissionError("LOADOUT_NOT_LOADED",name)
    active = [s for s in hero.skills if getattr(s,"is_active",True)]
    for row in [*hero.skills,*hero.perks]:
        if type(getattr(row,"is_active",True)) is not bool:
            raise RaidAdmissionError("INVALID_CAPABILITY_ACTIVE_FLAG","is_active")
    for row in active:
        catalog=getattr(row,"catalog_entry",None)
        if catalog is None or getattr(catalog,"has_kill_trigger",False):
            raise RaidAdmissionError("REQUIRED_SKILL_UNSUPPORTED",str(getattr(row,"id",None)))
        for source,fields in ((row,("power_value","cooldown_value","stamina_cost_value","radius_value","duration_value")),
                              (catalog,("power_base","cooldown_base","stamina_cost_base","radius_base","duration_base"))):
            for field in fields:
                value=getattr(source,field,None)
                if value is not None:_number(value,field,nonnegative=True)
        _metadata_numbers(getattr(row,"payload_json",None),_SKILL_METADATA_SPECS)
        _metadata_numbers(getattr(catalog,"metadata_json",None),_SKILL_METADATA_SPECS)
        for effect in row.effects:
            _number(getattr(effect,"effect_value",None),"effect_value")
            _metadata_numbers(getattr(effect,"effect_scaling_json",None),_EFFECT_SCALING_SPECS)
    skills,warnings=compile_hero_skills(hero=hero,tick_rate=tick_rate,strict_metadata=True)
    # Catalog power -> direct damage is an existing declared compiler contract.
    # It is acceptable only if the resulting whole skill is executable below.
    bad=[w.code for w in warnings if w.code not in {"inactive_skill", "skill_missing_effect_rows"}]
    if bad or len(skills)!=len(active) or any(classify_skill(s) is None for s in skills):
        raise RaidAdmissionError("REQUIRED_SKILL_UNSUPPORTED",str(bad))
    if len({s.skill_instance_id for s in skills}) != len(skills):
        raise RaidAdmissionError("DUPLICATE_SKILL_ID","skills")
    for row in hero.perks:
        if not getattr(row,"is_active",True): continue
        exact_runtime(getattr(row,"level",None),"perk.level")
        if row.level < 1 or not isinstance(getattr(getattr(row,"perk",None),"modifiers",None),Mapping):
            raise RaidAdmissionError("REQUIRED_PERK_UNSUPPORTED","perk")
    if precision:
        from app.services.combat_v2.precision_perks import build_exact_perks
        perks=build_exact_perks(hero.perks,hero_id=hero.id)
    else:
        perks=build_perk_modifier_totals(hero.perks,hero_id=hero.id)
    if perks.warnings:
        raise RaidAdmissionError("REQUIRED_PERK_UNSUPPORTED",str([w.code for w in perks.warnings]))
    for s in skills: finite_tree(s.model_dump())
    return skills,perks

def project_raid_full(hero, context, *, precision=False, rational=False):
    from app.services.combat_v2.hero_combat_resolver import LegacyPvpProjection
    from app.services.combat_v2.hit_location_runtime import equipment_coverage
    if rational: precision=True
    reference=health_reference(hero)
    if any(getattr(hero,k,None) is not False for k in ("is_dead","is_permadead","is_deleted","is_on_auction")) or not reference.full:
        raise RaidAdmissionError("HERO_NOT_READY","management health/lifecycle")
    innate={k:exact_runtime(getattr(hero.stats,k,None),k) for k in PRIMARY}
    generation=exact_runtime(hero.hero_generation_level,"generation")
    skills,perks=required_abilities(hero,context.tick_rate,precision=precision)
    apply = _apply
    if precision:
        from app.services.combat_v2.precision_numeric import apply_exact, PROFILE, wire_number, PrecisionError
        from app.services.combat_v2.precision_profile import validate_derived, policy_record, preflight
        apply = apply_exact
    gear=dict.fromkeys(PRIMARY,0)
    for eq in hero.equipment_items:
        if getattr(eq,"item",None) is None: raise RaidAdmissionError("EQUIPMENT_NOT_LOADED","item")
        for column,key in ITEM_BONUS_STAT_MAP.items():
            gear[key]+=exact_runtime(getattr(eq.item,column,None),column,signed=True)
    for key in PRIMARY: exact_runtime(gear[key],"gear."+key,signed=True)
    finite_tree(perks.snapshot_bonus_map(),"perk")
    for k in PRIMARY: exact_runtime(innate[k]+gear[k],"pre_perk."+k,signed=True)
    effective={k:exact_runtime(int(round(apply(innate[k]+gear[k],totals=perks,flat_keys=(k,),percent_keys=(k+"_pct",)))),"effective."+k) for k in PRIMARY}
    derived=compute_derived(CoreStats(**effective,generation_level=generation))
    if rational:
        from app.services.combat_v2.rational_profile import derived as rational_derived
        derived=rational_derived(effective,generation)
    elif precision:
        validate_derived(effective,generation,derived)
    helper=LegacyPvpProjection()
    max_hp=hero.max_hp_override if hero.max_hp_override is not None else max(1,int(round(apply(derived.max_hp,totals=perks,flat_keys=("max_hp","hp"),percent_keys=("max_hp_pct",)))))
    power=max(1,int(round(apply(compute_attack_power(stamina_total=effective['stamina']),totals=perks,flat_keys=('attack',),percent_keys=('attack_pct',)))))
    role=helper._normalize_role(hero.primary_role)
    basic=helper._default_basic_range_cm(role)
    bonuses=perks.snapshot_bonus_map()
    # All consumers see E in *_base. Primary bonuses live in the frozen source
    # contract only; runtime residual maps cannot apply them a second time.
    residual={k:v for k,v in bonuses.items() if k not in PRIMARY and k.removesuffix('_pct') not in PRIMARY}
    if precision:
        # Snapshot construction consumes these keys exactly once. Other hooks
        # retain their existing scalar wire type, or fail explicitly.
        consumed={'max_hp','hp','max_hp_pct','attack','attack_pct'}
        residual={k:wire_number(perks.flat(k) if k in perks.flat_totals else perks.percent_factor(k)-1,'perk.residual.'+k)
                  for k in residual if k not in consumed}
    passive={key:getattr(hero,key,default) for key,default in dict(affinity_bias=0.0,control_susceptibility=1.0,
        execution_resonance=1.0,hero_coherence=1.0,stability=1.0,transfer_conductivity=1.0).items()}
    for key,value in passive.items():_number(value,key)
    values=dict(
        **healthy_state(), combatant_id=f"hero:{hero.id}",hero_id=hero.id,user_id=hero.owner_id,team_id='a',slot_index=context.slot_index,
        display_name=hero.name,primary_role=role,secondary_role=helper._normalize_role(getattr(hero,'secondary_role',None),allow_none=True),
        **{k+'_base':v for k,v in effective.items()},equipment_bonus={},perk_bonus=residual,equipment_coverage=equipment_coverage(hero.equipment_items),
        max_hp=max_hp,starting_hp=max_hp,starting_stamina=effective['stamina'],accuracy=derived.accuracy,evasion=derived.evasion,
        critical_chance_pct=derived.critical_chance,critical_resistance_pct=derived.critical_resistance,armor_efficiency=derived.armor_efficiency,
        trauma_resistance_pct=derived.trauma_resistance,recovery_speed=derived.recovery_speed,initiative=derived.initiative,
        attack_power=power,move_speed_cm_per_tick=compute_move_speed_cm_per_tick(speed_total=effective['speed'],agility_total=effective['agility']),
        basic_attack_interval_ticks=compute_basic_attack_interval_ticks(primary_role=role,speed_total=effective['speed'],agility_total=effective['agility']),
        vision_range_cm=compute_vision_range_cm(vision_base=effective['vision'],vision_bonus=0),basic_attack_range_cm=basic,
        preferred_range_cm=helper._effective_preferred_range(role_preferred_range_cm=helper._default_preferred_range_cm(role),basic_attack_range_cm=basic,skills=skills),
        occupancy_radius_cm=60,order_stance='attack',order_primary_action='engage',skills=skills,tag_codes=helper._normalize_tag_codes(hero.tags),
        passive_modifiers=passive,
        hero_stat_contract=dict(profile=RAID_FULL,version=1,innate=innate,equipment=gear,perks=bonuses,effective=effective,derived=asdict(derived),generation_level=generation),
        snapshot_diagnostics=dict(actor_type='player_hero',source='raid_full_resolver',clan_id=context.clan_id))
    finite_tree(values)
    if precision:
        values['hero_stat_contract'].update(profile=PROFILE,numeric_policy=policy_record(perks))
    if rational:
        from app.services.combat_v2 import rational_profile as rp
        values['move_speed_cm_per_tick']=rp.move_speed(effective['speed'],effective['agility'])
        values['hero_stat_contract'].update(profile=rp.PROFILE,numeric_policy=rp.policy_record(perks,values))
        preflight=rp.preflight
    snapshot=CombatantSnapshot(**values)
    if precision:
        preflight(snapshot)
    return snapshot
