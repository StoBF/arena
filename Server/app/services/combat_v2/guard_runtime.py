"""Server-authoritative active defense. No displacement or independent retaliation."""
from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from app.services.combat_v2.qualified_contract import active as qualified
from app.services.combat_v2 import qualified_geometry as qg
from app.services.combat_v2 import qualified_ai as qa

import hashlib
import math
from dataclasses import replace

from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2 import defense_config as C
from app.services.combat_v2.counter_runtime import COUNTER_WINDOW_TICKS
from app.services.combat_v2.stamina_runtime import can_spend_stamina, spend_stamina


def can_guard(actor, tick):
    return (actor.hp > 0 and actor.state != "dead" and not actor.is_downed
            and actor.parry_target_id is None and tick >= actor.parry_recovery_until_tick
            and actor.control_state != "stun" and tick >= actor.hit_stagger_until_tick
            and tick >= actor.knockdown_recovery_until_tick and tick >= actor.guard_lockout_until_tick
            and actor.current_cast_skill_id is None and actor.attack_phase not in {"startup", "active"}
            and tick >= actor.attack_recovery_until_tick
            and tick >= actor.dodge_until_tick
            and actor.stamina >= C.GUARD_MIN_STAMINA and actor.posture_current > 0)


def enter_guard(*, context, actor, reason="defensive_choice", tactic=None):
    tick = context.current_tick
    if actor.guard_active or not can_guard(actor, tick):
        return False
    spend_stamina(context=context, combatant=actor, amount=C.GUARD_ENTER_COST, reason="guard_enter")
    actor.guard_active = True
    actor.guard_started_tick = tick
    actor.guard_until_tick = tick + C.GUARD_MAX_TICKS
    actor.perfect_block_consumed = False
    actor.ai_state = "guarding"
    context.emitter.emit(tick=tick, phase=context.current_phase, event_type=E.GUARD_ENTER,
        actor=actor, targets=[actor], payload={"target_id": actor.snapshot.combatant_id,
            "guard_until_tick": actor.guard_until_tick, "posture_current": actor.posture_current,
            "posture_max": actor.posture_max, "perfect_until_tick": tick + C.PERFECT_BLOCK_WINDOW_TICKS,
            "reason": reason, "animation_hint": "guard_idle",
            **({"arena_tactic": tactic} if tactic else {})})
    return True


def can_dodge(actor, tick):
    return (can_guard(actor, tick) and not actor.guard_active
            and tick >= actor.dodge_cooldown_until_tick
            and can_spend_stamina(actor, C.DODGE_ATTEMPT_COST))


def enter_dodge(*, context, actor, tactic=None):
    if not can_dodge(actor, context.current_tick):
        return False
    spend_stamina(context=context, combatant=actor, amount=C.DODGE_ATTEMPT_COST, reason="dodge_attempt",
                  extra_payload={"arena_tactic": tactic} if tactic else None)
    actor.dodge_until_tick = context.current_tick + C.DODGE_WINDOW_TICKS
    actor.dodge_cooldown_until_tick = context.current_tick + C.DODGE_COOLDOWN_TICKS
    return True


def exit_guard(*, context, actor, reason):
    if not actor.guard_active:
        return
    actor.guard_active = False
    actor.guard_lockout_until_tick = max(actor.guard_lockout_until_tick,
        context.current_tick + C.GUARD_REENTER_LOCKOUT_TICKS)
    context.emitter.emit(tick=context.current_tick, phase=context.current_phase, event_type=E.GUARD_EXIT,
        actor=actor, targets=[actor], payload={"target_id": actor.snapshot.combatant_id,
            "reason": reason, "guard_lockout_until_tick": actor.guard_lockout_until_tick,
            "animation_hint": "idle"})
    if context.observation is not None:
        context.observation.guard_exited(context.events[-1])


