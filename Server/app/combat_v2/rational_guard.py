"""Precision-v2 posture and residual damage; facing/AI qualification separate."""
import math
from dataclasses import replace
from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2 import defense_config as C
from app.services.combat_v2.counter_runtime import COUNTER_WINDOW_TICKS
from app.services.combat_v2.stamina_runtime import can_spend_stamina,spend_stamina
from app.services.combat_v2.guard_runtime import _facing_attack,_break_guard,exit_guard
from app.services.combat_v2.rational_registry import coefficient as R
from app.services.combat_v2.rational_math import source as number,decoded

def resolve_defense(*, context, source, target, resolution, attack_type, skill_id=None):
    # Successful targeting / the original dodge roll ALWAYS precede guard resolution.
    if not resolution.hit or not target.guard_active or target.hp <= 0 or not _facing_attack(source, target):
        return resolution
    tick = context.current_tick
    if target.is_downed or target.control_state == "stun" or tick < target.hit_stagger_until_tick:
        exit_guard(context=context, actor=target, reason="interrupted")
        return resolution
    skill = next((s for s in source.snapshot.skills if s.skill_instance_id == skill_id), None)
    if skill is not None and not bool(skill.metadata.get("guardable", True)):
        return resolution
    variant = "counter_punch" if attack_type == "counter" else ("skill" if skill_id else source.last_basic_attack_variant or "cross")
    perfect = tick < target.guard_started_tick + C.PERFECT_BLOCK_WINDOW_TICKS and not target.perfect_block_consumed
    stamina_cost = C.PERFECT_BLOCK_STAMINA_COST if perfect else C.BLOCK_STAMINA_COST
    posture_before, stamina_before = decoded(target.posture_current), number(target.stamina)
    target.last_posture_pressure_tick = tick
    if not can_spend_stamina(target, stamina_cost):
        _break_guard(context=context, source=source, target=target, posture_before=posture_before, reason="stamina_exhausted", location=resolution.hit_location)
        return replace(resolution, defense={"guard_break": True,
            "impact_multiplier": 0 if skill_id is not None and (skill is None or "impact_multiplier" not in skill.metadata) else 1,
            "minimum_stagger_ticks": C.GUARD_BREAK_REACTION_TICKS})
    spend_stamina(context=context, combatant=target, amount=stamina_cost, reason="block_perfect" if perfect else "block")
    pressure = number(C.POSTURE_PRESSURE.get(variant, C.POSTURE_PRESSURE["skill"])) * max(R('guard.raw_min'), min(R('guard.raw_max'), number(resolution.raw_power) / R('guard.raw_divisor')))
    if skill is not None:
        pressure *= max(0, number(skill.metadata.get("posture_multiplier", 1)))
    from app.services.combat_v2.impact_runtime import _modifier
    pressure *= number((resolution.hit_location or {}).get("zone_posture_multiplier", 1))
    pressure *= max(0, 1 + _modifier(target, "guard_posture_received_pct", tick))
    pressure *= R('guard.perfect_posture') if perfect else 1
    pressure = round(pressure, 6)
    target.posture_current = float(round(max(0, posture_before - pressure), 6))
    target.perfect_block_consumed = target.perfect_block_consumed or perfect
    broken = target.posture_current <= 0
    multiplier = R('guard.perfect_residual') if perfect else R('guard.block_residual')
    final_damage = max(0 if perfect else 1, int(math.floor(resolution.final_damage * multiplier)))
    from app.services.combat_v2 import precision_runtime as precision
    if precision.active(context):
        final_damage = precision.scale(context,resolution.final_damage,multiplier,
            stage='guard.residual',mode='floor',minimum=0 if perfect else 1)
    final_damage = min(resolution.final_damage, final_damage)
    impact_multiplier = R('guard.perfect_impact') if perfect else R('guard.block_impact')
    from app.services.combat_v2.impact_runtime import compute_impact_power
    incoming_impact = compute_impact_power(context=context, source=source, attack_variant=variant,
        is_critical=resolution.is_critical, skill=skill)
    location = resolution.hit_location or {}
    incoming_impact *= number(location.get("zone_impact_multiplier", 1)) / number(location.get("zone_armor_impact_resistance_multiplier", 1))
    if skill_id is not None and (skill is None or "impact_multiplier" not in skill.metadata):
        incoming_impact = 0
        impact_multiplier = 0
    defense = {"perfect": perfect, "guard_break": broken, "impact_multiplier": impact_multiplier,
        "knockback_multiplier": R('guard.perfect_knockback') if perfect else R('guard.block_knockback'),
        "knockdown_resistance_multiplier": R('guard.perfect_knockdown') if perfect else R('guard.block_knockdown'),
        "minimum_stagger_ticks": C.GUARD_BREAK_REACTION_TICKS if broken else 0}
    payload = {**location, "source_id": source.snapshot.combatant_id, "target_id": target.snapshot.combatant_id,
        "attack_variant": variant, "incoming_damage": resolution.final_damage, "final_damage": final_damage,
        "incoming_impact": round(incoming_impact, 6), "final_impact": round(incoming_impact * impact_multiplier, 6),
        "posture_before": posture_before, "posture_after": target.posture_current, "posture_max": target.posture_max,
        "posture_damage": min(posture_before, pressure), "stamina_before": stamina_before,
        "stamina_after": number(target.stamina), "perfect": perfect,
        "animation_hint": "perfect_block" if perfect else ("block_heavy" if variant in {"hook", "heavy", "skill", "counter_punch"} else "block_light"),
        "defense_modifiers": defense}
    block_event = context.emitter.emit(tick=tick, phase=context.current_phase,
        event_type=E.PERFECT_BLOCK if perfect else E.BLOCK, actor=source, targets=[target], payload=payload)
    context.emitter.emit(tick=tick, phase=context.current_phase, event_type=E.POSTURE_DAMAGE,
        actor=source, targets=[target], payload={"source_id": source.snapshot.combatant_id,
            "target_id": target.snapshot.combatant_id, "posture_before": posture_before,
            "posture_after": target.posture_current, "posture_max": target.posture_max,
            "amount": min(posture_before, pressure)})
    from app.services.combat_v2.chain_runtime import clear_chain, grant_initiative
    if perfect:
        clear_chain(source, "perfect_block")
        grant_initiative(context, target, source, "perfect_block")
    if broken:
        grant_initiative(context, source, target, "guard_break")
        _break_guard(context=context, source=source, target=target, posture_before=posture_before, reason="posture_depleted", location=resolution.hit_location)
    elif (perfect and tick >= target.counter_cooldown_until_tick and not target.counter_window_active
          and tick >= target.attack_recovery_until_tick and target.pending_basic_attack is None
          and target.parry_target_id is None and tick >= target.parry_recovery_until_tick):
        # One existing counter window. Its range/cooldown/stamina validation and
        # execution remain exclusively in the existing kernel counter path.
        target.counter_window_active = True
        target.counter_window_expires_tick = tick + COUNTER_WINDOW_TICKS
        target.counter_target_id = source.snapshot.combatant_id
        target.counter_trigger_reason = "perfect_block"
        target.counter_reaction_to_seq = int(block_event.seq)
        target.ai_state = "blocking"
        for kind in (E.COUNTER_WINDOW_OPEN, E.COUNTER_WINDOW_OPENED):
            context.emitter.emit(tick=tick, phase=context.current_phase, event_type=kind, actor=target, targets=[source],
                payload={"reason": "perfect_block", "counter_trigger_reason": "perfect_block",
                    "counter_available": True, "counter_window_active": True,
                    "counter_window_expires_tick": target.counter_window_expires_tick,
                    "reaction_to_seq": int(block_event.seq)})
    return replace(resolution, outcome="perfect_block" if perfect else "block", final_damage=final_damage,
        mitigated_amount=resolution.mitigated_amount + resolution.final_damage - final_damage, defense=defense)

