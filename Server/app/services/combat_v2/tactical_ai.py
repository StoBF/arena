"""T-only exact tactical predicates. Existing weights, hash bytes and order stay fixed."""

from app.services.combat_v2.causal_trace import producer as causal_producer
from fractions import Fraction as F
from math import isqrt
import hashlib

from app.services.combat_v2.precision_numeric import PrecisionError, checksum, ratio
from app.services.combat_v2.rational_math import source, decoded
from app.services.combat_v2.qualified_ai import hp_ratio, modifiers
from app.services.combat_v2.qualified_geometry import distance_sq, round_sqrt

# Transcribed normative literals from the named consumers, not float spellings.
# This additive execution descriptor does not alter the frozen R/S registries.
LITERALS = {
    'punish': ['.10','.90','.35','.15','-.10','.15','.15','300','.20','.25','.35','.15','.10','.10','.55'],
    'chain': ['.05','.85','.25','.25','.12','.08','.05','.2','.35','.05','.3','.04','.4','.08','.06','.1'],
    'retreat': ['.18','.22','.24','.28','.30','.35','.12','.45'],
}
EXTENSION_CHECKSUM = checksum(LITERALS)


def sign_affine(a, b, square):
    """Sign of a+b*sqrt(square), exactly, including irrational threshold ties."""
    a,b=source(a),source(b)
    if type(square) is not int or square < 0:
        raise PrecisionError('INVALID_GEOMETRY','tactical squared distance')
    if not b or not square:return (a>0)-(a<0)
    if a>=0 and b>0:return 1
    if a<=0 and b<0:return -1
    comparison=a*a-b*b*square
    return ((comparison>0)-(comparison<0))*(1 if a>0 else -1)


def clamp_affine(a,b,square,low,high):
    if sign_affine(a-low,b,square)<0:return low,F(0)
    if sign_affine(a-high,b,square)>0:return high,F(0)
    return a,b


def affine_diagnostic(a,b,square,digits=6):
    """Certified presentation rounding after the authoritative comparison."""
    root=isqrt(square)
    if not b or root*root==square:return round(a+b*root,digits)
    for bits in (64,128,256,512):
        scale=1<<bits;lo=F(isqrt(square*scale*scale),scale);hi=lo+F(1,scale)
        left,right=round(a+b*lo,digits),round(a+b*hi,digits)
        if left==right:return left
    raise PrecisionError('UNREPRESENTABLE_INTERMEDIATE','tactical diagnostic quantization')


def observe(context,actor,operation,inputs,output):
    body=dict(operation=operation,first_tick=context.current_tick,status='QUALIFIED_WITH_BOUNDS',
        detail='Exact rational / integer or squared algebraic predicate; source domain remains bounded',
        coefficient_extension_checksum=EXTENSION_CHECKSUM,inputs=inputs,output=output)
    body['checksum']=checksum(body)
    context.numeric_dependencies.setdefault(actor.snapshot.combatant_id,{})[operation]=body


