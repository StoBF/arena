"""Recovery awareness and ordinary-attack selection; never cancels a deadline."""
from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

import hashlib
import math

from app.services.combat_v2.attack_variant_runtime import preview_basic_attack_variant
from app.services.combat_v2.defense_config import ATTACK_STARTUP_TICKS
from app.services.combat_v2.effect_runtime import current_basic_attack_range_cm, is_reaction_locked
from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost, can_spend_stamina, stamina_ratio


def recovery_ticks_remaining(actor, tick):
    return max(0, actor.attack_recovery_until_tick - tick) if actor.attack_phase == "recovery" else 0


@causal_producer
def observe_recoveries(*, context, actor):
    from app.services.combat_v2.chain_runtime import protects_chain_transition
    live = {}
    for cid in sorted(actor.visible_target_ids):
        target = context.combatants_by_id.get(cid)
        if (target is None or target.hp <= 0 or target.snapshot.team_id == actor.snapshot.team_id
                or not recovery_ticks_remaining(target, context.current_tick)):
            continue
        if protects_chain_transition(context, target):
            continue
        key = f"{cid}:{target.attack_started_tick}:{target.attack_recovery_until_tick}"
        live[key] = actor.recovery_observed.get(key, context.current_tick)
    actor.recovery_observed = live


@causal_producer
def evaluate_punish(*, context, actor, target, line_clear):
    """Return a debug decision. Caller executes the same ordinary attack path.

    A stable roll per observed recovery prevents repeated independent retries.
    Readiness/geometry are revalidated every tick. No hidden target is inspected.
    """
    from app.services.combat_v2.chain_runtime import protects_chain_transition
    from app.services.combat_v2.tactical_contract import active as tactical
    if tactical():
        from app.services.combat_v2.tactical_ai import evaluate_punish as exact
        return exact(context=context, actor=actor, target=target, line_clear=line_clear)
    tick = context.current_tick
    remaining = recovery_ticks_remaining(target, tick)
    key = f"{target.snapshot.combatant_id}:{target.attack_started_tick}:{target.attack_recovery_until_tick}"
    first_seen = actor.recovery_observed.get(key)
    agility = actor.snapshot.agility_base + actor.snapshot.equipment_bonus.get("agility", 0) + actor.snapshot.perk_bonus.get("agility", 0)
    delay = max(1, min(3, 3 - int(agility + actor.snapshot.vision_base) // 20))
    distance = math.hypot(target.position_x_cm - actor.position_x_cm, target.position_z_cm - actor.position_z_cm)
    reach = current_basic_attack_range_cm(actor)
    variant = preview_basic_attack_variant(context=context, attacker=actor, target=target).variant
    startup = ATTACK_STARTUP_TICKS[variant]
    data = dict(attack_phase=actor.attack_phase, recovery_until_tick=actor.attack_recovery_until_tick,
        recovery_ticks_remaining=recovery_ticks_remaining(actor, tick), target_attack_phase=target.attack_phase,
        target_recovery_ticks_remaining=remaining, target_recovery_until_tick=target.attack_recovery_until_tick,
        target_attack_variant=target.last_basic_attack_variant, target_attack_outcome=target.last_basic_attack_outcome,
        punish_window_available=False, punish_candidate=target.snapshot.combatant_id,
        punish_rejected_reason=None, observed_since_tick=first_seen, reaction_delay_ticks=delay,
        attack_variant=variant, distance_to_target=round(distance, 3), chosen_action="normal_attack")
    reason = None
    if not remaining or target.hp <= 0 or target.snapshot.team_id == actor.snapshot.team_id:
        reason = "target_not_recovering"
    elif protects_chain_transition(context, target):
        reason = "authorized_chain_window"
    elif target.snapshot.combatant_id not in actor.visible_target_ids or first_seen is None:
        reason = "not_observed"
    elif tick < first_seen + delay:
        reason = "reaction_delay"
    elif actor.hp <= 0 or actor.state == "dead" or actor.control_state == "stun" or is_reaction_locked(actor, tick):
        reason = "actor_controlled"
    elif actor.pending_basic_attack is not None or tick < actor.attack_recovery_until_tick:
        reason = "actor_committed"
    elif actor.current_cast_skill_id is not None:
        reason = "actor_casting"
    elif actor.parry_target_id is not None or tick < actor.parry_recovery_until_tick:
        reason = "actor_parry_committed"
    elif tick < actor.dodge_until_tick:
        reason = "actor_dodging"
    elif tick < actor.next_basic_attack_tick:
        reason = "attack_cooldown"
    elif distance > reach:
        reason = "out_of_range"
    elif not line_clear:
        reason = "blocked_los"
    elif not can_spend_stamina(actor, basic_attack_stamina_cost(variant)):
        reason = "not_enough_stamina"
    elif startup >= remaining:
        reason = "startup_exceeds_window"
    if reason:
        data["punish_rejected_reason"] = reason
        return data
    data["punish_window_available"] = True
    from app.services.combat_v2.qualified_evidence import note
    note(context,actor,'recovery_runtime.evaluate_punish','Unquantized distance contribution and composed willingness threshold lack a full interval decision proof')
    hp_ratio = actor.hp / max(1, actor.snapshot.max_hp)
    stamina = stamina_ratio(actor)
    role = str(actor.snapshot.primary_role).lower()
    aggressive_role = role in {"striker", "assassin", "duelist", "vanguard"}
    aggression = 0.15 if actor.snapshot.order_stance == "attack" else -0.10 if actor.snapshot.order_stance in {"defense", "reserve", "support"} else 0.0
    recent = actor.last_defense_outcome if (actor.last_defense_source_id == target.snapshot.combatant_id and tick - actor.last_defense_tick <= 8) else None
    risk = startup / max(1, remaining)
    willingness = max(0.10, min(0.90, 0.35 + aggression + 0.15 * aggressive_role
        + min(0.15, agility / 300) + 0.20 * stamina - 0.25 * (hp_ratio < 0.35)
        - 0.15 * risk - 0.10 * distance / max(1, reach)
        + 0.10 * (recent in {"dodge", "block", "perfect_block", "parry"})))
    roll = int.from_bytes(hashlib.sha256(f"{context.seed_fingerprint}|{actor.snapshot.combatant_id}|{key}|punish".encode()).digest()[:8], "big") / 2**64
    from app.services.combat_v2.injury_ai_runtime import willingness as injury_willingness, comparison
    from app.services.combat_v2.injury_ai_config import PUNISH_MAX, RECOVERY_STAMINA
    baseline_willingness=willingness
    willingness=injury_willingness(actor,"punish",willingness,PUNISH_MAX)
    fallback="guard" if actor.guard_active else "recover_stamina" if stamina < 0.5 else "disengage" if hp_ratio < 0.35 else "normal_attack"
    baseline_action="punish_attack" if roll<baseline_willingness else fallback
    data.update(punish_roll=roll, punish_willingness=willingness, aggression=aggression,
                recent_defense_outcome=recent, attack_risk=risk)
    if roll < willingness:
        data["chosen_action"] = "punish_attack"
    else:
        data["punish_rejected_reason"] = "tactical_preference"
        data["chosen_action"] = fallback
        if actor.injuries.get("TORSO") and stamina < RECOVERY_STAMINA and roll < baseline_willingness:
            data["chosen_action"] = "recover_stamina"
    if actor.injuries:
        data.update(comparison(actor,"punish",baseline_action,data["chosen_action"],
            "injury_conserve_stamina" if data["chosen_action"]=="recover_stamina" else "injury_safer_defense",
            baseline_weight=baseline_willingness,actual_weight=willingness))
    return data
