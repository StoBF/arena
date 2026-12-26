"""Retrospective accounting. Never imported into the kernel's action rule."""
from collections import Counter
from tests.stage37_score import branch, metrics, outcome, summary, METRICS, CUTS
from tests.stage39_model import feature,band_of_energy
from tests.stage39_plan import PAIRS


def balance(b,w,s):
    if not w:return None
    own,edge=b["own"],w["prefix_length"]
    by_reason=Counter()
    debit=dict(search=0.,approach=0.,other_movement=0.,offense=0.,defense=0.,effects_or_other=0.)
    restored=0.
    cursor=s["initial_sta"]
    for seq,t,actor,reason,delta,before,after,offered in b["flow"]:
        if seq>=edge or actor!=own:continue
        assert t<=w["tick"] and before==cursor
        cursor=after
        by_reason[reason]+=delta
        if delta>0:restored+=delta;continue
        if reason=="move_search":key="search"
        elif reason=="move_engage":key="approach"
        elif reason.startswith("move_"):key="other_movement"
        elif reason.startswith("basic_attack_") or reason=="counter_punch":key="offense"
        elif reason.startswith(("guard","block","parry","perfect","dodge")):key="defense"
        else:key="effects_or_other"
        debit[key]-=delta
    assert cursor==w["sta"] and abs(cursor-s["initial_sta"]+sum(debit.values())-restored)<1.e-6
    # The normal planner follows the actor's current tick regen.
    clipped=sum(row[6]for row in b["clipping"] if row[1]==own and row[0]<=w["tick"])
    return dict(capacity=w["cap"],starting=s["initial_sta"],debits=debit,restored=restored,clipped=clipped,
                by_reason=dict(by_reason),observed=cursor,reconstructed=s["initial_sta"]-sum(debit.values())+restored)


def same_until_decision(a,b):
    from tests.stage39_kernel import same_prefix,stamp
    assert a["input"]==b["input"] and a["order"]==b["order"] and a["rng"]["initial"]==b["rng"]["initial"]
    assert same_prefix(a["focal"],b["focal"])
    for l,r in zip(a["windows"],b["windows"],strict=True):
        assert same_prefix(l,r)
        if l["selected"]!=r["selected"]:
            assert l["applied"] and r["applied"] and l["exchanged"] and l["in_band"]
            n=l["prefix_length"]
            assert a["raw_events"][:n]==b["raw_events"][:n]
            return dict(tick=l["tick"],prefix_length=n,prefix=l["prefix"],state=l["state"],
                selected=[l["selected"],r["selected"]],cost=[l["cost"],r["cost"]])
        assert all(l[x]==r[x]for x in ("cost","charge_seq","start_seq","realized"))
    assert stamp(a)==stamp(b) and a["raw_events"]==b["raw_events"]
    assert all(a[k]==b[k]for k in ("attacks","flow","timeline","resolutions","proposals","defense"))
    return None


