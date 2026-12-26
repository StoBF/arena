"""Precision-v2 six-zone mutation; public fields retain their existing meaning."""

from app.services.combat_v2.causal_trace import producer as causal_producer
from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2 import trauma_config as C
from app.services.combat_v2.anatomy_policy import FAMILIES
from app.services.combat_v2.rational_runtime import perk as _perk
from app.services.combat_v2.rational_math import decoded
from app.services.combat_v2.rational_anatomy import pressure, injury_penalty, trauma_state

@causal_producer
def apply_trauma(*, context, source, target, resolution, impact=None, knocked_down=False, variant="cross"):
    location = resolution.hit_location
    if not location or resolution.final_damage <= 0 or resolution.outcome not in C.DEFENSE_MODIFIERS:
        return None
    zone = location["hit_zone"]
    impact = impact or {}
    resistance_hook = {"HEAD": "head", "TORSO": "torso", "ARMS": "arm", "LEGS": "leg"}[FAMILIES[zone]] + "_trauma_resistance"
    result = pressure(damage=resolution.final_damage, max_hp=target.snapshot.max_hp, zone=zone,
        impact_ratio=impact.get("impact_ratio", 0), knockdown=knocked_down,
        outcome=resolution.outcome, armor=location["zone_armor_multiplier"],
        armor_impact=location["zone_armor_impact_resistance_multiplier"],
        dealt=_perk(source, "trauma_dealt_multiplier", 1), received=_perk(target, "trauma_received_multiplier", 1),
        resistance=decoded(target.snapshot.trauma_resistance_pct,2) / 100 + _perk(target, resistance_hook))
    threshold_factor = _perk(target, "injury_threshold_multiplier", 1)
    before,after,thresholds,level = trauma_state(target.zone_trauma.get(zone,0),result['trauma_added'],threshold_factor)
    target.zone_trauma[zone] = float(after)  # canonical micro-unit encoding; decoded strictly next contact
    previous = target.injuries.get(zone)
    previous_level = C.SEVERITIES.index(previous) + 1 if previous else 0
    upgraded = target.hp > 0 and target.state != "dead" and level > previous_level
    severity = C.SEVERITIES[level - 1] if upgraded else previous
    if upgraded:
        target.injuries[zone] = severity
    payload = dict(source_id=source.snapshot.combatant_id, target_id=target.snapshot.combatant_id,
        hit_zone=zone, severity=severity, previous_severity=previous, new_severity=severity,
        trauma_before=before, trauma_after=after, **result,
        threshold=thresholds[level - 1] if upgraded else None,
        attack_variant=variant, final_damage=resolution.final_damage,
        impact_ratio=impact.get("impact_ratio", 0), armor_protection=location["zone_protection"],
        blocked=resolution.outcome != "hit", critical=resolution.is_critical,
        injury_previous_severity=previous, injury_new_severity=severity,
        injury_threshold_crossed=upgraded, injury_effect_applied=upgraded and injury_penalty(target, zone) > 0,
        injury_penalty=injury_penalty(target, zone), animation_hint="injury_status")
    if context.precision_evidence is not None:
        context.precision_evidence.anatomical(context,source,target,resolution,before,result['trauma_added'],after,severity,
            decoded(target.snapshot.trauma_resistance_pct,2)/100+_perk(target,resistance_hook))
    # Technical state delta ensures replay seeks reproduce even subthreshold trauma.
    if after != before:
        context.emitter.emit(tick=context.current_tick, phase=context.current_phase,
            event_type=E.TRAUMA_CHANGED, actor=source, targets=[target], payload=payload,
            presentation_hints={"replay_client_ignore": True})
    if upgraded:
        context.emitter.emit(tick=context.current_tick, phase=context.current_phase,
            event_type=E.INJURY_WORSENED if previous else E.INJURY_APPLIED,
            actor=source, targets=[target], payload=payload,
            presentation_hints={"animation_hint": "injury_status"})
    context.record_decision_trace(actor=source, target=target.snapshot.combatant_id,
                                  reason="trauma_resolution", raw_payload=payload)
    return payload
