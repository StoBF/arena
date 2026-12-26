"""A committed intercept before damage RNG, never a second counter system."""
from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from app.services.combat_v2.qualified_contract import active as qualified
from app.services.combat_v2 import qualified_geometry as qg
from app.services.combat_v2 import qualified_ai as qa

import hashlib
import math

from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2 import parry_config as C
from app.services.combat_v2.effect_runtime import current_basic_attack_range_cm, is_reaction_locked
from app.services.combat_v2.stamina_runtime import can_spend_stamina, spend_stamina, stamina_ratio


def attack_parry_metadata(variant, skill=None):
    if skill is not None:
        # Opt-in is descriptive metadata, never a skill-ID exception. Only a
        # targeted offensive cast can be intercepted at the caster's contact.
        allowed = bool(skill.metadata.get("parryable", False)) and str(skill.target_type).upper() == "SINGLE" and any(e.effect_type == "damage" for e in skill.effects)
        return dict(parryable=allowed,
            parry_window_ticks=max(1, min(2, int(skill.metadata.get("parry_window_ticks", 2)))),
            parry_difficulty=max(0.0, min(1.0, float(skill.metadata.get("parry_difficulty", 0.5)))))
    return dict(parryable=variant in C.PARRY_WINDOWS, parry_window_ticks=C.PARRY_WINDOWS.get(variant, 0),
                parry_difficulty=C.PARRY_DIFFICULTY.get(variant, 1.0))


