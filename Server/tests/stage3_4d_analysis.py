"""Post-treatment comparisons. No function in this module chooses a move."""
from collections import Counter, defaultdict
from itertools import zip_longest
import math
import random
from statistics import mean

from tests.stage3_4d_arms import ARMS, semantic, unique_attack_map
from tests.stage34c_kernel import metrics

METRICS = ("incoming outgoing score dodge_sta starts guards parries win ticks stalls displaced unknown "
           "denied paid false_reactions landed damaging").split()
CONTROLS = ("contact","ordinary","reserve","earliest")


def resolve(case, key):
    return case["arms"][case["aliases"].get(key,key)]


def first(left, right):
    for i,(before,after) in enumerate(zip_longest(left,right)):
        if before!=after:
            return [i,before,after]


def diffs(control, other):
    if control is other:
        return None
    def draws(r):
        # The hit stream is keyed by contact, not by payment or local seq.
        events=[(x[0],"parry",x[1],x[3],x[4]) for x in r["draws"]]
        events.extend((x[6],"hit",x[3],x[9],True) for x in r["attacks"] if x[9])
        events.extend((x[0],"chain",x[1],x[12],True) for x in r["chains"] if x[12])
        return sorted(events,key=lambda x:(x[0],("parry","hit","chain").index(x[1]),x[2]))
    def choices(r):
        return [[x[i] for i in (0,1,2,4,5,6)] for x in r["choices"]]
    return dict(event=first(control["event_log"],other["event_log"]),
                choice=first(choices(control),choices(other)),resource=first(control["flow"],other["flow"]),
                defense=first(control["defense"],other["defense"]),
                random_key=first(draws(control),draws(other)))


def frame(row,seq,t):
    return next((f for f in row["frames"] if f[0]==seq and f[1]==t),None)


def selection(row,seq,t):
    return next((f for f in row["choices"] if f[0]==seq and f[1]==t),None)


def own_at(row,t):
    return next((x for x in row["attacks"] if x[3]==row["own"] and x[1]==t),None)


def status(row, attack):
    """Distinguish the opportunity from the eventual hit label."""
    if attack is None:
        return "absent"
    T=attack[2]
    at=frame(row,attack[0],T)
    if attack[6] is None and T>=row["ticks"] and row["end"]=="time_limit":
        return "censored"
    if attack[18]=="parried" or attack[7]=="PARRY":
        return "parry"
    if attack[7] not in ("DAMAGE","DODGE","MISS"):
        return "terminal_or_cancelled" if attack[6] is None else "cancelled"
    if not at:
        return "not_observed"
    if at[3]:
        return "retained"
    locks=set(at[5])
    if not at[13] or "distance" in locks:
        return "vanished_or_out"
    if "dead" in locks:
        return "death"
    if at[21] or at[26] or "parry" in locks:
        return "parry"
    if at[4] not in (None,"no_guard") or "guarding" in locks:
        return "guard"
    if "committed" in locks and own_at(row,T-1):
        return "closed"
    return "other_loss"


def same_before(a,x,b,y):
    if x is None or y is None:
        return False
    f=frame(a,x[0],x[2]-1)
    g=frame(b,y[0],y[2]-1)
    return bool(f and g and f[3] and g[3] and f[6:9]==g[6:9] and all(f[6:9])
                and f[2:6]==g[2:6] and f[9]==g[9] and f[21]==g[21])


