"""Pure chain previews and explicit, bounded recovery-transition authority."""

from app.services.combat_v2.causal_trace import producer as causal_producer
import copy
import hashlib
import math
from fractions import Fraction as F
from app.services.combat_v2.tactical_contract import active as tactical
from app.services.combat_v2 import tactical_ai as ta
from app.services.combat_v2 import chain_config as C
from app.services.combat_v2.effect_runtime import can_basic_attack, current_basic_attack_range_cm, is_reaction_locked
from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost, can_spend_stamina, stamina_ratio


def grant_initiative(context, actor, target, reason):
    if actor.hp <= 0 or target.hp <= 0 or actor.is_downed: return
    actor.initiative_target_id=target.snapshot.combatant_id
    actor.initiative_until_tick=context.current_tick+C.INITIATIVE_TICKS[reason]
    actor.initiative_reason=reason
    if target.initiative_target_id==actor.snapshot.combatant_id:
        target.initiative_target_id=None;target.initiative_until_tick=0;target.initiative_reason=None


def initiative_payload(actor, tick):
    live=actor.initiative_target_id is not None and tick<actor.initiative_until_tick
    return dict(initiative_owner=actor.snapshot.combatant_id if live else None,
        initiative_until_tick=actor.initiative_until_tick if live else 0,initiative_reason=actor.initiative_reason if live else None)


def clear_chain(actor, reason):
    actor.chain_window_until_tick=0
    actor.chain_target_id=None
    actor.chain_rejected_reason=reason


@causal_producer
def advance_momentum(context, actor):
    target=context.combatants_by_id.get(actor.initiative_target_id)
    if context.current_tick>=actor.initiative_until_tick or actor.hp<=0 or actor.is_downed or target is None or target.hp<=0:
        actor.initiative_target_id=None;actor.initiative_until_tick=0;actor.initiative_reason=None
    if actor.chain_window_until_tick:
        target=context.combatants_by_id.get(actor.chain_target_id)
        if actor.hp<=0 or target is None or target.hp<=0: clear_chain(actor,"death")
        elif actor.is_downed or target.is_downed: clear_chain(actor,"knockdown")
        elif is_reaction_locked(actor,context.current_tick): clear_chain(actor,"interrupted")
        elif context.current_tick>=actor.chain_window_until_tick: clear_chain(actor,"window_expired")
    if actor.pending_basic_attack is None and context.current_tick>=actor.attack_recovery_until_tick and not actor.chain_window_until_tick:
        actor.chain_depth=0


@causal_producer
def record_outcome(context, actor, target, outcome):
    actor.chain_previous_variant=actor.last_basic_attack_variant
    actor.chain_previous_outcome=outcome
    clear_chain(actor,outcome)
    if outcome=="parried": grant_initiative(context,target,actor,"parry")
    elif outcome=="perfect_block": grant_initiative(context,target,actor,"perfect_block")
    elif outcome=="dodge" and actor.last_basic_attack_variant in {"hook","heavy"}: grant_initiative(context,target,actor,"successful_dodge")
    elif outcome=="hit" and not (actor.initiative_reason=="guard_break" and actor.initiative_until_tick==context.current_tick+C.INITIATIVE_TICKS["guard_break"]): grant_initiative(context,actor,target,"successful_hit")
    if outcome not in {"hit","block"}: return
    if actor.chain_depth>=C.MAX_CHAIN_DEPTH: actor.chain_rejected_reason="max_depth";return
    if actor.hp<=0 or target.hp<=0: actor.chain_rejected_reason="death";return
    if actor.is_downed or target.is_downed: actor.chain_rejected_reason="knockdown";return
    transitions=C.CHAIN_BLOCK_TRANSITIONS if outcome=="block" else C.CHAIN_ALLOWED_TRANSITIONS if outcome=="hit" else {}
    if not transitions.get(actor.last_basic_attack_variant): return
    actor.chain_target_id=target.snapshot.combatant_id
    actor.chain_window_opened_tick=context.current_tick
    actor.chain_window_until_tick=context.current_tick+C.CHAIN_WINDOW_TICKS
    actor.chain_rejected_reason=None