def reaction_delay(actor):
    agility = actor.snapshot.agility_base + actor.snapshot.equipment_bonus.get("agility", 0) + actor.snapshot.perk_bonus.get("agility", 0)
    return max(1, min(3, 3 - int(agility + actor.snapshot.vision_base) // 20))


def parry_locked(actor, tick):
    return actor.parry_target_id is not None or tick < actor.parry_recovery_until_tick


def front_arc(source, defender):
    from app.services.combat_v2.qualified_contract import active
    if active(defender):
        from app.services.combat_v2.qualified_geometry import front_arc as exact
        return exact(source.position_x_cm-defender.position_x_cm,source.position_z_cm-defender.position_z_cm,defender.facing_deg,C.PARRY_FRONT_ARC_DEGREES)
    dx, dz = source.position_x_cm - defender.position_x_cm, source.position_z_cm - defender.position_z_cm
    distance = math.hypot(dx, dz)
    dot = dx * math.cos(math.radians(defender.facing_deg)) + dz * math.sin(math.radians(defender.facing_deg))
    return distance == 0 or dot >= distance * math.cos(math.radians(C.PARRY_FRONT_ARC_DEGREES / 2))


def contact(context, source, defender):
    from app.services.combat_v2.qualified_contract import active
    if active(context):
        from app.services.combat_v2.qualified_geometry import distance_sq
        if distance_sq(source.position_x_cm,source.position_z_cm,defender.position_x_cm,defender.position_z_cm)>current_basic_attack_range_cm(source)**2:
            return False
        return context.arena_runtime is None or context.arena_runtime.has_melee_line_or_contact(
            {'x':source.position_x_cm,'z':source.position_z_cm},{'x':defender.position_x_cm,'z':defender.position_z_cm})
    if math.hypot(source.position_x_cm-defender.position_x_cm, source.position_z_cm-defender.position_z_cm) > current_basic_attack_range_cm(source):
        return False
    return context.arena_runtime is None or context.arena_runtime.has_melee_line_or_contact(
        {"x": source.position_x_cm, "z": source.position_z_cm},
        {"x": defender.position_x_cm, "z": defender.position_z_cm})


def incoming_attack(source):
    if source.pending_basic_attack is not None:
        p = source.pending_basic_attack
        return dict(seq=source.attack_start_seq, active_tick=source.attack_active_tick,
            started_tick=source.attack_started_tick, target_id=p["target_id"], variant=p["attack_variant"],
            **attack_parry_metadata(p["attack_variant"]))
    if source.current_cast_skill_id is not None:
        skill=next((s for s in source.snapshot.skills if s.skill_instance_id==source.current_cast_skill_id),None)
        if skill is not None:
            return dict(seq=source.cast_attack_seq, active_tick=int(source.cast_commit_tick or 0),
                started_tick=int(source.cast_started_tick or 0), target_id=source.cast_target_ids[0] if source.cast_target_ids else None,
                variant="skill", **attack_parry_metadata("skill", skill))
    return None


def observe_attack_start(*, context, source, target, attack_seq):
    # Record an already perceived telegraph when emitted, without taking an
    # action in the source's turn. Guard keeps its existing observation policy.
    if source.snapshot.combatant_id in target.visible_target_ids:
        target.parry_observed[str(attack_seq)] = context.current_tick


def unavailable_reason(context, actor, source, attack):
    tick=context.current_tick
    if not attack or not attack["parryable"]: return "not_parryable"
    if attack["target_id"] != actor.snapshot.combatant_id: return "target_changed"
    if source.hp <= 0 or source.snapshot.team_id == actor.snapshot.team_id: return "target_invalid"
    if source.snapshot.combatant_id not in actor.visible_target_ids: return "not_visible"
    seen=actor.parry_observed.get(str(attack["seq"]))
    if seen is None: return "not_observed"
    if tick >= attack["active_tick"]: return "too_late"
    if tick < seen + reaction_delay(actor): return "reaction_delay"
    if actor.hp <= 0 or actor.control_state in {"stun", "root", "fear", "dominate"} or is_reaction_locked(actor,tick): return "controlled"
    if actor.pending_basic_attack is not None or actor.attack_phase in {"startup","active"} or tick < actor.attack_recovery_until_tick: return "attack_committed"
    if actor.guard_active: return "guarding"
    if tick < actor.dodge_until_tick: return "dodging"
    if actor.current_cast_skill_id is not None: return "casting"
    if parry_locked(actor,tick): return "parry_committed"
    if tick < actor.parry_cooldown_until_tick: return "cooldown"
    if not can_spend_stamina(actor,C.PARRY_STAMINA_COST): return "not_enough_stamina"
    if not front_arc(source,actor): return "outside_arc"
    if not contact(context,source,actor): return "no_contact"
    return None


def start_parry(*, context, actor, source, tactic=None):
    attack=incoming_attack(source)
    if unavailable_reason(context,actor,source,attack) is not None: return False
    tick=context.current_tick
    actor.parry_stamina_before=float(actor.stamina)
    spend_stamina(context=context,combatant=actor,amount=C.PARRY_STAMINA_COST,reason="parry")
    actor.parry_stamina_after=float(actor.stamina)
    actor.parry_start_tick=tick
    actor.last_parry_outcome="pending"
    actor.parry_active_until_tick=tick+1+attack["parry_window_ticks"]
    actor.parry_cooldown_until_tick=tick+C.PARRY_COOLDOWN_TICKS
    actor.parry_target_id=source.snapshot.combatant_id
    actor.parry_reaction_to_attack_seq=attack["seq"]
    actor.parry_reaction_delay_ticks=reaction_delay(actor)
    context.emitter.emit(tick=tick,phase=context.current_phase,event_type=E.PARRY_START,actor=actor,targets=[source],
        payload=dict(actor_id=actor.snapshot.combatant_id,target_id=source.snapshot.combatant_id,
            attack_seq=attack["seq"],attack_variant=attack["variant"],parry_start_tick=tick,
            parry_active_until_tick=actor.parry_active_until_tick,attack_active_tick=attack["active_tick"],
            reaction_delay_ticks=actor.parry_reaction_delay_ticks,stamina_before=actor.parry_stamina_before,
            stamina_after=actor.parry_stamina_after,animation_hint="parry_start",
            duration_ms=(actor.parry_active_until_tick-tick)*1000/context.tick_rate,
            **({"arena_tactic": tactic} if tactic else {})))
    return True


def fail_parry(*, context, actor, reason):
    if actor.parry_target_id is None: return
    target_id=actor.parry_target_id
    actor.parry_target_id=None
    actor.parry_active_until_tick=0
    actor.parry_recovery_until_tick=max(actor.parry_recovery_until_tick,context.current_tick+C.PARRY_FAILURE_RECOVERY_TICKS)
    actor.last_defense_outcome="parry_failed"
    actor.last_parry_outcome="failed"
    actor.last_defense_tick=context.current_tick
    actor.last_defense_source_id=target_id
    context.emitter.emit(tick=context.current_tick,phase=context.current_phase,event_type=E.PARRY_FAILED,
        actor=actor,targets=[target_id],payload=dict(actor_id=actor.snapshot.combatant_id,target_id=target_id,
            attack_seq=actor.parry_reaction_to_attack_seq,reason=reason,recovery_until_tick=actor.parry_recovery_until_tick,
            animation_hint="parry_failed",duration_ms=C.PARRY_FAILURE_RECOVERY_TICKS*1000/context.tick_rate))


@causal_producer
def advance_parry(*, context, actor):
    live={}
    for cid in sorted(actor.visible_target_ids):
        source=context.combatants_by_id.get(cid)
        attack=incoming_attack(source) if source and source.hp>0 else None
        if attack and attack["target_id"]==actor.snapshot.combatant_id:
            key=str(attack["seq"])
            live[key]=actor.parry_observed.get(key,context.current_tick)
    actor.parry_observed=live
    if actor.parry_target_id is None: return
    source=context.combatants_by_id.get(actor.parry_target_id)
    attack=incoming_attack(source) if source and source.hp>0 else None
    reason=None
    if actor.hp<=0 or actor.control_state in {"stun", "root", "fear", "dominate"} or is_reaction_locked(actor,context.current_tick): reason="interrupted"
    elif attack is None or attack["seq"]!=actor.parry_reaction_to_attack_seq: reason="attack_invalidated"
    elif attack["target_id"]!=actor.snapshot.combatant_id: reason="target_changed"
    elif context.current_tick>=actor.parry_active_until_tick: reason="window_expired"
    if reason: fail_parry(context=context,actor=actor,reason=reason)


@causal_producer
def try_resolve_parry(*, context, source, target):
    if target.parry_target_id != source.snapshot.combatant_id: return False
    attack=incoming_attack(source)
    tick=context.current_tick
    reason=None
    if not attack or not attack["parryable"] or attack["seq"]!=target.parry_reaction_to_attack_seq: reason="attack_changed"
    elif attack["target_id"]!=target.snapshot.combatant_id: reason="target_changed"
    elif not (target.parry_start_tick<tick<target.parry_active_until_tick) or tick!=attack["active_tick"]: reason="window_invalid"
    elif target.hp<=0 or target.control_state in {"stun", "root", "fear", "dominate"} or is_reaction_locked(target,tick) or target.guard_active or tick<target.attack_recovery_until_tick or target.current_cast_skill_id is not None: reason="interrupted"
    elif source.snapshot.combatant_id not in target.visible_target_ids: reason="not_visible"
    elif not front_arc(source,target): reason="outside_arc"
    elif not contact(context,source,target): reason="no_contact"
    if reason:
        fail_parry(context=context,actor=target,reason=reason)
        return False
    remaining=max(0,source.attack_recovery_until_tick-tick)
    duration=min(C.PARRY_DEFLECT_MAX_RECOVERY_TICKS,max(C.PARRY_DEFLECT_MIN_RECOVERY_TICKS,remaining+C.PARRY_DEFLECT_EXTRA_RECOVERY_TICKS))
    source.attack_recovery_until_tick=max(source.attack_recovery_until_tick,tick+duration)
    source.attack_phase="recovery"
    source.last_basic_attack_outcome="parried"
    source.last_parried_tick=tick
    from app.services.combat_v2.chain_runtime import clear_chain, grant_initiative
    clear_chain(source, "parried")
    grant_initiative(context, target, source, "parry")
    target.parry_target_id=None
    target.parry_active_until_tick=0
    target.parry_recovery_until_tick=tick+C.PARRY_SUCCESS_RECOVERY_TICKS
    target.last_defense_outcome="parry"
    target.last_parry_outcome="success"
    target.last_defense_tick=tick
    target.last_defense_source_id=source.snapshot.combatant_id
    payload=dict(source_id=source.snapshot.combatant_id,target_id=target.snapshot.combatant_id,
        actor_id=target.snapshot.combatant_id,attack_variant=attack["variant"],attack_seq=attack["seq"],
        parry_start_tick=target.parry_start_tick,attack_active_tick=attack["active_tick"],
        reaction_delay_ticks=target.parry_reaction_delay_ticks,stamina_before=target.parry_stamina_before,
        stamina_after=target.parry_stamina_after,front_arc_valid=True,parry_window_valid=True,
        attacker_recovery_until_tick=source.attack_recovery_until_tick,
        defender_recovery_until_tick=target.parry_recovery_until_tick,animation_hint="parry_success",
        duration_ms=C.PARRY_SUCCESS_RECOVERY_TICKS*1000/context.tick_rate)
    if context.arena_tactics is not None:
        payload.update(context.arena_tactics.confirmed_defense(target, source))
    context.emitter.emit(tick=tick,phase=context.current_phase,event_type=E.PARRY,actor=target,targets=[source],payload=payload)
    context.emitter.emit(tick=tick,phase=context.current_phase,event_type=E.ATTACK_CANCELLED,actor=source,targets=[target],
        payload=dict(target_id=target.snapshot.combatant_id,attack_variant=attack["variant"],attack_seq=attack["seq"],
            active_tick=attack["active_tick"],recovery_until_tick=source.attack_recovery_until_tick,reason="parried",
            animation_hint="parry_deflected",duration_ms=(source.attack_recovery_until_tick-tick)*1000/context.tick_rate))
    return True


def preview_parry_decision(*, context, actor, source, injury_enabled=True):
    if qualified(actor):return qa.preview_parry(context=context,actor=actor,source=source,injury_enabled=injury_enabled)
    from app.services.combat_v2.guard_runtime import defense_preference
    attack=incoming_attack(source) if source and source.hp>0 else None
    if not attack or attack["target_id"]!=actor.snapshot.combatant_id or source.snapshot.team_id==actor.snapshot.team_id:
        return None
    cid=source.snapshot.combatant_id
    reason=unavailable_reason(context,actor,source,attack)
    remaining=attack["active_tick"]-context.current_tick
    guard_roll,guard_willingness=defense_preference(context,actor,source,attack["variant"],attack["started_tick"], injury_enabled=injury_enabled)
    if reason is None and guard_roll<=guard_willingness: reason="guard_preferred"
    # Timing execution is imperfect, but fixed at decision time. This can
    # commit one tick early; there is never a success roll at the active hit.
    digest=hashlib.sha256(f"{context.seed_fingerprint}|{actor.snapshot.combatant_id}|{attack['seq']}|parry".encode()).digest()
    timing_roll=int.from_bytes(digest[8:16],"big")/2**64
    error_chance=max(C.PARRY_TIMING_ERROR_MIN,min(C.PARRY_TIMING_ERROR_MAX,
        C.PARRY_TIMING_ERROR_BASE+C.PARRY_TIMING_DIFFICULTY_WEIGHT*attack["parry_difficulty"]
        -actor.snapshot.agility_base/C.PARRY_TIMING_AGILITY_DIVISOR))
    timing_bias=C.PARRY_EARLY_COMMIT_MAX_TICKS if timing_roll<error_chance else 0
    if reason is None and remaining>attack["parry_window_ticks"]+timing_bias: reason="wait_for_window"
    recent=actor.last_defense_outcome if context.current_tick-actor.last_defense_tick<=12 else None
    willingness=max(0.05,min(0.65,0.18+0.22*(1-attack["parry_difficulty"])
        +min(0.12,actor.snapshot.agility_base/400)+0.12*stamina_ratio(actor)
        +0.05*(actor.snapshot.order_stance=="attack")+0.05*(actor.snapshot.primary_role.lower() in {"duelist","striker"})
        -0.12*(actor.hp<actor.snapshot.max_hp*0.35)-0.12*(recent=="parry_failed")
        +0.04*(actor.posture_current<actor.posture_max*0.4)))
    if injury_enabled:
        from app.services.combat_v2.injury_ai_runtime import willingness as injury_willingness
        from app.services.combat_v2.injury_ai_config import PARRY_MAX
        willingness=injury_willingness(actor,"parry",willingness,PARRY_MAX)
    roll=int.from_bytes(digest[:8],"big")/2**64
    data=dict(parry_candidate=cid,parry_available=reason is None,parry_window_ticks_remaining=remaining,
        parry_willingness=willingness,parry_roll=roll,parry_rejected_reason=reason or ("tactical_preference" if roll>=willingness else None),
        observed_attack_variant=attack["variant"],observed_attack_active_tick=attack["active_tick"],attack_seq=attack["seq"])
    data.update(parry_timing_bias_ticks=timing_bias,parry_timing_roll=timing_roll,parry_timing_error_chance=error_chance)
    selected=reason is None and roll<willingness
    data["selected"]=selected
    return data


@causal_producer
def choose_parry(*, context, actor):
    from app.services.combat_v2.injury_ai_runtime import comparison
    for cid in sorted(actor.visible_target_ids):
        source=context.combatants_by_id.get(cid)
        if context.arena_tactics is not None and source is not None and source.pending_basic_attack is not None:
            if context.arena_tactics.intercept(context, actor, source):
                return
            continue
        data=preview_parry_decision(context=context,actor=actor,source=source)
        if data is None: continue
        if actor.injuries:
            baseline=preview_parry_decision(context=context,actor=actor,source=source,injury_enabled=False)
            data.update(comparison(actor,"parry","parry" if baseline["selected"] else "no_parry",
                "parry" if data["selected"] else "no_parry",
                "injury_safer_defense" if actor.injuries.get("HEAD") else "injury_conserve_stamina",
                baseline_weight=baseline["parry_willingness"],actual_weight=data["parry_willingness"]))
        context.record_decision_trace(actor=actor,target=cid,reason="parry_decision",
            selected_combat_action="parry" if data["selected"] else None,raw_payload=data)
        if data["selected"] and start_parry(context=context,actor=actor,source=source): return
