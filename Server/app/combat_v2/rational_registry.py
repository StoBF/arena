"""Approved decimal authority, exclusive to the opt-in precision-v2 profile.

Values below are design literals, never recovered from runtime float spelling.
The descriptor is a policy identity, NOT an installed-source attestation.
"""
from fractions import Fraction
from app.services.combat_v2.precision_numeric import canonical, checksum

PROFILE = 'raid_full_hero_v2_precision_v2'
POLICY = 'exact_sources_rational_coefficients_v2'
CAPABILITY = 'precision_numeric_v2'
VERSION = 2

# owner, stage semantics, literal table. Each mechanic retains its own identity.
_GROUPS = {
 'direct': ('damage_resolution', 'ordered critical / ambush / zone round-even; mitigation floor; coverage round-even',
   {'crit':'1.5','ambush':'5','armor_cap':'.85','defense_divisor':'120','backpedal':'2','dodge_evasion':'1.35'}),
 'zone': ('hit_location_runtime', 'multiply modifiers before damage round-even; no intermediate rounding',
   {'head_damage':'1.1','head_impact':'1.2','head_knockdown':'1.05','limb_damage':'.95','arm_impact':'.95','arm_posture':'1.1','leg_knockdown':'1.1','limb_resistance_cap':'.25','head_min':'.5','head_max':'2','armor_min':'.5','armor_max':'1','armor_impact_max':'2','localized':'.05'}),
 'guard': ('guard_runtime', 'posture round-even 6 places then state round-even 6; residual floor',
   {'block_residual':'.5','perfect_residual':'.15','perfect_posture':'.35','block_impact':'.65','perfect_impact':'.25','block_knockback':'.5','perfect_knockback':'.2','block_knockdown':'1.5','perfect_knockdown':'2','raw_divisor':'10','raw_min':'.5','raw_max':'3'}),
 'periodic': ('periodic_runtime', 'round-even raw*(1-min(armor,.9)*.55), subtract defense//3, min1',
   {'armor_cap':'.9','armor_weight':'.55','defense_divisor':'3'}),
 'movement': ('stat_formulas', 'round-even then gameplay clamp 15..80; geometry separately qualified',
   {'base':'18','speed':'1.8','agility':'.8','minimum':'15','maximum':'80','cost_divisor':'100'}),
 'projectile': ('stat_formulas', 'round-even speed after factor clamp .75..1.75; geometry separately qualified',
   {'willpower':'.01','agility':'.005','minimum':'.75','maximum':'1.75'}),
 'stamina': ('stamina_runtime', 'exact private fractional state; public presentation round-even 3 only',
   {'idle':'.9','guard':'.5','retreat_distance_gain':'.2','jab':'6','cross':'7','hook':'8','heavy':'10','tired_light':'4','counter_punch':'9','block':'3','fireball':'16'}),
 'impact': ('impact_runtime', 'ordered power product / resistance; round-even 6 at existing reaction handoff',
   {'jab':'.55','cross':'.9','hook':'1.15','counter_punch':'1.2','heavy':'1.25','tired_light':'.4','resistance_base':'10','critical':'1.2','guard':'1.2','flinch':'.65','stagger':'.9','knockback':'1.15','medium':'1.45','strong':'1.9','step':'.4','offset':'.7','distance':'90'}),
 'knockdown': ('knockdown_runtime', 'pressure exact; recovery ceil at established stage; clamp6..12',
   {'threshold':'2.1','minimum':'.1','jab':'.25','cross':'.65','hook':'1','heavy':'1','counter_punch':'1','tired_light':'.15','base':'8','extra':'2','defense_divisor':'20','getup':'2'}),
 'trauma': ('trauma_pressure', 'min30 then round-even 6; sqrt interval certified at quantization',
   {'damage':'100','impact':'2','knockdown':'2','impact_cap':'6','single_cap':'30','zone_cap':'100','hit':'1','block':'.5','perfect_block':'.2','minor':'30','moderate':'55','severe':'85'}),
 'injury': ('trauma_runtime', 'exact penalty with resistance; severity thresholds unchanged',
   {'MINOR':'.04','MODERATE':'.08','SEVERE':'.12','maximum':'.12'}),
 'probability': ('stat_formulas', 'round-even 6 at probability handoff; RNG namespace unchanged',
   {'hit_base':'.65','hit_divisor':'200','hit_min':'.1','hit_max':'.95','crit_max':'.95','dodge_min':'.25','dodge_max':'.75','percent':'100'}),
 'ai': ('guard_runtime', 'existing bounded decisions; qualification incomplete, not a proof from this registry',
   {'guard_base':'.25','tank':'.2','low_hp':'.4','guard_max':'.9','perfect_base':'.08','perfect_max':'.45','perfect_divisor':'200'}),
 'derived': ('derived_stats', 'integer source sums; percent round-even2; armor exp interval round-even4',
   {'crit_l':'1.5','crit_v':'.8','crit_a':'.3','crit_g':'.1','res_w':'1.2','res_d':'.8','res_l':'.3','res_g':'.1','trauma_w':'2','trauma_d':'1.5','trauma_h':'.02','trauma_g':'.2','recovery_s':'.3','recovery_w':'.4','recovery_h':'.01','recovery_g':'.1','armor_d':'3','armor_h':'.05','armor_w':'.5','armor_scale':'.005','crit_cap':'75','trauma_cap':'95'}),
}

def entries():
    return [{ 'id':group+'.'+key, 'owner':owner, 'authority':'NORMATIVE_RATIONAL',
        'numerator':str(Fraction(literal).numerator), 'denominator':str(Fraction(literal).denominator),
        'formula_and_order':formula, 'rounding':'ties-to-even unless explicit floor/ceil',
        'quantization_stage':formula, 'input_domain':'typed source, rational numerator/denominator <=4096 bits',
        'output_domain':'private rational; public finite abs<=2^53-1 with declared rounding',
        'version':VERSION,'compatibility':CAPABILITY}
        for group,(owner,formula,values) in sorted(_GROUPS.items()) for key,literal in sorted(values.items())]

REGISTRY_JSON = canonical(entries())
REGISTRY_CHECKSUM = checksum(entries())
_VALUES = {e['id']:Fraction(int(e['numerator']),int(e['denominator'])) for e in entries()}

def coefficient(identifier):
    return _VALUES[identifier]