def attach(r,spec):
    group=r["group"]
    b=branch(r,"A" if group=="practice" else "N")
    w=b["focal"]
    r.update(tick=w["tick"] if w else None,feedback=feature("F",w["feedback"]) if w else None,
             energy=band_of_energy(w["view"]) if w else None,S=feature("S",w["view"]) if w else None,
             known=bool(w and type(w["feedback"]) is bool),feedback_reason=w["feedback_reason"] if w else None,
             resources=balance(b,w,spec),native=w["native"] if w else None,paired={},first_difference={},
             outcomes={k:outcome(trace,group)for k,trace in r["arms"].items()})
    if w:
        r["source"]=next(z for z in b["resolutions"] if z["seq"]==w["own_result"])
        r["incoming"]=next(z for z in b["resolutions"] if z["seq"]==w["incoming_result"])
        assert r["source"]["result_seq"]<w["prefix_length"] and r["incoming"]["result_seq"]<w["prefix_length"]
    else:
        r["no_opportunity"]=dict(calls=len(b["windows"]),in_band=sum(z["in_band"] for z in b["windows"]),
            reasons=Counter(z["gate"] or "exchange_missing" for z in b["windows"] if z["in_band"]))
    for pair in ("A-B",) if group=="practice" else PAIRS:
        l,h=pair.split("-")
        a,c=branch(r,l),branch(r,h)
        first=r["first_difference"][pair]=same_until_decision(a,c)
        cuts=r["paired"][pair]={}
        for cut in CUTS[group]:
            x,y=metrics(r,l,cut),metrics(r,h,cut)
            if x is None or y is None:
                if not w and cut!="whole" and first is None and group=="short":
                    assert a["events"]==c["events"] and a["terminal"]==c["terminal"]
                    delta=dict.fromkeys(METRICS,0)
                else:delta=None
            else:
                delta={k:round(x[k]-y[k],8)for k in METRICS}
            cuts[cut]=delta
    if group=="practice":
        why=None
        if not w:why="no_opportunity"
        elif not r["known"]:why="unknown"
        elif any(branch(r,l)["focal"]["realized"]!=v for l,v in zip("AB",("jab","cross"))):why="not_committed"
        elif r["paired"]["A-B"]["24"] is None:why="truncated"
        r.update(excluded=why,sample=None)
        if not why:
            delta=100*r["paired"]["A-B"]["24"]["score"]
            assert abs(round(delta)-delta)<1e-6 and r["first_difference"]["A-B"]
            r["sample"]=dict(id=r["id"],learner=r["learner"],opponent=r["opponent"],F=r["feedback"],
                             S=r["S"],delta_cp=round(delta))
    r["status"]="complete"


def small(r):
    row={k:v for k,v in r.items()if k not in ("arms","identity","controls")}
    row["arms"]={label:{k:b[k]for k in ("windows","ticks","win","end")} for label,b in r["arms"].items()}
    return row


def coverage(rows):
    selected=[r for r in rows if r["tick"] is not None]
    known=[r for r in selected if r["known"]]
    result=dict(n=len(rows),eligible=len(selected),known=len(known),unknown=len(selected)-len(known),
                no_choice=len(rows)-len(selected),feedback=Counter(r["feedback"] or "unknown" for r in selected),
                energy=Counter(r["energy"] for r in selected),why=Counter(r["feedback_reason"]for r in selected),
                same_tick_incoming=sum(r["tick"]==r["incoming"]["tick"] for r in selected),
                same_tick_own=sum(r["tick"]==r["source"]["tick"] for r in selected))
    if rows and rows[0]["group"]=="practice":
        result.update(valid=sum(bool(x["sample"])for x in rows),missing=Counter(x["excluded"]for x in rows if x["excluded"]))
    elif rows:
        result.update(F_actions=Counter(r["requests"]["F"] or "abstain"for r in selected),
            S_actions=Counter(r["requests"]["S"] or "abstain"for r in selected),
            FS_different=sum(bool(r["first_difference"]["F-S"])for r in selected))
    return result


def describe(rows):
    out=coverage(rows)
    for k in ("band","energy","learner","opponent","feedback"):
        out[k+"_groups"]={v:coverage([r for r in rows if str(r[k])==v])
               for v in sorted({str(r[k])for r in rows if r[k] is not None})}
    return out


def gate(rows,data):
    if len(rows)!=48:return dict(proceed=False,complete=False)
    m=data["contrasts"]["48"]
    verified=[m[k]for k in ("F-A","F-B","F-N","F-S")]
    exposed=Counter(r["band"][0]for r in rows if r["tick"] is not None)
    tests=dict(bands=all(exposed[b]>=10 for b in (24,64)),
          both={"jab","cross"}<={r["requests"]["F"]for r in rows},
          different=any(r["first_difference"]["F-S"] for r in rows),
          positive=all(x["mean"] is not None and x["mean"]>0 for x in verified),safe=all(x["safety"]for x in verified))
    return dict(proceed=all(tests.values()),complete=True,checks=tests)
