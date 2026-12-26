"""Pure self-injury preferences and same-candidate diagnostic comparisons.

No opponent injury/trauma input is accepted. These helpers never mutate state,
run simulations, or read hit/critical RNG. Callers retain legality authority.
"""
import hashlib
from app.services.combat_v2 import injury_ai_config as C
from app.services.combat_v2.anatomy_policy import family_severity
from app.services.combat_v2.stamina_runtime import stamina_ratio

ZONES = ("HEAD", "TORSO", "ARMS", "LEGS")


def self_injuries(actor):
    return {z: family_severity(actor.injuries, z) or "NONE" for z in ZONES}


def modifiers(actor):
    from app.services.combat_v2.qualified_contract import active
    if active(actor):
        from app.services.combat_v2.qualified_ai import modifiers as exact
        return exact(actor)
    weights = {z: C.SEVERITY_WEIGHT.get(s, 0) for z, s in self_injuries(actor).items()}
    h,t,a,l = (weights[z] for z in ZONES)
    fatigue = 1 - max(0, min(1, stamina_ratio(actor)))
    bounded = lambda value: max(-C.MAX_DELTA, min(C.MAX_DELTA, value))
    return dict(head_injury_weight=h, torso_injury_weight=t, arm_injury_weight=a, leg_injury_weight=l,
        parry=bounded(-h-C.ARM_PARRY_FACTOR*a-t*fatigue),
        guard=bounded(h-t*(stamina_ratio(actor)<C.LOW_STAMINA)), perfect_block=-h,
        chain=bounded(-C.ARM_CHAIN_FACTOR*a-t*fatigue-C.HEAD_UNCERTAIN_CHAIN_FACTOR*h*(actor.chain_previous_outcome=="block")),
        punish=bounded(-C.HEAD_PUNISH_FACTOR*h-C.ARM_PUNISH_FACTOR*a-t*fatigue),
        light_attack=bounded(C.LIGHT_ATTACK_FACTOR*a+t*fatigue), movement=bounded(C.MOVEMENT_FACTOR*l))


def willingness(actor, category, baseline, maximum):
    from app.services.combat_v2.qualified_contract import active
    if active(actor):
        from app.services.combat_v2.qualified_ai import willingness as exact
        return exact(actor,category,baseline,maximum)
    delta = modifiers(actor)[category]
    # Uninjured behavior is byte-for-byte equivalent, including its old bounds.
    return max(C.MIN_WILLINGNESS, min(maximum, baseline + delta)) if delta else baseline


def tactical_roll(context, actor, category, key):
    from app.services.combat_v2.qualified_contract import active
    if active(context):
        from app.services.combat_v2.qualified_ai import tactical_roll as exact
        return exact(context,actor,category,key)
    text=f"{context.seed_fingerprint}|{actor.snapshot.combatant_id}|{category}|{key}|injury_tactics"
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big") / 2**64


def comparison(actor, category, baseline_action, actual_action, reason, *, baseline_weight=None, actual_weight=None):
    mods=modifiers(actor)
    changed=baseline_action!=actual_action
    return dict(self_injuries=self_injuries(actor), injury_tactical_modifiers=mods,
        **{k:v for k,v in mods.items() if k.endswith("_injury_weight")},
        injury_aware_decision=bool(actor.injuries), injury_changed_decision=changed,
        injury_decision_category=category, injury_shadow_action=baseline_action, injury_actual_action=actual_action,
        injury_reason=reason if changed else None,
        injury_baseline_willingness=baseline_weight, injury_actual_willingness=actual_weight,
        **{f"injury_affected_{k}_willingness": category==k and baseline_weight!=actual_weight for k in ("chain","parry","guard","punish")},
        injury_affected_movement_choice=category=="movement" and changed)


def light_variant(context, actor, baseline, available):
    """Downweight expensive variants without removing them from legal choices."""
    from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost, can_spend_stamina
    if baseline not in {"hook","heavy"} or "jab" not in available:
        return baseline
    if not can_spend_stamina(actor,basic_attack_stamina_cost(baseline)):
        return baseline
    chance=modifiers(actor)["light_attack"]
    roll=tactical_roll(context,actor,"variant",f"{context.current_tick}:{actor.next_basic_attack_tick}:{actor.last_basic_attack_variant}")
    return "jab" if roll<chance else baseline


def prefer_movement_hold(context, actor, *, intent, distance, reach, line_clear):
    """At most one optional hold tick per 12 ticks; forced progress wins.

    This bounded candidate can conserve a chase step, or avoid needless in-range
    repositioning. It cannot stop an actor from subsequently engaging.
    """
    from app.services.combat_v2.effect_runtime import can_move, can_basic_attack
    if not family_severity(actor.injuries, "LEGS") or not can_move(actor,context.current_tick):return False
    if actor.forced_reengage_until_tick>context.current_tick or intent.priority>=90:return False
    if intent.intent_type not in {"approach","pressure","maintain_range","kite"}:return False
    if intent.reason in {"pressure_anti_stall_no_damage","forced_reengage_lockout"} or "reengage" in intent.reason:return False
    if distance is None or not line_clear:return False
    if distance<=reach:
        eligible=can_basic_attack(actor,context.current_tick)
    else:
        eligible=distance>reach*C.LONG_CHASE_RANGE_FACTOR and intent.intent_type in {"approach","pressure"}
    if not eligible or context.current_tick-getattr(actor,"injury_movement_hold_tick",-1000)<C.MOVEMENT_PAUSE_PERIOD:return False
    return tactical_roll(context,actor,"movement",context.current_tick)<modifiers(actor)["movement"]