@causal_producer
def advance_defense(*, context, actor):
    tick = context.current_tick
    if actor.attack_phase == "recovery" and tick >= actor.attack_recovery_until_tick:
        actor.attack_phase = "idle"
    if actor.guard_active:
        invalid = actor.hp <= 0 or actor.is_downed or actor.control_state == "stun" or tick < actor.hit_stagger_until_tick
        if invalid or tick >= actor.guard_until_tick or not can_spend_stamina(actor, C.GUARD_DRAIN_PER_TICK):
            exit_guard(context=context, actor=actor, reason="interrupted" if invalid else "guard_budget_expired")
        elif tick > actor.guard_started_tick:
            spend_stamina(context=context, combatant=actor, amount=C.GUARD_DRAIN_PER_TICK, reason="guard_drain")
    if actor.hp > 0 and (actor.last_posture_pressure_tick is None or tick - actor.last_posture_pressure_tick >= C.POSTURE_RECOVERY_DELAY_TICKS):
        before = actor.posture_current
        if qualified(actor):
            from app.services.combat_v2.rational_math import decoded, source, public
            actor.posture_current = public(min(source(actor.posture_max),
                decoded(before) + source(C.POSTURE_RECOVERY_PER_TICK)))
        else:
            actor.posture_current = min(actor.posture_max, actor.posture_current + C.POSTURE_RECOVERY_PER_TICK)
        if actor.posture_current > before:
            context.emitter.emit(tick=tick, phase=context.current_phase, event_type=E.POSTURE_RECOVERED,
                actor=actor, targets=[actor], payload={"target_id": actor.snapshot.combatant_id,
                    "posture_before": before, "posture_after": actor.posture_current,
                    "posture_max": actor.posture_max})


def _facing_attack(source, target):
    from app.services.combat_v2.qualified_contract import active
    if active(target):
        from app.services.combat_v2.qualified_geometry import front_arc
        return front_arc(source.position_x_cm-target.position_x_cm,source.position_z_cm-target.position_z_cm,target.facing_deg,C.GUARD_FRONT_ARC_DEGREES)
    dx, dz = source.position_x_cm - target.position_x_cm, source.position_z_cm - target.position_z_cm
    distance = math.hypot(dx, dz)
    dot = dx * math.cos(math.radians(target.facing_deg)) + dz * math.sin(math.radians(target.facing_deg))
    return distance == 0 or dot >= math.cos(math.radians(C.GUARD_FRONT_ARC_DEGREES / 2)) * distance


def _break_guard(*, context, source, target, posture_before, reason, location=None):
    exit_guard(context=context, actor=target, reason=reason)
    target.posture_current = 0.0
    target.guard_lockout_until_tick = context.current_tick + C.GUARD_BREAK_LOCKOUT_TICKS
    context.emitter.emit(tick=context.current_tick, phase=context.current_phase, event_type=E.GUARD_BREAK,
        actor=source, targets=[target], payload={**(location or {}), "source_id": source.snapshot.combatant_id,
            "target_id": target.snapshot.combatant_id, "posture_before": posture_before,
            "posture_after": 0.0, "reaction_ticks": C.GUARD_BREAK_REACTION_TICKS,
            "guard_lockout_until_tick": target.guard_lockout_until_tick, "reason": reason,
            "animation_hint": "guard_break"})


