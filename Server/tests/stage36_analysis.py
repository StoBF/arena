"""Retrospective contrasts. The controller never imports any score or treatment result."""
from collections import Counter,defaultdict
from statistics import mean
import random

from tests.stage35_metrics import measure
from tests.stage36_plan import SEED

CUTS=dict(U=("4","12","24","71","whole"),fresh=("24","48","whole"),full=("whole",))
FIELDS=("outgoing incoming hp_dealt hp_lost margin hp_margin score chain_sta dodge_sta spent regen starts "
        "guards blocks perfect parries counters interrupted denied kills deaths stalls displaced false_reactions").split()
PAIRS=(("F","N"),("J","N"),("J","F"))


def key(r,name):
    return r["aliases"].get(name,name)


def arm(r,name):
    return r["arms"][key(r,name)]


def counts(trace):
    observed=[x for x in trace["windows"] if x["applied"]]
    return dict(windows=len(observed),native_stop=sum(w["native"]=="stop" for w in observed),
                reserve_denials=sum(w["native"]=="stop" and w["sta"]-{"jab":6,"cross":7,"hook":8}[w["proposed"]]<12
                                    for w in observed),
                requests=sum(w["selected"]!=w["native"] for w in observed),
                overrides=sum(w["realized"] is not None and w["realized"]!=w["native"] for w in observed),
                late_veto=sum(w["realized"] is None for w in observed),
                actions=dict(Counter(w["realized"] or "veto" for w in observed)))


def cuts(row,group):
    # The elimination tick itself is included; time_limit ticks are exclusive.
    last=row["ticks"]-1 if row["end"]=="time_limit" else row["ticks"]
    assert row["timeline"][-1][0]==last
    w=row["focal"]
    out={}
    for cut in CUTS[group]:
        if cut=="whole":
            edge,begin,until=0,0,last
        elif w is None:
            out[cut]=None
            continue
        else:
            edge,begin=w["prefix_length"],w["tick"]
            until=71 if cut=="71" else begin+int(cut)
        x=measure(row,edge,begin,until)
        x.update(duration_ticks=last+1,terminal_outcome=row["end"],win=row["win"])
        if not x["complete"]:
            out[cut]=None
        else:
            out[cut]=x
    assert all(abs(out["whole"][f]-row[f])<1e-6 for f in ("outgoing","incoming","starts","dodge_sta","score"))
    return out


def attach(r):
    outcomes={}
    for name in sorted(set(r["arms"])|set(r["aliases"])):
        trace=arm(r,name)
        branch=key(r,name)
        if branch not in outcomes:
            outcomes[branch]=dict(counts=counts(trace),cuts=cuts(trace,r["group"]))
    r["outcomes"]=outcomes
    r["paired"]={}
    for label,ref in PAIRS:
        if key(r,label) not in outcomes or key(r,ref) not in outcomes:continue
        output=r["paired"][label+"-"+ref]={}
        for cut in CUTS[r["group"]]:
            a,b=(outcomes[key(r,k)]["cuts"][cut] for k in (label,ref))
            if a is None or b is None:
                if r["tick"] is None and cut!="whole":
                    assert arm(r,label)["events"]==arm(r,ref)["events"]
                    output[cut]={k:0 for k in FIELDS}
                else:output[cut]=None
            else:
                output[cut]={k:round(a[k]-b[k],8) for k in FIELDS}
    return r


def compressed(r):
    return {k:x for k,x in r.items() if k not in ("arms","comparison","controls","alignment")}


def cluster(rows):
    people=sorted({x["learner"] for x in rows})
    opp=sorted({x["opponent"] for x in rows})
    rng=random.Random(SEED)
    samples=[]
    for _ in range(2500):
        s=Counter(rng.choices(people,k=len(people)))
        t=Counter(rng.choices(opp,k=len(opp)))
        w=[s[r["learner"]]*t[r["opponent"]] for r in rows]
        if sum(w):samples.append(w)
    return samples


def avg(values):
    return round(mean(values),8) if values else None


def strata(rows,delta,field):
    result=defaultdict(list)
    for r,value in zip(rows,delta,strict=True):result[str(r[field])].append(value)
    return {k:dict(n=len(v),mean=avg(v),total=round(sum(v),8),better=sum(x>0 for x in v),
                   worse=sum(x<0 for x in v))for k,v in sorted(result.items())}


