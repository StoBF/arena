"""Isolated ordinary-defense observer with one optional change at choose_chain.

Only candidate policy choice is replaceable. All previews, time, order,
resource checks, activation, attacks, guard/parry and damage remain native.
Single-process use only; the runner owns admission and budgets.
"""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
import hashlib
from unittest.mock import patch

from app.services.combat_v2 import chain_runtime as chain, simulation_kernel as kernel
from app.services.combat_v2 import effect_runtime as effect
from app.services.combat_v2 import parry_runtime as parry, stamina_runtime as sta
from app.services.combat_v2.dodge_policy import digest
from tests.stage3_1_trace import _name, _rng
from tests.stage3_3_strikes import StrikeObserver, ident
from tests.stage34c_kernel import project
from tests.stage3_4d_arms import COLUMNS as PRIOR_COLUMNS, RhythmProbe
from tests.stage35_policy import mature_threat

STRIKES = ("jab", "cross", "hook")
ACTIONS = ("stop", *STRIKES)
COLUMNS = dict(PRIOR_COLUMNS,
    zones="seq tick source target variant key roll zone side_digest".split(),
    action_timing="seq previous_seq initial_recovery deadline actual_release release_reason".split(),
    posture=("tick actor stance ai_state phase recovery next_basic chain_until sta hp guard parry control "
             "can_basic in_range visible can_pay_min line_clear").split(),
    contact_state=("seq tick actor target distance_sq reach line_clear source_hp target_hp source_control "
                   "target_control target_phase target_recovery target_guard target_parry target_dodge "
                   "target_sta target_posture target_effects target_injuries").split(),
    frame_semantics="Frames and choices describe native defense only. Posture is after per-actor regen, "
        "before planner, no post-move readiness inferred. attack_state uses the 3.3 rounded presentation "
        "cost; flow, windows and posture keep raw balances. Zone and hit key fields are SHA-256. "
        "chains rows preserve native stochastic choices; windows contain the routing and executed outcome.",
    window_semantics="Decision after current contacts, before clearing or spending. prefix_length is the "
        "exclusive count before the change. 'applied' marks a focal window even when request is null "
        "(native). All resources and outcomes after the intervention are diagnostic, not policy inputs.")


def eligible(native, parent, *, tick, own, target, previous_seq, opened, until):
    """The native hard preview is necessary; an observed hit is not itself a gate."""
    return bool(native and native["chain_window_available"] and
                tuple(native["chain_candidates"]) == STRIKES and
                native["chain_previous_variant"] == "jab" and native["chain_previous_outcome"] == "hit" and
                opened == tick-1 and tick < until and parent and parent["actor"] == own and
                parent["target"] == target and parent["seq"] == previous_seq and
                parent["variant"] == "jab" and parent["kind"] != "counter" and
                parent["contact"] == opened and parent["outcome"] == "hit" and
                parent["result_event"] == "DAMAGE")


def selected_window(window, key, *, every, seen, enroll):
    """Exact replay key is an enrollment constraint, never part of policy view."""
    if every:
        return True
    if seen:
        return False
    if key is not None:
        return all(window[k] == key[k] for k in ("tick", "own", "target", "previous_seq"))
    return enroll is None or window["tick"] <= enroll


def willingness_map(weights, roll, native):
    # A rejected native continuation must never become paid on this surface.
    return {v: v if native != "stop" and roll < weights[v] else "stop" for v in STRIKES}


def route(native, requested, surface, variant_map):
    if surface not in ("variant","choice","stop"):
        raise ValueError("unknown control surface")
    if requested is None:
        return native, None
    if requested not in ACTIONS:
        return native, "invalid_request"
    if surface != "variant":
        return requested, None
    if native == "stop":
        return native, "native_stop"
    if requested == "stop":
        return native, "not_a_variant"
    return variant_map[requested], ("willingness" if variant_map[requested] == "stop" else None)