@causal_producer
def preview_chain(context, actor):
    tick=context.current_tick;target=context.combatants_by_id.get(actor.chain_target_id)
    variants=(C.CHAIN_BLOCK_TRANSITIONS if actor.chain_previous_outcome=="block" else C.CHAIN_ALLOWED_TRANSITIONS).get(actor.chain_previous_variant,())
    reason=None
    if not actor.chain_window_until_tick or tick>=actor.chain_window_until_tick: reason="window_closed"
    elif actor.chain_depth>=C.MAX_CHAIN_DEPTH: reason="max_depth"
    elif actor.chain_previous_outcome not in {"hit","block"}: reason="previous_outcome"
    elif target is None or target.hp<=0 or actor.hp<=0: reason="death"
    elif target.is_downed or actor.is_downed: reason="knockdown"
    elif actor.control_state in {"stun","root","fear","dominate"}: reason="controlled"
    elif actor.current_cast_skill_id is not None or tick<actor.dodge_until_tick: reason="committed"
    elif actor.counter_window_active and tick<actor.counter_window_expires_tick: reason="counter_priority"
    elif target.snapshot.team_id==actor.snapshot.team_id or target.snapshot.combatant_id not in actor.visible_target_ids: reason="not_visible_enemy"
    else:
        proxy=copy.copy(actor);proxy.attack_recovery_until_tick=0
        if not can_basic_attack(proxy,tick): reason="action_locked"
        elif (not ta.in_range(actor,target,current_basic_attack_range_cm(actor))) if tactical() else math.hypot(target.position_x_cm-actor.position_x_cm,target.position_z_cm-actor.position_z_cm)>current_basic_attack_range_cm(actor):reason="out_of_range"
        elif context.arena_runtime is not None and not context.arena_runtime.has_melee_line_or_contact({"x":actor.position_x_cm,"z":actor.position_z_cm},{"x":target.position_x_cm,"z":target.position_z_cm}):reason="blocked_los"
    candidates=[v for v in variants if can_spend_stamina(actor,basic_attack_stamina_cost(v)*C.CHAIN_STAMINA_MODIFIER)] if reason is None else []
    if reason is None and not candidates:reason="low_stamina" if variants else "no_transition"
    return dict(chain_depth=actor.chain_depth,chain_window_available=reason is None,
        chain_window_until_tick=actor.chain_window_until_tick,chain_previous_variant=actor.chain_previous_variant,
        chain_previous_outcome=actor.chain_previous_outcome,chain_candidates=candidates,
        chain_selected_variant=None,chain_willingness=None,chain_roll=None,chain_rejected_reason=reason,
        **initiative_payload(actor,tick))


def protects_chain_transition(context, actor):
    return bool(actor.chain_window_until_tick and preview_chain(context,actor)["chain_window_available"])


@causal_producer
def choose_chain(context, actor):
    data=preview_chain(context,actor)
    if context.current_tick<actor.chain_window_opened_tick+C.CHAIN_MIN_RECOVERY_TICKS:return None
    if (context.arena_tactics is not None and data["chain_window_available"]
            and context.arena_tactics.exit_chain(context, actor, [
                basic_attack_stamina_cost(v)*C.CHAIN_STAMINA_MODIFIER for v in data["chain_candidates"]])):
        data.update(chain_rejected_reason="guard_exposure", chosen_action="stop_and_recover_stamina")
        return data
    if data["chain_window_available"]:
        from app.services.combat_v2.qualified_evidence import note
        note(context,actor,'chain_runtime.choose_chain','Composed chain willingness and range eligibility remain partially qualified')
        target=context.combatants_by_id[actor.chain_target_id]
        digest=hashlib.sha256(f"{context.seed_fingerprint}|{actor.snapshot.combatant_id}|{actor.attack_start_seq}|chain".encode()).digest()
        candidates=data["chain_candidates"]
        variant=candidates[int.from_bytes(digest[8:16],"big")%len(candidates)]
        own=actor.initiative_target_id==target.snapshot.combatant_id and context.current_tick<actor.initiative_until_tick
        willingness=ta.chain_weight(context,actor,target,variant,own) if tactical() else max(.05,min(.85,.25+.25*stamina_ratio(actor)+.12*own
            +.08*(actor.snapshot.order_stance=="attack")+.05*(actor.snapshot.primary_role.lower() in {"striker","duelist"})
            -.2*(actor.hp<actor.snapshot.max_hp*.35)+.05*(target.hp<target.snapshot.max_hp*.3)
            +.04*(target.posture_current<target.posture_max*.4)-.08*target.guard_active
            -.06*(variant=="hook")-.1*(context.current_tick-actor.last_parried_tick<16)+C.CHAIN_WILLINGNESS_MODIFIER))
        roll=F(int.from_bytes(digest[:8],"big"),2**64) if tactical() else int.from_bytes(digest[:8],"big")/2**64
        from app.services.combat_v2.injury_ai_runtime import willingness as injury_willingness, comparison
        from app.services.combat_v2.injury_ai_config import CHAIN_MAX
        baseline_willingness=willingness
        willingness=ta.injury_weight(actor,"chain",willingness,F('.85')) if tactical() else injury_willingness(actor,"chain",willingness,CHAIN_MAX)
        if actor.injuries:
            data.update(comparison(actor,"chain","continue_"+variant if roll<baseline_willingness else "stop",
                "continue_"+variant if roll<willingness else "stop","injury_end_chain",
                baseline_weight=baseline_willingness,actual_weight=willingness))
        data.update(chain_willingness=willingness,chain_roll=roll)
        if roll<willingness:data["chain_selected_variant"]=variant
        else:data["chain_rejected_reason"]="tactical_preference"
        if tactical():
            from app.services.combat_v2.precision_numeric import ratio
            ta.observe(context,actor,'chain_runtime.choose_chain',dict(willingness=ratio(willingness),roll=ratio(roll)),dict(variant=variant,selected=roll<willingness))
    low_stamina=stamina_ratio(actor)<(F('.35') if tactical() else .35)
    low_hp=ta.hp_ratio(actor)<F('.35') if tactical() else actor.hp<actor.snapshot.max_hp*.35
    data["chosen_action"]="continue_"+data["chain_selected_variant"] if data["chain_selected_variant"] else "stop_and_recover_stamina" if low_stamina else "stop_and_reposition" if low_hp else "stop_and_guard"
    return data
