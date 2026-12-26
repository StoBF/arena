"""Read the irreversible native event order, not the pose at the end of the tick."""
from collections import Counter, defaultdict
import math
import random
from statistics import mean

from tests.stage35_plan import SURFACES

FIELDS=("outgoing incoming margin hp_dealt hp_lost hp_margin score chain_sta dodge_sta spent regen starts "
        "blocks perfect parries counters interrupted denied kills deaths stalls displaced false_reactions").split()


def measure(row,cut,begin,until):
    own=row["own"]
    # terminal_seq may be strictly after the cut even for a pre-existing inbound attack.
    resolved=[q for q in row["attacks"] if q[13] is not None and q[13]>=cut and q[6] is not None and q[6]<=until]
    incoming=[a for a in resolved if a[4]==own]
    outgoing=[a for a in resolved if a[3]==own]
    starts=[a for a in row["attacks"] if a[3]==own and a[0]>=cut and a[1]<=until]
    debit={q[21] for q in starts if q[15]=="chain"}
    exact=defaultdict(float)
    regen=0
    for seq,t,actor,reason,delta,*_ in row["flow"]:
        if actor!=own or seq<cut or t>until:continue
        if delta>0:regen+=delta
        else:exact[("chain:" if seq in debit else "")+reason]-=delta
    costs={k:round(v,8) for k,v in exact.items()}
    active=costs.get("dodge_attempt",0)
    sent,taken=sum(q[8] for q in outgoing),sum(q[8] for q in incoming)
    dealt,lost=sum(q[12] for q in outgoing),sum(q[12] for q in incoming)
    seen=[q for q in row["timeline"] if q[0]<=until]
    end=seen[-1] if seen else None
    finished=row["end"]!="time_limit" and row["ticks"]<=until
    done=finished or bool(end and end[0]>=until)
    return dict(first_seq=cut,begin=begin,until=until,complete=done,
        actual_through=end[0] if end else None,elapsed=max(0,end[0]-begin+1) if end else 0,
        outgoing=sent,incoming=taken,margin=sent-taken,hp_dealt=dealt,hp_lost=lost,hp_margin=dealt-lost,
        score=round(sent-taken-.02*active,8),dodge_sta=active,chain_sta=sum(a[14] for a in starts if a[15]=="chain"),
        spent=round(sum(costs.values()),8),regen=round(regen,8),costs=costs,starts=len(starts),
        end_sta=end[1] if end else None,end_hp=end[2] if end else None,
        guards=sum(q[2]==own and q[3]=="GUARD_ENTER" and q[0]>=cut and q[1]<=until for q in row["defense"]),
        blocks=sum(q[18]=="block" for q in incoming),perfect=sum(q[18]=="perfect_block" for q in incoming),
        parries=sum(q[18]=="parried" for q in incoming),counters=sum(q[15]=="counter" for q in starts),
        interrupted=sum(q[18] in ("interrupted","prior_ko","target_left_contact") for q in outgoing),
        unresolved_starts=sum(q[6] is None or q[6]>until for q in starts),
        denied=sum(q[1]==own and begin<=q[0]<=until and q[3]=="insufficient_sta" for q in row["proposals"]),
        kills=int(bool(end and end[4]<=0)),deaths=int(bool(end and end[2]<=0)),terminal=finished,
        win=row["win"] if finished else None,stalls=row["stalls"],displaced=row["displaced"],
        false_reactions=row["false_reactions"])


