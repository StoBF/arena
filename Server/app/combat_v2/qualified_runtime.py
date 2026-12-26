"""Existing modifier semantics with exact per-source rounding and typed guards."""
from app.services.combat_v2.rational_math import source
from app.services.combat_v2.precision_numeric import PrecisionError, public_integer, bounded
from app.services.combat_v2.qualified_ai import K
from app.services.combat_v2.qualified_geometry import point


def stat_delta(actor,key):
    # Legacy aggregation rounds each effect before summing. stack_count is not
    # newly multiplied here: that would change the established effect contract.
    return sum(round(source(e.magnitude,'modifier.'+key)) for e in actor.active_effects if e.stat_key==key)


def move_speed(actor):
    from app.services.combat_v2.hit_location_config import LOCALIZED_EFFECTS
    from app.services.combat_v2.rational_anatomy import injury_penalty
    base=actor.snapshot.move_speed_cm_per_tick
    delta=stat_delta(actor,'move_speed_cm_per_tick')
    factor=K('movement.guard') if actor.guard_active else 1
    speed=max(0,int(bounded((base+delta)*factor,'movement.speed')))
    leg=sum(round(source(e.magnitude)) for e in actor.active_effects if e.stat_key=='move_speed_cm_per_tick' and e.payload.get('localized_effect')==LOCALIZED_EFFECTS['LEGS'])
    without_leg=max(0,int((base+delta-leg)*factor))
    speed=max(1,speed) if leg<0 and without_leg>0 else speed
    penalty=injury_penalty(actor,'LEGS')
    return public_integer(max(1,int(speed*(1-penalty))) if speed>0 and penalty else speed,'movement.speed')


def validate(context):
    for actor in context.combatants_by_id.values():
        point(actor.position_x_cm,actor.position_z_cm)
        if type(actor.facing_deg) is not int:
            raise PrecisionError('INVALID_GEOMETRY','integer facing degrees required')
        for effect in actor.active_effects:
            if effect.stat_key not in {None, 'attack_power', 'move_speed_cm_per_tick', 'basic_attack_range_cm'}:
                raise PrecisionError('UNSUPPORTED_EFFECT_COMBINATION', 'unknown stat modifier')
            if effect.control_state not in {None, 'stun', 'root', 'silence'}:
                raise PrecisionError('UNSUPPORTED_EFFECT_COMBINATION', 'unknown control state')
            source(effect.magnitude,'active_effect.magnitude')
            if type(effect.stack_count) is not int or effect.stack_count<1:
                raise PrecisionError('UNSUPPORTED_EFFECT_COMBINATION','invalid stack count')
        move_speed(actor)
