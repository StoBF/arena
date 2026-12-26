"""Offline 1v1 instrumentation. Never imported by a worker, route or policy.

Attach to one fresh kernel, never the class. The regular ledger still evaluates
the real legal gates, records debits and produces the signed, bounded counters.
Only the test arms choose among those already legal proposals. In particular
there is no change to initiative, RNG, activation, cooldown or resolution.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import math

from app.services.combat_v2 import defense_config as rules
from app.services.combat_v2.damage_resolution import BACKPEDAL_EVASION_MULTIPLIER, _avoidance_chances
from app.services.combat_v2.dodge_policy import DodgeLedger, digest
from app.services.combat_v2.stat_formulas import compute_hit_chance


def _name(event):
    return getattr(event.event_type, "value", event.event_type)


def _rng(context):
    return digest(context.rng.getstate())


def _arm(name, view):
    """Only public windup variant and remaining ticks; legality is not reimplemented."""
    if name == "always":
        return True
    if name == "contact":
        return view["ticks_to_contact"] == 0
    if name in ("hook", "heavy"):
        return view["variant"] == name
    raise ValueError("unknown comparator")


def _roll(context, source, target, kind):
    # Independent check of the actual direct-basic hash namespace; never draw
    # from a combat RNG or compute a roll until the resolver has returned.
    parts = [context.seed_fingerprint, context.battle_uuid, str(context.current_tick),
             source.snapshot.combatant_id, target.snapshot.combatant_id, "basic", "basic", "", kind]
    key = hashlib.sha256("|".join(parts).encode()).digest()
    return key.hex(), round(int.from_bytes(key[:8],"big")/(1 << 64),12)


def check_contact(context, source, target, resolution, start, event):
    """Passive branch versus active branch at the observed contact, not a replay win."""
    roll_key, expected = _roll(context,source,target,"hit")
    assert expected == resolution.hit_roll, "different hit namespace"
    crit = None
    if resolution.hit:
        _,crit = _roll(context,source,target,"crit")
        assert crit == resolution.crit_roll, "different crit namespace"
    multiplier = BACKPEDAL_EVASION_MULTIPLIER if resolution.backpedal_evasion_bonus_applied else 1.0
    passive = compute_hit_chance(source.snapshot,target.snapshot,target_evasion_multiplier=multiplier)
    avoidance, _ = _avoidance_chances(accuracy=max(0,int(source.snapshot.accuracy)),
        evasion=max(0,round(float(target.snapshot.evasion)*multiplier)),
        avoidance_chance=round(max(0,1.0-passive),6))
    without = "hit" if expected < passive else "dodge" if expected < passive+avoidance else "miss"
    active = bool(start and start["tick"] <= event.tick < start["until_exclusive"]
                  and start["until_exclusive"] == target.dodge_until_tick)
    causal = active and _name(event)=="DODGE" and without=="hit"
    return dict(hit_key=roll_key,hit_roll=expected,crit_roll=crit,threshold=resolution.hit_chance,
                threshold_without_active=passive,passive_dodge_band=avoidance,
                branch_without_active=without,in_window=active,causal=causal)


class _Observation:
    def __init__(self, trace, original):
        self.trace, self.original = trace, original

    def _relay(self, method, *args, **kwargs):
        if self.original is not None:
            return getattr(self.original,method)(*args,**kwargs)

    def reset(self,battle_uuid):
        self._relay("reset",battle_uuid)

    def export(self):
        return self._relay("export")

    def signal(self, **kw):
        self._relay("signal",**kw)
        if kw["actor"].snapshot.hero_id == self.trace.hid:
            self.trace.signal(**kw)

    def cancelled(self, **kw):
        self._relay("cancelled",**kw)
        row=self.trace.rows.get(kw["seq"])
        if row and row["target"]==kw["actor_id"]:
            event=kw["event"]
            row["outcome"]=dict(tick=event.tick,seq=event.seq,event=_name(event),damage=0,
                                reason=event.payload.get("reason"),causal=False,in_window=False)

    def intent(self, **kw):
        self._relay("intent",**kw)

    def started(self, **kw):
        self._relay("started",**kw)
        if kw["actor"].snapshot.hero_id==self.trace.hid:
            self.trace.debit(kw["actor"],kw["seq"],kw["events"])

    def resolved(self, **kw):
        self._relay("resolved",**kw)

    def guard_exited(self,event):
        self._relay("guard_exited",event)


class Trace:
    def __init__(self, kernel, run, hero_id, comparator, suppress):
        if comparator not in (None, "heavy", "hook", "always", "contact"):
            raise ValueError("unknown comparator")
        self.run,self.hid,self.arm,self.suppress = run,hero_id,comparator,suppress
        self.rows={}
        self.shadow=DodgeLedger({hero_id:None})
        self.context=None
        self.process=kernel._process_tick
        self.original=kernel.observation
        kernel.observation=_Observation(self,self.original)
        kernel._process_tick=self.tick

    def tick(self, context):
        if self.context is None:
            assert len(context.combatants_by_id)==2 and context.combat_profile is None
            self.context=context
            self.rng_in=_rng(context)
            self.cid=context.combatant_id_by_hero_id[self.hid]
            self.delegate=context.dodge_ledger
            context.dodge_ledger=self
        if self.context is not context:
            raise RuntimeError("trace is per run, use a fresh kernel")
        offset=len(context.events)
        self.process(context)
        for event in context.events[offset:]:
            if (_name(event)=="ATTACK_START" and self.cid in event.target_ids
                    and event.payload.get("attack_type")=="basic"):
                self.row(event)
            elif _name(event)=="PARRY" and event.actor_combatant_id==self.cid:
                row=self.rows.get(event.payload.get("attack_seq"))
                if row:
                    row["outcome"]=dict(tick=event.tick,seq=event.seq,event="PARRY",damage=0,
                                        reason="parry",causal=False,in_window=False)

    def row(self,event):
        if event.seq not in self.rows:
            self.rows[event.seq]=dict(run=self.run,battle=self.context.battle_uuid,hero_id=self.hid,
                target=self.cid,source=event.actor_combatant_id,signal_tick=event.tick,
                attack_seq=event.seq,active_tick=event.payload["active_tick"],
                variant=event.payload.get("attack_variant"),observed_tick=None,reaction_delay=None,
                choice="baseline",reason="not_observed",eligible=False,opportunity_tick=None,
                decision_tick=None,view=None,frames=[],start=None,outcome=None)
        return self.rows[event.seq]

    def signal(self, *, actor, enemy_id, tick, attack, seen_now, reaction_delay, guard, dodge):
        row=self.row(attack)
        enemy=self.context.combatants_by_id[enemy_id]
        reach=attack.payload["basic_attack_range_cm"]
        distance=math.hypot(actor.position_x_cm-enemy.position_x_cm, actor.position_z_cm-enemy.position_z_cm)
        visible=enemy_id in seen_now
        if visible and row["observed_tick"] is None:
            row.update(observed_tick=tick,reaction_delay=reaction_delay)
        ttc=row["active_tick"]-tick
        reserve=actor.stamina >= rules.DODGE_ATTEMPT_COST+6
        if not visible:reason="not_visible"
        elif row["observed_tick"]+reaction_delay>row["active_tick"]:reason="late_reaction"
        elif row["observed_tick"]+reaction_delay>tick:reason="reaction_pending"
        elif actor.guard_active:reason="active_guard"
        elif actor.stamina<rules.GUARD_MIN_STAMINA:reason="insufficient_stamina"
        elif tick<actor.dodge_cooldown_until_tick:reason="cooldown"
        elif not guard or not dodge:reason="defense_unavailable"
        elif not reserve:reason="exhausted_reserve"
        elif distance>reach:reason="out_of_reach"
        else:reason="not_selected"
        row["frames"].append(dict(tick=tick,visible=visible,delay=reaction_delay,remaining=ttc,
            range_cm=reach,distance_cm=distance,reserve=reserve,guard=guard,dodge=dodge,
            active_guard=actor.guard_active,cooldown_until=actor.dodge_cooldown_until_tick,
            stamina=actor.stamina,reason=reason))
        if not row["eligible"] and not row["start"]:
            row["reason"]=reason

    def propose(self,context,actor,enemy,current,**kwargs):
        if actor.snapshot.hero_id != self.hid:
            return self.delegate.propose(context,actor,enemy,current,**kwargs) if self.delegate else False
        ledger=self.delegate if self.delegate and self.hid in self.delegate.policies else self.shadow
        seq=enemy.attack_start_seq
        tick=context.current_tick
        before=ledger.totals[str(self.hid)]["guarded"]
        vetoes=ledger.totals[str(self.hid)].get("unsupported_context",0)
        wanted=ledger.propose(context,actor,enemy,current,**kwargs)
        row=self.rows.get(seq)
        if row is None:
            if wanted:
                raise AssertionError("policy proposed without a traceable attack")
            return False
        frame=row["frames"][-1]
        frame["normal_choice"]=current
        pending=ledger.pending.get(self.hid)
        if not pending or pending["attack_seq"]!=seq or pending["decision_tick"]!=tick:
            if ledger.totals[str(self.hid)]["guarded"]>before:
                frame["reason"]="protected_defense" if current!="no_guard" else "protected_parry"
            elif frame["reason"]=="not_selected":
                frame["reason"]="not_supported_or_orders"
            if not row["eligible"]:
                row["reason"]=frame["reason"]
            assert not wanted
            return False
        view=dict(pending["view"])
        if self.arm:
            wanted=_arm(self.arm,view)
        reason=("selected" if wanted else "normal_defense")
        if not self.arm and ledger.totals[str(self.hid)].get("unsupported_context",0)>vetoes:
            assert not wanted
            reason="unsupported_context"
        if seq==self.suppress:
            wanted=False
            reason="paired_baseline"
        if not row["eligible"]:
            row.update(eligible=True,opportunity_tick=tick,first_view=view)
        frame.update(choice="dodge" if wanted else "baseline",reason=reason,view=view)
        # Bind the full pre-choice runtime, not just the published position.
        frame.update(state_sha256=digest([repr(context.combatants_by_id[c]) for c in context.ordered_combatant_ids]),
                     rng_sha256=_rng(context),prefix_length=len(context.events))
        row.update(choice=frame["choice"],reason=reason,decision_tick=tick,view=view)
        return wanted

    def started(self,actor,tick,events):
        if self.delegate:
            self.delegate.started(actor,tick,events)
        if actor.snapshot.hero_id==self.hid:
            for row in reversed(self.rows.values()):
                if row["decision_tick"]==tick and row["choice"]=="dodge":
                    self.debit(actor,row["attack_seq"],events)
                    break

    def debit(self,actor,seq,events):
        row=self.rows.get(seq)
        if not row or row["start"]:
            return
        for e in events:
            if (_name(e)=="STAMINA_SPENT" and e.actor_combatant_id==self.cid
                    and e.payload.get("reason")=="dodge_attempt"):
                row["start"]=dict(seq=e.seq,tick=e.tick,cost=e.payload["amount"],
                    reason=e.payload["reason"],before=e.payload["before"],after=e.payload["after"],
                    until_exclusive=actor.dodge_until_tick,cooldown_until=actor.dodge_cooldown_until_tick,
                    policy=row["choice"]=="dodge" and row["decision_tick"]==e.tick)
                break

    def resolved(self,**kwargs):
        if self.delegate:
            self.delegate.resolved(**kwargs)
        if kwargs["target"].snapshot.hero_id!=self.hid:
            return
        event=kwargs["event"]
        seq=kwargs["attack_seq"]
        row=self.rows.get(seq)
        if row is None and seq is not None and 0<=seq<len(self.context.events):
            row=self.row(self.context.events[seq])
        if not row or row["outcome"] is not None:
            return
        source,target,resolution=kwargs["source"],kwargs["target"],kwargs["resolution"]
        assert row["source"]==source.snapshot.combatant_id and self.cid in event.target_ids
        result=check_contact(self.context,source,target,resolution,row["start"],event)
        row["outcome"]=dict(tick=event.tick,seq=event.seq,event=_name(event),
            resolution=resolution.outcome,damage=resolution.final_damage,**result)
        self.shadow.pending.pop(self.hid,None)

    def finish(self):
        return self.delegate.finish() if self.delegate else {}

    def export(self,sim):
        rows=list(self.rows.values())
        attempts=[r for r in rows if r["start"] and r["start"]["policy"]]
        actual=[e.seq for e in sim.events if _name(e)=="STAMINA_SPENT"
                and e.actor_combatant_id==self.cid and e.payload.get("reason")=="dodge_attempt"]
        captured=[r["start"]["seq"] for r in rows if r["start"]]
        assert actual==captured,(actual,captured)
        for row in rows:
            if row["choice"]=="dodge" and not row["start"]:
                row["reason"]="failed_activation"
            row["unknown"]=row["outcome"] is None
        totals=dict(opportunities=sum(r["eligible"] for r in rows),attempts=len(attempts),
            confirmed=sum(bool(r["outcome"] and r["outcome"]["causal"]) for r in attempts),
            unknown=sum(r["unknown"] for r in rows if r["eligible"]),
            false_reactions=sum(bool(r["outcome"] and r["outcome"]["event"]=="ATTACK_CANCELLED")
                                for r in attempts),
            stamina=sum(r["start"]["cost"] for r in attempts),
            guarded=sum(frame["reason"] in ("protected_defense","protected_parry")
                        for row in rows for frame in row["frames"]),
            baseline_attempts=len(actual)-len(attempts),all_unresolved=sum(r["unknown"] for r in rows),
            reasons=dict(Counter(r["reason"] for r in rows)))
        return dict(run=self.run,battle=self.context.battle_uuid,hero_id=self.hid,combatant=self.cid,
                    comparator=self.arm,truncated=False,rows=rows,totals=totals,
                    rng=dict(initial=self.rng_in,terminal=_rng(self.context)))


def install_trace(kernel, *, run, hero_id, comparator=None, suppress=None):
    """Install on a NEW kernel, after setting any policies and existing bounded observer."""
    return Trace(kernel,run,hero_id,comparator,suppress)