def outcomes(row):
    last=row["timeline"][-1][0]
    whole=measure(row,0,0,last)
    assert all(abs(row[k]-whole[k])<1e-5 for k in ("outgoing","incoming","score","starts","dodge_sta"))
    result={"whole":whole}
    w=row["focal"]
    if not w:return result
    t,cut=w["tick"],w["prefix_length"]
    a=next((x for x in row["attacks"] if x[0]==w["start_seq"]),None)
    paid=None if not a else a[0]
    candidates=[x for x in row["attacks"] if x[3]==row["own"] and x[0]>=cut and x[0]!=paid]
    basic=next((x for x in candidates if x[15]!="counter"),None)
    automatic=next((x for x in candidates if x[15] in ("ordinary","punish")),None)
    after=[x for x in row["posture"] if x[1]==row["own"] and x[0]>=t]
    # The per-actor snapshot is after regen, before normal offense. It is
    # not substituted for the decision-time balance or an actual start.
    ready=next((x[0] for x in after if x[13] and x[0]>=x[6]),None)
    ready_here=next((x[0] for x in after if x[13] and x[0]>=x[6] and all(x[14:18])),None)
    released=next((x[0] for x in after if x[13]),None)
    def brief(x):
        return None if not x else [x[i] for i in (0,1,2,5,14,15,7,8,18)]
    result["action"]=dict(selected=w["selected"],realized=w["realized"],cost=w["cost"],charge=w["charge_seq"],
        hit=brief(a),release_clock=released,ready_clock=ready,ready_range_floor=ready_here,
        next_start=brief(candidates[0]) if candidates else None,next_basic=brief(basic),next_auto=brief(automatic),
        execution=next((q for q in row["action_timing"] if q[0]==paid),None),
        recovery=w["prior_recovery"] if a is None else next(q[2] for q in row["action_timing"] if q[0]==paid),
        deadline=w["prior_deadline"] if a is None else next(q[3] for q in row["action_timing"] if q[0]==paid))
    for k,end in (("impact",a[2] if a else t),("4",t+4),("12",t+12),("24",t+24)):
        result[k]=measure(row,cut,t,end)
    return result


def line(record, surface, name, horizon="24"):
    key=record["surfaces"][surface][name]
    value=record["outcomes"][key]
    if record["group"]=="full" or record["tick"] is None:
        return value["whole"]
    return value[horizon]


def best(record, surface, actions, horizon="24"):
    scores={name:line(record,surface,name,horizon)["score"] for name in actions}
    top=max(scores.values())
    bottom=min(scores.values())
    return dict(optimal=[k for k,v in scores.items() if v==top],ceiling=top,
                regret={k:round(top-v,8) for k,v in scores.items()},
                worst=[k for k,v in scores.items() if v==bottom],span=round(top-bottom,8))


def frontier(records, surface, first=True):
    taken=[r for r in records if r["status"]=="complete" and (r["first"] or not first)]
    actions=SURFACES[surface]
    if not taken:return None
    all_labels=("native",*actions,"stamina","rule")
    values={k:[line(r,surface,k)["score"] for r in taken] for k in all_labels}
    sums={k:round(sum(s),8) for k,s in values.items()}
    chosen=max(actions,key=lambda k:sums[k])
    ceiling=[max(values[k][i] for k in actions) for i in range(len(taken))]
    tied=sum(sum(values[k][i]==ceiling[i] for k in actions)>1 for i in range(len(taken)))
    gains={k:round(mean(ceiling)-mean(values[k]),9) for k in ("native",chosen)}
    # Additional bound: keep the actual proposed variant, change willingness
    # only. This is post hoc, never a selector.
    freq=None
    if surface=="choice":
        pairs=[(line(r,surface,"stop")["score"],line(r,surface,r["arms"]["native"]["focal"]["proposed"])["score"])
               for r in taken]
        freq=dict(ceiling=mean(max(x,y) for x,y in pairs),all_stop=mean(x for x,y in pairs),
                  always_accept=mean(y for x,y in pairs),tied=sum(x==y for x,y in pairs),
                  stop_better=sum(x>y for x,y in pairs),accept_better=sum(x<y for x,y in pairs))
    return dict(n=len(taken),means={k:round(mean(z),8) for k,z in values.items()},constant=chosen,
        n_tied=tied,ceiling=round(mean(ceiling),8),gain=gains,frequency=freq,gate=min(gains.values())>=1)


def selection(dev):
    ok=len(dev)==38 and sum(r["first"] for r in dev)==35 and all(
        r["status"]=="complete" and all(arm["24"]["complete"] for arm in r["outcomes"].values())
        for r in dev)
    result={}
    for s in SURFACES:
        first=frontier(dev,s)
        result[s]=dict(complete=ok,first=first,all=frontier(dev,s,False),
                       gate=first["gate"] if ok else None,constant=first["constant"] if ok else None)
    return result


def stat(rows, values):
    a=defaultdict(list)
    for row,v in zip(rows,values,strict=True):a[row].append(v)
    return {k:dict(n=len(v),mean=round(mean(v),8),sum=round(sum(v),8)) for k,v in a.items()}


def bootstrap(rows):
    # All windows in a fight receive the very same product weight.
    students=sorted({r["learner"] for r in rows})
    opponents=sorted({r["opponent"] for r in rows})
    rng=random.Random(35001220)
    draws=[]
    for _ in range(2500):
        s=Counter(rng.choices(students,k=len(students)))
        o=Counter(rng.choices(opponents,k=len(opponents)))
        weights=[s[r["learner"]]*o[r["opponent"]] for r in rows]
        if sum(weights):draws.append(weights)
    return draws