@causal_producer
def evaluate_punish(*,context,actor,target,line_clear):
    from app.services.combat_v2.recovery_runtime import recovery_ticks_remaining
    from app.services.combat_v2.chain_runtime import protects_chain_transition
    from app.services.combat_v2.attack_variant_runtime import preview_basic_attack_variant
    from app.services.combat_v2.defense_config import ATTACK_STARTUP_TICKS
    from app.services.combat_v2.effect_runtime import current_basic_attack_range_cm,is_reaction_locked
    from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost,can_spend_stamina,stamina_ratio
    from app.services.combat_v2.injury_ai_runtime import comparison
    tick=context.current_tick;remaining=recovery_ticks_remaining(target,tick)
    key=f'{target.snapshot.combatant_id}:{target.attack_started_tick}:{target.attack_recovery_until_tick}'
    first_seen=actor.recovery_observed.get(key)
    agility=source(actor.snapshot.agility_base)+source(actor.snapshot.equipment_bonus.get('agility',0))+source(actor.snapshot.perk_bonus.get('agility',0))
    delay=max(1,min(3,3-int(agility+actor.snapshot.vision_base)//20))
    square=distance_sq(actor.position_x_cm,actor.position_z_cm,target.position_x_cm,target.position_z_cm)
    reach=current_basic_attack_range_cm(actor)
    variant=preview_basic_attack_variant(context=context,attacker=actor,target=target).variant
    startup=ATTACK_STARTUP_TICKS[variant]
    data=dict(attack_phase=actor.attack_phase,recovery_until_tick=actor.attack_recovery_until_tick,
        recovery_ticks_remaining=recovery_ticks_remaining(actor,tick),target_attack_phase=target.attack_phase,
        target_recovery_ticks_remaining=remaining,target_recovery_until_tick=target.attack_recovery_until_tick,
        target_attack_variant=target.last_basic_attack_variant,target_attack_outcome=target.last_basic_attack_outcome,
        punish_window_available=False,punish_candidate=target.snapshot.combatant_id,punish_rejected_reason=None,
        observed_since_tick=first_seen,reaction_delay_ticks=delay,attack_variant=variant,
        distance_to_target=F(round_sqrt(square*1000000),1000),chosen_action='normal_attack')
    reason=None
    if not remaining or target.hp<=0 or target.snapshot.team_id==actor.snapshot.team_id:reason='target_not_recovering'
    elif protects_chain_transition(context,target):reason='authorized_chain_window'
    elif target.snapshot.combatant_id not in actor.visible_target_ids or first_seen is None:reason='not_observed'
    elif tick<first_seen+delay:reason='reaction_delay'
    elif actor.hp<=0 or actor.state=='dead' or actor.control_state=='stun' or is_reaction_locked(actor,tick):reason='actor_controlled'
    elif actor.pending_basic_attack is not None or tick<actor.attack_recovery_until_tick:reason='actor_committed'
    elif actor.current_cast_skill_id is not None:reason='actor_casting'
    elif actor.parry_target_id is not None or tick<actor.parry_recovery_until_tick:reason='actor_parry_committed'
    elif tick<actor.dodge_until_tick:reason='actor_dodging'
    elif tick<actor.next_basic_attack_tick:reason='attack_cooldown'
    elif square>reach*reach:reason='out_of_range'
    elif not line_clear:reason='blocked_los'
    elif not can_spend_stamina(actor,basic_attack_stamina_cost(variant)):reason='not_enough_stamina'
    elif startup>=remaining:reason='startup_exceeds_window'
    if reason:
        data['punish_rejected_reason']=reason
        observe(context,actor,'recovery_runtime.evaluate_punish',dict(square=str(square),reach=reach),dict(rejected=reason))
        return data
    hp=hp_ratio(actor);stamina=stamina_ratio(actor)
    aggressive=actor.snapshot.primary_role.lower() in {'striker','assassin','duelist','vanguard'}
    aggression=F('.15') if actor.snapshot.order_stance=='attack' else F('-.10') if actor.snapshot.order_stance in {'defense','reserve','support'} else F(0)
    recent=actor.last_defense_outcome if actor.last_defense_source_id==target.snapshot.combatant_id and tick-actor.last_defense_tick<=8 else None
    risk=F(startup,max(1,remaining))
    a=F('.35')+aggression+F('.15')*aggressive+min(F('.15'),agility/300)+F('.20')*stamina-F('.25')*(hp<F('.35'))-F('.15')*risk+F('.10')*(recent in {'dodge','block','perfect_block','parry'})
    b=-F('.10')/max(1,reach)
    a,b=clamp_affine(a,b,square,F('.10'),F('.90'))
    roll=F(int.from_bytes(hashlib.sha256(f'{context.seed_fingerprint}|{actor.snapshot.combatant_id}|{key}|punish'.encode()).digest()[:8],'big'),2**64)
    baseline_selected=sign_affine(a-roll,b,square)>0
    delta=modifiers(actor)['punish']
    actual_a,actual_b=clamp_affine(a+delta,b,square,F('.05'),F('.90')) if delta else (a,b)
    selected=sign_affine(actual_a-roll,actual_b,square)>0
    fallback='guard' if actor.guard_active else 'recover_stamina' if stamina<F('.5') else 'disengage' if hp<F('.35') else 'normal_attack'
    actual='punish_attack' if selected else fallback
    if not selected and actor.injuries.get('TORSO') and stamina<F('.55') and baseline_selected:actual='recover_stamina'
    baseline=affine_diagnostic(a,b,square);weight=affine_diagnostic(actual_a,actual_b,square)
    data.update(punish_window_available=True,punish_roll=roll,punish_willingness=weight,aggression=aggression,
        recent_defense_outcome=recent,attack_risk=risk,chosen_action=actual,punish_rejected_reason=None if selected else 'tactical_preference')
    if actor.injuries:
        data.update(comparison(actor,'punish','punish_attack' if baseline_selected else fallback,actual,
            'injury_conserve_stamina' if actual=='recover_stamina' else 'injury_safer_defense',baseline_weight=baseline,actual_weight=weight))
    observe(context,actor,'recovery_runtime.evaluate_punish',dict(square=str(square),a=ratio(actual_a),b=ratio(actual_b),roll=ratio(roll),current_stamina=ratio(source(actor.stamina))),dict(selected=selected,action=actual))
    return data


@causal_producer
def chain_weight(context,actor,target,variant,own):
    from app.services.combat_v2.stamina_runtime import stamina_ratio
    from app.services.combat_v2 import chain_config as C
    value=(F('.25')+F('.25')*stamina_ratio(actor)+F('.12')*own+F('.08')*(actor.snapshot.order_stance=='attack')
        +F('.05')*(actor.snapshot.primary_role.lower() in {'striker','duelist'})-F('.2')*(hp_ratio(actor)<F('.35'))
        +F('.05')*(hp_ratio(target)<F('.3'))+F('.04')*(decoded(target.posture_current)<source(target.posture_max)*F('.4'))
        -F('.08')*target.guard_active-F('.06')*(variant=='hook')-F('.1')*(context.current_tick-actor.last_parried_tick<16)
        +source(C.CHAIN_WILLINGNESS_MODIFIER))
    return max(F('.05'),min(F('.85'),value))


def injury_weight(actor,category,weight,maximum):
    delta=modifiers(actor)[category]
    return max(F('.05'),min(maximum,weight+delta)) if delta else weight


def in_range(actor,target,reach):
    return distance_sq(actor.position_x_cm,actor.position_z_cm,target.position_x_cm,target.position_z_cm)<=reach*reach
