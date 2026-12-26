"""Analysis-only functions. Nothing here is an action model."""
from collections import Counter
import random
from statistics import mean, pstdev

from tests.stage35_metrics import measure
from tests.stage310_plan import COMPARISONS, HALF, STATES, SEED

CUTS=("24","48")
CODES={"jab":"A","cross":"B"}
METRICS=("outgoing incoming margin hp_dealt hp_lost hp_margin score chain_sta dodge_sta spent regen starts "
         "guards blocks perfect parries counters interrupted denied stalls displaced false_reactions unresolved_starts "
         "ticks duration_ticks direct direct_hp direct_paid direct_resolved direct_positive direct_hit direct_parried "
         "direct_block direct_dodge direct_miss follow_outgoing follow_score follow_starts").split()


def cut(b,lag):
    w=b["focal"]
    own=b["own"]
    t,edge=w["tick"],w["prefix_length"]
    end=t+int(lag)
    out=measure(b,edge,t,end)
    if not out["complete"]:raise ValueError("unobserved time is not a zero")
    hit,=[a for a in b["attacks"]if a[0]==w["start_seq"] and a[3]==own and a[4]==w["target"]]
    done=hit[13] is not None and hit[13]>=edge and hit[6] is not None and hit[6]<=end
    damage=hit[8]if done else 0
    outcome=hit[18]if done else None
    out.update(ticks=b["ticks"],duration_ticks=len(b["timeline"]),direct=damage,
          direct_hp=hit[12]if done else 0,direct_paid=hit[14],direct_resolved=int(done),direct_positive=int(damage>0),
          direct_hit=int(outcome=="hit"),direct_parried=int(outcome=="parried"),
          direct_block=int(outcome in ("block","perfect_block")),direct_dodge=int(done and hit[7]=="DODGE"),
          direct_miss=int(done and hit[7]=="MISS"),follow_outgoing=out["outgoing"]-damage,
          follow_score=round(out["score"]-damage,8),follow_starts=out["starts"]-1)
    out["strike"]=dict(seq=hit[0],start=hit[1],due=hit[2],result_seq=hit[13]if done else None,
         result_tick=hit[6]if done else None,variant=hit[5],outcome=outcome,damage=hit[8]if done else None)
    return out


def attach(r):
    r["cuts"]={k:{lag:cut(b,lag) for lag in CUTS}for k,b in r["arms"].items()}
    r["delta"]={t:round(r["cuts"]["B"][t]["score"]-r["cuts"]["A"][t]["score"],8)for t in CUTS}
    r["status"]="complete"
    return dict(id=r["id"],state=r["state"],label=r["label"],split=r["split"],delta=r["delta"],
                cuts=r["cuts"],wins={k:b["win"]for k,b in r["arms"].items()})


def lock_choices(rows):
    if len(rows)!=STATES*HALF or any(r["split"]!="discovery"for r in rows):
        raise ValueError("discovery is not complete and separate")
    assert len({r["label"]for r in rows})==len(rows)
    totals=Counter()
    for r in rows:
        cp=r["delta"]["24"]*100
        assert abs(cp-round(cp))<1e-6
        totals[r["state"]]+=round(cp)
    assert len(totals)==STATES and set(Counter(r["state"] for r in rows).values())=={HALF}
    # With exactly five samples per state, the sign of this integer sum is
    # precisely the sign of the equally weighted mean. No float tie epsilon.
    def choose(x):return "cross" if x>0 else "jab"
    return {"states":{sid:choose(x)for sid,x in totals.items()},"global":choose(sum(totals.values()))}


def avg(values):
    return round(mean(values),8)


def bootstrap(specs):
    heroes=sorted({s["learner"]for s in specs})
    others=sorted({s["opponent"] for s in specs})
    rng=random.Random(SEED)
    for _ in range(2500):
        l=Counter(rng.choices(heroes,k=len(heroes)))
        r=Counter(rng.choices(others,k=len(others)))
        weights=[l[s["learner"]]*r[s["opponent"]] for s in specs]
        if sum(weights):yield weights


def summarize(rows,choices,specs):
    assert len(rows)==len(specs)*HALF
    groups={s["id"]:[r for r in rows if r["state"]==s["id"]] for s in specs}
    assert all(len(rr)==HALF for rr in groups.values())
    weights=list(bootstrap(specs))
    out=dict(contrasts={},states={},choices=Counter(choices["states"].values()),pairs=len(rows))
    for sid,block in groups.items():
        by_time=out["states"][sid]={}
        for lag in CUTS:
            values=[r["delta"][lag]for r in block]
            by_time[lag]=dict(mean=avg(values),values=values,sd=round(pstdev(values),8),
                     direct=avg([r["cuts"]["B"][lag]["direct"]-r["cuts"]["A"][lag]["direct"]for r in block]))
    def key(sid,arm):
        if arm=="state":arm=choices["states"][sid]
        if arm=="global":arm=choices["global"]
        return CODES[arm]
    for lag in CUTS:
        contrasts=out["contrasts"][lag]={}
        for name in COMPARISONS:
            pair=name.split("-")
            deltas=[]
            lost=[]
            gained=[]
            duration=[]
            different=[]
            for spec in specs:
                sid=spec["id"]
                a,b=(key(sid,k)for k in pair)
                block=groups[sid]
                if a!=b:different.append(sid)
                d={field:avg([round(r["cuts"][a][lag][field]-r["cuts"][b][lag][field],8)
                            for r in block])for field in METRICS}
                deltas.append(d)
                for r in block:
                    wins=r["wins"]
                    if wins[a]==1 and wins[b]!=1:gained.append(r["id"])
                    if wins[b]==1 and wins[a]!=1:lost.append(r["id"])
                    duration.append(r["cuts"][a][lag]["ticks"]/max(1,r["cuts"][b][lag]["ticks"])-1)
            scores=[d["score"] for d in deltas]
            means={f:avg([d[f] for d in deltas])for f in METRICS}
            dist=sorted(sum(w*score for w,score in zip(draw,scores))/sum(draw)for draw in weights)
            interval=[round(dist[round((len(dist)-1)*q)],8)for q in (.025,.975)]
            safe=not lost and mean(duration)<=.05 and means["outgoing"]>=-1 and means["dodge_sta"]<=12 and all(
                means[k]<=0 for k in ("stalls","displaced","false_reactions"))
            result=contrasts[name]=dict(mean=means["score"],means=means,ci95=interval,
                  disagreements=different,safety=safe,lost_wins=lost,added_wins=gained,relative_duration=avg(duration))
            for k in ("learner","opponent"):
                result["by_"+k]={who:avg([x for s,x in zip(specs,scores)if s[k]==who])for who in sorted({s[k]for s in specs})}
    return out


def decision(comparison):
    target=("state-jab","state-cross","state-global")
    p=comparison["contrasts"]
    primary=[p["24"][name]for name in target]
    improved=sum(x>0 for x in p["24"]["state-global"]["by_learner"].values())
    tests=dict(complete=comparison["pairs"]==HALF*STATES,both=len(comparison["choices"])==2,
          gain=all(x["mean"]>=1 for x in primary),lower=all(x["ci95"][0]>0 for x in primary),
          learners=improved>=4,persistent=all(p["48"][name]["mean"]>0 for name in target),
          safety=all(p[t][name]["safety"] for t in CUTS for name in target))
    return dict(proceed=all(tests.values()),checks=tests,improved=improved)