def focal(ordinary, contact, arm, move, treatment, maps):
    """No numerical seq join across branches. Return nonmatches as well."""
    a,c,b = ordinary,contact,arm
    base = next(x for x in a["attacks"] if x[0]==move[0])
    sig=semantic(base)
    x,y,z = [maps[k][0].get(sig) for k in ("ordinary","contact",treatment)]
    t=move[1]
    T=t+1
    assert T==base[2]
    reason=status(a,base)
    f=frame(a,base[0],T)
    old=own_at(a,t)
    paid=bool(z and z[11]==t)
    before=same_before(a,x,c,y) and same_before(a,x,b,z)
    same_hit=bool(x and y and z and x[9] and x[9:11]==y[9:11]==z[9:11])
    collision=any(sig in maps[k][1] for k in ("ordinary","contact",treatment))
    contact_status=status(c,y)
    matching=bool(x and y and z and not collision)
    active=bool(paid and z[20] and z[7]=="DODGE" and z[19] is not None and z[10]<z[19])
    prerequisites=dict(unique=matching,prestate=before,draw=same_hit,
        lost_in_both=reason==contact_status=="closed" and y[11] is None,
        both_positive=bool(x and y and min(x[12],y[12])>0 and x[7]==y[7]=="DAMAGE"),active=active)
    credit=all(prerequisites.values())
    if credit:
        assert selection(b,z[0],t)[6] and z[12]==0 and z[6]==T
    # Keep a time-defined exchange whether or not a matching strike survives.
    end=min(T+12,a["ticks"]-1) if a["end"]=="time_limit" else T+12
    exchange={}
    for name,row in (("ordinary",a),("contact",c),(treatment,b)):
        metrics_now=metrics(row,row["own"],end)
        exchange[name]={k:metrics_now[k] for k in ("incoming","outgoing","dodge_sta","score","starts","guards","parries")}
    new=own_at(b,t)
    later=next((v for v in b["attacks"] if v[3]==b["own"] and v[1]>=t),None)
    shifted=bool(old and (not new or semantic(old)!=semantic(new)))
    kind=("no_start" if not old else "unmatched_prestate" if not before else "omitted" if later is None
          else "delayed" if not new else "changed" if shifted else "same")
    # Positive harm is an observed difference, not a proof of sole causal mechanism.
    own_loss=None if not old or not before else old[8]-(new[8] if new else 0)
    proposals=[q[3] for q in a["proposals"] if q[0]==t and q[1]==a["own"]]
    return dict(seq=base[0],t=t,T=T,status=reason,prior_risk=move[10],risk=move[4],
        ordinary_vetoes=f[5] if f else None,at_t_requests=proposals,
        signature=sig,contact_status=contact_status,seq_contact=y[0] if y else None,seq_arm=z[0] if z else None,
        collision=collision,paid_early=paid,checks=prerequisites,strict=credit,
        saved_hp=x[12] if credit else 0,own_start=old[0] if old else None,own_change=kind,
        own_contact=(own_at(c,t)or [None])[0],own_arm=(new or [None])[0],
        next_start=[later[0],later[1]] if later else None,own_loss=own_loss,
        own_draw_matches=bool(old and new and semantic(old)==semantic(new) and old[9] and old[9:11]==new[9:11]),
        exchange_end=end,shortened=end<T+12,exchange=exchange)


def summarize_arms(case):
    a=resolve(case,"ordinary")
    c=resolve(case,"contact")
    mapped={k:unique_attack_map(resolve(case,k)) for k in ARMS}
    case["focal"]={}
    for name in ("readiness","earliest"):
        b=resolve(case,name)
        case["focal"][name]=[focal(a,c,b,move,name,mapped) for move in a["choices"] if move[2]==1]
    case["divergence"]={ref:{k:diffs(resolve(case,ref),resolve(case,k)) for k in names}
                        for ref,names in (("ordinary",ARMS[1:]),("contact",("readiness","earliest")),
                                          ("readiness",("earliest","reserve")))}
    # Local seq pairs are useful pointers but never keys for attribution.
    case["attack_pairs"]={}
    for control,treatment in (("ordinary","contact"),("ordinary","readiness"),
                              ("contact","readiness"),("contact","earliest"),("contact","reserve")):
        x,cx=mapped[control]
        y,cy=mapped[treatment]
        rows=[]
        for key in sorted(x.keys()|y.keys()|cx|cy):
            u,v=x.get(key),y.get(key)
            how=("collision" if key in cx|cy else "new" if not u else "gone" if not v else
                 "same_hit" if u[9] and u[9:11]==v[9:11] else "different_or_no_hit_draw")
            rows.append([u[0] if u else None,v[0] if v else None,how])
        case["attack_pairs"][control+":"+treatment]=rows
    for row in case["arms"].values():
        del row["event_log"]
        row.pop("focal",None)
        row["denied"]=sum(q[1]==row["own"] and q[3]=="insufficient_sta" for q in row["proposals"])
        row["paid"]=row["ledger"]["attempts"]
        row["false_reactions"]=row["ledger"]["false_reactions"]
        row["damaging"]=sum(q[3]==row["own"] and q[8]>0 for q in row["attacks"])
        row["landed"]=sum(q[3]==row["own"] and q[7] in ("DAMAGE","COUNTER_DAMAGE") for q in row["attacks"])
        # Keep every observed clock and veto, even if no choice was offered.
        row["score"]=round(row["score"],6)
    return case


