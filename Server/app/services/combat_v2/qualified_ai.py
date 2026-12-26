"""Revision-scoped AI arithmetic; priorities, hash bytes and draw count unchanged."""

from app.services.combat_v2.causal_trace import producer as causal_producer
import hashlib
from fractions import Fraction as F
from app.services.combat_v2.rational_registry import coefficient as C
from app.services.combat_v2.rational_math import source, decoded
from app.services.combat_v2.precision_numeric import PrecisionError, checksum
from app.services.combat_v2.anatomy_policy import family_severity

# Missing normative literals from injury_ai_config/parry_config and the actual
# guard/parry formulas. This is an execution-v1 extension; the frozen 138-entry
# scalar registry is unchanged. Never derived from str(runtime_float).
LITERALS = {
    'injury.max_delta':'0.24','injury.minimum':'0.05','injury.low_stamina':'0.40',
    'injury.arm_parry':'0.5','injury.arm_chain':'0.8','injury.uncertain_chain':'0.25',
    'injury.head_punish':'0.5','injury.arm_punish':'0.5','injury.light':'2','injury.movement':'2',
    'guard.low_hp_bonus':'0.2','guard.heavy_bonus':'0.2','guard.pressured':'0.1',
    'guard.low_posture':'0.4','guard.perfect_posture':'0.35',
    'parry.error_base':'0.12','parry.error_difficulty':'0.25','parry.error_agility':'500',
    'parry.error_min':'0.05','parry.error_max':'0.30','parry.min':'0.05','parry.max':'0.65',
    'parry.base':'0.18','parry.difficulty':'0.22','parry.agility_cap':'0.12','parry.agility_divisor':'400',
    'parry.stamina':'0.12','parry.attack_stance':'0.05','parry.role':'0.05','parry.low_hp':'0.35',
    'parry.low_hp_penalty':'0.12','parry.failed_penalty':'0.12','parry.posture_bonus':'0.04','parry.low_posture':'0.4',
    'parry.jab':'0.95','parry.cross':'0.5','parry.hook':'0.25','parry.heavy':'0.2','parry.tired_light':'0.75',
    'movement.casting':'0.45','movement.backpedal':'0.65','movement.guard':'0.35',
}
EXTENSION_CHECKSUM = checksum(LITERALS)


def K(key):
    return F(LITERALS[key])


def hp_ratio(actor):
    maximum, hp = actor.snapshot.max_hp, actor.hp
    if type(maximum) is not int or type(hp) is not int or maximum <= 0 or not 0 <= hp <= maximum:
        raise PrecisionError('INVALID_PHYSICAL_INPUT','AI HP ratio')
    return F(hp, maximum)


def vulnerability(target):
    return (1-hp_ratio(target))*100 // 1


def modifiers(actor):
    from app.services.combat_v2.stamina_runtime import stamina_ratio
    weights={z:C('injury.'+s) if (s:=family_severity(actor.injuries,z)) else F(0) for z in ('HEAD','TORSO','ARMS','LEGS')}
    h,t,a,l=(weights[z] for z in ('HEAD','TORSO','ARMS','LEGS'))
    ratio=stamina_ratio(actor); fatigue=1-max(0,min(1,ratio))
    bounded=lambda value:max(-K('injury.max_delta'),min(K('injury.max_delta'),value))
    return dict(head_injury_weight=h,torso_injury_weight=t,arm_injury_weight=a,leg_injury_weight=l,
        parry=bounded(-h-K('injury.arm_parry')*a-t*fatigue),guard=bounded(h-t*(ratio<K('injury.low_stamina'))),perfect_block=-h,
        chain=bounded(-K('injury.arm_chain')*a-t*fatigue-K('injury.uncertain_chain')*h*(actor.chain_previous_outcome=='block')),
        punish=bounded(-K('injury.head_punish')*h-K('injury.arm_punish')*a-t*fatigue),
        light_attack=bounded(K('injury.light')*a+t*fatigue),movement=bounded(K('injury.movement')*l))


def willingness(actor,category,baseline,maximum):
    delta=modifiers(actor)[category]
    # Callers not yet migrated supply an already-computed binary64 source;
    # preserving that source is exact but does not qualify its upstream formula.
    return max(K('injury.minimum'),min(source(maximum),source(baseline)+delta)) if delta else baseline


@causal_producer
def tactical_roll(context,actor,category,key):
    text=f'{context.seed_fingerprint}|{actor.snapshot.combatant_id}|{category}|{key}|injury_tactics'
    return F(int.from_bytes(hashlib.sha256(text.encode()).digest()[:8],'big'),2**64)