def contrast(rows,label,ref,endpoint,weights=None):
    if not rows:return None
    diff=[r["paired"][label+"-"+ref][endpoint] for r in rows]
    if any(v is None for v in diff):
        return dict(n=len(rows),unresolved=[r["id"] for r,d in zip(rows,diff) if d is None],
                    total=None,mean=None,safety=False)
    score=[v["score"] for v in diff]
    eligible=[d for r,d in zip(rows,score) if r["tick"] is not None]
    changed=[d for r,d in zip(rows,score) if any(r["outcomes"][key(r,l)]["counts"]["overrides"] for l in (label,ref))]
    means={k:avg([x[k] for x in diff])for k in FIELDS}
    bound=None
    if weights:
        samples=sorted(sum(w*x for w,x in zip(draw,score))/sum(draw) for draw in weights)
        bound=[round(samples[round((len(samples)-1)*q)],8) for q in (.025,.975)]
    ids=sorted({r["learner"] for r in rows})
    omit={p:avg([d for r,d in zip(rows,score) if r["learner"]!=p]) for p in ids}
    wins_lost=[]
    wins_added=[]
    duration=[]
    for r in rows:
        lhs,rhs=(r["outcomes"][key(r,k)]["cuts"]["whole"] for k in (label,ref))
        if rhs["win"]==1 and lhs["win"]!=1:wins_lost.append(r["id"])
        if lhs["win"]==1 and rhs["win"]!=1:wins_added.append(r["id"])
        # Preserve the Stage 3.5 ratio of engine total_ticks. Elapsed tick counts
        # are also exported separately (the last tick is zero-based).
        k=[x["duration_ticks"]-int(x["terminal_outcome"]!="time_limit") for x in (lhs,rhs)]
        duration.append(k[0]/max(k[1],1)-1)
    safety=dict(offense=means["outgoing"]>=-1,extra_active_sta=means["dodge_sta"]<=12,
        duration=mean(duration)<=.05,no_lost_win=not wins_lost,stalls=means["stalls"]<=0,
        no_displacement=means["displaced"]<=0,no_false=means["false_reactions"]<=0)
    return dict(n=len(rows),ids=[r["id"] for r in rows],total=round(sum(score),8),mean=avg(score),
        eligible_n=len(eligible),eligible_mean=avg(eligible),override_n=len(changed),override_mean=avg(changed),
        better=sum(v>0 for v in score),tied=score.count(0),worse=sum(v<0 for v in score),means=means,
        by={f:strata(rows,score,f) for f in ("learner","opponent","role","side","proposed")},
        loo=omit,ci95=bound,nonempty_resamples=len(weights or []),relative_duration=avg(duration),
        lost_wins=wins_lost,added_wins=wins_added,checks=safety,safety=all(safety.values()))


def admission(fresh):
    out={}
    for arm_name in ("F","J"):
        if len(fresh)!=96 or any(r["status"]!="complete" for r in fresh):
            out[arm_name]=dict(pass_gate=False,incomplete=True)
            continue
        lo,hi=(contrast(fresh,arm_name,"N",cut) for cut in ("24","48"))
        if lo["mean"] is None or hi["mean"] is None:
            out[arm_name]=dict(pass_gate=False,unresolved=True)
            continue
        improving=sorted(p for p,r in hi["by"]["learner"].items() if r["mean"]>0)
        out[arm_name]=dict(pass_gate=(lo["mean"]>0 and hi["mean"]>0 and len(improving)>=3
                                    and lo["safety"] and hi["safety"]),
            short_mean=lo["mean"],long_mean=hi["mean"],improved=improving,
            safe_24=lo["safety"],safe_48=hi["safety"],safety_details=[lo["checks"],hi["checks"]])
    return out


def summary(data):
    groups={}
    for group in CUTS:
        planned=[s["id"]for s in data["protocol"]["inputs"] if s["group"]==group]
        cases=[r for r in data["records"] if r["group"]==group and r["status"]=="complete"]
        out=groups[group]=dict(planned=len(planned),n=len(cases),missing=[k for k in planned if not any(r["id"]==k for r in cases)],
            eligible=sum(r["tick"] is not None for r in cases),learners=len({r["learner"] for r in cases}),
            opponents=len({r["opponent"] for r in cases}))
        if not cases:continue
        labels=sorted(set.intersection(*(set(r["arms"])|set(r["aliases"]) for r in cases)))
        out["exposure"]={}
        weights=cluster(cases)
        out["contrasts"]={}
        out["totals"]={}
        for name in labels:
            unit=[r["outcomes"][key(r,name)]["counts"] for r in cases]
            out["exposure"][name]={k:sum(v[k]for v in unit)for k in unit[0] if k!="actions"}
            out["exposure"][name].update(actions=sum((Counter(v["actions"])for v in unit),Counter()),
                 override_fights=sum(v["overrides"]>0 for v in unit))
        for cut in CUTS[group]:
            totals=out["totals"][cut]={}
            for name in labels:
                vals=[r["outcomes"][key(r,name)]["cuts"][cut]for r in cases if cut=="whole" or r["tick"] is not None]
                if not vals or any(x is None for x in vals):
                    totals[name]=None
                    continue
                totals[name]={f:round(sum(x[f]for x in vals),8) for f in FIELDS+["duration_ticks"]}
                totals[name].update(wins=sum(x["win"]==1 for x in vals),adjudicated=sum(x["win"] is not None for x in vals))
            out["contrasts"][cut]={l+"-"+r:contrast(cases,l,r,cut,weights) for l,r in PAIRS if l in labels and r in labels}
    return groups
