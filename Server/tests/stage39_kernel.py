"""Observe the actor's own completion, never an amount from the forensic log.

The existing 3.7 selector, costs, native previews and live executor remain
authoritative. The external enrollment clock sees only completion identities.
Only one argument ever reaches a model: a nullable bit for F or self STA/cap
for S. The other fields below are retained for independent verification.
"""
from contextlib import contextmanager
from unittest.mock import patch

from tests import stage37_kernel as old

PAIR, COST, stamp = old.PAIR, old.COST, old.stamp
BANDS = ((24,55),(64,95))
COLUMNS = dict(old.COLUMNS,
    raw_events="Unmodified model_dump(mode=json) of each simulation event. Diagnostic only.",
    clipping="tick actor reason before offered credited clipped".split(),
    resolutions=("Sequence pointers are local start and terminal events. Outcome is the attacker's "
        "last_basic_attack_outcome after pending clears, never an event amount. Fresh sight before "
        "and after that same call is required. Counters do not refresh this field and invalidate older feedback."),
    feedback=("own_result and incoming_result point to completed attack START seqs; null = none. "
        "Only earlier terminal_seq than the pre-choice event count qualifies. applied consumes the "
        "single intervention including a native match or abstention. Unknown is not a negative label."))
SAME = ("order","stance","initiative","posture","phase","recovery","distance","reach","forced_until",
        "own_result","incoming_result","feedback","feedback_reason","in_band","exchanged","actor_observation")
POSITIVE = ("hit","block")
ZERO = ("miss","dodge","parried","whiff","interrupted")


def feedback(source,own,target,tick,edge):
    """Pure projection of own observed state. No rescan for an older known result."""
    if source is None:return None,"absent"
    if source["actor"]!=own or source["target"]!=target:return None,"wrong_target"
    if source["result_seq"] is None or source["result_seq"]>=edge or source["tick"]>tick:
        return None,"pending"
    if source["type"]=="counter":return None,"counter"
    if not source["visible"]:return None,"unseen"
    if source["available_tick"] is None or tick<source["available_tick"]:return None,"delayed"
    value=source["outcome"]
    if value in POSITIVE:return True,"known"
    if value in ZERO:return False,"known"
    return None,"ambiguous"


def prior_resolution(history,actor,target,edge):
    return next((r for r in reversed(history) if r["actor"]==actor and r["target"]==target
                 and r["result_seq"] is not None and r["result_seq"]<edge),None)


def _route(policy,bit):
    if not isinstance(policy,tuple):return policy
    kind,callback=policy
    if kind=="FS":
        f,s=callback
        if not (callable(f) and callable(s)):raise ValueError("invalid paired recording policy")
        # Two independent predictions at this same boundary, only F controls
        # the physical request. S receives no indication of F's input/output.
        def both(view):
            decision=f(bit)
            s(dict(sta=view["sta"],cap=view["cap"]))
            return decision if type(bit) is bool else None
        return both
    if not callable(callback) or kind not in ("F","S"):raise ValueError("invalid policy")
    if kind=="S":return lambda view:callback(dict(sta=view["sta"],cap=view["cap"]))
    def ask(_):
        request=callback(bit)
        return request if type(bit) is bool else None
    return ask


def same_prefix(a,b):
    if not old.same_prefix(a,b):return False
    return a is None or all(a[k]==b[k]for k in SAME)


def _fresh(context,actor):
    return sorted(context.perception_runtime.seen_this_tick(actor,context.current_tick))


