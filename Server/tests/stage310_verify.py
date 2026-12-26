"""Independent exact-state readback. Only Python stdlib and sealed data readers.

Replays no simulation, uses neither discovery code nor cached policy scores.
A state, not a continuation, is the unit of weighting and resampling.
"""
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
import json
from math import isclose, sqrt
from pathlib import Path
import random
from statistics import mean, pstdev, variance
import sys

if __package__:
    from . import stage37_verify as prior
    from . import stage39_verify as exchange
else:
    import stage37_verify as prior
    import stage39_verify as exchange


CUTS=("24","48")
HALVES=("discovery","confirmation")
PAIRS=("state-jab","state-cross","state-global","global-jab","global-cross","cross-jab")
SEED=31001220
ARMS={"A":"jab","B":"cross"}
FIELDS=("tick own target prefix_length prefix state rng key_hash index previous deadline native "
        "view pool slots legal eligible gate conditions applied order stance initiative posture phase "
        "recovery forced_until own_result incoming_result feedback feedback_reason actor_observation").split()


def _hash(x):
    return sha256(json.dumps(x,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def _mean(values):
    return round(mean(values),8) if values else None


def _index(rows,key):
    result={r[key]:r for r in rows}
    assert len(result)==len(rows),("duplicate",key)
    return result


def _address(*args):
    return sha256(("ARENA|3.10|exact|v1|"+"|".join(map(str,args))).encode("ascii")).hexdigest()


def _selection(p,audit):
    # Reconstruct the constrained first feasible tuple. No prior reward,
    # random roll or event result is used to order a candidate.
    by_id=_index(p["selection"],"id")
    assert len(by_id)==62 and set(by_id)==set(audit["eligible"])==set(audit["pairs"])
    ordered=sorted(by_id,key=lambda k:_address("rank",k))
    assert list(by_id)==ordered
    for k,item in by_id.items():
        old=audit["pairs"][k]
        assert item["rank"]==_address("rank",k)
        assert all(item[f]==old[f] for f in ("side","learner","opponent"))
        assert item["band"]==old["band"][0]
    def search(i,prefix):
        if i==6:return prefix
        available=[k for k in ordered if by_id[k]["learner"]==f"H{i}"]
        for trio in combinations(available,3):
            if sum(by_id[k]["side"]=="a" for k in trio)!=1+i%2:continue
            if sum(by_id[k]["band"]==24 for k in trio)!=2-i%2:continue
            new=prefix+trio
            if len({by_id[k]["opponent"] for k in new})<len(new):continue
            if max(Counter(by_id[k]["role"]for k in new).values())>6:continue
            found=search(i+1,new)
            if found is not None:return found
        return None
    chosen=search(0,())
    assert chosen==tuple(s["id"]for s in p["inputs"])
    assert set(chosen)=={k for k in ordered if by_id[k]["selected"]}
    assert sorted(Counter(s["opponent_role"]for s in p["inputs"]).values())==[6,6,6]
    for s in p["inputs"]:
        w=audit["pairs"][s["id"]]
        assert all(w[k]==s[k]for k in ("input","own","learner","opponent","side","band","tick","prefix"))
        assert w["state"]==s["state_digest"] and w["target"]==s["enemy"]
        assert s["opponent_role"]==by_id[s["id"]]["role"]


def _plan(p):
    assert p["bootstrap_seed"]==SEED
    states=_index(p["inputs"],"id")
    assert len(states)==18 and len(_index(p["inputs"],"input"))==18
    assert Counter(s["learner"]for s in states.values())=={f"H{i}":3 for i in range(6)}
    assert Counter(tuple(s["band"])for s in states.values())=={(24,55):9,(64,95):9}
    assert len({s["opponent"] for s in states.values()})>=6
    for s in states.values():
        native=s["initial"]
        assert s["input"]==_hash(native) and native["mode"]=="one_v_one"
        assert native["seed_fingerprint"]==s["seed"] and native["battle_uuid"]==s["battle"]
        assert s["band"][0]<=s["tick"]<=s["band"][1]
        assert s["execution_horizon"]>=s["tick"]+49
        assert {a["combatant_id"] for a in native["participants"]}=={s["own"],s["enemy"]}
    items=p["schedule"]
    assert len(items)==180
    schedule=_index(items,"id")
    _index(items,"label")
    assert all(x["label"] not in {s["seed"] for s in states.values()}for x in items)
    assert Counter((x["state"],x["split"]) for x in items)=={(k,h):5 for k in states for h in HALVES}
    expected=[(k,h,i)for h in HALVES for k in states for i in range(5)]
    for item,(k,h,i) in zip(items,expected,strict=True):
        assert (item["state"],item["split"],item["index"])==(k,h,i)
        assert item["id"]==f"{k}:{h[0]}{i}" and item["label"]==_address("future",k,h,i)[:16]
    controls={x for s in p["probes"]for x in s["labels"]}
    assert len(controls)==4 and not controls.intersection(x["label"]for x in items)
    return states,schedule


def _check_choice(spec,b,rows,action,checked):
    own=spec["own"]
    enemy=spec["enemy"]
    hero=next(h for h in spec["initial"]["participants"]if h["combatant_id"]==own)
    charges=_index(rows["flow"],"seq")
    attacks=_index(rows["attacks"],"seq")
    clocks=_index(rows["cadence"],"seq")
    observed=exchange._observations(b,attacks,checked)
    enrolled=None
    linked=set()
    for w in b["windows"]:
        tick,edge=w["tick"],w["prefix_length"]
        assert w["own"]==own and w["target"]==enemy
        pool=prior._pool(hero["primary_role"],w["sta"],w["cap"])
        assert w["cap"]==hero["stamina_base"] and w["pool"]==pool
        assert w["slots"]==prior._slots(pool,w["previous"])
        assert w["legal"]==list(dict.fromkeys(x for x in pool if prior.COST[x]<=w["sta"]))
        ix=0
        if len(pool)>1:
            raw=bytes.fromhex(w["key_hash"])
            if enrolled is None:
                # The original proposal and all earlier queries were frozen.
                assert raw==prior._hash(spec["seed"],spec["battle"],tick,own,enemy,w["deadline"],w["previous"] or "")
            ix=int.from_bytes(raw[:8],"big")%len(pool)
        assert ix==w["index"]
        if not w["injuries"]:assert w["native"]==w["slots"][ix]
        assert w["native_index_calls"]==1 and w["rng_stable"]
        assert w["gate"]==prior._reason(w,["jab","cross"]) and w["eligible"]==(w["gate"] is None)
        assert w["conditions"]["injured"]==bool(w["injuries"])
        assert w["conditions"]["clear"]==(not(w["guard"] or w["parry"] is not None or tick<w["dodge"]))
        assert w["conditions"]["range"]==(w["distance"]<=w["reach"])
        mine=exchange._latest(observed,own,enemy,edge)
        incoming=exchange._latest(observed,enemy,own,edge)
        assert (w["own_result"],w["incoming_result"])==((mine and mine["seq"]),(incoming and incoming["seq"]))
        flag,why=exchange._visible(mine,own,enemy,tick,edge)
        assert (flag,why)==(w["feedback"],w["feedback_reason"])
        both=mine is not None and incoming is not None
        assert both==w["exchanged"] and w["in_band"]==(spec["band"][0]<=tick<=spec["band"][1])
        offered=enrolled is None and w["in_band"] and both and w["eligible"]
        assert w["applied"]==offered
        if offered:
            assert tick==spec["tick"] and flag is not None
            assert w["prefix"]==spec["prefix"] and w["state"]==spec["state_digest"]
            assert set(ARMS.values())<=set(w["legal"]) & set(w["slots"])
            assert w["request"]==w["selected"]==w["realized"]==action
            assert w["view"]==dict(sta=w["sta"],cap=w["cap"])
            assert w["actor_observation"]["feedback"] is flag
            assert w["deadline"]<=tick and w["recovery"]<=tick
            enrolled=w
        else:
            assert w["request"] is None and w["selected"]==w["native"]
            checked["native_other_calls"]+=1
        if w["realized"] is None:
            assert not offered and w["start_seq"] is None and w["charge_seq"] is None and not w["cost"]
            continue
        a=attacks[w["start_seq"]]
        cost=charges[w["charge_seq"]]
        name=w["realized"]
        assert w["selected"]==name==a["variant"] and a["type"]=="ordinary"
        assert a["actor"]==cost["actor"]==own and a["target"]==enemy
        assert a["start"]==cost["tick"]==tick and a["due"]==tick+prior.LAGS[name]
        assert edge<=cost["seq"]==a["charge_seq"]<a["seq"] and w["sta"]==cost["before"]
        assert cost["reason"]=="basic_attack_"+name and isclose(-cost["delta"],prior.COST[name])
        assert w["cost"]==a["cost"]==prior.COST[name] and a["seq"] not in linked
        clock=clocks[a["seq"]]
        assert not clock["authorized"] and clock["interval"]==hero["basic_attack_interval_ticks"]
        assert clock["startup"]==prior.LAGS[name] and clock["variant"]==name
        linked.add(a["seq"])
    assert linked=={a["seq"]for a in attacks.values()if a["type"]=="ordinary"and a["actor"]==own}
    assert enrolled and enrolled==b["focal"]
    checked["paid_choices"]+=1
    return attacks[enrolled["start_seq"]]


def _cut(rows,own,focus,bound):
    """Use result sequence for comparisons, start sequence for follow-up costs."""
    edge,begin,end=bound
    y=prior._score(rows,own,edge,begin,end)
    completed=(focus["result_seq"] is not None and focus["result_seq"]>=edge
               and focus["result_tick"] is not None and focus["result_tick"]<=end)
    direct=focus["damage"] if completed else 0
    outcome=focus["outcome"] if completed else None
    y.update(direct=direct,direct_hp=focus["hp_loss"] if completed else 0,
        direct_paid=focus["cost"],direct_resolved=int(completed),direct_positive=int(direct>0),
        direct_hit=int(outcome=="hit"),direct_parried=int(outcome=="parried"),
        direct_block=int(outcome in ("block","perfect_block")),
        direct_dodge=int(completed and focus["result_kind"]=="DODGE"),
        direct_miss=int(completed and focus["result_kind"]=="MISS"),
        follow_outgoing=y["outgoing"]-direct,follow_score=round(y["score"]-direct,8),
        follow_starts=y["starts"]-1)
    assert y["starts"]>=1 and y["follow_outgoing"]>=0
    return y


def _branch(spec,b,p,action,checked):
    assert b["input"]==spec["input"] and b["own"]==spec["own"]
    assert b["execution_horizon"]==spec["execution_horizon"]
    rows={k:[dict(zip(p["columns"][k],x,strict=True))for x in b[k]]
          for k in ("attacks","flow","proposals","cadence","timeline")}
    focal=_check_choice(spec,b,rows,action,checked)
    assert b["timeline"][-1][0]==b["ticks"]-int(b["end"]=="time_limit")
    if b["end"]=="time_limit":
        assert b["win"] is None and b["ticks"]==spec["execution_horizon"]
    else:
        assert b["end"]=="elimination" and min(b["final_hp"].values())==0
        assert (b["final_hp"][b["own"]]>0)==bool(b["win"])
    hp={a["combatant_id"]:a["starting_hp"]for a in spec["initial"]["participants"]}
    for a in sorted((x for x in rows["attacks"] if x["result_seq"] is not None),key=lambda q:q["result_seq"]):
        assert a["hp_loss"]==min(a["damage"],hp[a["target"]])
        hp[a["target"]]-=a["hp_loss"]
    assert hp==b["final_hp"] and b["stalls"]==0
    assert b["false_reactions"]==b["ledger"]["false_reactions"]
    w=b["focal"]
    assert b["displaced"]==int(bool(w["guard"] or w["parry"] is not None or w["tick"]<w["dodge"]))
    result={}
    for cut in CUTS:
        bounds=prior._bounds(cut,b)
        assert bounds is not None,("incomplete",spec["id"],cut)
        y=_cut(rows,b["own"],focal,bounds)
        y.update(ticks=b["ticks"],duration_ticks=len(b["timeline"]),displaced=b["displaced"],
            false_reactions=b["false_reactions"],stalls=b["stalls"])
        result[cut]=y
    return dict(cuts=result,win=b["win"],terminal=b["end"],outcome=focal["outcome"])


def _anchor(b):
    w=b["focal"]
    return _hash(dict(actor_order=b["order"],initial_rng=b["rng"]["initial"],window={k:w[k]for k in FIELDS}))


def _pair(r,item,s,p,anchors,checked):
    assert all(r[k]==item[k]for k in ("id","state","label","split"))
    assert set(r["arms"])==set(ARMS)
    a,b=(r["arms"][k]for k in "AB")
    assert prior._same_state(a,b)
    for branch in (a,b):
        assert branch["random"]["label"]==item["label"]
        signature=_anchor(branch)
        assert signature==anchors.setdefault(s["id"],signature)
    values={name:_branch(s,r["arms"][k],p,name,checked)for k,name in ARMS.items()}
    checked["paired"]+=1
    return dict(id=item["id"],state=s["id"],split=item["split"],label=item["label"],arms=values)


def _avg_rows(rows):
    assert rows
    return {f:_mean([r[f]for r in rows])for f in rows[0]}


def _delta(a,b):
    return {k:round(a[k]-b[k],8)for k in a}


def _sign(x):
    return int(x>0)-int(x<0)


def _leader(value):
    return "cross" if value>0 else "jab"


def _values(group,cut):
    return [_delta(x["arms"]["cross"]["cuts"][cut],x["arms"]["jab"]["cuts"][cut])for x in group]


def _choose(groups):
    # Centipoints preserve exact ties. No confirmation labels enter this call.
    values={}
    for sid,rows in groups.items():
        assert rows and all(r["split"]=="discovery"for r in rows)
        scores=[d["score"]for d in _values(rows,"24")]
        assert all(isclose(100*x,round(100*x),abs_tol=1.e-6)for x in scores)
        values[sid]=Fraction(sum(round(100*x)for x in scores),len(scores))
    return {"states":{sid:_leader(x)for sid,x in values.items()},"global":_leader(sum(values.values()))}


def _state(s,rows,choices):
    sid=s["id"]
    choice=choices["states"].get(sid)
    out=dict(learner=s["learner"],opponent=s["opponent"],n=len(rows),side=s["side"],band=s["band"],
             id=sid,choice=choice,ids=[x["id"] for x in rows],cuts={},arms={})
    for cut in CUTS:
        differences=_values(rows,cut)
        scores=[d["score"] for d in differences]
        gain=_mean(scores)
        out["cuts"][cut]=dict(mean=gain,total=round(sum(scores),8),min=min(scores),max=max(scores),
            sd=round(pstdev(scores),8),sign=_sign(gain),positive=sum(x>0 for x in scores),
            negative=sum(x<0 for x in scores),tied=scores.count(0),values=scores,
            direct_mean=_mean([d["direct"]for d in differences]),follow_mean=_mean([d["follow_score"]for d in differences]))
        assert isclose(out["cuts"][cut]["direct_mean"]+out["cuts"][cut]["follow_mean"],gain,abs_tol=2e-8)
        out["arms"][cut]={name:_avg_rows([r["arms"][name]["cuts"][cut]for r in rows])for name in ARMS.values()}
    return out


def _variation(states,cut):
    # Population decomposition on observed continuation draws, plus an
    # estimate correcting the variance of state means for finite draws.
    means=[s["cuts"][cut]["mean"]for s in states]
    vectors=[s["cuts"][cut]["values"]for s in states]
    within=mean(pstdev(xs)**2 for xs in vectors)
    between=pstdev(means)**2
    noise=mean(variance(xs)/len(xs) for xs in vectors) if all(len(x)>1 for x in vectors) else None
    adjusted=variance(means)-noise if noise is not None and len(means)>1 else None
    return dict(within_variance=round(within,8),between_observed_variance=round(between,8),
                between_observed_sd=round(sqrt(between),8),within_rms_sd=round(sqrt(within),8),
                total_variance=round(within+between,8),
                state_mean_noise=round(noise,8)if noise is not None else None,
                between_adjusted_untruncated=round(adjusted,8)if adjusted is not None else None,
                both_signs=sum(min(xs)<0<max(xs)for xs in vectors))


def _weights(states):
    rng=random.Random(SEED)
    a=sorted({s["learner"]for s in states})
    b=sorted({s["opponent"]for s in states})
    result=[]
    for _ in range(2500):
        ha=Counter(rng.choices(a,k=len(a)))
        hb=Counter(rng.choices(b,k=len(b)))
        w=[ha[s["learner"]]*hb[s["opponent"]] for s in states]
        if sum(w):result.append(w)
    return result


def _participants(states,values,key):
    names=sorted({s[key]for s in states})
    combined=list(zip(states,values,strict=True))
    inside={k:_mean([x for s,x in combined if s[key]==k])for k in names}
    omit={k:_mean([x for s,x in combined if s[key]!=k])for k in names}
    count={k:dict(states=sum(s[key]==k for s in states),pairs=sum(s["n"] for s in states if s[key]==k))
           for k in names}
    return inside,omit,count


def _action(key,state,choices):
    if key=="state":return choices["states"][state["id"]]
    if key=="global":return choices["global"]
    assert key in ARMS.values()
    return key


def _contrast(states,groups,choices,pair,cut,weights):
    left,right=pair.split("-")
    differences=[]
    denominators=[]
    duration=[]
    losses=[]
    wins=[]
    for s in states:
        l,r=(_action(k,s,choices)for k in (left,right))
        differences.append(_delta(s["arms"][cut][l],s["arms"][cut][r]))
        if l!=r:denominators.append(s["id"])
        ratios=[]
        for trial in groups[s["id"]]:
            a,b=(trial["arms"][k]for k in (l,r))
            if a["win"]==1 and b["win"]!=1:wins.append(trial["id"])
            if b["win"]==1 and a["win"]!=1:losses.append(trial["id"])
            ratios.append(a["cuts"][cut]["ticks"]/max(1,b["cuts"][cut]["ticks"])-1)
        duration.append(mean(ratios))
    scores=[d["score"] for d in differences]
    means=_avg_rows(differences)
    by_hero,omit_hero,hero_n=_participants(states,scores,"learner")
    by_enemy,omit_enemy,enemy_n=_participants(states,scores,"opponent")
    draws=sorted(sum(w*x for w,x in zip(ws,scores))/sum(ws)for ws in weights)
    limits=[round(draws[round((len(draws)-1)*q)],8)for q in (.025,.975)] if draws else None
    checks=dict(offense=means["outgoing"]>=-1,extra_active_sta=means["dodge_sta"]<=12,
        duration=mean(duration)<=.05,no_lost_win=not losses,no_displacement=means["displaced"]<=0,
        no_false=means["false_reactions"]<=0,stalls=means["stalls"]<=0)
    return dict(n=len(states),pairs=sum(s["n"]for s in states),total=round(sum(scores),8),
        mean=means["score"],means=means,by_learner=by_hero,by_opponent=by_enemy,
        learner_counts=hero_n,opponent_counts=enemy_n,loo=omit_hero,loo_opponent=omit_enemy,
        by_state={s["id"]:d for s,d in zip(states,scores,strict=True)},
        ci95=limits,boot=len(draws),disagreement_n=len(denominators),disagreements=denominators,
        disagreement_pairs=sum(s["n"]for s in states if s["id"]in denominators),
        better=sum(x>0 for x in scores),tied=scores.count(0),worse=sum(x<0 for x in scores),
        improved=sum(x>0 for x in by_hero.values()),safety=all(checks.values()),checks=checks,
        lost_wins=losses,added_wins=wins,relative_duration=round(mean(duration),8))


def _stability(states,base,cut,initial):
    result={k:[] for k in ("repeat","reverse","discovery_tie","confirmation_tie","both_tie")}
    for s in states:
        sid=s["id"]
        a,b=base[sid]["cuts"][initial]["sign"],s["cuts"][cut]["sign"]
        name=("both_tie" if a==b==0 else "discovery_tie" if a==0 else "confirmation_tie" if b==0
              else "repeat" if a==b else "reverse")
        result[name].append(sid)
    return dict({k:len(v)for k,v in result.items()},ids=result)


def _split(inputs,groups,choices,base=None):
    rows=[_state(s,groups[k],choices)for k,s in inputs.items() if groups.get(k)]
    ids={s["id"]:s for s in rows}
    missing={k:5-len(groups.get(k,[])) for k in inputs if len(groups.get(k,[]))!=5}
    output=dict(n=len(rows),pairs=sum(s["n"]for s in rows),missing=missing,states=ids,
                counts=Counter(s["choice"]for s in rows if s["choice"]is not None),
                disagreements=[s["id"]for s in rows if s["choice"] and s["choice"]!=choices["global"]],
                variation={},totals={},contrasts={},stability={},same_horizon_stability={})
    if not rows:return output
    weights=_weights(rows)
    for cut in CUTS:
        output["variation"][cut]=_variation(rows,cut)
        if base:
            output["stability"][cut]=_stability(rows,base,cut,"24")
            output["same_horizon_stability"][cut]=_stability(rows,base,cut,cut)
        named=("jab","cross","state","global") if choices.get("global") else ("jab","cross")
        output["totals"][cut]={name:_avg_rows([s["arms"][cut][_action(name,s,choices)]for s in rows])
                                  for name in named}
        output["contrasts"][cut]={pair:_contrast(rows,groups,choices,pair,cut,weights)
             for pair in PAIRS if all(x in named for x in pair.split("-"))}
    return output


def _gate(a,b):
    complete=all(part["n"]==18 and part["pairs"]==90 and not part["missing"]for part in (a,b))
    if not complete:return dict(proceed=False,checks=dict(complete=False),improved=None)
    keys=("state-jab","state-cross","state-global")
    p=b["contrasts"]
    primary=[p["24"][k] for k in keys]
    count=p["24"]["state-global"]["improved"]
    required=dict(complete=complete,both=all(a["counts"].get(name,0)>0 for name in ARMS.values()),
        gain=all(x["mean"]>=1 for x in primary),lower=all(x["ci95"] and x["ci95"][0]>0 for x in primary),
        learners=count>=4,persistent=all(p["48"][k]["mean"]>0 for k in keys),
        safety=all(p[c][k]["safety"]for c in CUTS for k in keys))
    return dict(proceed=all(required.values()),checks=required,improved=count)


def verify(e):
    if not __debug__:raise ValueError("assertions required")
    p=e["protocol"]
    assert _hash(p)==e["protocol_sha256"]
    states,schedule=_plan(p)
    assert _hash(e["audit"])==p["audit_sha256"]
    _selection(p,e["audit"])
    checked=Counter(states=len(states),scheduled=len(schedule))
    anchors={}
    grouped={part:defaultdict(list)for part in HALVES}
    records=_index([r for r in e["records"] if r.get("status","complete")=="complete"],"id")
    assert set(records)<=set(schedule)
    assert list(records)==[k for k in schedule if k in records]
    for key,item in schedule.items():
        if key not in records:continue
        sid=item["state"]
        row=_pair(records[key],item,states[sid],p,anchors,checked)
        grouped[item["split"]][sid].append(row)
    disc,conf=(grouped[h] for h in HALVES)
    decided=all(len(disc.get(k,()))==5 for k in states)
    choices=_choose(disc)if decided else {"states":{},"global":None}
    if decided:
        assert choices==e["choices"] and _hash(choices)==e["choices_sha256"]
    else:
        assert not conf and not e.get("choices")
    discovery=_split(states,disc,choices)
    confirmation=_split(states,conf,choices,discovery["states"])
    return dict(checked=dict(checked),choices=choices,choices_sha256=_hash(choices)if decided else None,
                discovery=discovery,confirmation=confirmation,gate=_gate(discovery,confirmation))


if __name__=="__main__":
    print(json.dumps(verify(json.loads(Path(sys.argv[1]).read_bytes())),sort_keys=True,ensure_ascii=False))