def contrast(records,surface,name,control,weights=None):
    if not records:return None
    pairs=[(line(r,surface,name),line(r,surface,control)) for r in records]
    diffs={k:[round(a[k]-b[k],8) for a,b in pairs] for k in FIELDS}
    diff=diffs["score"]
    means={k:round(mean(d),8) for k,d in diffs.items()}
    bounds=None
    if weights:
        samples=sorted(sum(w*x for w,x in zip(draw,diff))/sum(draw) for draw in weights)
        bounds=[round(samples[round((len(samples)-1)*q)],8) for q in (.025,.975)]
    ids=[r["learner"] for r in records]
    split={key:stat([r[key] for r in records],diff) for key in ("case_id","learner","opponent","side","role")}
    conditional=[x for r,x in zip(records,diff) if r["tick"] is not None]
    leave={key:round(mean(x for i,x in zip(ids,diff) if i!=key),8)
           for key in sorted(set(ids))} if len(set(ids))>1 else {}
    growth=mean(r["arms"][r["surfaces"][surface][name]]["ticks"]/
                max(1,r["arms"][r["surfaces"][surface][control]]["ticks"])-1 for r in records)
    wins=mean((a["win"] or 0)-(b["win"] or 0) for a,b in pairs)
    safety=dict(offense=means["outgoing"]>=-1,extra_active_sta=means["dodge_sta"]<=12,
        duration=growth<=.05,win_nonloss=wins>=0,stalls=means["stalls"]<=0,
        no_displacement=means["displaced"]<=0,no_false=means["false_reactions"]<=0)
    return dict(n=len(pairs),windows=len(conditional),means=means,score_delta=diff,
        eligible_mean=round(mean(conditional),8) if conditional else None,
        equal_fight=round(mean(x["mean"] for x in split["case_id"].values()),8),
        better=sum(x>0 for x in diff),tied=diff.count(0),worse=sum(x<0 for x in diff),
        by=split,leave_one_learner_out=leave,boot=len(weights or []),ci95=bounds,
        relative_duration=round(growth,8),win_delta=wins,all_terminals=all(a["terminal"] and b["terminal"] for a,b in pairs),
        safety=safety,guardrails=all(safety.values()))


def full_admission(records,gate):
    chosen=None
    checks={}
    for s in ("choice","variant"):
        if not gate[s]["gate"]:continue
        data=[r for r in records if r["group"]=="fresh" and r["status"]=="complete" and s in r["surfaces"]]
        comparisons={c:contrast(data,s,"rule",c) for c in ("native","constant")}
        gain=set.intersection(*({i for i,v in z["by"]["learner"].items() if v["mean"]>0}
                            for z in comparisons.values())) if data else set()
        different={r["requests"][s]["rule"]["request"] for r in data if r.get("tick") is not None}
        eligible=(len(data)==144 and len(gain)>=3 and len(different)>1 and
                  all(x["guardrails"] and x["means"]["score"]>0 for x in comparisons.values()))
        checks[s]=dict(n=len(data),improved=sorted(gain),actions=sorted(str(x) for x in different),
                       match=eligible,contrasts=comparisons)
        if eligible and chosen is None:chosen=s
    return dict(surface=chosen,checks=checks)


def summarize(records):
    output={}
    for group in ("dev","grid","fresh","full"):
        for s in SURFACES:
            data=[r for r in records if r["group"]==group and r["status"]=="complete" and s in r["surfaces"]]
            if not data:continue
            for key,rows in [("all",data)]+([("first",[r for r in data if r["first"]])] if group=="dev" else []):
                draws=bootstrap(rows)
                labels=tuple(rows[0]["surfaces"][s])
                totals={name:{k:round(sum(line(r,s,name)[k] for r in rows),7) for k in FIELDS} for name in labels}
                contrasts={name+"-native":contrast(rows,s,name,"native",draws) for name in labels if name!="native"}
                if "constant" in labels:
                    contrasts["rule-constant"]=contrast(rows,s,"rule","constant",draws)
                output[f"{group}:{s}:{key}"]=dict(ids=[r["id"] for r in rows],totals=totals,contrasts=contrasts,
                    zero=[r["case_id"] for r in rows if r["tick"] is None])
    return output