class _Exchange(old._Ordinary):
    def __init__(self,engine,hero,policy,band):
        super().__init__(engine,hero,policy,PAIR,band[1],False,False)
        self.band=band
        self.resolutions=[]
        # These are the already installed neutral StrikeObserver wrappers. Completion
        # is detected by the return from a native action, not by inspecting its score.
        self.advance_native=engine._advance_basic_attack
        self.counter_native=engine._resolve_counter_attack

    def remember(self,context,attacker,target,row,seen_before,outcome):
        assert row["actor"]==old.ident(attacker) and row["target"]==target
        # Only the terminal pointer is copied from the old observer to *link*
        # the physical completion to its ledger; no result type or amount.
        end=row["terminal_seq"]
        assert end is not None and end<len(context.events)
        assert not self.resolutions or self.resolutions[-1]["result_seq"]<end
        seen_after=_fresh(context,attacker)
        visible=target in seen_before and target in seen_after
        tick=context.current_tick
        self.resolutions.append(dict(seq=row["seq"],actor=old.ident(attacker),target=target,
            type=row["kind"],tick=tick,result_seq=end,seen_before=seen_before,seen_after=seen_after,
            visible=visible,visible_tick=tick if visible else None,
            available_tick=tick if visible and row["kind"]!="counter" else None,
            outcome=outcome if visible else None))

    def advance(self,*,context,attacker):
        pending=attacker.pending_basic_attack
        if not pending:return self.advance_native(context=context,attacker=attacker)
        seq=attacker.attack_start_seq
        target=pending["target_id"]
        before=_fresh(context,attacker)
        result=self.advance_native(context=context,attacker=attacker)
        if attacker.pending_basic_attack is None:
            self.remember(context,attacker,target,self.witness.by_seq[seq],before,attacker.last_basic_attack_outcome)
        return result

    def counter(self,*,context,attacker,target):
        before=_fresh(context,attacker)
        n=len(self.witness.rows)
        result=self.counter_native(context=context,attacker=attacker,target=target)
        if len(self.witness.rows)!=n:
            row,=self.witness.rows[n:]
            assert row["kind"]=="counter"
            # A counter must never inherit the preceding basic outcome.
            self.remember(context,attacker,old.ident(target),row,before,None)
        return result

    def preview(self,*,context,attacker,target,injury_enabled=True):
        if not injury_enabled:
            return self.native_preview(context=context,attacker=attacker,target=target,injury_enabled=False)
        now,edge=context.current_tick,len(context.events)
        own,enemy=old.ident(attacker),old.ident(target)
        source=prior_resolution(self.resolutions,own,enemy,edge)
        incoming=prior_resolution(self.resolutions,enemy,own,edge)
        exchanged=source is not None and incoming is not None
        in_band=self.band[0]<=now<=self.band[1]
        bit,reason=feedback(source,own,enemy,now,edge)
        # Snapshot actor-only facts before variant selection and before the
        # parent's callback. IDs and the clock are never inputs to either model.
        observation=dict(sta=attacker.stamina,cap=old.sta.stamina_max(attacker),feedback=bit,
                         seen=_fresh(context,attacker),source_visible_tick=source["visible_tick"] if source else None,
                         source_available_tick=source["available_tick"] if source else None)
        first=self.first is None
        previous=self.policy
        self.enroll=self.band[1] if in_band and exchanged else -1
        self.policy=_route(previous,bit)
        before=old._rng(context)
        index=old.variants._deterministic_index
        count=0
        def counted(**kw):
            nonlocal count
            count+=1
            return index(**kw)
        try:
            with patch.object(old.variants,"_deterministic_index",counted):
                result=super().preview(context=context,attacker=attacker,target=target)
        finally:
            self.policy,self.enroll=previous,self.band[1]
        w=self.windows[-1]
        assert count==1 and w["rng"]==before and w["prefix_length"]==edge
        assert w["applied"]==(w["eligible"] and first and in_band and exchanged)
        assert w["applied"] or (w["request"] is None and w["selected"]==w["native"])
        w.update(own_result=source["seq"] if source else None,incoming_result=incoming["seq"] if incoming else None,
                 actor_observation=observation,feedback=bit,feedback_reason=reason,exchanged=exchanged,
                 in_band=in_band,native_index_calls=count,rng_stable=True)
        return result


@contextmanager
def _observer(probe):
    with old._observer(probe), \
         patch.object(probe.engine,"_advance_basic_attack",probe.advance), \
         patch.object(probe.engine,"_resolve_counter_attack",probe.counter), \
         patch.object(old.kernel,"apply_stamina_regen_for_tick",probe.regen):
        yield


def _check_enrollment(b):
    lo,hi=b["band"]
    assert (lo,hi) in BANDS and not b["every"] and tuple(b["pair"])==PAIR
    first=None
    for w in b["windows"]:
        gate=old._gate(w["pool"],w["slots"],w["legal"],w["native"],PAIR,w["conditions"])
        assert w["gate"]==gate and w["eligible"]==(gate is None)
        assert w["in_band"]==(lo<=w["tick"]<=hi)
        args=w["own"],w["target"],w["prefix_length"]
        own=prior_resolution(b["resolutions"],*args)
        enemy=prior_resolution(b["resolutions"],args[1],args[0],args[2])
        assert w["own_result"]==(own and own["seq"]) and w["incoming_result"]==(enemy and enemy["seq"])
        assert w["exchanged"]==(own is not None and enemy is not None)
        assert (w["feedback"],w["feedback_reason"])==feedback(own,args[0],args[1],w["tick"],args[2])
        assert w["applied"]==(first is None and w["in_band"] and w["exchanged"] and w["eligible"])
        assert w["native_index_calls"]==1 and w["rng_stable"]
        if w["applied"]:first=w
        else:assert w["request"] is None and w["selected"]==w["native"]
    assert first==b["focal"]


def matches(row,policy):
    """Alias only with matching input and horizon (checked by caller), decision and charge."""
    try:
        _check_enrollment(row)
        w=row["focal"]
        rule=_route(policy,w["feedback"] if w else None)
        if w and (w["refusal"] or w["selected"] not in w["slots"]):return False
        return old.matches(row,rule)
    except (AssertionError, KeyError, TypeError, IndexError, ValueError):
        return False


def play(initial,own,ticks,policy="N",*,band=(24,55)):
    """One real, externally charged fresh kernel invocation; no retry or state splicing."""
    band=tuple(band)
    assert band in BANDS and initial.mode=="one_v_one" and initial.combat_profile is None
    assert len(initial.participants)==2 and not any(x.skills for x in initial.participants)
    hero,=[x for x in initial.participants if x.combatant_id==own]
    limit=1200 if ticks is None else ticks
    assert type(limit) is int and 0<limit<=1200
    engine=old.kernel.CombatV2SimulationKernel(max_ticks=limit)
    fingerprint=old.digest(initial.model_dump(mode="json"))
    if policy in ("plain","bare"):
        return old._control(engine,initial,policy=="bare")
    probe=_Exchange(engine,hero,policy,band)
    with _observer(probe):
        sim=engine.run_battle(initial)
    assert fingerprint==old.digest(initial.model_dump(mode="json"))
    b=old._export(initial,sim,probe,limit==1200,fingerprint,limit)
    b.update(resolutions=probe.resolutions,band=list(band),clipping=probe.clipping,
             raw_events=[e.model_dump(mode="json") for e in sim.events])
    assert sorted((a[0],a[13])for a in b["attacks"] if a[13] is not None)==sorted(
        (z["seq"],z["result_seq"])for z in b["resolutions"])
    _check_enrollment(b)
    return b
