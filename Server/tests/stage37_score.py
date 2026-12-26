"""Scoring is unreachable from the selector. No learning after the training seal."""
from collections import Counter
from statistics import mean

from tests.stage35_metrics import measure
from tests.stage37_model import context,predict

CUTS=dict(practice=("24","whole"),short=("24","48","whole"),full=("whole",))
PAIRS=("C-N","G-N","P-N","G-C","P-C","P-G")
METRICS=("outgoing incoming margin hp_dealt hp_lost hp_margin score chain_sta dodge_sta spent regen starts "
         "guards blocks perfect parries counters interrupted denied kills deaths stalls displaced false_reactions unresolved_starts").split()


def physical(row,label):
    return row["aliases"].get(label,label)


def branch(row,label):
    return row["arms"][physical(row,label)]


def metrics(row,label,cut):
    return row["outcomes"][physical(row,label)][cut]


def outcome(b,group):
    last=b["ticks"]-int(b["end"]=="time_limit")
    assert b["timeline"][-1][0]==last
    focal=b["focal"]
    out={}
    for lag in CUTS[group]:
        if lag=="whole":begin=edge=0;until=last
        elif not focal:
            out[lag]=None
            continue
        else:
            begin=focal["tick"]
            edge=focal["prefix_length"]
            until=begin+int(lag)
        m=measure(b,edge,begin,until)
        m.update(duration_ticks=last+1,engine_ticks=b["ticks"],end=b["end"],win=b["win"])
        out[lag]=m if m["complete"] else None
    assert all(abs(out["whole"][f]-b[f])<1e-6 for f in ("outgoing","incoming","score","starts","spent","regen"))
    return out


def departure(a,b):
    from tests.stage37_kernel import same_prefix,stamp
    assert a["input"]==b["input"] and a["order"]==b["order"] and a["rng"]["initial"]==b["rng"]["initial"]
    for i,(l,r) in enumerate(zip(a["windows"],b["windows"],strict=True)):
        assert same_prefix(l,r)
        if l["selected"]!=r["selected"]:
            assert l["applied"] and r["applied"] and l["eligible"] and r["eligible"]
            return dict(index=i,tick=l["tick"],prefix_length=l["prefix_length"],prefix=l["prefix"],
                  state=l["state"],actions=[l["selected"],r["selected"]],cost=[l["cost"],r["cost"]])
        assert all(l[k]==r[k] for k in ("charge_seq","start_seq","realized","cost"))
    assert stamp(a)==stamp(b) and a["flow"]==b["flow"] and a["attacks"]==b["attacks"]
    return None


def attach(r,p,trained):
    group=r["group"]
    native=branch(r,"A" if group=="practice" else "N")
    w=native["focal"]
    cell=context(w["sta"],w["cap"],p["bins"]) if w else None
    r.update(tick=w["tick"] if w else None,cell=cell,decision=None,native=w["native"] if w else None,
             outcomes={k:outcome(b,group) for k,b in r["arms"].items()},paired={},first_difference={})
    labels=set(r["arms"])|set(r["aliases"])
    if w:
        r["decision"]=dict(prefix=w["prefix"],state=w["state"],view=w["view"],pool=w["pool"],legal=w["legal"],
            empty=predict(p["initial"],"P",r["learner"],cell),before=w["native"],
            predictions={k:predict(trained,k,r["learner"],cell) for k in "CGP"} if trained else None,
            realized={k:branch(r,k)["focal"]["realized"] for k in sorted(labels)})
    for pair in ("A-B",) if group=="practice" else PAIRS:
        l,h=pair.split("-")
        if not {l,h}<=labels:continue
        r["first_difference"][pair]=departure(branch(r,l),branch(r,h))
        r["paired"][pair]={}
        for cut in CUTS[group]:
            a,b=(metrics(r,k,cut)for k in (l,h))
            if a is None or b is None:
                if not w and cut!="whole" and r["first_difference"][pair] is None and group=="short":
                    diff=dict.fromkeys(METRICS,0)
                else:diff=None
            else:
                diff={k:round(a[k]-b[k],8)for k in METRICS}
            r["paired"][pair][cut]=diff
    if group=="practice":
        why=None
        if w is None:why="no_opportunity"
        elif any(branch(r,l)["focal"]["realized"]!=v for l,v in zip("AB",p["pair"])):why="not_committed"
        elif r["paired"]["A-B"]["24"] is None:why="truncated"
        r.update(excluded=why,sample=None)
        if why is None:
            delta=r["paired"]["A-B"]["24"]["score"]*100
            assert abs(delta-round(delta))<1e-6 and r["first_difference"]["A-B"]
            r["sample"]=dict(id=r["id"],learner=r["learner"],cell=cell,delta_cp=round(delta))
    r["status"]="complete"