def triggers(cases):
    rescue, harm=[],[]
    for case in cases:
        if case["status"]!="complete" or case["kind"]!="short":
            continue
        for arm,records in case["focal"].items():
            for f in records:
                ex=f["exchange"]
                key=[case["id"],f["seq"],arm]
                if f["strict"] and arm=="readiness" and ex[arm]["score"]>ex["contact"]["score"]:
                    rescue.append(key)
                if (f["paid_early"] and f["checks"]["prestate"] and
                    (f["own_change"] in ("changed","delayed","omitted") or ex[arm]["outgoing"]<ex["contact"]["outgoing"])):
                    harm.append(key)
    return dict(benefit=rescue,offense_risk=harm)


def interval(deltas):
    people=sorted({x for x,_,_ in deltas})
    rivals=sorted({x for _,x,_ in deltas})
    rng=random.Random(34042026)
    samples=[]
    for _ in range(2500):
        a=Counter(rng.choices(people,k=len(people)))
        b=Counter(rng.choices(rivals,k=len(rivals)))
        n=sum(a[x]*b[y] for x,y,_ in deltas)
        if n:
            samples.append(sum(a[x]*b[y]*v for x,y,v in deltas)/n)
    samples.sort()
    return dict(nonempty=len(samples),ci95=[round(samples[math.floor((len(samples)-1)*q)],6)
                for q in (.025,.975)] if samples else None,
                omit={str(i):round(mean(v for x,_,v in deltas if x!=i),6) for i in people if len(people)>1})


def confusion(rows,field):
    counts=Counter()
    for f in rows:
        if f["status"] not in ("retained","closed"):
            counts[f["status"]]+=1
        elif f[field] is None:
            counts["unknown_"+f["status"]]+=1
        else:
            counts[{(True,"closed"):"TP",(True,"retained"):"FP",
                    (False,"retained"):"TN",(False,"closed"):"FN"}[f[field],f["status"]]]+=1
    return {k:counts[k] for k in sorted(set(counts)|{"TP","FP","TN","FN","unknown_closed","unknown_retained","censored"})}


