"""Independent Stage 3.8 reader. Only stdlib plus the pinned 3.7 data reader.

No simulator, adapter, sampler, policy or fitting imports. All aggregates use
event and debit rows, not the runner's outcomes, gate or branch differences.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isclose, isfinite
from pathlib import Path
import random
from statistics import mean, median
import sys

if __package__:
    from . import stage37_verify as prior
else:
    import stage37_verify as prior

SEED = 38001220
PIN = "ab5d62279be507faa1fa4825f332821c738c0f706ec68a57bd79f15dbe804b47"
PAIR = ["jab", "cross"]
ARMS = "NABG"
PAIRS = ("G-N", "G-A", "G-B", "A-N", "B-N")
CUTS = {"short": ("24", "48", "whole"), "full": ("whole",)}
LO, HI = 68/94, 100/109


def _model(plan):
    raw = plan["serialized_model"].encode("utf-8")
    assert sha256(raw).hexdigest() == plan["model_sha256"] == PIN
    m = json.loads(raw)
    assert prior._digest(m) == PIN
    assert m["schema"] == "stage37_ordinary_v1" and m["bins"] == 2 and m["pair"] == PAIR
    assert m["pooled"] == {"low": [30, -4800], "high": [112, 5600]}
    return m["pooled"]


def _energy(w):
    if w is None:
        return None, None
    sta, cap = w["sta"], w["cap"]
    assert all(type(x) in (float, int) and isfinite(x) for x in (sta,cap))
    assert 0 <= sta <= cap and cap > 0
    ratio = sta / cap
    return ("high" if ratio >= .80 else "low"), LO <= ratio <= HI


def _action(label, w, pooled):
    if w is None:
        return None
    if label == "N":
        return w["native"]
    if label in ("A","B"):
        return PAIR[int(label=="B")]
    assert label == "G"
    cell, _ = _energy(w)
    n, total = pooled[cell]
    assert n >= 8 and total != 0
    return PAIR[int(total < 0)]


def _specs(plan):
    specs = prior._index(plan["inputs"],"id")
    for field in ("seed","battle","input"):
        prior._index(plan["inputs"],field)
    student, rivals, accounts = {}, defaultdict(set), {}
    groups = {g:[] for g in CUTS}
    for spec in plan["inputs"]:
        group = spec["group"]
        groups[group].append(spec)
        assert spec["execution_horizon"] == {"short":96,"full":1200}[group]
        state = spec["initial"]
        assert prior._digest(state) == spec["input"]
        assert state["seed_fingerprint"] == spec["seed"] and state["battle_uuid"] == spec["battle"]
        assert state["mode"] == "one_v_one" and len(state["participants"]) == 2
        a, b = sorted(state["participants"], key=lambda x:x["combatant_id"]!=spec["own"])
        assert (a["combatant_id"],b["combatant_id"]) == (spec["own"],spec["enemy"])
        assert a["team_id"] == spec["side"] and a["team_id"] != b["team_id"]
        assert (a["primary_role"],b["primary_role"]) == (spec["role"],spec["opponent_role"])
        assert all(not x["injuries"] and not x["skills"] and x["starting_stamina"]==x["stamina_base"] for x in (a,b))
        for actor, name in ((a,spec["learner"]),(b,spec["opponent"])):
            snapshot = {k:v for k,v in actor.items() if k not in ("team_id","combatant_id") and not k.startswith("spawn_")}
            assert accounts.setdefault(name,snapshot) == snapshot
        student[spec["learner"]] = a["hero_id"]
        rivals[group].add(b["hero_id"])
    assert len(set(student.values())) == len(student) >= 6
    assert not set(student.values()) & set.union(*rivals.values())
    assert not rivals["short"] & rivals["full"]
    short = groups["short"]
    assert len(short)==96
    assert Counter(s["side"] for s in short)=={"a":48,"b":48}
    assert sorted(Counter(s["role"] for s in short).values()) == [32]*3
    assert sorted(Counter(s["opponent_role"] for s in short).values()) == [32]*3
    assert set(Counter((s["learner"],s["side"]) for s in short).values())=={8}
    assert set(Counter((s["opponent"],s["side"]) for s in short).values())=={2}
    assert len({(s["learner"],s["opponent"]) for s in short})==96
    return specs,groups


def _eligible(i,w,first_seq):
    # Previous *starts of every type* matter. A failed earlier ordinary
    # callback also spends the chance, even if it produced no attack event.
    return (i==0 and w["tick"]<=31 and w["eligible"]
            and (first_seq is None or first_seq>=w["prefix_length"]))


def _windows(rows,b,spec,checked):
    attacks = prior._index(rows["attacks"],"seq")
    flow = prior._index(rows["flow"],"seq")
    cadence = prior._index(rows["cadence"],"seq")
    own=spec["own"]
    student=next(x for x in spec["initial"]["participants"] if x["combatant_id"]==own)
    first_seq=min((x["seq"] for x in attacks.values() if x["actor"]==own),default=None)
    scheduled=set()
    first=None
    for i,w in enumerate(b["windows"]):
        t=w["tick"]
        assert w["own"]==own and w["target"]==spec["enemy"]
        sta,cap=w["view"]["sta"],w["view"]["cap"]
        assert (sta,cap)==(w["sta"],w["cap"]) and cap==student["stamina_base"] and 0<=sta<=cap
        assert w["role"]==spec["role"]
        pool=prior._pool(w["role"],sta,cap)
        assert pool==w["pool"]
        assert w["legal"]==list(dict.fromkeys(x for x in pool if sta>=prior.COST[x]))
        slots=prior._slots(pool,w["previous"])
        assert slots==w["slots"]
        index=0
        if len(pool)>1:
            raw=prior._hash(spec["seed"],spec["battle"],t,own,w["target"],w["deadline"],w["previous"] or "")
            assert w["key_hash"]==raw.hex()
            index=int.from_bytes(raw[:8],"big")%len(pool)
            checked["ordinary_keys"]+=1
        else:
            assert w["key_hash"] is None
        assert w["index"]==index and w["repeat_input"]==pool[index]
        cond=w["conditions"]
        assert cond["injured"]==bool(w["injuries"])
        assert cond["range"]==(w["distance"]<=w["reach"])
        assert cond["clear"]==(not (w["guard"] or w["parry"] is not None or t<w["dodge"]))
        assert w["gate"]==prior._reason(w,PAIR) and w["eligible"]==(w["gate"] is None)
        if slots[index]!=w["native"]:
            assert slots[index] in ("heavy","hook") and w["native"]=="jab" and cond["injured"]
        enrolled=_eligible(i,w,first_seq)
        assert w["native_index_calls"]==1 and w["rng_stable"]
        assert w["opening_candidate"]==(i==0 and (first_seq is None or first_seq>=w["prefix_length"]))
        assert w["applied"]==enrolled
        if enrolled:
            assert t>=w["deadline"] and t>=w["recovery"]
            assert set(PAIR)<=set(w["legal"]) & set(slots)
            assert first_seq==w["start_seq"] and w["realized"]==w["selected"]
            assert w["realized"] is not None
            first=w
            checked["enrolled_paths"]+=1
        else:
            assert w["selected"]==w["native"] and w["request"] is None
            checked["unmodified"]+=1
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
        assert payment["tick"]==shot["start"]==t and shot["due"]==t+prior.LAGS[variant]
        assert w["prefix_length"]<=payment["seq"]==shot["charge_seq"]<shot["seq"]
        assert payment["reason"]=="basic_attack_"+variant and payment["before"]==sta
        assert shot["cost"]==w["cost"]==prior.COST[variant] and isclose(-payment["delta"],prior.COST[variant])
        clock=cadence[shot["seq"]]
        assert not clock["authorized"] and clock["variant"]==variant and clock["tick"]==t
        assert clock["startup"]==prior.LAGS[variant] and clock["interval"]==student["basic_attack_interval_ticks"]
        checked["ordinary_commits"]+=1
    assert scheduled=={a["seq"] for a in attacks.values() if a["actor"]==own and a["type"]=="ordinary"}
    assert b["focal"]==first
    op=b["opening"]
    assert op["applied_count"]==int(first is not None)
    assert op["later_overrides"]==op["extra_draws"]==0 and op["first_seq"]==first_seq
    if first_seq is not None:
        assert op["first_type"]==attacks[first_seq]["type"] and op["first_tick"]==attacks[first_seq]["start"]


def _physical(spec,b,plan,checked):
    own=spec["own"]
    assert b["input"]==spec["input"] and b["own"]==own and b["pair"]==PAIR
    assert b["execution_horizon"]==spec["execution_horizon"]
    rows={k:[dict(zip(plan["columns"][k],x,strict=True)) for x in b[k]]
          for k in ("attacks","flow","proposals","timeline","cadence","zones","draws","chains")}
    prior._keys(rows,spec,b,checked)
    _windows(rows,b,spec,checked)
    if b["end"]=="time_limit":
        assert b["ticks"]==spec["execution_horizon"] and b["timeline"][-1][0]==b["ticks"]-1
        assert b["win"] is None
    else:
        assert b["end"]=="elimination" and b["timeline"][-1][0]==b["ticks"]
        assert min(b["final_hp"].values())==0 and (b["final_hp"][own]>0)==bool(b["win"])
    hp={a["combatant_id"]:a["starting_hp"] for a in spec["initial"]["participants"]}
    for a in sorted((x for x in rows["attacks"] if x["result_seq"] is not None),key=lambda q:q["result_seq"]):
        assert a["hp_loss"]==min(a["damage"],hp[a["target"]])
        hp[a["target"]]-=a["hp_loss"]
    assert hp==b["final_hp"]
    values={}
    for cut in CUTS[spec["group"]]:
        bound=prior._bounds(cut,b)
        if bound is None:
            values[cut]=None
        else:
            z=values[cut]=prior._score(rows,own,*bound)
            z.update(ticks=b["ticks"],duration_ticks=b["ticks"]+int(b["end"]=="elimination"),win=b["win"],
                     stalls=b["stalls"],displaced=b["displaced"],false_reactions=b["false_reactions"])
    total=values["whole"]
    for field in ("outgoing","incoming","score","starts","dodge_sta","spent","regen"):
        assert isclose(total[field],b[field],abs_tol=1e-6),(spec["id"],field)
    student=next(x for x in spec["initial"]["participants"] if x["combatant_id"]==own)
    assert isclose(student["starting_stamina"]+total["regen"]-total["spent"],b["end_sta"],abs_tol=.00001)
    assert b["stalls"]==int(spec["group"]=="full" and b["end"]=="time_limit")
    assert b["false_reactions"]==b["ledger"]["false_reactions"]
    assert b["displaced"]==sum(bool(w["applied"] and w["start_seq"] is not None and
                  (w["guard"] or w["parry"] is not None or w["tick"]<w["dodge"])) for w in b["windows"])
    checked["physical"]+=1
    return values

SCREEN_STATE=("tick","own","target","sta","cap","view","pool","slots","legal","previous",
              "deadline","prefix_length","prefix","state","rng","conditions")


def _screen(spec,entry):
    z=entry["screen"]
    assert entry["id"]==spec["id"] and z["input"]==spec["input"] and z["own"]==spec["own"]
    assert z["screen"] and not set(z).intersection(("index","key_hash","native","selected","hit_roll",
        "damage","score","winner","win","outgoing","incoming","result","terminal","attacks","events"))
    if z["tick"] is None:
        assert not z["eligible"] and not entry["eligible"] and entry["cell"] is None
        return None
    cell,inside=_energy(z)
    assert 0<=z["tick"]<=31 and z["target"]==spec["enemy"]
    assert z["view"]==dict(sta=z["sta"],cap=z["cap"])
    pool=prior._pool(spec["role"],z["sta"],z["cap"])
    assert z["pool"]==pool and z["slots"]==prior._slots(pool,z["previous"])
    assert z["legal"]==list(dict.fromkeys(x for x in pool if z["sta"]>=prior.COST[x]))
    gate=all(prior._reason(dict(z,native=x),PAIR) is None for x in z["slots"])
    assert z["eligible"]==gate
    if not gate:
        assert not entry["eligible"] and entry["cell"] is None
        return None
    assert set(PAIR)<=set(z["legal"]) & set(z["slots"])
    assert entry["cell"]==cell and entry["eligible"]==inside
    return cell if inside else None


def _link(screen,w):
    assert w is not None
    for field in SCREEN_STATE:
        assert screen[field]==w[field],("screen prefix",field)


def _feasible(slots,students):
    available=defaultdict(list)
    for slot,person in students.items():
        available[person].append(slot)
    return all(len(pair)==2 and any("low" in slots[x] and "high" in slots[y]
                for x,y in (pair,pair[::-1])) for pair in available.values())


def _assignment(slots,students):
    # Enumerate at most 2**12 possible energy assignments, independently of
    # strike, outcome and the observed *number of wins* of any policy.
    from itertools import product
    used=sorted(i for i,opts in slots.items() if opts)
    def key(cells):
        distinct=defaultdict(set)
        for slot,cell in zip(used,cells):
            distinct[students[slot]].add(cell)
        return (abs(cells.count("low")-6), -sum(len(v)==2 for v in distinct.values()),
                tuple(slots[i][cell] for i,cell in zip(used,cells)))
    best=min(product(*(tuple(slots[i]) for i in used)),key=key)
    return list(key(best)[2])


def _recruit(candidates,logs,selection):
    slots={i:{} for i in range(12)}
    students={}
    sides={}
    stream=defaultdict(list)
    for j,s in enumerate(candidates):
        i=s["slot"]
        assert students.setdefault(i,s["learner"])==s["learner"]
        assert sides.setdefault(i,s["side"])==s["side"]
        stream[s["round"]].append((j,s))
    assert set(stream)==set(range(16)) and len(candidates)==192
    assert len({x["opponent"] for x in candidates})==len(candidates)
    assert all(len(rr)==12 and {s["slot"] for _,s in rr}==set(slots) for rr in stream.values())
    assert len({(students[i],sides[i])for i in slots})==12 and len(set(students.values()))==6
    receipts={}
    for rd,entries in sorted(stream.items()):
        for j,s in entries:
            bucket=slots[s["slot"]]
            if len(bucket)==2:continue
            log=logs[len(receipts)]
            assert (log["id"],log["slot"],log["round"])==(s["id"],s["slot"],rd)
            cell=_screen(s,log)
            receipts[s["id"]]=log
            if cell:
                bucket.setdefault(cell,j)
        if _feasible(slots,students):break
    assert len(receipts)==len(logs)
    expected=[candidates[i]["id"] for i in _assignment(slots,students)]
    assert selection==expected and set(selection)=={x["id"] for x in logs if x["selected"]}
    counts=Counter(receipts[i]["cell"] for i in expected)
    return receipts,dict(attempts=len(logs),selected=expected,rounds=rd+1,
        excluded=len(logs)-sum(x["eligible"] for x in logs),
        counts=dict(counts),shortfall={k:max(0,6-counts[k]) for k in ("low","high")},
        missing_slots=[i for i in slots if not slots[i]])


def _one(spec,r,plan,pooled,checked,screen=None):
    for k in ("id","group","own","learner","opponent","side","role"):assert spec[k]==r[k]
    assert set(r["arms"])|set(r["aliases"])==set(ARMS)
    assert "G" in r["arms"] and len(r["arms"])<=3
    values={k:_physical(spec,b,plan,checked)for k,b in r["arms"].items()}
    reference=r["arms"]["G"]
    focal=reference["focal"]
    assert r["tick"]==(focal["tick"] if focal else None)
    if screen is not None:
        _link(screen,focal)
        checked["screen_links"]+=1
    cell,inside=_energy(focal)
    if focal is None:
        assert r["prediction"] is None and len(r["arms"])==1
    else:
        n,total=pooled[cell]
        predicted=_action("G",focal,pooled)
        receipt=dict(sha256=PIN,cell=cell,action=predicted,n=n,sum_cp=total,sta=focal["sta"],cap=focal["cap"])
        assert all(r["prediction"][k]==x for k,x in receipt.items())
        assert focal["request"]==predicted
        checked["model_calls"]+=1
    arms={}
    paths={}
    for label in ARMS:
        path=prior._resolve(r,label)
        b=paths[label]=r["arms"][path]
        prior._same_state(reference,b)
        w=b["focal"]
        assert bool(w)==bool(focal)
        desired=_action(label,w,pooled)
        if w is not None:
            assert w["selected"]==w["realized"]==desired
        arms[label]=dict(values=values[path],selected=desired,
                         changed=int(bool(w) and desired!=w["native"]))
    disagrees={}
    for contrast in PAIRS:
        l,h=contrast.split("-")
        different=prior._same_state(paths[l],paths[h])
        assert different==(arms[l]["selected"]!=arms[h]["selected"])
        disagrees[contrast]=different
    if cell:
        assert not disagrees["G-A" if cell=="high" else "G-B"]
        assert disagrees["G-B" if cell=="high" else "G-A"]
    checked["aliases"]+=len(r["aliases"])
    return dict(id=spec["id"],learner=spec["learner"],opponent=spec["opponent"],role=spec["role"],side=spec["side"],
                eligible=bool(focal),cell=cell,inside=inside,arms=arms,disagrees=disagrees,
                exclusion=None if focal else reference["opening"]["reason"])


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


def _duration(r,pair):
    a,b=(r["arms"][x]["values"]["whole"] for x in pair.split("-"))
    return dict(relative=a["ticks"]/max(b["ticks"],1)-1,
                engine_delta=a["ticks"]-b["ticks"],elapsed_delta=a["duration_ticks"]-b["duration_ticks"])


def _sample(rows,name):
    out=dict(n=len(rows),eligible=sum(r["eligible"] for r in rows),
             learners=len({x["learner"] for x in rows}),opponents=len({x["opponent"] for x in rows}),
             counts=dict(Counter(x["cell"] or "no_opportunity" for x in rows)),overrides={},
             totals={},contrasts={})
    if not rows:return out
    for label in ARMS:
        n=sum(r["arms"][label]["changed"] for r in rows)
        out["overrides"][label]=dict(decisions=n,cases=n)
    weights=_weights(rows)
    for cut in CUTS[name]:
        totals=out["totals"][cut]={}
        for label in ARMS:
            vals=[r["arms"][label]["values"][cut] for r in rows if cut=="whole" or r["eligible"]]
            if not vals or any(x is None for x in vals):
                totals[label]=None
                continue
            totals[label]={k:round(sum(x[k] for x in vals),8) for k in vals[0] if k!="win"}
            totals[label].update(adjudicated=sum(x["win"] is not None for x in vals),wins=sum(x["win"]==1 for x in vals))
        out["contrasts"][cut]={}
        for pair in PAIRS:
            q=prior._paired(rows,pair,cut,weights)
            ratios=[_duration(r,pair) for r in rows]
            q["median_relative_duration"]=round(median(x["relative"] for x in ratios),8)
            q["median_elapsed_delta"]=median(x["elapsed_delta"] for x in ratios)
            out["contrasts"][cut][pair]=q
    return out


def _group(name,planned,records):
    rows=[records[i] for i in planned if i in records]
    inside=[x for x in rows if x["inside"]]
    result=_sample(rows,name)
    result.update(planned=96 if name=="short" else 12,missing=[i for i in planned if i not in records],
        exclusions={r["id"]:r["exclusion"]for r in rows if not r["eligible"]},
        support=dict(inside=len(inside),outside=sum(x["inside"] is False for x in rows),
                     without_choice=sum(not x["eligible"] for x in rows)),
        inside=_sample(inside,name) if len(inside)!=len(rows) else dict(result),
        bins={k:_sample([r for r in rows if r["cell"]==k],name) for k in ("low","high")},
        by_room={})
    for r in rows:
        meta={k:r[k]for k in ("learner","opponent","cell","inside","eligible","disagrees")}
        meta["duration"]={pair:_duration(r,pair) for pair in PAIRS}
        meta["actions"]={a:r["arms"][a]["selected"] for a in ARMS}
        meta["whole"]={a:{k:r["arms"][a]["values"]["whole"][k]for k in
            ("score","hp_margin","win","ticks","duration_ticks")}for a in ARMS}
        result["by_room"][r["id"]]=meta
    return result

def _standardize(short,full):
    # This is not a forecast of the unconditional win rate. In particular
    # zero untested extrapolation is NOT silently credited to an unsupported bin.
    dist=Counter((r["cell"] if r["inside"] else "outside" if r["eligible"] else "no_opportunity")
                 for r in short["by_room"].values())
    n=short["n"]
    supported=[k for k in ("low","high") if full["bins"][k]["n"]]
    known=sum(dist[k] for k in supported)
    unknown={k:v for k,v in dist.items()if k not in supported and v}
    shares={k:(dist[k]/n if n else None)for k in ("low","high","outside","no_opportunity")}
    out=dict(n=n,frequencies=dict(dist),shares=shares,unknown=unknown,known=known,inside_only={},
             notes="Conditional on represented in-range openings. Outside and no-opportunity outcomes were not sampled in full rooms; no imputation.")
    if not known:return out
    for pair in PAIRS:
        effects={k:full["bins"][k]["contrasts"]["whole"][pair] for k in supported}
        def aggregate(fn):
            return round(sum(dist[k]*fn(q) for k,q in effects.items())/known,8)
        out["inside_only"][pair]=dict(
            score=aggregate(lambda q:q["mean"]),
            effective_hp=aggregate(lambda q:q["means"]["hp_margin"]),
            relative_duration=aggregate(lambda q:q["relative_duration"]),
            net_win_fraction=aggregate(lambda q:(len(q["added_wins"])-len(q["lost_wins"]))/q["n"])
                if all(t["adjudicated"]==full["bins"][k]["n"] for k in supported
                       for t in full["bins"][k]["totals"]["whole"].values()) else None)
    return out


def _gate(group):
    separate=prior._efficacy(group)
    keys=("G-N","G-A","G-B")
    all_three=set()
    if all(k in separate for k in keys):
        all_three=set.intersection(*({h for h,val in group["contrasts"]["whole"][k]["by_learner"].items()
                                      if val>0} for k in keys))
    return dict(comparisons=separate,improved_against_all=sorted(all_three),
                all_comparators=all(separate.get(k,{}).get("minima_met",False) for k in keys))


def verify(e):
    if not __debug__:raise ValueError("assertions required")
    plan=e["protocol"]
    assert prior._digest(plan)==e["protocol_sha256"]
    assert plan["bootstrap_seed"]==SEED
    assert plan["prior_protocol"]=="6184567263bdab0a433b0cbe2a97f5820b37ab32fa0abe7cb9683eba544964aa"
    assert tuple(plan["contrasts"])==PAIRS
    assert plan["support"]["minimum"]==[68,94] and plan["support"]["maximum"]==[100,109]
    assert plan["support"]["split"]==.8
    assert plan["pair"]==PAIR and plan["bins"]==2
    limits=dict(min_offense_delta=-1,max_dodge_sta_delta=12,max_relative_duration_growth=.05,
        max_displaced=0,max_extra_stalls=0,max_extra_false=0,max_win_loss=0,efficacy_min_rooms=12,
        efficacy_min_students=6,efficacy_min_opponents=6,minimum_students_improved=4,gain_hp=1,
        positive_lower95_vs_both=True)
    assert all(plan["thresholds"][k]==v for k,v in limits.items())
    pooled=_model(plan)
    specs,split=_specs(plan)
    selected=e["selected_full"]
    logs,screening=_recruit(split["full"],e["screening"],selected)
    plan_ids=dict(short=[s["id"]for s in split["short"]],full=selected)
    checked=Counter(inputs=len(specs),screens=len(logs),later_overrides=0,extra_draws=0)
    complete=prior._index([x for x in e["records"] if x["status"]=="complete"],"id")
    assert set(complete)<=set(plan_ids["short"]+selected)
    records={}
    for identity,r in complete.items():
        spec=specs[identity]
        screen=logs[identity]["screen"] if spec["group"]=="full" else None
        records[identity]=_one(spec,r,plan,pooled,checked,screen)
    checked["complete"]=len(records)
    groups={g:_group(g,ids,records)for g,ids in plan_ids.items()}
    return dict(checked=dict(checked),model=dict(sha256=PIN,pooled=pooled),
                screening=screening,groups=groups,full_gate=_gate(groups["full"]),
                standardized=_standardize(groups["short"],groups["full"]))


if __name__=="__main__":
    print(json.dumps(verify(json.loads(Path(sys.argv[1]).read_bytes())),sort_keys=True,ensure_ascii=False))
