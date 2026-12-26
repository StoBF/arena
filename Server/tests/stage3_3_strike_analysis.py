"""Reduce immutable combat traces without a simulator, SQL session or player secrets."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import random
from statistics import median, mean
import sys


def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def ratio(n,d):
    return round(n/d,6) if d else None


TARGETS={"room-4-0":(261,97,99,100),"room-5-1":(874,380,382,383),"drill-4-2":(49,18,20,21),
    "drill-5-2":(101,38,40,41),"drill-5-5":(294,128,130,131),"room-2-0":(204,None,None,None),
    "room-0-0":(401,None,None,None)}
PHASES=["preparation: status, defense timers, hazard", "perception update", "guard+dodge then parry",
        "resolve due contacts in initiative order", "evaluate explicit chains", "observe recovery",
        "per actor: regen, counter, punish, guard/lock checks, target and skills, tactical move, ready basic",
        "active trajectory uses _advance_basic_attack / _commit_basic_attack; this is not the first commitment"]
FRAME=["tick","visible","distance_cm","remaining","delay","sta","guard_choice_legal","dodge_choice_legal",
       "guard_active","parry","own_phase","own_recovery_exclusive","own_previous_seq","control",
       "dodge_cooldown_exclusive","decision","dodge_exclusive","prefix_length_at_signal"]
PROPOSAL=["tick","actor","target","reason","distance_cm","reach","next_basic","phase","until","sta",
          "variant_if_chosen","cost_if_chosen","attack_seq","actor_order"]
FLOW=["seq","tick","actor","reason","delta_sta","before","after"]


def rows_for(trace,cid):
    return [r for r in trace["attacks"] if r["actor"]==cid]


def classify(tr, cid):
    incoming=[r for r in tr["attacks"] if r["target"]==cid and r["kind"]!="counter"]
    own=rows_for(tr,cid)
    by_seq={r["seq"]:r for r in own}
    result=[]
    for threat in incoming:
        onset=threat["seen"]
        due=threat["due"]
        ordered=[r for r in own if threat["tick"]<=r["tick"]<due]
        frame=next((x for x in threat["frames"] if x[0]==onset),None)
        before=None
        if frame and (frame[10] in ("active","startup","recovery") or frame[11]>onset):
            before=next((r for r in reversed(own) if r["tick"]<onset and
                         (r["release"] is None or onset<r["release"])),None)
        attempts=[r for r in ordered if r["pre"].get("threat")==threat["seq"]]
        after=[r for r in attempts if r["pre"]["actionable"]]
        selected=after[0] if after else attempts[0] if attempts else before or (ordered[0] if ordered else None)
        if onset is None:why="no_observation"
        elif after and selected["kind"]=="ordinary" and selected["pre"]["free_before"]:why="actionable_at_normal_start"
        elif after:why="actionable_other_commitment"
        elif attempts:why="visible_before_reaction"
        elif before:why="earlier_lock"
        elif ordered and ordered[0]["tick"]<onset:why="before_observation"
        elif ordered:why="ambiguous"
        elif threat["earliest"]>due:why="late_without_new_commitment"
        else:why="no_new_commitment"
        last=threat["frames"][-1] if threat["frames"] else None
        lost=bool(threat["defense_open"] is not None and threat["defense_open"]<due and last
            and last[0]==due and not last[6])
        theft=bool(lost and (last[10] in ("startup","active","recovery") or last[11]>due))
        result.append(dict(attack=threat["seq"],classify=why,own=selected["seq"] if selected else None,
            earlier=before["seq"] if before else None,lost=lost,by_attack=theft,
            candidates=[r["seq"] for r in ordered],first_defense=threat["defense_open"]))
    assert all(r["own"] is None or r["own"] in by_seq for r in result)
    return result


def history_before(incoming,tick):
    # Timing features use completed and visible attack history in older ticks only.
    # No read of a future due tick, attack pool, rolls, private opponent or identity.
    return sorted(r["seen"] for r in incoming if r["seen"] is not None and r["seen"]<tick
       and r["contact"] is not None and r["contact"]<tick and
       any(f[0]==r["contact"] and f[1] for f in r["frames"]))


def foresee(history,tick):
    if len(history)<3:return None
    stamps=history[-4:]
    cadence=median([t-s for s,t in zip(stamps,stamps[1:])])
    return [stamps[-1],cadence,0<stamps[-1]+cadence-tick<=4,0<stamps[-1]+18-tick<=4]


def rhythm(tr, cid):
    incoming=[r for r in tr["attacks"] if r["target"]==cid and r["kind"]!="counter"]
    rows=[]
    for own in rows_for(tr,cid):
        if own["kind"]!="ordinary" or not own["target_visible"] or own["pre"]["threat"] is not None:continue
        tick=own["tick"]
        history=history_before(incoming,tick)
        prediction=foresee(history,tick)
        # Truth attached only after the one-way prediction. No exposure of
        # an already emitted but still unseen attack to the predictor.
        actual=min((r["seen"] for r in incoming if r["seen"] is not None and tick < r["seen"] <= tick+4),default=None)
        reason="insufficient_history" if prediction is None else "censored" if tick+4>=tr['ticks'] and actual is None else "scored"
        rows.append([own["seq"],tick,reason,len(history),*(prediction or [None]*4),actual])
    return rows


def score_predictions(rows):
    scoring=[r for r in rows if r[2]=="scored"]
    observed=len([r for r in scoring if r[-1] is not None])
    out=dict(eligible_commitments=len(rows),scored=len(scoring),actual=observed,
             exclusions=dict(Counter(r[2] for r in rows if r[2]!="scored")))
    for name,i in (("visible_history",6),("fixed_18",7)):
        tp=sum(r[i] and r[-1] is not None for r in scoring)
        fp=sum(r[i] and r[-1] is None for r in scoring)
        out[name]=dict(true=tp,false=fp,missed=observed-tp,correct_quiet=len(scoring)-observed-fp,
            warned=tp+fp,precision=ratio(tp,tp+fp),sensitivity=ratio(tp,observed),fpr=ratio(fp,len(scoring)-observed))
    return out


def forecast_uncertainty(items):
    """Descriptive only. Resample whole room confusion tables, not windups."""
    data=[(x["spec"]["student"],x["spec"]["opponent"],score_predictions(x["warnings"])) for x in items]
    students=sorted({x for x,_,_ in data})
    opponents=sorted({x for _,x,_ in data})
    def diff(weights, pos):
        den=sum(w*(r["actual"] if pos else r["scored"]-r["actual"]) for w,(_,_,r) in zip(weights,data))
        field="true" if pos else "false"
        num=sum(w*(r["visible_history"][field]-r["fixed_18"][field]) for w,(_,_,r) in zip(weights,data))
        return ratio(num,den)
    randomizer=random.Random(331220)
    samples={True:[],False:[]}
    for _ in range(2500):
        left=Counter(randomizer.choices(students,k=len(students)))
        right=Counter(randomizer.choices(opponents,k=len(opponents)))
        weights=[left[i]*right[j] for i,j,_ in data]
        for which,values in samples.items():
            value=diff(weights,which)
            if value is not None:values.append(value)
    out={}
    for pos,values in samples.items():
        values.sort()
        out["sensitivity" if pos else "false_positive_rate"]=dict(
          delta=diff([1]*len(data),pos), resamples=len(values),
          interval95=[values[round(t*(len(values)-1))] for t in (.025,.975)] if values else None,
          without={str(i):diff([int(s!=i) for s,_,_ in data],pos) for i in students})
    return out


def windows(trace,start,end):
    out={}
    for cid in trace["actors"]:
        hits=[r for r in trace["attacks"] if r["contact"] is not None and start<=r["contact"]<end]
        proposals=[r for r in trace["attacks"] if start<=r["tick"]<end and r["actor"]==cid]
        flow=[s for s in trace["stamina"] if s[2]==cid and start<=s[1]<end]
        outgoing=sum(r["damage"] for r in hits if r["actor"]==cid)
        incoming=sum(r["damage"] for r in hits if r["target"]==cid)
        paid=-sum(s[4] for s in flow if s[4]<0)
        restored=sum(s[4] for s in flow if s[4]>0)
        dodge=-sum(s[4] for s in flow if s[3]=="dodge_attempt")
        out[cid]=dict(starts=len(proposals),counter=sum(r["kind"]=="counter" for r in proposals),
               chain=sum(r["kind"]=="chain" for r in proposals),damage=outgoing,received=incoming,
               gross=round(paid,6),recovered=round(restored,6),net=round(restored-paid,6),
               dodge_sta=dodge,score=round(outgoing-incoming-.02*dodge,6))
    return dict(start=start,exclusive_end=end,actors=out)


def record_case(item, trace, rows):
    key=item["spec"]["key"]
    seq,seen,tick,due=TARGETS[key]
    attack=next((r for r in trace["attacks"] if r["seq"]==seq),None)
    student=next(k for k,v in trace["actors"].items() if v["side"]==item["spec"].get("side","a"))
    if not attack or attack["target"]!=student or (seen is not None and (attack["seen"],attack["due"])!=(seen,due)):
        return dict(seq=seq,status="NOT RUN",reason="defense trajectory changed before target; no retargeting")
    aligned=next((r for r in rows if r["attack"]==seq),None)
    if aligned is None:return dict(seq=seq,status="NOT RUN",reason="not a basic windup")
    nearby=[r for r in rows_for(trace,student) if attack["tick"]-8<=r["tick"]<=attack['due']+1]
    proposal=next((r for r in nearby if tick is not None and r["tick"]==tick),None)
    if tick is None:
        proposal=next((r for r in nearby if r["seq"]==aligned["own"]),None)
    if proposal is None:why="no_matching_precontact_start"
    elif proposal["tick"]<attack["seen"]:why="already_committed_before_observation"
    elif proposal["tick"]<attack["earliest"]:why="already_committed_before_reaction"
    elif proposal["kind"]!="ordinary":why="counter_or_explicit_chain_or_punish"
    else:why="planner_has_no_wait_alternative"
    return dict(seq=seq,status="NOT RUN",reason=why,signal=attack,classification=aligned,
          own=proposal,nearby=[r['seq'] for r in nearby],
          exchange=windows(trace,attack["tick"],min(attack["tick"]+12,trace["ticks"]+1)))


def historical_early(suite,key,seq):
    """Only original paired archives may witness the separate paid dodge action."""
    root=suite.parent/"stage3_2-20261219-1954"/"exchange-raw"
    base=read(root/(key+"-ordinary.json"))
    early=read(root/(key+"-now.json"))
    if "alias" in early:
        return dict(status="not_an_independent_action",alias=early["alias"])
    assert base["input"]==early["input"] and base["battle"]==early["battle"]
    paid=next((x for x in early["decisions"] if x["seq"]==seq and x["paid"]),None)
    if not paid:return dict(status="no_matching_paid_start")
    prior=next((x for x in base["decisions"] if not x["paid"] and all(
        paid[k]==x[k] for k in ("seq","tick","state","rng","event_count","prefix","sta","ttl"))),None)
    if not prior:return dict(status="not_paired")
    left,right=[next(x for x in branch["rows"] if x["attack_seq"]==seq) for branch in (base,early)]
    a,b=left.get("outcome") or {},right.get("outcome") or {}
    aligned=bool(a.get("hit_key") and all(a[k]==b.get(k) for k in ("tick","hit_roll","hit_key")))
    return dict(status="same_draw" if aligned else "ambiguous",prior=prior,paid=paid,
                baseline=a,alternative=b,start=right.get("start"),
                causal=bool(aligned and b.get("causal") and a.get("damage",0)>0))


def _mean(values):
    return round(mean(values),6) if values else None


def paired(rows):
    data=[(s,o,a['full']['actors'][a['student']],b['full']['actors'][b['student']]) for s,o,a,b in rows]
    values=[a["score"]-b["score"] for _,_,a,b in data]
    learners=sorted({s for s,_,_,_ in data})
    opponents=sorted({o for _,o,_,_ in data})
    randomizer=random.Random(331220)
    boot=[]
    for _ in range(2500):
        u=Counter(randomizer.choices(learners,k=len(learners)));v=Counter(randomizer.choices(opponents,k=len(opponents)))
        weights=[u[i]*v[j] for i,j,_,_ in data]
        if sum(weights):boot.append(sum(x*w for x,w in zip(values,weights))/sum(weights))
    boot.sort()
    report=dict(direction="contact defense minus ordinary, not attack waiting",pairs=len(data),learners=len(learners),opponents=len(opponents),
        room_deltas=values,mean=_mean(values),usable_resamples=len(boot),
        ci95=[round(boot[round(t*(len(boot)-1))],6) for t in (.025,.975)],
        without={str(i):_mean([x for (s,*_),x in zip(data,values) if s!=i]) for i in learners},
        changes={field:_mean([a[field]-b[field] for _,_,a,b in data]) for field in ("damage","received","counter","gross","net","dodge_sta")})
    return report


def compact(data):
    keys=sorted({k for row in data for k in row})
    return dict(columns=keys,rows=[[r.get(k) for k in keys] for r in data])


def lock_accounting(items):
    """Measure the first and last frame, not the aggregate defense label."""
    counts=Counter()
    details=[]
    def attacking(frame):
        return frame[10] in ("startup","active") or frame[0]<frame[11]
    for battle in items:
        rows=battle["dict_actions"]
        for r in rows:
            if r["target"]!=battle["student"] or r["variant"]!="hook":
                continue
            counts["hooks"]+=1
            fs=r["frames"]
            if not fs or not attacking(fs[-1]):
                continue
            counts["final_attack_lock"]+=1
            seen=r["seen"]
            start=next((x for x in rows if x["actor"]==r["target"] and
                        seen is not None and seen<=x["tick"]<r["due"]),None)
            if seen is None:
                reason="unobserved"
            elif attacking(fs[0]):
                reason="prior_lock"
            elif start is None:
                reason="ambiguous"
            elif start["tick"]<r["earliest"]:
                reason="before_reaction"
            elif start["pre"]["free_before"] and start["kind"]=="ordinary":
                reason="free_after_reaction"
            else:
                reason="not_free"
            counts[reason]+=1
            details.append([battle["id"],r["seq"],seen,r["earliest"],r["due"],
                fs[0][12] if attacking(fs[0]) else None,start["seq"] if start else None,
                start["tick"]-seen if start else None,reason])
    return dict(counts=dict(counts),rows=details,columns=["room","threat","seen","reaction_due",
        "contact_due","prior_lock_seq","first_new_attack_seq","new_start_minus_seen","classification"])


def summarize(items):
    actors=[x["actors"][x['student']] for x in items]
    timeline=[r for x in items for r in x['classification']]
    opportunities=[(x['id'],r["attack"]) for x in items for r in x["classification"] if r["classify"]=="actionable_at_normal_start"]
    summary=dict(rooms=len(items),learners=len({x["spec"]["student"] for x in items}),attacks_in=len(timeline),
        classes=dict(Counter(r["classify"] for r in timeline)),
        before_due_ordinary_fires=len(opportunities),threat_ids=opportunities,
        defense_open_then_lost=sum(r["lost"] for r in timeline),lost_to_attack=sum(r["by_attack"] for r in timeline),
        rhythm=score_predictions([r for item in items for r in item["warnings"]]))
    for key in ("starts","basic","counter","chain","short_gaps","gaps","complete","landed","damaging","available_ticks","locked_ticks"):
        summary[key]=sum(x[key] for x in actors)
    summary.update(completion_rate=ratio(summary["complete"],summary["starts"]),
        landed_per_completed=ratio(summary["landed"],summary["complete"]),positive_per_started=ratio(summary["damaging"],summary["starts"]))
    short=[]
    for group in items:
        idx={r["seq"]:r for r in group["dict_actions"]}
        for r in idx.values():
            if r["actor"]!=group["student"] or not r.get("gap_below_profile"):continue
            prior=idx.get(r["previous"])
            short.append([group['id'],r["seq"],r["gap"],r["kind"],
                prior["seq"] if prior else None,prior["variant"] if prior else None,
                prior["outcome"] if prior else None,r["variant"],r["prior_deadline"],r["tick"]])
    summary["short_intervals"]=short
    summary["short_kinds"]=dict(Counter(r[3] for r in short))
    summary["short_chain_proven"]=sum(x[3]=="chain" and x[4] is not None and x[9]<x[8] for x in short)
    summary["outcomes"]=dict(sum((Counter(a["outcomes"]) for a in actors),Counter()))
    summary["student_starts_by_origin"]=dict(Counter(r["kind"] for x in items for r in x["dict_actions"] if r["actor"]==x["student"]))
    summary["posture_and_time"]=dict(sum((Counter(a["time_by_reason"]) for a in actors),Counter()))
    summary["ordinary_start_phases"]=dict(Counter(
        "post_reaction" if r["pre"]["actionable"] else "before_reaction"
        if r["pre"]["threat"] is not None else "no_current_observed_threat"
        for x in items for r in x["dict_actions"] if r["actor"]==x["student"] and r["kind"]=="ordinary"))
    summary["distinct_rooms_with_actionable_start"]=len({room for room,_ in opportunities})
    summary["distinct_learners_with_actionable_start"]=len({x['spec']['student'] for x in items
        if any(room==x["id"] for room,_ in opportunities)})
    summary["student_mechanics"]=dict(
        available_seconds=summary["available_ticks"]/10,
        starts_per_available_second=ratio(10*summary["starts"],summary["available_ticks"]),
        hits_per_available_second=ratio(10*summary["landed"],summary["available_ticks"]),
        damage_first_120_ticks=sum(x["common"]["actors"][x['student']]["damage"] for x in items),
        damage_total=sum(x["full"]["actors"][x['student']]["damage"] for x in items),
        damage_received=sum(x["full"]["actors"][x['student']]["received"] for x in items),
        won=sum(x["instrumented"]["win"]==x["spec"]["side"] for x in items),
        stalled=sum(x["instrumented"]["end"]!="elimination" for x in items),
        gross_sta=round(sum(x["full"]["actors"][x['student']]["gross"] for x in items),5),
        restored_sta=round(sum(x["full"]["actors"][x['student']]["recovered"] for x in items),5))
    summary["no_wait_authority"]=True
    summary["discretionary_delay_count"]=0
    summary["hook_locks"]=lock_accounting(items)
    summary["rhythm"]["past_minus_fixed_descriptive_only"]=forecast_uncertainty(items)
    return summary

def reduce(suite):
    plan=read(suite/"strike-plan.json")
    assert digest(plan)==(suite/'strike-plan.sha256').read_text().split()[0]
    run=read(suite/"strike-run.json")
    raw={}
    for key,mode,sha in run['rows']:
        path=suite/"strike-raw"/f"{key}-{mode}.json"
        assert hashlib.sha256(path.read_bytes()).hexdigest()==sha
        raw[key,mode]=read(path)
    result=[]
    totals=Counter()
    for spec in plan["fixtures"]:
        for mode in spec["arms"]:
            key=spec["spec"]["key"]
            x=raw[key,mode]
            assert x["input_sha256"]==spec["input"]
            assert x["proof"]==x["control"]["proof"]
            trace=x["trace"]
            student=x["student"]
            assert sum(v["starts"] for v in trace["actors"].values())==len(trace["attacks"])
            paired_frames=classify(trace,student)
            first=min([r["tick"] for r in trace["attacks"]],default=0)
            elapsed=trace["ticks"]+(trace["end"]!="time_limit")
            row=dict(id=key,arm=mode,spec=spec["spec"],cohort=spec["cohort"],student=student,
                identity=spec["actors"],sha256=x["input_sha256"],battle=trace['battle'],
                instrumented=x["proof"],control=x["control"],prior=x.get('original'),
                actors=trace["actors"],order=trace["order"],dict_actions=trace["attacks"],proposals=trace["proposals"],
                stamina=trace["stamina"],classification=paired_frames,first_exchange=windows(trace,first,min(elapsed,first+12)),
                common=windows(trace,0,min(elapsed,120)),full=windows(trace,0,elapsed),
                warnings=rhythm(trace,student),decisions=x['baseline_decisions'])
            for cid in trace["actors"]:
                own=rows_for(trace,cid)
                expected=trace["actors"][cid]
                assert len(own)==expected["starts"]
                assert all(r["charge"]<r["seq"] and r["observed_events"]<=r["charge"] for r in own)
                assert all(abs(r["sta_before"]-r["sta_after"]-r["cost"])<1e-4 for r in own)
                assert all(trace["proposals"][r["proposal"]][12]==r["seq"] for r in own)
                for r in own:
                    prior=next((x for x in own if x["seq"]==r["previous"]),None)
                    if r["kind"]=="chain":
                        assert prior and prior["outcome"] in ("hit","block")
                        assert prior["contact"]<r["tick"] and r["tick"]<r["prior_deadline"]
                    if r["kind"]=="ordinary":
                        assert r["prior_deadline"]<=r["tick"] and r["pre"]["clear"] and r["pre"]["in_range"]
                expected["first_basic"]=next((r["tick"] for r in own if r["kind"]!="counter"),None)
                expected["first_contact"]=next((r["contact"] for r in own if r["contact"] is not None),None)
                expected["first_in_range_proposal"]=next((p[0] for p in trace["proposals"]
                    if p[1]==cid and p[4]<=p[5]),None)
            if key in TARGETS:
                row["witness"]=record_case(row,trace,paired_frames)
            if trace['end']!="time_limit":
                assert row["full"]["actors"][student]["damage"]==trace["actors"][student]["damage"]
            for name in ("starts","landed","damaging","counter","chain","complete"):
                totals[name]+=sum(v[name] for v in trace["actors"].values())
            result.append(row)
    indexes={(x["id"],x["arm"]):x for x in result}
    summaries={}
    for origin in ("archived","fresh"):
        rows=[x for x in result if x["cohort"]==origin and x['arm']=="ordinary" and x["spec"]["kind"]=="ordinary"]
        assert len(rows)==12
        summary=summarize(rows)
        if origin=="archived":
            assert (summary["starts"],summary["basic"],summary["counter"],summary["attacks_in"],summary["gaps"],summary["short_gaps"])==(402,389,13,347,377,86)
            assert summary["hook_locks"]["counts"]==dict(hooks=97,final_attack_lock=41,
                prior_lock=26,before_reaction=13,free_after_reaction=2)
        else:
            controls=[indexes[x["id"],"contact"] for x in rows]
            summary["fixed_defense"]=summarize(controls)
            summary["contact_minus_ordinary"]=paired([(x['spec']['student'],x['spec']['opponent'],y,x) for x,y in zip(rows,controls)])
        summaries[origin]=summary
    examples={}
    for key,(seq,seen,tick,due) in TARGETS.items():
        a,b=[indexes[key,m] for m in ("ordinary","contact")]
        w=a["witness"]
        if seen is not None:
            assert w["signal"]["seen"]==seen and w["signal"]["due"]==due and w["own"]["tick"]==tick
        if key in ("room-4-0","room-5-1"):
            assert w["signal"]["damage"]==6 and w["own"]["variant"]==("cross" if key=="room-4-0" else "jab")
        fixed=b["witness"]
        left,right=w.get("own"),fixed.get("own")
        same_choice=bool(left and right and all(left.get(field)==right.get(field) for field in
            ("actor","target","tick","variant","kind","sta_before","pre_state","pre_rng","observed_events","pre_prefix")))
        same_contact=bool(same_choice and w["signal"].get("hit_roll") is not None
            and all(w["signal"].get(k)==fixed["signal"].get(k) for k in ("actor","target","seq","due","contact","hit_roll")))
        examples[key]=dict(ordinary=w,contact=fixed,identical_pre_offense_and_rng=same_choice,
             same_threat_contact_and_draw=same_contact,delay_pair_executed=False,
             archived_early_dodge=historical_early(suite,key,seq),
             same_trajectory=a['instrumented']['events']==b['instrumented']['events'],
             intervention="NOT RUN: no legal independent attack wait; defense comparison not credited to waiting")
    for row in result:
        row["actions"]=compact(row.pop("dict_actions"))
    return dict(schema="strike_evidence_v1",plan=plan,plan_sha256=digest(plan),timing=run,
        controls=examples,summary=summaries,physical_action_rows=dict(totals),rooms=result,
        phase_order=PHASES,provenance="Both-side observer with canonical event reconciliation. Original input and ALL observed defense-boundary prefixes checked against prior rows; pre-offense snapshots are new reconstruction, not recovered historical diagnostics. No replay awarded progress.",
        timing_verdict="NOT RUN: ready basic is automatic at the point of commitment; no existing discretionary wait option in the current branch. A/A validates the observer. No B attack-delay run was invented. The contact comparator is not attack deferral.",
        strike_owner=dict(target="decision_runtime.decide_combat_action returns target and skill only",
               priority="simulation_kernel._process_tick:490-519 defenses, due contacts, authorized continuation; 565-571 counter/punish and lock priority",
               selection="simulation_kernel._process_tick:609-711; hold is a movement intent only; ready in-range line-clear basic invokes resolver automatically",
               payment="simulation_kernel._resolve_basic_attack:2830-2899 writes retreat/facing/variant then makes nonrefundable debit then sets cadence",
               contact="simulation_kernel._advance_basic_attack:3032-3075 decides interruption, range, death, parry or actual damage",
               distinguish="chain-authorized explicitly bypasses normal interval. counter starts and resolves immediately. A recovery-only guard/rest against a recovering enemy is not an available WAIT in a live pending windup."),
        schemas=dict(action="run + input + actor + ATTACK_START seq; ATTACK is not a second start. proposals index is zero based. Paid actions pre_state/pre_rng refer to entry before variant mutation, not after. Due tick is the published telegraph.",
            phase="signal callbacks sample defense before due contacts. pre.threat references an actually delivered, still-unresolved threat; decision gate needs visibility + reaction deadline. No omniscient future data goes to a controller.",
            frames=FRAME,proposals=PROPOSAL,stamina=FLOW,short_intervals=["room","new_seq","gap","origin","prior_seq","prior_variant","prior_outcome","variant","previous_deadline","tick"],
            warnings=["own_seq","tick","status","n_completed_visible_past_attacks","last_seen","median_visible_gap","median_warning","fixed18_warning","truth_next_seen_within_4"],
            rates="One start per attack. Recovery and release measured from due/contact until return to idle or authorized transition. Lost opportunity is earlier guard eligibility lost by due tick, not an available planner WAIT. Completion includes parry, hit roll includes guarded zero. Available ticks exclude lock/dead/unreached turn; approach and cadence counted separately. Undefined denominator null. 10 ticks/s.",
            scope="Each historical room, fresh room and targeted drill counted in its own denominator. Per-room defense-only contrast paired on immutable fields. Single controller baseline means no supported treatment effect or waiting benefit is estimable."))


if __name__=="__main__":
    d=Path(sys.argv[1]).resolve()
    assert d.parent==Path(__file__).resolve().parents[2]/"artifacts" and d.name.startswith("stage3_3_v2-")
    report=reduce(d)
    payload=json.dumps(report,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()
    file=d/"strike.json"
    if file.exists():assert file.read_bytes()==payload
    else:
        with file.open("xb") as f:f.write(payload)
    print("verified",hashlib.sha256(payload).hexdigest(),len(payload))
    for k,s in report["summary"].items():
        print(k,{name:v for name,v in s.items() if name not in ("threat_ids","short_intervals","fixed_defense","contact_minus_ordinary")})
    for k,c in report["controls"].items():
        w=c['ordinary']
        print(k,w["classification"],w["reason"],(w["own"] or {}).get("outcome"),(w["own"] or {}).get("damage"))
