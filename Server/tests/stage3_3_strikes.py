"""Passive two-sided observer for one unmodified legacy 1v1 kernel instance.

No class monkeypatch, classifier, networking, state rewrite, roll or fallback
action. Only reports facts already observed. Installed AFTER any other test
observer so all original callbacks run in the same order. Event IDs are local
to a run/battle. ATTACK_START is canonical, not its presentation companions.
"""
from __future__ import annotations

from collections import Counter
import math
from statistics import median

from app.services.combat_v2.dodge_policy import digest
from app.services.combat_v2.effect_runtime import current_basic_attack_range_cm
from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost
from app.services.combat_v2.counter_runtime import COUNTER_COST
from tests.stage3_1_trace import _name, _rng, check_contact

FRAME = ["tick", "visible", "distance_cm", "remaining_to_contact", "reaction_delay",
         "sta_before_defense", "can_guard", "can_dodge", "guard_active", "parry",
         "own_phase", "own_recovery_exclusive", "own_start_seq", "control",
         "cooldown_exclusive", "decision", "active_dodge_exclusive", "defense_event_count"]
PROPOSAL = ["tick", "actor", "target", "reason", "distance_cm", "reach_cm",
            "next_basic", "phase", "until", "sta", "variant_if_chosen", "required_if_chosen",
            "start_seq_if_committed", "ordinal_in_actor_order"]
FLOW = ["seq","tick","actor","reason","delta_sta","before","after"]
SCHEMA = dict(frames=FRAME, proposals=PROPOSAL, stamina=FLOW,
    id="run + battle + actor + seq (generic ATTACK_START); unstarted requests use tick/actor/ordinal",
    phase_order=["expire/regen-defense", "perception", "choose_active_defense + choose_parry",
       "due contact(s) in initiative order", "authorized chains", "observe recovery",
       "actor regen then counter, recovery response, skill/target, positioning or normal basic"],
    semantics="cm: unrounded Euclidean geometry; engine rounded distance recorded separately. "
              "Frame observations occur before contact. Closed lifespan at the final completed tick; null is unknown. "
              "available = non-locked actor ticks (includes approach and cooldown). "
              "landed = a successful direct hit roll, including block with zero damage. "
              "completed = a contact check resolved by roll or parry. Per-second rates use 10 ticks/s, zero denominators null.")


def ident(a):
    return a.snapshot.combatant_id


def distance(a,b):
    return round(math.hypot(a.position_x_cm-b.position_x_cm,a.position_z_cm-b.position_z_cm),6)


def locks(a,t):
    if a.hp <= 0 or a.state=="dead": return "dead"
    if a.is_downed: return "down"
    if a.active_traversal is not None or t<a.traversal_recovery_until_tick: return "traversal"
    if a.parry_target_id is not None or t<a.parry_recovery_until_tick: return "parry"
    if a.guard_active: return "guard"
    if a.attack_phase in ("startup","active") or a.pending_basic_attack: return "attack_startup"
    if t<a.attack_recovery_until_tick: return "attack_recovery"
    if a.current_cast_skill_id is not None: return "cast"
    if a.control_state=="stun" or t<a.hit_stagger_until_tick or t<a.knockdown_recovery_until_tick: return "control"
    return None


def ratio(a,b):
    return round(a/b,6) if b else None


def med(values):
    return median(values) if values else None


class _Relay:
    def __init__(self, trace, prior):
        self.trace,self.prior=trace,prior

    def _call(self, name, *args, **kwargs):
        if self.prior is not None:
            return getattr(self.prior,name)(*args,**kwargs)

    def reset(self,*args,**kwargs): return self._call("reset",*args,**kwargs)
    def export(self): return self._call("export")
    def guard_exited(self,event): return self._call("guard_exited",event)
    def cancelled(self,**kw): return self._call("cancelled",**kw)

    def signal(self,**kw):
        self._call("signal",**kw)
        self.trace.signal(**kw)

    def intent(self,**kw):
        self._call("intent",**kw)
        row=self.trace.by_seq.get(kw["seq"])
        if row and row["frames"] and row["frames"][-1][0]==kw["tick"]:
            row["frames"][-1][15]=kw["choice"]

    def started(self,**kw):
        self._call("started",**kw)
        row=self.trace.by_seq.get(kw["seq"])
        if row:
            for event in kw["events"]:
                if _name(event)=="STAMINA_SPENT" and event.payload.get("reason")=="dodge_attempt":
                    row["active_dodge"]=dict(tick=event.tick,seq=event.seq,
                        until_exclusive=kw["actor"].dodge_until_tick)

    def resolved(self,**kw):
        self._call("resolved",**kw)
        row=self.trace.by_seq.get(kw["attack_seq"])
        if row and kw['resolution'].dodged and not kw['rational']:
            row["dodge_check"]=check_contact(self.trace.context,kw["source"],kw["target"],
                   kw["resolution"],row.get("active_dodge"),kw["event"])