@causal_producer
def resolve_defense(*, context, source, target, resolution, attack_type, skill_id=None):
    from app.services.combat_v2.rational_math import active
    if active(context):
        from app.services.combat_v2.rational_guard import resolve_defense as exact
        return exact(context=context,source=source,target=target,resolution=resolution,attack_type=attack_type,skill_id=skill_id)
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
    posture_before, stamina_before = target.posture_current, float(target.stamina)
    target.last_posture_pressure_tick = tick
    if not can_spend_stamina(target, stamina_cost):
        _break_guard(context=context, source=source, target=target, posture_before=posture_before, reason="stamina_exhausted", location=resolution.hit_location)
        return replace(resolution, defense={"guard_break": True,
            "impact_multiplier": 0.0 if skill_id is not None and (skill is None or "impact_multiplier" not in skill.metadata) else 1.0,
            "minimum_stagger_ticks": C.GUARD_BREAK_REACTION_TICKS})
    spend_stamina(context=context, combatant=target, amount=stamina_cost, reason="block_perfect" if perfect else "block")
    pressure = C.POSTURE_PRESSURE.get(variant, C.POSTURE_PRESSURE["skill"]) * max(0.5, min(3.0, resolution.raw_power / 10.0))
    if skill is not None:
        pressure *= max(0.0, float(skill.metadata.get("posture_multiplier", 1.0)))
    from app.services.combat_v2.impact_runtime import _modifier
    pressure *= float((resolution.hit_location or {}).get("zone_posture_multiplier", 1.0))
    pressure *= max(0.0, 1.0 + _modifier(target, "guard_posture_received_pct", tick))
    pressure *= C.PERFECT_POSTURE_MULTIPLIER if perfect else 1.0
    pressure = round(pressure, 6)
    target.posture_current = round(max(0.0, posture_before - pressure), 6)
    target.perfect_block_consumed = target.perfect_block_consumed or perfect
    broken = target.posture_current <= 0
    multiplier = C.PERFECT_DAMAGE_MULTIPLIER if perfect else C.GUARD_DAMAGE_MULTIPLIER
    final_damage = max(0 if perfect else 1, int(math.floor(resolution.final_damage * multiplier)))
    from app.services.combat_v2 import precision_runtime as precision
    if precision.active(context):
        final_damage = precision.scale(context,resolution.final_damage,multiplier,
            stage='guard.residual',mode='floor',minimum=0 if perfect else 1)
    final_damage = min(resolution.final_damage, final_damage)
    impact_multiplier = C.PERFECT_IMPACT_MULTIPLIER if perfect else C.GUARD_IMPACT_MULTIPLIER
    from app.services.combat_v2.impact_runtime import compute_impact_power
    incoming_impact = compute_impact_power(context=context, source=source, attack_variant=variant,
        is_critical=resolution.is_critical, skill=skill)
    location = resolution.hit_location or {}
    incoming_impact *= float(location.get("zone_impact_multiplier", 1.0)) / float(location.get("zone_armor_impact_resistance_multiplier", 1.0))
    if skill_id is not None and (skill is None or "impact_multiplier" not in skill.metadata):
        incoming_impact = 0.0
        impact_multiplier = 0.0
    defense = {"perfect": perfect, "guard_break": broken, "impact_multiplier": impact_multiplier,
        "knockback_multiplier": C.PERFECT_KNOCKBACK_MULTIPLIER if perfect else C.GUARD_KNOCKBACK_MULTIPLIER,
        "knockdown_resistance_multiplier": C.PERFECT_KNOCKDOWN_RESISTANCE if perfect else C.GUARD_KNOCKDOWN_RESISTANCE,
        "minimum_stagger_ticks": C.GUARD_BREAK_REACTION_TICKS if broken else 0}
    payload = {**location, "source_id": source.snapshot.combatant_id, "target_id": target.snapshot.combatant_id,
        "attack_variant": variant, "incoming_damage": resolution.final_damage, "final_damage": final_damage,
        "incoming_impact": round(incoming_impact, 6), "final_impact": round(incoming_impact * impact_multiplier, 6),
        "posture_before": posture_before, "posture_after": target.posture_current, "posture_max": target.posture_max,
        "posture_damage": min(posture_before, pressure), "stamina_before": stamina_before,
        "stamina_after": float(target.stamina), "perfect": perfect,
        "animation_hint": "perfect_block" if perfect else ("block_heavy" if variant in {"hook", "heavy", "skill", "counter_punch"} else "block_light"),
        "defense_modifiers": defense}
    if context.arena_tactics is not None:
        payload.update(context.arena_tactics.confirmed_defense(target, source))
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


def defense_preference(context, actor, enemy, variant, started, *, injury_enabled=True):
    from app.services.combat_v2.qualified_contract import active
    if active(context):
        from app.services.combat_v2.qualified_ai import defense_preference as exact
        return exact(context,actor,enemy,variant,started,injury_enabled)
    key = f"{enemy.snapshot.combatant_id}:{started}"
    digest = hashlib.sha256(f"{context.seed_fingerprint}|{actor.snapshot.combatant_id}|{key}|defense".encode()).digest()
    roll = int.from_bytes(digest[:4], "big") / 2**32
    low_hp = qa.hp_ratio(actor) < qa.C("ai.low_hp") if qualified(actor) else actor.hp / max(1, actor.snapshot.max_hp) < 0.4
    tank = str(actor.snapshot.primary_role).lower() in {"tank", "guardian", "vanguard"}
    heavy = variant in {"hook", "heavy", "skill", "counter_punch"}
    pressured = actor.last_posture_pressure_tick is not None and context.current_tick - actor.last_posture_pressure_tick < C.POSTURE_RECOVERY_DELAY_TICKS
    baseline = min(0.90, 0.25 + 0.20 * tank + 0.20 * low_hp + 0.20 * heavy - 0.10 * pressured)
    from app.services.combat_v2.injury_ai_runtime import willingness
    from app.services.combat_v2.injury_ai_config import GUARD_MAX
    return roll, willingness(actor, 'guard', baseline, GUARD_MAX) if injury_enabled else baseline