def _alternative(context, actor, index, requested):
    """Read the real willingness for a candidate, without changing any draw.

    Re-run the pure native chooser with an isolated list permutation at its
    *proposal* boundary. The original preview runs each time. This does not
    affect the application's returned candidates, the independently repeated
    authorization in _resolve_basic_attack, or any consumer outside this call.
    """
    original = chain.preview_chain
    def proposal(ctx, a):
        data = original(ctx,a)
        candidates = list(data["chain_candidates"])
        assert data["chain_window_available"] and tuple(candidates)==STRIKES
        slot = candidates.index(requested)
        candidates[index], candidates[slot] = candidates[slot], candidates[index]
        return dict(data, chain_candidates=candidates)
    with patch.object(chain, "preview_chain", proposal):
        value = chain.choose_chain(context, actor)
    assert value["chain_candidates"][index] == requested
    assert value["chain_selected_variant"] in (None, requested)
    value["chain_candidates"] = list(STRIKES)
    return value


def _selected(native, variants, chosen, actor):
    """Return control to the real executor; a stop only clears the chain."""
    if chosen == (native["chain_selected_variant"] or "stop"):
        return native
    if chosen == "stop":
        action = ("stop_and_recover_stamina" if sta.stamina_ratio(actor)<.35 else
                  "stop_and_reposition" if actor.hp<actor.snapshot.max_hp*.35 else "stop_and_guard")
        return dict(native, chain_selected_variant=None, chain_rejected_reason="tactical_preference",
                    chosen_action=action)
    return dict(variants[chosen], chain_selected_variant=chosen, chain_rejected_reason=None,
                chosen_action="continue_"+chosen)


def _state(context):
    return digest([repr(context.combatants_by_id[c]) for c in context.ordered_combatant_ids])


def _distance2(a,b):
    return (a.position_x_cm-b.position_x_cm)**2 + (a.position_z_cm-b.position_z_cm)**2


def _body(k,a,tick):
    return dict(hp=a.hp, sta=a.stamina, cap=sta.stamina_max(a), x=a.position_x_cm, z=a.position_z_cm,
        facing=a.facing_deg, role=a.snapshot.primary_role, stance=a.snapshot.order_stance, ai=a.ai_state,
        posture=a.posture_current, posture_max=a.posture_max, guard=a.guard_active, guard_until=a.guard_until_tick,
        guard_lock=a.guard_lockout_until_tick, parry=a.parry_target_id, parry_recovery=a.parry_recovery_until_tick,
        parry_cd=a.parry_cooldown_until_tick, dodge=a.dodge_until_tick, dodge_cd=a.dodge_cooldown_until_tick,
        down=a.is_downed, stagger=a.hit_stagger_until_tick, knockdown=a.knockdown_recovery_until_tick,
        control=a.control_state, casting=a.current_cast_skill_id, phase=a.attack_phase,
        recovery=a.attack_recovery_until_tick, deadline=a.next_basic_attack_tick,
        counter=a.counter_window_active, counter_until=a.counter_window_expires_tick,
        power=effect.current_attack_power(a), range=effect.current_basic_attack_range_cm(a),
        movement=effect.current_move_speed_cm_per_tick(a), interval=a.snapshot.basic_attack_interval_ticks,
        regen_block=a.stamina_regen_blocked_until_tick, previous_seq=a.attack_start_seq, depth=a.chain_depth,
        parried_at=a.last_parried_tick, initiative_until=a.initiative_until_tick,
        injuries=deepcopy(a.injuries), trauma=deepcopy(a.zone_trauma),
        effects=[deepcopy(k._serialize_active_effect(x)) for x in a.active_effects],
        can_basic=effect.can_basic_attack(a,tick))


def _threat(context, a, b):
    pending=b.pending_basic_attack
    if not pending or pending["target_id"]!=ident(a):
        return None,None
    tick=context.current_tick
    seen=a.incoming_attack_observed.get(f"{ident(b)}:{b.attack_started_tick}")
    visible=ident(b) in context.perception_runtime.seen_this_tick(a,tick)
    data=dict(visible=visible,first_seen=seen,delay=parry.reaction_delay(a),tick=tick,
              variant=pending["attack_variant"],remaining=b.attack_active_tick-tick)
    legal=mature_threat(**data)
    return legal,dict(data,seq=b.attack_start_seq,started=b.attack_started_tick,due=b.attack_active_tick,
                      parry_seen=a.parry_observed.get(str(b.attack_start_seq)),mature=legal is not None)