class StrikeObserver:
    def __init__(self,kernel,run):
        self.kernel,self.run=kernel,run
        self.context=None
        self.by_seq={}
        self.pending={}
        self.proposals=[]
        self.rows=[]
        self.holds={}
        self.decided={}
        self.in_recovery=False
        self.first_active=False
        self.position=[]
        self.capture={}
        self.events_before=0
        self.tick_pre={}
        self.slot={}
        self.phases=[]
        self.wrapped={}
        kernel.observation=_Relay(self,kernel.observation)
        for name,wrapper in (("_process_tick",self.tick),("_advance_basic_attack",self.advance),
                 ("_try_recovery_response",self.recovery),("_should_prioritize_tactical_move",self.planner),
                 ("_resolve_basic_attack",self.basic),("_resolve_counter_attack",self.counter)):
            self.wrapped[name]=getattr(kernel,name)
            setattr(kernel,name,wrapper)

    def signal(self, *, actor, enemy_id, tick, attack, seen_now, reaction_delay, guard, dodge):
        row=self.by_seq.get(attack.seq)
        if not row:return
        visible=enemy_id in seen_now
        frame=[tick,visible,distance(actor,self.context.combatants_by_id[enemy_id]),
               attack.payload["active_tick"]-tick,reaction_delay,round(actor.stamina,6),guard,dodge,actor.guard_active,
               actor.parry_target_id is not None or tick<actor.parry_recovery_until_tick,actor.attack_phase,
               actor.attack_recovery_until_tick,actor.attack_start_seq,actor.control_state,
               actor.dodge_cooldown_until_tick,None,actor.dodge_until_tick,len(self.context.events)]
        row["frames"].append(frame)
        if row["seen"] is None and visible:
            row.update(seen=tick,delay=reaction_delay,earliest=tick+reaction_delay)
        if row["delivered"] is None:row["delivered"]=tick

    def tick(self, context):
        if self.context is None:
            self.context=context
            assert len(context.combatants_by_id)==2 and context.combat_profile is None
            self.rng_in=_rng(context)
            self.order=list(context.ordered_combatant_ids)
            self.holds={cid:Counter() for cid in self.order}
        assert self.context is context
        tick=context.current_tick
        self.first_active=True
        self.slot={}
        self.decided={}
        self.events_before=len(context.events)
        self.wrapped["_process_tick"](context)
        for cid in self.order:
            actor=context.combatants_by_id[cid]
            self.holds[cid][self.slot.get(cid) or locks(actor,tick) or "no_actor_turn"]+=1
        for e in context.events[self.events_before:]:
            kind=_name(e)
            if kind in ("DEATH","DIED","COMBATANT_DIED"):
                self.phases.append([tick,e.seq,kind,e.actor_combatant_id])

    def advance(self, *, context, attacker):
        t=context.current_tick
        actors=context.combatants_by_id
        if self.first_active:
            self.first_active=False
            for cid in self.order:
                a=actors[cid]
                self.slot[cid]=locks(a,t)
                old=self.pending.get(cid)
                if old and a.hp>0 and a.attack_phase=="idle" and t>=a.attack_recovery_until_tick:
                    old["release"]=t
                    self.pending.pop(cid)
                if a.pending_basic_attack and a.attack_start_seq in self.by_seq:
                    row=self.by_seq[a.attack_start_seq]
                    target=actors[row["target"]]
                    if (row["visible"] is None and
                           cid in context.perception_runtime.seen_this_tick(target,t)):
                        row["visible"]=t
                    if row["frames"] and row["frames"][-1][0]==t:
                        frame=row["frames"][-1]
                        if target.parry_target_id is not None:frame[15]="parry"
                        if (row.get("defense_open") is None and frame[1] and row["earliest"] is not None and
                                t>=row["earliest"] and frame[6] and not frame[8] and t<=row["due"]):
                            row["defense_open"]=t
        row=None
        if attacker.pending_basic_attack:
            row=self.by_seq.get(attacker.attack_start_seq)
        if row is None:return self.wrapped["_advance_basic_attack"](context=context,attacker=attacker)
        target=actors[row["target"]]
        now=distance(attacker,target)
        reach=current_basic_attack_range_cm(attacker)
        dead=attacker.hp<=0 or target.hp<=0
        before=len(context.events)
        result=self.wrapped["_advance_basic_attack"](context=context,attacker=attacker)
        if not attacker.pending_basic_attack:
            row["contact_cm"]=now
            row["contact_reach"]=reach
            row["active_check"]=t
            row["recovery_end"]=attacker.attack_recovery_until_tick
            self.resolve(row,context.events[before:],dead)
        return result

    def recovery(self, *, context, actor):
        self.in_recovery=True
        try:
            ans=self.wrapped["_try_recovery_response"](context=context,actor=actor)
            if ans and ident(actor) not in self.decided:
                self.slot[ident(actor)]="recovery_response_hold"
            return ans
        finally:
            self.in_recovery=False

    def proposal(self,c,a,b,reason):
        cid=ident(a)
        row=[c.current_tick,cid,ident(b),reason,distance(a,b),current_basic_attack_range_cm(a),
             a.next_basic_attack_tick,a.attack_phase,a.attack_recovery_until_tick,round(a.stamina,6),
             None,None,None,self.order.index(cid)]
        self.proposals.append(row)
        self.decided[cid]=row
        return row

    def planner(self,*,context,combatant,target):
        c,a,b=context,combatant,target
        selected=self.wrapped["_should_prioritize_tactical_move"](context=c,combatant=a,target=b)
        if selected:reason="positioning"
        elif self.kernel._distance_cm(a,b)>current_basic_attack_range_cm(a):reason="approach"
        elif not self.kernel._basic_attack_line_clear(c,a,b):reason="obstacle"
        elif c.current_tick<a.next_basic_attack_tick:reason="cadence"
        elif locks(a,c.current_tick):reason=locks(a,c.current_tick)
        else:reason="eligible_pending"
        self.proposal(c,a,b,reason)
        self.slot[ident(a)]=reason
        return selected

    def basic(self,context,attacker,target,*,schedule_startup=False,chain_variant=None):
        kind="chain" if chain_variant is not None else "punish" if self.in_recovery else "ordinary"
        return self.call(context,attacker,target,kind,dict(schedule_startup=schedule_startup,chain_variant=chain_variant))

    def counter(self,*,context,attacker,target):
        return self.call(context,attacker,target,"counter",None)

    def call(self,c,a,b,kind,kw):
        cid=ident(a)
        p=self.decided.get(cid) if kind=="ordinary" else None
        if p is None:p=self.proposal(c,a,b,kind)
        tick=c.current_tick
        before=len(c.events)
        # Capture PRE effects, not a reconstruction from the charge. The
        # default selector already chose a target, but did not yet pay.
        actual_before=dict(tick=tick,actor=cid,target=ident(b),kind=kind,
             proposal=len(self.proposals)-1,observed_events=before,
             sta_before=round(a.stamina,6),start_cm=distance(a,b),reach=current_basic_attack_range_cm(a),
             source_pos=[a.position_x_cm,a.position_z_cm],target_pos=[b.position_x_cm,b.position_z_cm],
             prior_deadline=a.next_basic_attack_tick,prior_recovery=a.attack_recovery_until_tick,
             target_visible=ident(b) in c.perception_runtime.seen_this_tick(a,tick),
             own_order=a.snapshot.order_primary_action,
             pre_state=digest([repr(c.combatants_by_id[k]) for k in c.ordered_combatant_ids]),pre_rng=_rng(c))
        if kind=="counter":
            result=self.wrapped["_resolve_counter_attack"](context=c,attacker=a,target=b)
        else:
            result=self.wrapped["_resolve_basic_attack"](c,a,b,**kw)
        events=c.events[before:]
        starts=[e for e in events if _name(e)=="ATTACK_START" and e.actor_combatant_id==cid]
        if not starts:
            variant=a.last_basic_attack_variant
            need=COUNTER_COST if kind=="counter" else basic_attack_stamina_cost(variant) if variant else None
            reason="insufficient_sta" if a.stamina_exhausted and need is not None and need>actual_before["sta_before"] else "not_committed"
            p[3],p[10],p[11]=reason,variant,need
            self.slot[cid]=reason
            return result
        assert len(starts)==1
        e=starts[0];info=e.payload
        variant=info["attack_variant"]
        charges=[s for s in events if _name(s)=="STAMINA_SPENT" and s.actor_combatant_id==cid
                 and s.payload["reason"] in ("counter_punch","basic_attack_"+variant)]
        assert len(charges)==1,(kind,variant,[(s.seq,s.payload.get("reason")) for s in events])
        charge=charges[0]
        assert charge.seq<e.seq and charge.tick==e.tick==tick
        assert bool(info.get("authorized_chain_transition"))==(kind=="chain")
        active=info.get("active_tick",tick)
        row=dict(**actual_before,seq=e.seq,variant=variant,charge=charge.seq,
            cost=charge.payload["amount"],sta_after=charge.payload["after"],due=active,
            startup=info["startup_ticks"],active_ticks=info["active_ticks"],recovery=info["recovery_ticks"],
            recovery_end=info.get("recovery_until_tick",tick+info["recovery_ticks"]),
            previous=info.get("chain_from_attack_seq"),reaction=info.get("reaction_to_seq"),
            release=None,visible=None,delivered=None,seen=None,delay=None,earliest=None,defense_open=None,
            frames=[],contact=None,damage=0,outcome=None,terminal_seq=None)
        assert e.seq not in self.by_seq
        if cid in self.pending:
            prev=self.pending[cid]
            prev.update(release=tick,release_reason="chain_transition" if kind=="chain" else "new_action")
        self.pending[cid]=row
        self.by_seq[e.seq]=row
        self.rows.append(row)
        p[3],p[10],p[11],p[12]=kind,variant,row["cost"],e.seq
        self.slot[cid]=kind
        if kind=="counter":
            row.update(contact_cm=row["start_cm"],contact_reach=self.kernel._counter_range_cm(a),active_check=tick)
            self.resolve(row,events,False)
        return result

    def resolve(self,row,events,dead):
        for e in events:
            kind=_name(e)
            if kind=="ATTACK_CANCELLED" and e.actor_combatant_id==row["actor"]:
                why="prior_ko" if dead else e.payload["reason"]
                row.update(terminal_seq=e.seq,outcome=why)
            if kind=="PARRY" and e.actor_combatant_id==row["target"]:
                row.update(terminal_seq=e.seq,outcome="parried",contact=e.tick)
            if kind not in ("DAMAGE","MISS","DODGE") or e.actor_combatant_id!=row["actor"]:continue
            if e.payload.get("attack_type") not in ("basic","counter"):continue
            assert row["terminal_seq"] is None
            p=e.payload
            outcome=p["outcome"]
            if kind=="DODGE":
                check=row.get("dodge_check",{})
                outcome=("active_dodge" if check.get("causal") else
                         "passive_dodge" if not check.get("in_window") or check.get("branch_without_active")=="dodge"
                         else "natural_miss_changed_label")
            row.update(terminal_seq=e.seq,contact=e.tick,outcome=outcome,hit_roll=p['hit_roll'],
                hit_chance=p["hit_chance"],crit_roll=p['crit_roll'],mitigated=p['mitigated_amount'],
                damage=int(p["amount"]),zero_mitigation=kind=="DAMAGE" and not p['amount'],
                result_event=kind)

    def export(self,sim):
        assert self.context is not None
        c=self.context
        events=sim.events
        assert [e.seq for e in events if _name(e)=="ATTACK_START" and
            e.payload.get("attack_type") in ("basic","counter")]==list(self.by_seq)
        assert [r["charge"] for r in self.rows]==[e.seq for e in events if _name(e)=="STAMINA_SPENT"
              and (e.payload["reason"].startswith("basic_attack_") or e.payload["reason"]=="counter_punch")]
        flows=[[e.seq,e.tick,e.actor_combatant_id,e.payload['reason'],
                (1 if _name(e)=="STAMINA_RESTORED" else -1)*e.payload["amount"],
                e.payload["before"],e.payload["after"]] for e in events if _name(e) in ("STAMINA_SPENT","STAMINA_RESTORED")]
        for row in self.rows:
            if row["outcome"] is None:
                source,target=(c.combatants_by_id[row[k]] for k in ("actor","target"))
                row["outcome"]=("earlier_attacker_ko" if source.hp<=0 else
                          "earlier_target_ko" if target.hp<=0 else "truncated" if sim.end_reason=="time_limit" else "unknown")
            if row["release"] is None:row["release_reason"]="not_observed_before_end"
            else:row.setdefault("release_reason","idle")
            if row["contact"] is not None:assert row["contact"]==row["due"]
        actors={}
        for cid in self.order:
            a=c.combatants_by_id[cid]
            own=[r for r in self.rows if r["actor"]==cid]
            previous=None
            for row in own:
                if row["kind"]=="counter":continue
                if previous:
                    row["gap"]=row["tick"]-previous["tick"]
                    row["gap_below_profile"]=row["gap"]<a.snapshot.basic_attack_interval_ticks
                previous=row
            all_damage=[e for e in events if _name(e)=="DAMAGE" and e.actor_combatant_id==cid
                         and e.payload.get("attack_type") in ("basic","counter")]
            assert [r["terminal_seq"] for r in own if r.get("result_event")=="DAMAGE"]==[e.seq for e in all_damage]
            dmg=sum(r["damage"] for r in own)
            assert dmg==sum(e.payload["amount"] for e in all_damage)
            total=len(own)
            attacks=[r for r in own if r["kind"]!="counter"]
            hits=[r for r in own if r.get("result_event")=="DAMAGE"]
            damaging=[r for r in own if r["damage"]>0]
            complete=sum(r["contact"] is not None for r in own)
            holds=self.holds[cid]
            locked=sum(holds[k] for k in ("attack_recovery","attack_startup","control","parry","guard","traversal","cast","down"))
            available=sum(holds.values())-locked-holds["dead"]-holds["no_actor_turn"]
            own_candidates=[p for p in self.proposals if p[1]==cid]
            actors[cid]=dict(hero=a.snapshot.hero_id,side=a.snapshot.team_id,
                proposal_count=len(own_candidates),proposal_reasons=dict(Counter(p[3] for p in own_candidates)),
                starts=total,basic=len(attacks),counter=total-len(attacks),
                chain=sum(r["kind"]=="chain" for r in own),
                short_gaps=sum(r.get("gap_below_profile",False) for r in attacks),profile_interval=a.snapshot.basic_attack_interval_ticks,
                gaps=max(0,len(attacks)-1),complete=complete,landed=len(hits),damaging=len(damaging),
                first_legal=own[0]["tick"] if own else None,first_swing=own[0]["tick"] if own else None,
                first_landed=hits[0]["contact"] if hits else None,
                first_damage=damaging[0]["contact"] if damaging else None,
                completion_per_start=ratio(complete,total),hits_per_start=ratio(len(hits),total),hits_per_contact=ratio(len(hits),complete),
                available_ticks=available,locked_ticks=locked,time_by_reason=dict(holds),
                attempts_per_available_second=ratio(total*c.tick_rate,available),
                hits_per_available_second=ratio(len(hits)*c.tick_rate,available),
                median_startup=med([r["startup"] for r in own]),median_scheduled_recovery=med([r["recovery"] for r in own]),
                median_observed_lock=med([r["release"]-r["tick"] for r in own if r["release"] is not None]),
                median_observed_recovery=med([r["release"]-r["contact"] for r in own if r["release"] is not None and r["contact"] is not None]),
                damage=dmg,outcomes=dict(Counter(r["outcome"] for r in own)),end_hp=a.hp,end_sta=round(a.stamina,6))
        return dict(run=self.run,battle=c.battle_uuid,rng=dict(initial=self.rng_in,terminal=_rng(c)),
                    actors=actors,order=self.order,attacks=self.rows,proposals=self.proposals,stamina=flows,
                    ticks=sim.total_ticks,end=sim.end_reason,win=sim.winner_team)


def install(kernel, *, run):
    return StrikeObserver(kernel,run)