def defense_preference(context,actor,enemy,variant,started,injury_enabled):
    from app.services.combat_v2.defense_config import POSTURE_RECOVERY_DELAY_TICKS
    key=f'{enemy.snapshot.combatant_id}:{started}'
    digest=hashlib.sha256(f'{context.seed_fingerprint}|{actor.snapshot.combatant_id}|{key}|defense'.encode()).digest()
    tank=str(actor.snapshot.primary_role).lower() in {'tank','guardian','vanguard'}
    low=hp_ratio(actor)<C('ai.low_hp')
    heavy=variant in {'hook','heavy','skill','counter_punch'}
    pressured=actor.last_posture_pressure_tick is not None and context.current_tick-actor.last_posture_pressure_tick<POSTURE_RECOVERY_DELAY_TICKS
    baseline=min(C('ai.guard_max'),C('ai.guard_base')+C('ai.tank')*tank+K('guard.low_hp_bonus')*low+K('guard.heavy_bonus')*heavy-K('guard.pressured')*pressured)
    return F(int.from_bytes(digest[:4],'big'),2**32), willingness(actor,'guard',baseline,C('ai.guard_max')) if injury_enabled else baseline


def parry_values(context,actor,attack,recent,injury_enabled):
    from app.services.combat_v2.stamina_runtime import stamina_ratio
    # Basic attack difficulty is a normative design literal. Skill metadata is
    # an actual stored binary64 source, never decimalized.
    difficulty=K('parry.'+attack['variant']) if attack['variant'] in ('jab','cross','hook','heavy','tired_light') else source(attack['parry_difficulty'])
    digest=hashlib.sha256(f"{context.seed_fingerprint}|{actor.snapshot.combatant_id}|{attack['seq']}|parry".encode()).digest()
    error=max(K('parry.error_min'),min(K('parry.error_max'),K('parry.error_base')+K('parry.error_difficulty')*difficulty-F(actor.snapshot.agility_base)/K('parry.error_agility')))
    weight=max(K('parry.min'),min(K('parry.max'),K('parry.base')+K('parry.difficulty')*(1-difficulty)
        +min(K('parry.agility_cap'),F(actor.snapshot.agility_base)/K('parry.agility_divisor'))+K('parry.stamina')*stamina_ratio(actor)
        +K('parry.attack_stance')*(actor.snapshot.order_stance=='attack')+K('parry.role')*(actor.snapshot.primary_role.lower() in {'duelist','striker'})
        -K('parry.low_hp_penalty')*(hp_ratio(actor)<K('parry.low_hp'))-K('parry.failed_penalty')*(recent=='parry_failed')
        +K('parry.posture_bonus')*(decoded(actor.posture_current)<source(actor.posture_max)*K('parry.low_posture'))))
    if injury_enabled:weight=willingness(actor,'parry',weight,K('parry.max'))
    return F(int.from_bytes(digest[:8],'big'),2**64),F(int.from_bytes(digest[8:16],'big'),2**64),error,weight


@causal_producer
def preview_parry(*,context,actor,source,injury_enabled=True):
    from app.services.combat_v2 import parry_runtime as P
    from app.services.combat_v2.guard_runtime import defense_preference as guard
    attack=P.incoming_attack(source) if source and source.hp>0 else None
    if not attack or attack['target_id']!=actor.snapshot.combatant_id or source.snapshot.team_id==actor.snapshot.team_id:return None
    reason=P.unavailable_reason(context,actor,source,attack)
    remaining=attack['active_tick']-context.current_tick
    guard_roll,guard_weight=guard(context,actor,source,attack['variant'],attack['started_tick'],injury_enabled=injury_enabled)
    if reason is None and guard_roll<=guard_weight:reason='guard_preferred'
    recent=actor.last_defense_outcome if context.current_tick-actor.last_defense_tick<=12 else None
    roll,timing,error,weight=parry_values(context,actor,attack,recent,injury_enabled)
    bias=P.C.PARRY_EARLY_COMMIT_MAX_TICKS if timing<error else 0
    if reason is None and remaining>attack['parry_window_ticks']+bias:reason='wait_for_window'
    return dict(parry_candidate=source.snapshot.combatant_id,parry_available=reason is None,
        parry_window_ticks_remaining=remaining,parry_willingness=weight,parry_roll=roll,
        parry_rejected_reason=reason or ('tactical_preference' if roll>=weight else None),
        observed_attack_variant=attack['variant'],observed_attack_active_tick=attack['active_tick'],attack_seq=attack['seq'],
        parry_timing_bias_ticks=bias,parry_timing_roll=timing,parry_timing_error_chance=error,
        selected=reason is None and roll<weight)