def _view(a, threat, tick, own_initiative):
    return dict(sta=a.stamina,cap=sta.stamina_max(a),hp=a.hp,max_hp=a.snapshot.max_hp,
                cadence=a.snapshot.basic_attack_interval_ticks,role=a.snapshot.primary_role,
                stance=a.snapshot.order_stance,initiative=own_initiative,injuries=deepcopy(a.injuries),
                recovery_in=max(0,a.attack_recovery_until_tick-tick),threat=threat)


class _Witness(StrikeObserver):
    def __init__(self,k):
        super().__init__(k,"native")
        self.contact_state=[]

    def advance(self, *, context, attacker):
        a=attacker
        if a.pending_basic_attack and context.current_tick==a.attack_active_tick:
            b=context.combatants_by_id.get(a.pending_basic_attack["target_id"])
            if b is not None:
                self.contact_state.append([a.attack_start_seq,context.current_tick,ident(a),ident(b),
                    _distance2(a,b),effect.current_basic_attack_range_cm(a),
                    self.kernel._basic_attack_line_clear(context,a,b),a.hp,b.hp,a.control_state,b.control_state,
                    b.attack_phase,b.attack_recovery_until_tick,b.guard_active,b.parry_target_id,b.dodge_until_tick,
                    b.stamina,b.posture_current,digest([repr(x) for x in b.active_effects]),deepcopy(b.injuries)])
        return super().advance(context=context,attacker=a)


class _Chain(RhythmProbe):
    """3.4D ordinary observer. No changed dodge decisions, priorities, effects or auto-attacks."""
    def __init__(self,k,hero,treatment,key,surface,every,enroll):
        super().__init__(k,hero,"ordinary")
        self.k,self.treatment,self.key=k,treatment,key
        self.surface,self.every,self.enroll=surface,every,enroll
        self.windows=[]
        self.posture=[]
        self.counter_sources={}
        self.seen=False
        self.edge={}

    def tick(self, context):
        super().tick(context)
        if context.current_tick==47:
            self.edge=dict(state48=_state(context),rng48=_rng(context))

    def observe_event(self, **kw):
        e=super().observe_event(**kw)
        if _name(e)=="ATTACK_START" and e.payload.get("attack_type")=="counter":
            a=self.context.combatants_by_id[e.actor_combatant_id]
            # Counters have their own start event but do not replace the basic
            # seq member used by the location namespace.
            self.counter_sources[e.seq]=a.attack_start_seq
        return e

    def regen(self, *, context, combatant):
        delta=super().regen(context=context,combatant=combatant)
        a=combatant
        b=next(x for x in context.combatants_by_id.values() if x is not a)
        tick=context.current_tick
        self.posture.append([tick,ident(a),a.snapshot.order_stance,a.ai_state,a.attack_phase,
            a.attack_recovery_until_tick,a.next_basic_attack_tick,a.chain_window_until_tick,a.stamina,a.hp,
            a.guard_active,a.parry_target_id,a.control_state,effect.can_basic_attack(a,tick),
            self.k._distance_cm(a,b)<=effect.current_basic_attack_range_cm(a),
            ident(b) in context.perception_runtime.seen_this_tick(a,tick),
            sta.can_spend_stamina(a,sta.TIRED_LIGHT_COST),self.k._basic_attack_line_clear(context,a,b)])
        return delta

    def chain(self, context, actor):
        native=super().chain(context,actor)
        if native is None or ident(actor)!=self.cid:
            return native
        t=context.current_tick
        parent=self.witness.by_seq.get(actor.attack_start_seq)
        if not eligible(native,parent,tick=t,own=self.cid,target=actor.chain_target_id,
                        previous_seq=actor.attack_start_seq,opened=actor.chain_window_opened_tick,
                        until=actor.chain_window_until_tick):
            return native
        b=context.combatants_by_id[actor.chain_target_id]
        threat,diag=_threat(context,actor,b)
        active=actor.initiative_target_id==ident(b) and t<actor.initiative_until_tick
        view=_view(actor,threat,t,active)
        data=dict(tick=t,own=self.cid,target=ident(b),previous_seq=actor.attack_start_seq,
            parent_result_seq=parent["terminal_seq"],opened=actor.chain_window_opened_tick,
            until=actor.chain_window_until_tick,sta=actor.stamina,candidates=list(native["chain_candidates"]),
            native=native["chain_selected_variant"] or "stop",native_action=native["chosen_action"],
            prior_recovery=actor.attack_recovery_until_tick,prior_deadline=actor.next_basic_attack_tick,
            view=view,threat_diag=diag,distance_sq=_distance2(actor,b),
            line=self.k._basic_attack_line_clear(context,actor,b),prefix_length=len(context.events),
            state=_state(context),rng=_rng(context),
            actors={ident(x):_body(self.k,x,t) for x in (actor,b)})
        applied=selected_window(data,self.key,every=self.every,seen=self.seen,enroll=self.enroll)
        request=None
        if applied:
            self.seen=True
            if callable(self.treatment):
                request=self.treatment(deepcopy(view))
            elif self.treatment=="same":
                request=data["native"]
            elif self.treatment!="native":
                request=self.treatment
        # The policy has returned. Neither the diagnostics nor the chosen
        # candidate from the native draw can now leak into its action.
        key_hash=self.chains[-1][-1]
        index=int.from_bytes(bytes.fromhex(key_hash)[8:16],"big")%len(STRIKES)
        variants={v:(native if i==index else _alternative(context,actor,index,v))
                  for i,v in enumerate(STRIKES)}
        weights={v:d["chain_willingness"] for v,d in variants.items()}
        roll=native["chain_roll"]
        assert all(w["chain_roll"]==roll and (roll<weights[v])==(w["chain_selected_variant"]==v)
                   for v,w in variants.items())
        assert len(context.events)==data["prefix_length"] and _rng(context)==data["rng"] and _state(context)==data["state"]
        variant_map=willingness_map(weights,roll,data["native"])
        action,refusal=route(data["native"],request,self.surface,variant_map)
        selected=_selected(native,variants,action,actor)
        if request in STRIKES and self.surface=="variant" and data["native"]!="stop":
            selected=variants[request]
        data.update(roll=roll,key_hash=key_hash,proposed=STRIKES[index],willingness=native["chain_willingness"],
                    weights=weights,variant_map=variant_map,applied=applied,request=request,selected=action,
                    action=selected["chosen_action"],refusal=refusal)
        self.windows.append(data)
        return selected