def summary(rows,group):
    if not rows:return {}
    labels=sorted(set(rows[0]["arms"])|set(rows[0]["aliases"]))
    result=dict(n=len(rows),eligible=sum(r["tick"] is not None for r in rows),totals={},contrasts={},use={})
    for k in labels:
        windows=[w for r in rows for w in branch(r,k)["windows"]]
        active=[w for w in windows if w["applied"]]
        result["use"][k]=dict(ordinary_calls=len(windows),enrolled=len(active),native=dict(Counter(w["native"] for w in active)),
               actions=dict(Counter(w["realized"]for w in active)),changed=sum(w["native"]!=w["realized"] for w in active),
               unsupported=dict(Counter(w["gate"] for w in windows if w["gate"])))
    for cut in CUTS[group]:
        table=result["totals"][cut]={}
        for k in labels:
            vals=[metrics(r,k,cut) for r in rows if cut=="whole" or r["tick"] is not None]
            if not vals or any(x is None for x in vals):
                table[k]=None
                continue
            table[k]={f:round(sum(x[f]for x in vals),8)for f in METRICS+["duration_ticks","engine_ticks"]}
            table[k].update(wins=sum(x["win"]==1 for x in vals),adjudicated=sum(x["win"] is not None for x in vals))
        diffs=result["contrasts"][cut]={}
        for pair in rows[0]["paired"]:
            a,b=pair.split("-")
            delta=[r["paired"][pair][cut]for r in rows]
            if any(x is None for x in delta):
                diffs[pair]=dict(mean=None,safety=False)
                continue
            vals=[x["score"] for x in delta]
            lost=[r["id"]for r in rows if branch(r,b)["win"]==1 and branch(r,a)["win"]!=1]
            duration=mean(branch(r,a)["ticks"]/max(1,branch(r,b)["ticks"])-1 for r in rows)
            means={f:round(mean(u[f] for u in delta),8)for f in METRICS}
            safe=not lost and duration<=.05 and means["outgoing"]>=-1 and means["dodge_sta"]<=12 and all(
                    means[k]<=0 for k in ("stalls","displaced","false_reactions"))
            totals=Counter()
            for r,d in zip(rows,vals):totals[r["learner"]]+=d
            diffs[pair]=dict(mean=means["score"],total=round(sum(vals),8),means=means,safety=safe,lost_wins=lost,
                improved=sorted(k for k,v in totals.items() if v>0),relative_duration=round(duration,8),
                disagreements=[r["id"]for r in rows if r["first_difference"][pair]])
    return result


def gate(data,expected):
    out={"labels":[]}
    if not data or data["n"]!=expected:return out
    cuts=data["contrasts"]
    if any(v["mean"] is None for k in ("24","48")for v in cuts[k].values()):return out
    for name in "GP":
        keys=[name+"-N",name+"-C"]
        gains=[cuts[k][key] for k in ("24","48") for key in keys]
        improved=sorted(set.intersection(*(set(cuts["48"][key]["improved"]) for key in keys)))
        ok=dict(positive=all(g["mean"]>0 for g in gains),safe=all(g["safety"] for g in gains),
                changed=bool(gains[0]["disagreements"]),students=len(improved)>=3)
        out[name]=dict(pass_gate=all(ok.values()),improved=improved,checks=ok)
    pg=cuts["48"]["P-G"]
    if out["P"]["pass_gate"] and pg["disagreements"] and pg["mean"]>0:out["labels"]=list("NGP")
    elif out["G"]["pass_gate"]:out["labels"]=list("NCG")
    return out