def group(cases,gates):
    people=sorted({x["learner"] for x in cases})
    opponents=sorted({x["opponent"] for x in cases})
    rows=[f for case in cases for f in case["focal"]["readiness"]]
    early=[f for case in cases for f in case["focal"]["earliest"]]
    ordinary=[resolve(case,"ordinary") for case in cases]
    threats=sum(sum(q[4]==row["own"] for q in row["attacks"]) for row in ordinary)
    opportunities=sum(row["ledger"]["opportunities"] for row in ordinary)
    def outcomes(focal):
        return dict(strict=sum(f["strict"] for f in focal),saved_hp=sum(f["saved_hp"] for f in focal),
            paid_matched=sum(f["paid_early"] and f["checks"]["prestate"] for f in focal),
            own=Counter(f["own_change"] for f in focal if f["paid_early"] and f["checks"]["prestate"]),
            unmatched_prefix=sum(not f["checks"]["prestate"] for f in focal),
            lost_own_damage=sum(max(0,f["own_loss"] or 0) for f in focal if f["paid_early"]),
            negative_own=sum((f["own_loss"] or 0)>0 for f in focal if f["paid_early"]))
    totals={}
    for name in ARMS:
        subset=[resolve(case,name) for case in cases]
        totals[name]={k:round(sum(r[k] for r in subset),6) if all(r[k] is not None for r in subset) else None
                      for k in METRICS}
        totals[name]["zero_payments"]=sum(not r["paid"] for r in subset)
        totals[name]["payment_outcomes"]=Counter(q[7] for r in subset for q in r["attacks"]
                                                 if q[4]==r["own"] and q[11] is not None)
    contrast={}
    for name in CONTROLS:
        points=[(x["learner"],x["opponent"],round(resolve(x,"readiness")["score"]-resolve(x,name)["score"],6))
                for x in cases]
        delta={k:round((totals["readiness"][k]-totals[name][k])/len(cases),6)
               if totals[name][k] is not None else None for k in METRICS}
        ci=interval(points)
        delta["relative_duration"]=round(mean(resolve(x,"readiness")["ticks"]/resolve(x,name)["ticks"]-1
                                                   for x in cases),6)
        tests=dict(material=delta["score"]>=gates["gain_hp"],
               lower=bool(ci["ci95"] and ci["ci95"][0]>0), offense=delta["outgoing"]>=gates["min_offense_delta"],
               extra_sta=delta["dodge_sta"]<=gates["max_dodge_sta_delta"],
               displaced=delta["displaced"]<=gates["max_displaced"],
               stalls=delta["stalls"]<=gates["max_extra_stalls"],
               false_reactions=delta["false_reactions"]<=gates["max_extra_false"],
               duration=delta["relative_duration"]<=gates["max_relative_duration_growth"],
               wins=delta["win"]>=-gates["max_win_loss"] if delta["win"] is not None else None)
        contrast[name]=dict(delta=delta,**ci,checks=tests,by_learner={str(i):round(mean(v for x,_,v in points if x==i),6)
               for i in people},pair_score_deltas=[v for _,_,v in points])
    per_person={}
    for i in people:
        selected=[x for x in cases if x["learner"]==i]
        fs=[f for x in selected for f in x["focal"]["readiness"]]
        per_person[str(i)]=dict(n=len(selected),early=len(fs),closures=sum(f["status"]=="closed" for f in fs),
            rescues=sum(f["strict"] for f in fs),hp=sum(f["saved_hp"] for f in fs),
            exposures=Counter(f["signature"][3] for f in fs),payments={name:sum(resolve(x,name)["paid"] for x in selected) for name in ARMS})
    cohorts={str(i) for i in people if all(contrast[k]["by_learner"][str(i)]>0 for k in ("ordinary","contact"))}
    return dict(n=len(cases),ids=[x["id"] for x in cases],learners=len(people),opponents=len(opponents),
        incoming=threats,opportunities=opportunities,contact_only=opportunities-len(rows),early=len(rows),
        empty=[x["id"] for x in cases if not resolve(x,"ordinary")["choices"]],
        per_start=round(len(rows)/threats,6) if threats else None,per_pair=round(len(rows)/len(cases),6),
        prior_confusion=confusion(rows,"prior_risk"),confusion=confusion(rows,"risk"),
        primary=outcomes(rows),earliest=outcomes(early),totals=totals,contrasts=contrast,persons=per_person,
        improved_vs_both=sorted(cohorts),coverage=dict(
            learners=len(people)>=6,opponents=len(opponents)>=6,pairs=len(cases)>=12,
            timings=min(len(rows),opportunities-len(rows))>=10,improved=len(cohorts)>=4),
        efficacy_claim=False)


def summary(evidence):
    groups=defaultdict(list)
    for case in evidence["cases"]:
        if case["status"]=="complete":
            groups[case["cohort"]].append(case)
    return {k:group(v,evidence["protocol"]["gates"]) for k,v in groups.items()}