@contextmanager
def _observer(probe):
    with patch.object(kernel,"choose_chain",probe.chain), \
         patch.object(kernel,"choose_active_defense",probe.defense), \
         patch.object(kernel,"apply_stamina_regen_for_tick",probe.regen):
        yield


def _prefix(events):
    kept=[e for e in events if e["tick"]<=47 and e["event_type"]!="BATTLE_ENDED"]
    return dict(prefix48=digest(kept),n48=len(kept))


def _bare(k,initial,rng):
    edge={}
    if rng:
        process=k._process_tick
        def boundary(context):
            if not edge:
                edge.update(initial=_rng(context),context=context)
            process(context)
            if context.current_tick==47:
                edge.update(state48=_state(context),rng48=_rng(context))
        k._process_tick=boundary
    sim=k.run_battle(initial)
    events=[e.model_dump(mode="json") for e in sim.events]
    return dict(events=digest(events),terminal=digest(sim.final_combatant_states),event_count=len(events),
        ticks=sim.total_ticks,end=sim.end_reason,**_prefix(events),
        rng=dict(initial=edge["initial"],terminal=_rng(edge["context"])) if edge else None,
        state48=edge.get("state48"),rng48=edge.get("rng48"))


def _outcome(w, rows):
    """Post-run linkage. The actual engine is free to refuse after a proposal."""
    linked=[r for r in rows if r["actor"]==w["own"] and r["target"]==w["target"]
            and r["kind"]=="chain" and r["previous"]==w["previous_seq"] and r["tick"]==w["tick"]]
    if not linked:
        w.update(realized="stop" if w["selected"]=="stop" else None,start_seq=None,charge_seq=None,cost=0)
        if w["selected"]!="stop":
            w["refusal"]="late_noncommit"
        return
    row,=linked
    assert row["variant"]==w["selected"] and row["charge"]>=w["prefix_length"]
    assert row["cost"]==sta.basic_attack_stamina_cost(row["variant"])
    w.update(realized=row["variant"],start_seq=row["seq"],charge_seq=row["charge"],cost=row["cost"])


