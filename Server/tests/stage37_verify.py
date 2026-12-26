"""Independent Stage 3.7 recount. Standard library only, no game or learner imports.

Run with python -B -X utf8 tests/stage37_verify.py <learning_evidence.json>.
Branch-local sequence numbers are used for boundaries and payments only.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
import random
from statistics import mean
import sys


COST = {"jab":6, "cross":7, "hook":8, "heavy":10, "tired_light":4}
LAGS = {"jab":1, "cross":2, "hook":4, "heavy":4, "tired_light":2}
CUTS = {"practice":("24","whole"), "short":("24","48","whole"), "full":("whole",)}
PAIRS = ("C-N","G-N","P-N","G-C","P-C","P-G")
SEED = 37001220
STAMP = ("events","terminal","ticks","end","rng","event_count")


def _digest(obj):
    raw=json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    return sha256(raw.encode("utf8")).hexdigest()


def _index(rows,field):
    result={x[field]:x for x in rows}
    assert len(result)==len(rows), ("duplicate",field)
    return result


def _cell(w,bins):
    sta,cap=w["view"]["sta"],w["view"]["cap"]
    assert 0<=sta<=cap and cap>0 and bins in (1,2)
    return "all" if bins==1 else ("high" if sta/cap>=.8 else "low")


def _prediction(model,hero,cell,label):
    pooled=model["pooled"]
    total,points=pooled[cell]
    n,q=total,points
    source="pooled"
    if label=="C":
        n=sum(m[0] for m in pooled.values())
        q=sum(m[1] for m in pooled.values())
        source="constant"
    if label=="P":
        own,personal=model["personal"][hero][cell]
        if own>=8:
            n,q=own,personal
            source="personal"
        else:
            source="shared_fallback"
    action=None
    numerator=denominator=None
    if n<8:
        source="insufficient"
    else:
        numerator,denominator=(q*total+8*points,(n+8)*total) if source=="personal" else (q,n)
        if numerator:
            action=model["pair"][int(numerator<0)]
        else:
            source="tie"
    return dict(action=action,reason=source,n=n,sum_cp=q,numerator=numerator,denominator=denominator)


def _checkpoint(m):
    return dict(model=deepcopy(m),sha256=_digest(m),
                predictions={h:{c:{l:_prediction(m,h,c,l) for l in "CGP"} for c in m["pooled"]}
                             for h in m["personal"]})


def _remove_one(m,log):
    # Drop the earliest largest absolute signed sample from the actual source
    # of each preference, updating both totals before reapplying shrinkage.
    result={}
    for hero,table in m["personal"].items():
        result[hero]={}
        for cell,(n,_) in table.items():
            dest=result[hero][cell]={}
            for label in "CGP":
                pool=[s for s in log if label=="C" or (s["cell"]==cell and
                      (label!="P" or n<8 or s["learner"]==hero))]
                strongest=max(pool,key=lambda s:abs(s["delta_cp"]),default=None)
                other=deepcopy(m)
                if strongest:
                    for part in (other["pooled"],other["personal"][strongest["learner"]]):
                        z=part[strongest["cell"]]
                        z[0]-=1
                        z[1]-=strongest["delta_cp"]
                before=_prediction(m,hero,cell,label)["action"]
                after=_prediction(other,hero,cell,label)["action"]
                dest[label]=dict(removed=strongest["id"] if strongest else None,before=before,after=after,
                                 changed=before!=after)
    return result


def _rebuild(plan,log,heroes):
    bins=plan["bins"]
    assert bins in (1,2) and len(set(plan["pair"]))==len(plan["pair"])==2 and set(plan["pair"])<=set(COST)
    cells=("all",) if bins==1 else ("low","high")
    pooled={k:[0,0] for k in cells}
    m=dict(schema="stage37_ordinary_v1",pair=plan["pair"],bins=bins,pooled=pooled,
           personal={k:deepcopy(pooled) for k in sorted(heroes)})
    _index(log,"id")
    empty=_checkpoint(m)
    mid=empty
    history=[]
    for i,sample in enumerate(log,1):
        cell=sample["cell"]
        local=m["personal"][sample["learner"]][cell]
        for pair in (local,pooled[cell]):
            pair[0]+=1
            pair[1]+=sample["delta_cp"]
        history.append(dict(sample,pooled=pooled[cell][:],personal=local[:],sha256=_digest(m)))
        if i==len(log)//2:
            mid=_checkpoint(m)
    return dict(empty=empty,intermediate=mid,final=_checkpoint(m),history=history,sensitivity=_remove_one(m,log))


def _specs(plan):
    cases=plan["inputs"]
    _index(cases,"id")
    for field in ("input","seed","battle"):
        _index(cases,field)
    per_group={g:[] for g in CUTS}
    builds={}
    rivals=defaultdict(set)
    students=defaultdict(set)
    heroes={}
    opponent_ids={}
    for spec in cases:
        state=spec["initial"]
        assert _digest(state)==spec["input"]
        assert state["seed_fingerprint"]==spec["seed"] and state["battle_uuid"]==spec["battle"]
        assert state["mode"]=="one_v_one" and len(state["participants"])==2
        own,enemy=sorted(state["participants"],key=lambda p:p["combatant_id"]!=spec["own"])
        assert (own["combatant_id"],enemy["combatant_id"])==(spec["own"],spec["enemy"])
        assert own["team_id"]==spec["side"] and own["primary_role"]==spec["role"]
        group=spec["group"]
        assert spec["execution_horizon"]=={"practice":56,"short":96,"full":1200}[group]
        per_group[group].append(spec)
        student=spec["learner"]
        students[group].add(student)
        rivals[group].add(enemy["hero_id"])
        assert opponent_ids.setdefault(spec["opponent"],enemy["hero_id"])==enemy["hero_id"]
        assert heroes.setdefault(student,own["hero_id"])==own["hero_id"]
        # Side-dependent IDs and spawn coordinates are not part of an effective build.
        frozen={k:v for k,v in own.items() if k not in ("combatant_id","team_id")
                and not k.startswith("spawn_")}
        assert builds.setdefault(student,frozen)==frozen
    assert len(set(heroes.values()))==len(heroes)>=6
    assert len(set(opponent_ids.values()))==len(opponent_ids)
    for group,planned in per_group.items():
        sides=Counter((s["learner"],s["side"]) for s in planned)
        assert len(sides)==2*len(heroes) and len(set(sides.values()))==1
        assert len({(s["role"],s["opponent_role"]) for s in planned})==9
        if group=="full":assert len(planned)==len({(s["learner"],s["opponent"]) for s in planned})==12
    assert sum(map(len,rivals.values()))==len(set.union(*rivals.values()))
    assert not set.union(*rivals.values()).intersection(heroes.values())
    assert len({tuple(sorted(x)) for x in students.values()})==1
    assert sorted(Counter(v["primary_role"] for v in builds.values()).values())==[2,2,2]
    return per_group,set(heroes)


def _hash(*args):
    return sha256("|".join(map(str,args)).encode()).digest()


def _roll(key):
    return int.from_bytes(key[:8],"big")/2**64


def _keys(rows,spec,b,checked):
    seed,uid=spec["seed"],spec["battle"]
    for shot in rows["attacks"]:
        if shot["hit_key"] is None:continue
        family="counter" if shot["type"]=="counter" else "basic"
        k=_hash(seed,uid,shot["result_tick"],shot["actor"],shot["target"],"basic",family,"","hit")
        assert k.hex()==shot["hit_key"] and round(_roll(k),12)==shot["hit_roll"]
        checked["hit_keys"]+=1
    for z in rows["zones"]:
        key=b["counter_sources"].get(str(z["seq"]),z["seq"])
        k=_hash(seed,uid,z["tick"],z["source"],z["target"],key,z["variant"],"hit_location")
        assert k.hex()==z["key"] and isclose(_roll(k),z["roll"],abs_tol=1e-10)
        checked["zone_keys"]+=1
    for d in rows["draws"]:
        k=_hash(seed,d["actor"],d["seq"],"parry")
        assert (k.hex(),_roll(k),_roll(k[8:]))==(d["parry_key"],d["roll"],d["timing_roll"])
        checked["parry_keys"]+=1
    for d in rows["chains"]:
        if not d["key"]:continue
        k=_hash(seed,d["actor"],d["previous_seq"],"chain")
        assert d["available"] and d["key"]==k.hex() and d["roll"]==_roll(k)
        offer=d["candidates"][int.from_bytes(k[8:16],"big")%len(d["candidates"])]
        assert d["selected"]==(offer if d["roll"]<d["willingness"] else None)
        checked["chain_keys"]+=1


def _pool(role,sta,cap):
    # Reconstruct the native weighted pool before any filtering or repeat rule.
    ratio=sta/max(cap,1)
    if ratio<.15:return ["tired_light"]
    if ratio<.35:return ["tired_light","jab","tired_light"]
    heavy=role.lower() in ("vanguard","tank","guardian")
    if ratio<.60:
        return ["hook","cross","jab","hook"] if heavy else ["jab","cross","hook","jab"]
    if heavy:return ["hook","heavy","cross","jab","heavy","hook"]
    if role.lower() in ("controller","support"):return ["jab","cross","jab","hook"]
    return ["jab","cross","hook","jab","cross","heavy"]


def _slots(pool,prev):
    return [pool[(i+1)%len(pool)] if v==prev and len(set(pool))>1 else v for i,v in enumerate(pool)]


def _reason(w,pair):
    legal=set(w["legal"])
    conditions=w["conditions"]
    checks=((w["native"] not in legal,"unavailable"),
            (w["native"]=="tired_light","exhaustion"),
            (len(legal)<2,"no_choice"),(not set(pair)<=legal,"not_in_pool"),
            (not set(pair)<=set(w["slots"]),"repeat"),(conditions["injured"],"injury"),
            (conditions["forced"],"forced"),(not conditions["planner"],"planner"),
            (not all(conditions[k] for k in ("ready","visible","line","range","clear")),"veto"))
    return next((reason for blocked,reason in checks if blocked),None)


def _windows(rows,b,spec,plan,checked):
    attacks=_index(rows["attacks"],"seq")
    flow=_index(rows["flow"],"seq")
    cadence=_index(rows["cadence"],"seq")
    own=spec["own"]
    student=next(x for x in spec["initial"]["participants"] if x["combatant_id"]==own)
    scheduled=set()
    first=None
    for w in b["windows"]:
        t=w["tick"]
        assert w["own"]==own and w["target"]==spec["enemy"]
        sta,cap=w["view"]["sta"],w["view"]["cap"]
        assert cap==student["stamina_base"] and 0<=sta<=cap
        pool=_pool(spec["role"],sta,cap)
        assert w["pool"]==pool
        assert w["legal"]==list(dict.fromkeys(x for x in pool if sta>=COST[x]))
        slots=_slots(pool,w["previous"])
        assert w["slots"]==slots
        index=0
        if len(pool)>1:
            raw=_hash(spec["seed"],spec["battle"],t,own,w["target"],w["deadline"],w["previous"] or "")
            assert w["key_hash"]==raw.hex()
            index=int.from_bytes(raw[:8],"big")%len(pool)
            checked["ordinary_keys"]+=1
        else:assert w["key_hash"] is None
        before=slots[index]
        assert w["index"]==index and w["repeat_input"]==pool[index]
        assert (w["sta"],w["cap"])==(sta,cap) and w["role"]==spec["role"]
        conditions=w["conditions"]
        assert conditions["injured"]==bool(w["injuries"])
        assert conditions["range"]==(w["distance"]<=w["reach"])
        assert conditions["clear"]==(not (w["guard"] or w["parry"] is not None or t<w["dodge"]))
        assert w["gate"]==_reason(w,plan["pair"])
        # Injury awareness can only downgrade a heavy/hook to jab. A reroute
        # vetoes this intervention; never count a tactical fallback as a pair.
        if before!=w["native"]:
            assert before in ("heavy","hook") and w["native"]=="jab" and conditions["injured"] and not w["eligible"]
        assert w["eligible"]==(w["gate"] is None)
        if w["eligible"]:
            assert set(plan["pair"])<=set(slots)&set(w["legal"]) and w["native"] in w["legal"]
            assert t>=w["deadline"]
            checked["supported"]+=1
        else:
            checked["refusals"]+=1
        group=spec["group"]
        enrolled=(w["eligible"] and (group=="full" or
                  (first is None and t<=(31 if group=="practice" else 47))))
        assert w["applied"]==enrolled
        if enrolled and first is None:first=w
        if not enrolled:assert w["selected"]==w["native"]
        p,=[p for p in rows["proposals"] if (p["tick"],p["actor"],p["target"])==(t,own,w["target"])
            and p["reason"] in ("ordinary","insufficient_sta","not_committed")
            and p["variant_if_chosen"]==w["selected"]]
        assert (p["reason"],p["start_seq_if_committed"])==(w["authorization"],w["start_seq"])
        if w["realized"] is None:
            assert w["start_seq"] is None and w["charge_seq"] is None and not w["cost"]
            checked["not_committed"]+=1
            continue
        shot,payment=attacks[w["start_seq"]],flow[w["charge_seq"]]
        variant=w["realized"]
        assert shot["seq"] not in scheduled
        scheduled.add(shot["seq"])
        assert shot["type"]=="ordinary" and shot["variant"]==w["selected"]==variant
        assert shot["actor"]==payment["actor"]==own and shot["target"]==w["target"]
        assert payment["tick"]==shot["start"]==t and shot["due"]==t+LAGS[variant]
        assert w["prefix_length"]<=payment["seq"]==shot["charge_seq"]<shot["seq"]
        assert payment["reason"]=="basic_attack_"+variant and isclose(payment["before"],sta,abs_tol=1e-7)
        assert shot["cost"]==w["cost"]==COST[variant] and isclose(-payment["delta"],COST[variant])
        clock=cadence[shot["seq"]]
        assert not clock["authorized"] and clock["variant"]==variant and clock["tick"]==t
        assert clock["startup"]==LAGS[variant] and clock["interval"]==student["basic_attack_interval_ticks"]
        checked["ordinary_commits"]+=1
    assert scheduled=={a["seq"] for a in rows["attacks"] if a["actor"]==own and a["type"]=="ordinary"}
    assert b["focal"]==first


def _bounds(cut,b):
    last=b["ticks"]-int(b["end"]=="time_limit")
    if cut=="whole":return 0,0,last
    w=b["focal"]
    if w is None:return None
    target=w["tick"]+int(cut)
    if target>last and b["end"]!="elimination":return None
    return w["prefix_length"],w["tick"],min(target,last)


def _score(rows,own,edge,start,end):
    starts=[a for a in rows["attacks"] if a["actor"]==own and a["seq"]>=edge and a["start"]<=end]
    impact=[a for a in rows["attacks"] if a["result_seq"] is not None and a["result_seq"]>=edge
            and a["result_tick"] is not None and a["result_tick"]<=end]
    outgoing=[a for a in impact if a["actor"]==own]
    incoming=[a for a in impact if a["target"]==own]
    flow=[f for f in rows["flow"] if f["actor"]==own and f["seq"]>=edge and f["tick"]<=end]
    sent=sum(a["damage"] for a in outgoing)
    taken=sum(a["damage"] for a in incoming)
    dealt=sum(a["hp_loss"] for a in outgoing)
    lost=sum(a["hp_loss"] for a in incoming)
    dodge=sum(-f["delta"] for f in flow if f["reason"]=="dodge_attempt")
    denied=sum(x["actor"]==own and x["reason"]=="insufficient_sta" and start<=x["tick"]<=end
               for x in rows["proposals"])
    return dict(outgoing=sent,incoming=taken,hp_lost=lost,hp_dealt=dealt,score=round(sent-taken-.02*dodge,8),
        hp_margin=dealt-lost,margin=sent-taken,dodge_sta=round(dodge,8),starts=len(starts),denied=denied,
        spent=round(sum(-min(0,q["delta"]) for q in flow),8),regen=round(sum(max(0,q["delta"]) for q in flow),8),
        guards=sum(f["reason"]=="guard_enter" for f in flow),chain_sta=sum(a["cost"] for a in starts if a["type"]=="chain"),
        blocks=sum(a["outcome"]=="block" for a in incoming),perfect=sum(a["outcome"]=="perfect_block" for a in incoming),
        parries=sum(a["outcome"]=="parried" for a in incoming),counters=sum(a["type"]=="counter" for a in starts),
        interrupted=sum(a["outcome"] in ("interrupted","prior_ko","target_left_contact") for a in outgoing),
        unresolved_starts=sum(a["result_tick"] is None or a["result_tick"]>end for a in starts))


def _physical(spec,b,plan,checked):
    own=spec["own"]
    assert b["input"]==spec["input"] and b["own"]==own
    assert b["execution_horizon"]==spec["execution_horizon"] and b["pair"]==plan["pair"]
    rows={k:[dict(zip(plan["columns"][k],x,strict=True)) for x in b[k]]
          for k in ("attacks","flow","proposals","timeline","cadence","zones","draws","chains")}
    _keys(rows,spec,b,checked)
    _windows(rows,b,spec,plan,checked)
    if b["end"]=="time_limit":
        assert b["ticks"]==spec["execution_horizon"] and b["timeline"][-1][0]==b["ticks"]-1
        if spec["group"]!="full":assert b["win"] is None
    elif b["end"]=="elimination":
        assert min(b["final_hp"].values())==0 and (b["final_hp"][own]>0)==bool(b["win"])
        assert b["timeline"][-1][0]==b["ticks"]
    hp={a["combatant_id"]:a["starting_hp"] for a in spec["initial"]["participants"]}
    for a in sorted((x for x in rows["attacks"] if x["result_seq"] is not None),key=lambda q:q["result_seq"]):
        assert a["hp_loss"]==min(a["damage"],hp[a["target"]])
        hp[a["target"]]-=a["hp_loss"]
    assert hp==b["final_hp"]
    values={}
    for cut in CUTS[spec["group"]]:
        bound=_bounds(cut,b)
        if bound is None:
            values[cut]=None
        else:
            z=values[cut]=_score(rows,own,*bound)
            z.update(ticks=b["ticks"],duration_ticks=b["ticks"]+int(b["end"]=="elimination"),win=b["win"],
                     stalls=b["stalls"],displaced=b["displaced"],false_reactions=b["false_reactions"])
    total=values["whole"]
    for field in ("outgoing","incoming","score","starts","dodge_sta"):
        assert isclose(total[field],b[field],abs_tol=1e-6),(spec["id"],field)
    student=next(x for x in spec["initial"]["participants"] if x["combatant_id"]==own)
    assert isclose(student["starting_stamina"]+total["regen"]-total["spent"],b["end_sta"],abs_tol=.00001)
    assert b["stalls"]==int(spec["group"]=="full" and b["end"] in ("timeout","time_limit","max_ticks","technical_failure"))
    assert b["false_reactions"]==b["ledger"]["false_reactions"]
    assert b["displaced"]==sum(bool(w["applied"] and w["start_seq"] is not None and
                  (w["guard"] or w["parry"] is not None or w["tick"]<w["dodge"])) for w in b["windows"])
    checked["physical"]+=1
    return values


def _resolve(r,label):
    seen=set()
    while label in r["aliases"]:
        assert label not in seen and label not in r["arms"]
        seen.add(label)
        label=r["aliases"][label]
    assert label in r["arms"]
    return label


def _same_state(a,b):
    # Compare every common decision through the first different selection.
    assert a["input"]==b["input"] and a["order"]==b["order"] and a["rng"]["initial"]==b["rng"]["initial"]
    prefix=("tick","own","target","prefix_length","prefix","state","rng","key_hash","pool","legal",
            "slots","previous","deadline","native","view","eligible","applied","gate","conditions",
            "order","stance","initiative","posture","phase","recovery","forced_until")
    for x,y in zip(a["windows"],b["windows"],strict=True):
        assert all(x[k]==y[k] for k in prefix)
        if x["selected"]!=y["selected"]:
            assert x["applied"] and y["applied"]
            return True
        assert all(x[k]==y[k] for k in ("realized","charge_seq","start_seq","cost"))
    assert all(a[k]==b[k] for k in STAMP+("attacks","flow","timeline"))
    return False


def _one(spec,r,plan,m,checked):
    for k in ("id","group","own","learner","opponent","side","role"):assert spec[k]==r[k]
    labels=set(r["arms"])|set(r["aliases"])
    if spec["group"]=="practice":
        assert labels==set("AB")
        first="A"
    else:
        first="N"
        if spec["group"]=="short":assert labels==set("NCGP")
        else:assert labels in (set("NGP"),set("NCG"))
    values={label:_physical(spec,b,plan,checked) for label,b in r["arms"].items()}
    reference=r["arms"][_resolve(r,first)]
    focal=reference["focal"]
    assert r["tick"]==(focal["tick"] if focal else None)
    arms={}
    for label in sorted(labels):
        alias=_resolve(r,label)
        branch=r["arms"][alias]
        _same_state(reference,branch)
        w=branch["focal"]
        assert bool(w)==bool(focal)
        changes=0
        for z in branch["windows"]:
            action=None
            if z["applied"]:
                if label in ("A","B"):action=plan["pair"][int(label=="B")]
                elif label!="N":action=_prediction(m,spec["learner"],_cell(z,plan["bins"]),label)["action"]
            assert z["selected"]==(action or z["native"])
            changes+=int(z["selected"]!=z["native"])
        arms[label]=dict(values=values[alias],changed=changes,selected=w["selected"] if w else None,
                         realized=w["realized"] if w else None)
    differs={}
    for contrast in PAIRS:
        u,v=contrast.split("-")
        if {u,v}<=labels:
            differs[contrast]=_same_state(r["arms"][_resolve(r,u)],r["arms"][_resolve(r,v)])
    checked["aliases"]+=len(r["aliases"])
    return dict(id=spec["id"],learner=spec["learner"],opponent=spec["opponent"],role=spec["role"],side=spec["side"],
                eligible=bool(focal),cell=_cell(focal,plan["bins"]) if focal else None,arms=arms,disagrees=differs)


def _sample(row,pair):
    if not row["eligible"]:return None,"no_opportunity"
    arms=row["arms"]
    if any(arms[k]["realized"]!=v for k,v in zip("AB",pair,strict=True)):return None,"not_committed"
    a,b=(arms[k]["values"]["24"] for k in "AB")
    if a is None or b is None:return None,"truncated"
    points=100*(a["score"]-b["score"])
    assert isclose(round(points),points,abs_tol=1.e-6)
    return dict(id=row["id"],learner=row["learner"],cell=row["cell"],delta_cp=round(points)),None


def _weights(rows):
    rng=random.Random(SEED)
    students=sorted({x["learner"] for x in rows})
    opponents=sorted({x["opponent"] for x in rows})
    out=[]
    for _ in range(2500):
        s=Counter(rng.choices(students,k=len(students)))
        t=Counter(rng.choices(opponents,k=len(opponents)))
        w=[s[r["learner"]]*t[r["opponent"]] for r in rows]
        if sum(w):out.append(w)
    return out


def _avg(xs):
    return round(mean(xs),8) if xs else None


def _parts(rows,delta,k):
    values=sorted({r[k] for r in rows})
    return ({v:_avg([x for r,x in zip(rows,delta) if r[k]==v]) for v in values},
            {v:_avg([x for r,x in zip(rows,delta) if r[k]!=v]) for v in values})


def _paired(rows,contrast,cut,weights):
    lhs,rhs=contrast.split("-")
    diff=[]
    lost=[]
    gained=[]
    ratios=[]
    for r in rows:
        a,b=(r["arms"][k]["values"] for k in (lhs,rhs))
        ua,ub=a["whole"],b["whole"]
        x,y=a[cut],b[cut]
        if not r["eligible"] and cut!="whole":
            assert x is None and y is None and ua==ub and not r["disagrees"][contrast]
            x,y=ua,ub
        if x is None or y is None:
            return dict(n=len(rows),unresolved=True,total=None,mean=None,safety=False,lost_wins=None)
        if ub["win"]==1 and ua["win"]!=1:lost.append(r["id"])
        if ua["win"]==1 and ub["win"]!=1:gained.append(r["id"])
        ratios.append(ua["ticks"]/max(ub["ticks"],1)-1)
        diff.append({k:round(x[k]-y[k],8) for k in x if k!="win"})
    delta=[a["score"] for a in diff]
    eligible=[x for r,x in zip(rows,delta) if r["eligible"]]
    disagree=[x for r,x in zip(rows,delta) if r["disagrees"][contrast]]
    means={k:_avg([d[k] for d in diff]) for k in diff[0]}
    draws=sorted(sum(w*d for w,d in zip(sample,delta))/sum(sample) for sample in weights)
    limits=[round(draws[round((len(draws)-1)*q)],8) for q in (.025,.975)] if draws else None
    tests=dict(offense=means["outgoing"]>=-1,extra_active_sta=means["dodge_sta"]<=12,
               duration=mean(ratios)<=.05,no_lost_win=not lost,stalls=means["stalls"]<=0,
               no_displacement=means["displaced"]<=0,no_false=means["false_reactions"]<=0)
    people,omit=_parts(rows,delta,"learner")
    opponents,omit_rival=_parts(rows,delta,"opponent")
    return dict(n=len(rows),total=round(sum(delta),8),mean=means["score"],means=means,
        eligible_n=len(eligible),eligible_mean=_avg(eligible),disagreement_n=len(disagree),
        disagreement_mean=_avg(disagree),disagreement_total=round(sum(disagree),8),agreement_n=len(eligible)-len(disagree),
        better=sum(x>0 for x in delta),tied=delta.count(0),worse=sum(x<0 for x in delta),
        by_learner=people,by_opponent=opponents,by_role=_parts(rows,delta,"role")[0],by_side=_parts(rows,delta,"side")[0],
        loo=omit,loo_opponent=omit_rival,boot=len(draws),ci95=limits,checks=tests,safety=all(tests.values()),
        lost_wins=lost,added_wins=gained,relative_duration=_avg(ratios),
        material=means["score"]>=1 and bool(limits and limits[0]>0))


def _group(name,specs,records):
    rows=[records[s["id"]] for s in specs if s["id"] in records]
    missing=[s["id"] for s in specs if s["id"] not in records]
    out=dict(n=len(rows),planned=len(specs),missing=missing,eligible=sum(r["eligible"] for r in rows),
             learners=len({x["learner"] for x in rows}),opponents=len({x["opponent"] for x in rows}),
             counts=dict(Counter(x["cell"] or "no_opportunity" for x in rows)),overrides={},
             totals={},contrasts={},behavior={})
    if not rows:return out
    labels=set(rows[0]["arms"])
    assert all(set(r["arms"])==labels for r in rows)
    for label in sorted(labels):
        out["overrides"][label]=dict(decisions=sum(r["arms"][label]["changed"] for r in rows),
                                      cases=sum(bool(r["arms"][label]["changed"]) for r in rows))
    for hero in sorted({s["learner"] for s in specs}):
        rr=[r for r in rows if r["learner"]==hero]
        out["behavior"][hero]=dict(n=len(rr),eligible=sum(r["eligible"] for r in rr),
            disagree={pair:sum(r["disagrees"][pair] for r in rr) for pair in rows[0]["disagrees"]},
            first_actions={k:dict(Counter(r["arms"][k]["selected"] or "no_opportunity" for r in rr))
                           for k in sorted(labels)})
    weights=_weights(rows)
    for cut in CUTS[name]:
        totals=out["totals"][cut]={}
        for label in sorted(labels):
            vals=[r["arms"][label]["values"][cut] for r in rows if cut=="whole" or r["eligible"]]
            if not vals or any(x is None for x in vals):
                totals[label]=None
                continue
            totals[label]={k:round(sum(x[k] for x in vals),8) for k in vals[0] if k!="win"}
            totals[label].update(adjudicated=sum(x["win"] is not None for x in vals),wins=sum(x["win"]==1 for x in vals))
        out["contrasts"][cut]={p:_paired(rows,p,cut,weights) for p in PAIRS if set(p.split("-"))<=labels}
    return out


def _gate(group):
    result={"labels":[]}
    if not group["n"] or group["missing"]:return result
    cuts=group["contrasts"]
    primary=cuts["48"]
    if any(p["mean"] is None for k in ("24","48") for p in cuts[k].values()):return result
    for arm in "GP":
        pairs=[arm+"-N",arm+"-C"]
        gains=[cuts[k][p] for k in ("24","48") for p in pairs]
        improved=set.intersection(*({h for h,z in primary[p]["by_learner"].items() if z>0} for p in pairs))
        tests=dict(changed=primary[pairs[0]]["disagreement_n"]>0,
                   positive=all(v["mean"]>0 for v in gains),safe=all(v["safety"] for v in gains),
                   students=len(improved)>=3)
        result[arm]=dict(pass_gate=all(tests.values()),checks=tests,improved=sorted(improved))
    if result["P"]["pass_gate"] and primary["P-G"]["disagreement_n"] and primary["P-G"]["mean"]>0:
        result["labels"]=list("NGP")
    elif result["G"]["pass_gate"]:
        result["labels"]=list("NCG")
    return result


def _efficacy(group):
    out={}
    if not group["n"]:return out
    for label,pair in group["contrasts"]["whole"].items():
        if pair["mean"] is None:continue
        better=sum(v>0 for v in pair["by_learner"].values())
        checks=dict(complete=not group["missing"],rooms=group["n"]>=12,learners=group["learners"]>=6,
                    opponents=group["opponents"]>=6,improved=better>=4,
                    effect=pair["material"],safety=pair["safety"])
        out[label]=dict(checks=checks,improved=better,minima_met=all(checks.values()))
    return out


def verify(e):
    if not __debug__:raise ValueError("assertions required")
    plan=e["protocol"]
    assert _digest(plan)==e["protocol_sha256"]
    assert plan["bootstrap_seed"]==SEED
    thresholds=dict(min_offense_delta=-1,max_dodge_sta_delta=12,max_relative_duration_growth=.05,
        max_displaced=0,max_extra_stalls=0,max_extra_false=0,max_win_loss=0,efficacy_min_rooms=12,
        efficacy_min_students=6,efficacy_min_opponents=6,minimum_students_improved=4,gain_hp=1,
        positive_lower95_vs_both=True)
    assert all(plan["thresholds"][k]==v for k,v in thresholds.items())
    groups,heroes=_specs(plan)
    complete=_index([r for r in e["records"] if r["status"]=="complete"],"id")
    assert set(complete)<={s["id"] for s in plan["inputs"]}
    checked=Counter(inputs=len(plan["inputs"]),complete=len(complete))
    samples=[]
    excluded={}
    for s in groups["practice"]:
        identity=s["id"]
        if identity not in complete:
            excluded[identity]="missing"
            continue
        row=_one(s,complete[identity],plan,None,checked)
        example,why=_sample(row,plan["pair"])
        if example is None:excluded[identity]=why
        else:samples.append(example)
    assert samples==e["samples"],"practice evidence differs from the signed labels"
    fitted=_rebuild(plan,samples,heroes)
    assert fitted["empty"]["model"]==plan["initial"] and fitted["empty"]["sha256"]==plan["initial_sha256"]
    for k,item in fitted.items():
        assert _digest(item)==_digest(e["fit"][k]),("checkpoint mismatch",k)
    m=fitted["final"]["model"]
    results={}
    for name in ("short","full"):
        rows={}
        for spec in groups[name]:
            identity=spec["id"]
            if identity in complete:
                rows[identity]=_one(spec,complete[identity],plan,m,checked)
        results[name]=_group(name,groups[name],rows)
    admission=_gate(results["short"])
    if e.get("admission") is not None:
        assert admission["labels"]==e["admission"]["labels"]
    if results["full"]["n"]:
        assert set(results["full"]["overrides"])==set(admission["labels"])
    return dict(checked=dict(checked),practice=dict(planned=len(groups["practice"]),pairs=len(samples),
        exclusions=excluded,log_sha256=_digest(samples),learners=dict(Counter(x["learner"] for x in samples))),
        model=dict(hashes={k:fitted[k]["sha256"] for k in ("empty","intermediate","final")},
            history_sha256=_digest(fitted["history"]),sensitivity_sha256=_digest(fitted["sensitivity"]),
            reconstructed=m,predictions=fitted["final"]["predictions"]),
        groups=results,admission=admission,full_gate=_efficacy(results["full"]))


if __name__=="__main__":
    print(json.dumps(verify(json.loads(Path(sys.argv[1]).read_bytes())),sort_keys=True,ensure_ascii=False))