@causal_producer
def choose_active_defense(*, context, actor):
    """React to observed telegraphs, without reading future hit rolls or hidden actors."""
    tick = context.current_tick
    threats = []
    live_keys = set()
    for enemy_id in sorted(actor.visible_target_ids):
        enemy = context.combatants_by_id.get(enemy_id)
        if enemy is None or enemy.hp <= 0 or enemy.snapshot.team_id == actor.snapshot.team_id:
            continue
        pending = enemy.pending_basic_attack
        if pending and pending["target_id"] == actor.snapshot.combatant_id:
            active_tick, started, variant = enemy.attack_active_tick, enemy.attack_started_tick, pending["attack_variant"]
        elif enemy.current_cast_skill_id is not None:
            skill = next((s for s in enemy.snapshot.skills if s.skill_instance_id == enemy.current_cast_skill_id), None)
            if skill is None or not any(e.effect_type == "damage" for e in skill.effects):
                continue
            from app.services.combat_v2.raid_profile_contract import RAID_FULL
            from app.services.combat_v2.vault_warden_kit_v2 import ATTACKS, eligible_in_geometry, is_warden_r2
            state = enemy.warden_action_state
            warden_area = (context.combat_profile == RAID_FULL and is_warden_r2(enemy.snapshot)
                and skill.skill_code in ("stone_sweep", "fault_slam")
                and state.get("key") == skill.skill_code and state.get("status") == "windup")
            if warden_area:
                if not eligible_in_geometry(ATTACKS[state["key"]], origin=tuple(state["origin"]),
                        facing=tuple(state["direction"]), facing_deg=state["facing_deg"],
                        point=(int(actor.position_x_cm), int(actor.position_z_cm)), basic_reach_cm=state["reach_cm"]):
                    continue
                active_tick, started, variant = int(state["impact_tick"]), int(state["start_tick"]), "skill"
            else:
                if actor.snapshot.combatant_id not in enemy.cast_target_ids:
                    continue
                active_tick, started, variant = int(enemy.cast_commit_tick or tick), int(enemy.cast_started_tick or tick), "skill"
        else:
            continue
        distance = None if qualified(context) else math.hypot(enemy.position_x_cm - actor.position_x_cm, enemy.position_z_cm - actor.position_z_cm)
        if variant != "skill" and (qg.distance_sq(enemy.position_x_cm,enemy.position_z_cm,actor.position_x_cm,actor.position_z_cm)>180**2 if qualified(context) else distance > 180):
            continue
        key = f"{enemy_id}:{started}"
        live_keys.add(key)
        first_seen = actor.incoming_attack_observed.setdefault(key, tick)
        agility = actor.snapshot.agility_base + actor.snapshot.equipment_bonus.get("agility", 0) + actor.snapshot.perk_bonus.get("agility", 0)
        vision = actor.snapshot.vision_base
        delay = max(1, min(3, 3 - int(agility + vision) // 20))
        if (context.observation is not None and variant != "skill" and context.perception_runtime is not None
                and enemy.attack_start_seq is not None and 0 <= enemy.attack_start_seq < len(context.events)):
            context.observation.signal(
                actor=actor, enemy_id=enemy_id, tick=tick, attack=context.events[enemy.attack_start_seq],
                seen_now=context.perception_runtime.seen_this_tick(actor, tick), reaction_delay=delay,
                guard=not actor.guard_active and can_guard(actor, tick), dodge=can_dodge(actor, tick))
        if tick < first_seen + delay or tick > active_tick:
            continue
        threats.append((active_tick, enemy_id, enemy, variant, key, first_seen, delay))
    actor.incoming_attack_observed = {k: v for k, v in actor.incoming_attack_observed.items() if k in live_keys}
    if not threats or actor.guard_active or not can_guard(actor, tick):
        return
    active_tick, _, enemy, variant, key, first_seen, delay = min(threats, key=lambda item: item[:2])
    if context.arena_tactics is not None and variant != "skill":
        context.arena_tactics.defend(context, actor, enemy, active_tick, first_seen, delay, threats)
        return
    started = int(key.rsplit(":", 1)[1])
    roll, willingness = defense_preference(context, actor, enemy, variant, started)
    low_hp = qa.hp_ratio(actor) < qa.C("ai.low_hp") if qualified(actor) else actor.hp / max(1, actor.snapshot.max_hp) < 0.4
    pressured = actor.last_posture_pressure_tick is not None and tick - actor.last_posture_pressure_tick < C.POSTURE_RECOVERY_DELAY_TICKS
    from app.services.combat_v2.injury_ai_runtime import modifiers, comparison
    from app.services.combat_v2.injury_ai_config import MIN_WILLINGNESS
    _, baseline_willingness = defense_preference(context, actor, enemy, variant, started, injury_enabled=False)
    perfect_base = min(qa.C("ai.perfect_max"),qa.C("ai.perfect_base")+qa.F(actor.snapshot.agility_base)/qa.C("ai.perfect_divisor")) if qualified(actor) else min(0.45, 0.08 + actor.snapshot.agility_base / 200.0)
    perfect_weight = max(qa.K("injury.minimum") if qualified(actor) else MIN_WILLINGNESS, perfect_base + modifiers(actor)["perfect_block"])
    def candidate(weight, perfect):
        if roll > weight: return "no_guard"
        if actor.snapshot.evasion > actor.snapshot.defense_base and actor.posture_current < (qa.source(actor.posture_max)*qa.K("guard.low_posture") if qualified(actor) else actor.posture_max * 0.4) and tick >= actor.dodge_cooldown_until_tick:
            return "dodge"
        if roll < perfect and actor.posture_current > (qa.source(actor.posture_max)*qa.K("guard.perfect_posture") if qualified(actor) else actor.posture_max * 0.35):
            return "wait_for_perfect" if tick < active_tick else "perfect_block_attempt"
        return "guard"
    base_choice, actual_choice = candidate(baseline_willingness, perfect_base), candidate(willingness, perfect_weight)
    ledger = context.dodge_ledger
    learned = (ledger is not None and variant != "skill" and ledger.propose(
        context, actor, enemy, actual_choice, legal=can_dodge(actor,tick),
        first_seen=first_seen, delay=delay))
    if learned:
        # The executor rechecks posture, control, cooldown, commitments and
        # the actual stamina debit. A failed gate does not replace a defense.
        index = len(context.events)
        if enter_dodge(context=context, actor=actor):
            entries = context.events[index:]
            ledger.started(actor, tick, entries)
            if context.observation is not None:
                context.observation.intent(actor_id=actor.snapshot.combatant_id, seq=enemy.attack_start_seq,
                                           tick=tick, choice="dodge")
                context.observation.started(actor=actor, seq=enemy.attack_start_seq, tick=tick, events=entries)
            context.record_decision_trace(actor=actor, target=enemy.snapshot.combatant_id,
                reason="active_defense", selected_combat_action="dodge",
                raw_payload={"observed_since_tick":first_seen,"reaction_delay_ticks":delay,
                             "incoming_variant":variant,"incoming_active_tick":active_tick})
            return
    observe = context.observation if variant != "skill" else None
    if observe is not None:
        observe.intent(actor_id=actor.snapshot.combatant_id, seq=enemy.attack_start_seq, tick=tick,
                       choice=actual_choice)
        first_event = len(context.events)
    if actor.injuries:
        if base_choice == "no_guard":
            from app.services.combat_v2.parry_runtime import preview_parry_decision
            parry = preview_parry_decision(context=context, actor=actor, source=enemy, injury_enabled=False)
            if parry and parry["selected"]: base_choice = "parry"
            # If both guard branches decline, injury did not change this stage.
            if actual_choice == "no_guard": base_choice = "no_guard"
        diagnostic = comparison(actor, "guard", base_choice, actual_choice,
            "injury_safer_defense" if willingness >= baseline_willingness else "injury_conserve_stamina",
            baseline_weight=baseline_willingness, actual_weight=willingness)
        context.record_decision_trace(actor=actor, target=enemy.snapshot.combatant_id,
            reason="injury_ai_decision", raw_payload=diagnostic)
    if roll > willingness:
        return
    choice = "guard"
    if actor.snapshot.evasion > actor.snapshot.defense_base and actor.posture_current < (qa.source(actor.posture_max)*qa.K("guard.low_posture") if qualified(actor) else actor.posture_max * 0.4) and tick >= actor.dodge_cooldown_until_tick:
        if enter_dodge(context=context, actor=actor):
            choice = "dodge"
    else:
        perfect_chance = perfect_weight
        if roll < perfect_chance and actor.posture_current > (qa.source(actor.posture_max)*qa.K("guard.perfect_posture") if qualified(actor) else actor.posture_max * 0.35):
            choice = "perfect_block_attempt"
            if tick < active_tick:
                return
        actor.facing_deg = qg.facing(enemy.position_x_cm-actor.position_x_cm,enemy.position_z_cm-actor.position_z_cm) if qualified(actor) else int(round(math.degrees(math.atan2(enemy.position_z_cm - actor.position_z_cm, enemy.position_x_cm - actor.position_x_cm))))
        if not enter_guard(context=context, actor=actor, reason=choice):
            return
    if observe is not None:
        observe.started(actor=actor, seq=enemy.attack_start_seq, tick=tick, events=context.events[first_event:])
    context.record_decision_trace(actor=actor, target=enemy.snapshot.combatant_id, reason="active_defense",
        selected_combat_action=choice, raw_payload={"observed_since_tick": first_seen,
            "reaction_delay_ticks": delay, "incoming_variant": variant, "incoming_active_tick": active_tick,
            "posture": actor.posture_current, "stamina": actor.stamina, "low_hp": low_hp,
            "recent_pressure": pressured, "role": actor.snapshot.primary_role})