def _export(sim,initial,probe):
    witness=probe.witness
    output=project(initial,sim,probe,witness,probe.k.max_ticks==1200)
    probe.receipts(output,witness)
    events=[e.model_dump(mode="json") for e in sim.events]
    event_log=[]
    for e in events:
        p=e["payload"]
        event_log.append([e["seq"],e["tick"],e["actor_combatant_id"],e["event_type"],
            e["target_ids"][0] if e["target_ids"] else None,p.get("reason"),p.get("attack_variant"),
            p.get("amount"),digest(e)])
    for window in probe.windows:
        _outcome(window,witness.rows)
        window["prefix"]=digest(events[:window["prefix_length"]])
    zones,timing=[],[]
    for row,att in zip(witness.rows,output["attacks"],strict=True):
        seq=row["seq"]
        src,dst=row["actor"],row["target"]
        event=events[seq]
        p=event["payload"]
        timing.append([seq,row["previous"],p.get("recovery_until_tick"),
            row["tick"]+p["effective_attack_interval_ticks"] if "effective_attack_interval_ticks" in p else None,
            row["release"],row["release_reason"]])
        if row.get("terminal_seq") is None:
            continue
        end=events[row["terminal_seq"]]
        t,payload=end["tick"],end["payload"]
        if row["kind"]=="counter" and row.get("hit_roll") is not None:
            key=f"{initial.seed_fingerprint}|{initial.battle_uuid}|{t}|{src}|{dst}|basic|counter||hit"
            raw=hashlib.sha256(key.encode()).digest()
            assert round(int.from_bytes(raw[:8],"big")/2**64,12)==row["hit_roll"]
            att[9]=raw.hex()
        if payload.get("hit_zone_roll") is not None:
            source_seq=probe.counter_sources.get(seq,seq)
            key=f"{initial.seed_fingerprint}|{initial.battle_uuid}|{t}|{src}|{dst}|{source_seq}|{row['variant']}|hit_location"
            raw=hashlib.sha256(key.encode()).digest()
            roll=int.from_bytes(raw[:8],"big")/2**64
            assert abs(roll-payload["hit_zone_roll"])<1e-10
            zones.append([seq,t,src,dst,row["variant"],raw.hex(),roll,payload.get("hit_zone"),
                          payload.get("hit_side_digest")])
    output.update(own=probe.cid,windows=probe.windows,focal=next((x for x in probe.windows if x["applied"]),None),
        action_timing=timing,posture=probe.posture,contact_state=witness.contact_state,
        zones=zones,counter_sources={str(k):v for k,v in probe.counter_sources.items()},event_log=event_log,
        stalls=int(probe.k.max_ticks==1200 and sim.end_reason in ("timeout","time_limit","max_ticks","technical_failure")),
        displaced=sum(bool(w["start_seq"] is not None and
                     (w["actors"][probe.cid]["guard"] or w["actors"][probe.cid]["parry"] is not None
                      or w["actors"][probe.cid]["dodge"] > w["tick"])) for w in probe.windows),
        unknown=output["ledger"]["unknown"],false_reactions=output["ledger"]["false_reactions"],
        **_prefix(events),**probe.edge)
    return output


def play(initial, own, ticks, treatment="native", key=None, *, surface="choice", every=False, enroll=47):
    """Exactly one battle. The caller must reserve a run before entering."""
    assert initial.mode=="one_v_one" and initial.combat_profile is None and len(initial.participants)==2
    assert not (every and key is not None)
    if not callable(treatment) and treatment not in ("native","same","plain","bare",*ACTIONS):
        raise ValueError("unknown treatment")
    hero,=[x for x in initial.participants if x.combatant_id==own]
    k=kernel.CombatV2SimulationKernel(max_ticks=1200 if ticks is None else ticks)
    if treatment in ("plain","bare"):
        return _bare(k,initial,treatment=="bare")
    fingerprint=digest(initial.model_dump(mode="json"))
    probe=_Chain(k,hero,treatment,key,surface,every,enroll)
    probe.witness=_Witness(k)
    with _observer(probe):
        sim=k.run_battle(initial)
    assert digest(initial.model_dump(mode="json"))==fingerprint
    result=_export(sim,initial,probe)
    result["input"]=fingerprint
    return result
