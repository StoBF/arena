"""Stage 3.9 data-only verifier. No game, lab adapter, sampler, or learner imports.

Use with -B -X utf8 tests/stage39_verify.py <learning_evidence.json>.
Prior imports below are standard-library readers, not the code that generated
the trajectories. Treatment, labels and outcomes are rederived from raw rows.
"""
from collections import Counter, defaultdict
from math import isclose, isfinite
from pathlib import Path
from statistics import mean, median
import json
import random
import sys

if __package__:
    from . import stage37_verify as old
else:
    import stage37_verify as old

SEED=39001220
PAIR=["jab","cross"]
BANDS=((24,55),(64,95))
CUTS={"practice":("24","whole"),"short":("24","48","whole"),"full":("whole",)}
PAIRS=("F-N","F-A","F-B","F-S","A-N","B-N","S-N")
LABELS={"practice":"AB","short":"NABFS","full":"NABFS"}


def _specs(p):
    old._index(p["inputs"],"id")
    for k in ("input","seed","battle"):old._index(p["inputs"],k)
    groups={g:[] for g in CUTS}
    builds={}
    rivals=defaultdict(set)
    owners={}
    for s in p["inputs"]:
        init=s["initial"]
        g=s["group"]
        groups[g].append(s)
        assert tuple(s["band"]) in BANDS and s["execution_horizon"]==(1200 if g=="full" else 144)
        assert old._digest(init)==s["input"] and init["mode"]=="one_v_one"
        assert init["battle_uuid"]==s["battle"] and init["seed_fingerprint"]==s["seed"]
        a,b=sorted(init["participants"],key=lambda x:x["combatant_id"]!=s["own"])
        assert [x["combatant_id"] for x in (a,b)]==[s["own"],s["enemy"]]
        assert a["team_id"]==s["side"]!=b["team_id"]
        assert a["primary_role"]==s["role"] and b["primary_role"]==s["opponent_role"]
        for actor,alias in ((a,s["learner"]),(b,s["opponent"])):
            assert actor["starting_stamina"]==actor["stamina_base"] and not actor["skills"] and not actor["injuries"]
            assert owners.setdefault(alias,actor["hero_id"])==actor["hero_id"]
            build={k:v for k,v in actor.items() if not k.startswith("spawn_") and k not in ("combatant_id","team_id")}
            assert builds.setdefault(alias,build)==build
        rivals[g].add(b["hero_id"])
    assert len(set(owners.values()))==len(owners)
    assert sum(map(len,rivals.values()))==len(set.union(*rivals.values()))
    for g,per in (("practice",16),("short",8),("full",2)):
        rows=groups[g]
        assert len(rows)==6*per and len(rivals[g])>=(6 if g=="full" else 12)
        assert Counter(s["learner"]for s in rows)=={f"H{i}":per for i in range(6)}
        assert set(Counter((s["learner"],tuple(s["band"]))for s in rows).values())=={per//2}
        if g=="full":
            assert len({(s["learner"],s["opponent"])for s in rows})==12
            assert len({(s["learner"],s["side"]) for s in rows})==12
        else:
            assert set(Counter((s["learner"],tuple(s["band"]),s["side"])for s in rows).values())=={per//4}
    return groups


def _latest(rows,actor,target,edge):
    # A same-tick impact can precede the choice. Never use a later result
    # (including a result of a strike already in flight) as a prior event.
    return max((z for z in rows if z["actor"]==actor and z["target"]==target
                and z["result_seq"] is not None and z["result_seq"]<edge),
               key=lambda z:z["result_seq"],default=None)


def _visible(z,own,target,tick,edge):
    if z is None:return None,"absent"
    if (z["actor"],z["target"])!=(own,target):return None,"wrong_target"
    if z["result_seq"] is None or z["result_seq"]>=edge or z["tick"]>tick:return None,"pending"
    if z["type"]=="counter":return None,"counter"
    if target not in z["seen_before"] or target not in z["seen_after"]:return None,"unseen"
    if z["available_tick"] is None or z["available_tick"]>tick:return None,"delayed"
    if z["outcome"] in ("hit","block"):return True,"known"
    if z["outcome"] in ("miss","dodge","parried","interrupted","whiff"):return False,"known"
    return None,"ambiguous"


def _observations(physical,attacks,checked):
    history=physical["resolutions"]
    index=old._index(history,"seq")
    assert set(index)=={a["seq"]for a in attacks.values() if a["result_seq"] is not None}
    assert len({x["result_seq"]for x in history})==len(history)
    for z in history:
        a=attacks[z["seq"]]
        assert z["tick"]==a["result_tick"] and a["start"]<=z["tick"]
        assert z["result_seq"]==a["result_seq"]>z["seq"]
        assert all(z[k]==a[k] for k in ("actor","target","type"))
        seen=z["target"] in z["seen_before"] and z["target"] in z["seen_after"]
        assert z["visible"]==seen and z["visible_tick"]==(z["tick"] if seen else None)
        assert z["available_tick"]==(z["tick"] if seen and a["type"]!="counter" else None)
        # Compare the direct self outcome to the terminal only as a forensic
        # cross-check. The independent signal above never uses attack damage.
        if not seen or a["type"]=="counter":
            assert z["outcome"] is None
        elif a["result_kind"]=="DODGE":
            assert z["outcome"]=="dodge"
        elif a["outcome"]=="target_left_contact":
            assert z["outcome"]=="whiff"
        elif a["outcome"]=="prior_ko":
            assert z["outcome"] in ("interrupted","whiff")
        else:
            assert z["outcome"]==a["outcome"],(z,a)
        checked["resolutions"]+=1
    return history


def _eligible(w,band,has_both,used):
    return not used and w["eligible"] and band[0]<=w["tick"]<=band[1] and has_both


def _windows(rows,b,spec,checked):
    attacks=old._index(rows["attacks"],"seq")
    history=_observations(b,attacks,checked)
    flow=old._index(rows["flow"],"seq")
    cadence=old._index(rows["cadence"],"seq")
    own,other=spec["own"],spec["enemy"]
    actor=next(x for x in spec["initial"]["participants"] if x["combatant_id"]==own)
    scheduled=set()
    first=None
    for w in b["windows"]:
        t,edge=w["tick"],w["prefix_length"]
        assert w["own"]==own and w["target"]==other
        sta,cap=w["sta"],w["cap"]
        assert w["view"]["sta"]==sta and w["view"]["cap"]==cap==actor["stamina_base"]
        assert isfinite(sta) and 0<=sta<=cap and cap>0
        assert isclose(sta,actor["starting_stamina"]+sum(f["delta"] for f in flow.values()
                  if f["actor"]==own and f["seq"]<edge),abs_tol=1e-6)
        pool=old._pool(actor["primary_role"],sta,cap)
        slots=old._slots(pool,w["previous"])
        assert w["pool"]==pool and w["slots"]==slots
        assert w["legal"]==list(dict.fromkeys(v for v in pool if sta>=old.COST[v]))
        ix=0
        if len(pool)>1:
            raw=old._hash(spec["seed"],spec["battle"],t,own,other,w["deadline"],w["previous"] or "")
            assert w["key_hash"]==raw.hex()
            ix=int.from_bytes(raw[:8],"big")%len(pool)
            checked["ordinary_keys"]+=1
        else:assert w["key_hash"] is None
        assert w["index"]==ix and w["repeat_input"]==pool[ix]
        assert w["conditions"]["injured"]==bool(w["injuries"])
        assert w["conditions"]["range"]==(w["distance"]<=w["reach"])
        assert w["conditions"]["clear"]==(not (w["guard"] or w["parry"] is not None or t<w["dodge"]))
        assert old._reason(w,PAIR)==w["gate"] and w["eligible"]==(w["gate"] is None)
        if slots[ix]!=w["native"]:
            assert slots[ix] in ("heavy","hook") and w["native"]=="jab" and w["injuries"]
        assert w["native_index_calls"]==1 and w["rng_stable"]
        if w["eligible"]:
            assert t>=w["deadline"] and t>=w["recovery"] and set(PAIR)<=set(slots)&set(w["legal"])
        prior=_latest(history,own,other,edge)
        incoming=_latest(history,other,own,edge)
        for z,field in ((prior,"own_result"),(incoming,"incoming_result")):
            assert w[field]==(None if z is None else z["seq"])
            if z:
                assert z["tick"]<=t
                checked["same_tick_sources"]+=int(z["tick"]==t)
        observed,reason=_visible(prior,own,other,t,edge)
        assert w["feedback"] is observed and w["feedback_reason"]==reason,(w["feedback_reason"],reason)
        snap=w["actor_observation"]
        assert snap["feedback"] is observed and (snap["sta"],snap["cap"])==(sta,cap)
        assert (other in snap["seen"])==w["conditions"]["visible"]
        assert snap["source_visible_tick"]==(prior and prior["visible_tick"])
        assert snap["source_available_tick"]==(prior and prior["available_tick"])
        if observed is not None:
            assert observed==(attacks[prior["seq"]]["damage"]>0)
        both=prior is not None and incoming is not None
        assert w["exchanged"]==both and w["in_band"]==(spec["band"][0]<=t<=spec["band"][1])
        chosen=_eligible(w,spec["band"],both,first is not None)
        assert w["applied"]==chosen
        if chosen:
            first=w
            checked["enrolled_paths"]+=1
        else:
            assert w["selected"]==w["native"] and w["request"] is None
            checked["unmodified"]+=1
        p,=[p for p in rows["proposals"] if (p["tick"],p["actor"],p["target"])==(t,own,other)
            and p["reason"] in ("ordinary","insufficient_sta","not_committed")
            and p["variant_if_chosen"]==w["selected"]]
        assert (p["reason"],p["start_seq_if_committed"])==(w["authorization"],w["start_seq"])
        if w["realized"] is None:
            assert w["start_seq"] is None and w["charge_seq"] is None and w["cost"]==0
            checked["not_committed"]+=1
            continue
        a,f=attacks[w["start_seq"]],flow[w["charge_seq"]]
        assert a["type"]=="ordinary" and a["variant"]==w["selected"]==w["realized"]
        assert a["actor"]==f["actor"]==own and a["target"]==other
        assert f["tick"]==a["start"]==t and a["due"]==t+old.LAGS[a["variant"]]
        assert edge<=f["seq"]==a["charge_seq"]<a["seq"] and f["before"]==sta
        assert f["reason"]=="basic_attack_"+a["variant"] and isclose(-f["delta"],a["cost"])
        assert w["cost"]==a["cost"]==old.COST[a["variant"]] and a["seq"] not in scheduled
        clock=cadence[a["seq"]]
        assert not clock["authorized"] and clock["interval"]==actor["basic_attack_interval_ticks"]
        assert clock["startup"]==old.LAGS[a["variant"]] and clock["variant"]==a["variant"]
        scheduled.add(a["seq"])
        checked["ordinary_commits"]+=1
    assert scheduled=={a["seq"]for a in attacks.values()if a["actor"]==own and a["type"]=="ordinary"}
    assert b["focal"]==first


def _physical(spec,b,p,checked):
    own=spec["own"]
    assert spec["input"]==b["input"] and own==b["own"] and list(b["band"])==spec["band"]
    assert b["execution_horizon"]==spec["execution_horizon"]
    rows={k:[dict(zip(p["columns"][k],x,strict=True)) for x in b[k]]
          for k in ("attacks","flow","proposals","timeline","cadence","zones","draws","chains")}
    old._keys(rows,spec,b,checked)
    _windows(rows,b,spec,checked)
    if b["end"]=="time_limit":
        assert b["ticks"]==spec["execution_horizon"] and b["win"] is None
    else:
        assert b["end"]=="elimination" and min(b["final_hp"].values())==0
        assert (b["final_hp"][own]>0)==bool(b["win"])
    assert rows["timeline"][-1]["tick"]==b["ticks"]-int(b["end"]=="time_limit")
    hp={a["combatant_id"]:a["starting_hp"]for a in spec["initial"]["participants"]}
    for a in sorted((x for x in rows["attacks"]if x["result_seq"] is not None),key=lambda q:q["result_seq"]):
        assert a["hp_loss"]==min(a["damage"],hp[a["target"]])
        hp[a["target"]]-=a["hp_loss"]
    assert hp==b["final_hp"]
    values={}
    for cut in CUTS[spec["group"]]:
        bound=old._bounds(cut,b)
        if bound is None:
            values[cut]=None
        else:
            z=values[cut]=old._score(rows,own,*bound)
            z.update(ticks=b["ticks"],duration_ticks=b["ticks"]+int(b["end"]=="elimination"),win=b["win"],
                     stalls=b["stalls"],displaced=b["displaced"],false_reactions=b["false_reactions"])
    total=values["whole"]
    for field in ("outgoing","incoming","score","starts","dodge_sta","spent","regen"):
        assert isclose(total[field],b[field],abs_tol=1.e-6)
    initial=next(a for a in spec["initial"]["participants"]if a["combatant_id"]==own)
    assert isclose(initial["starting_stamina"]+total["regen"]-total["spent"],b["end_sta"],abs_tol=.00001)
    assert b["stalls"]==int(spec["group"]=="full" and b["end"]=="time_limit")
    assert b["false_reactions"]==b["ledger"]["false_reactions"]
    assert b["displaced"]==sum(bool(w["applied"] and w["start_seq"] is not None and
        (w["guard"] or w["parry"] is not None or w["tick"]<w["dodge"]))for w in b["windows"])
    checked["physical"]+=1
    return values

def _cell(w,which):
    if w is None:return None
    if which=="F":
        if type(w["feedback"]) is not bool:return None
        return "damage" if w["feedback"] else "zero"
    assert which=="S"
    return "high" if w["sta"]/w["cap"]>=.8 else "low"


def _request(w,label,tables):
    if w is None or label=="N":return None
    if label in ("A","B"):return PAIR[int(label=="B")]
    cell=_cell(w,label)
    return None if cell is None else tables[label]["cells"][cell]["action"]


def _one(spec,r,p,tables,checked):
    group=spec["group"]
    for k in ("id","group","own","learner","opponent","side","role"):assert spec[k]==r[k]
    labels=LABELS[group]
    assert set(r["arms"])|set(r["aliases"])==set(labels)==set(r["requests"])
    values={k:_physical(spec,b,p,checked)for k,b in r["arms"].items()}
    reference=r["arms"][old._resolve(r,labels[0])]
    focal=reference["focal"]
    assert r["tick"]==(focal["tick"] if focal else None)
    arms={}
    paths={}
    for label in labels:
        key=old._resolve(r,label)
        b=paths[label]=r["arms"][key]
        old._same_state(reference,b)
        w=b["focal"]
        request=_request(w,label,tables)
        assert r["requests"][label]==request,(r["id"],label,request,r["requests"][label])
        if w is not None:
            assert all(w[k]==focal[k]for k in ("feedback","feedback_reason","own_result","incoming_result","actor_observation"))
            assert w["selected"]==(request or w["native"])
            if w["realized"] is None:
                assert w["refusal"] and label not in r["aliases"]
        else:assert focal is None
        arms[label]=dict(values=values[key],request=request,selected=w["selected"] if w else None,
            realized=w["realized"] if w else None,changed=int(bool(w) and w["realized"] is not None and w["realized"]!=w["native"]))
    differs={}
    for pair in PAIRS:
        l,h=pair.split("-")
        if l in arms and h in arms:
            differs[pair]=old._same_state(paths[l],paths[h])
            assert differs[pair]==(arms[l]["selected"]!=arms[h]["selected"])
    checked["aliases"]+=len(r["aliases"])
    return dict(id=spec["id"],learner=spec["learner"],opponent=spec["opponent"],role=spec["role"],side=spec["side"],
                band="%d-%d"%tuple(spec["band"]),eligible=focal is not None,F=_cell(focal,"F"),S=_cell(focal,"S"),
                channel=focal["feedback_reason"] if focal else None,
                energy=("below_60" if focal["sta"]/focal["cap"]<.60 else "60_to_80" if focal["sta"]/focal["cap"]<.80
                        else "at_least_80") if focal else None,arms=arms,disagrees=differs)


def _sample(r):
    if not r["eligible"]:return None,"no_opportunity"
    if r["F"] is None:return None,"unknown"
    if any(r["arms"][k]["realized"]!=a for k,a in zip("AB",PAIR)):return None,"not_committed"
    a,b=(r["arms"][k]["values"]["24"] for k in "AB")
    if a is None or b is None:return None,"truncated"
    points=100*(a["score"]-b["score"])
    assert isclose(round(points),points,abs_tol=1.e-6)
    return dict(id=r["id"],learner=r["learner"],opponent=r["opponent"],F=r["F"],S=r["S"],delta_cp=round(points)),None


def _summary(rows):
    n=len({x["id"]for x in rows})
    assert n==len(rows)
    people=sorted({x["learner"]for x in rows})
    opponents=sorted({x["opponent"]for x in rows})
    cp=sum(x["delta_cp"]for x in rows)
    enough=n>=8 and len(people)>=3 and len(opponents)>=3
    return dict(n=n,sum_cp=cp,mean=round(cp/(100*n),8) if n else None,learners=people,opponents=opponents,
                supported=enough,action=("jab" if cp>0 else "cross") if enough and cp else None)


def _tables(samples):
    old._index(samples,"id")
    tables={}
    sensitivity={}
    for policy,labels in (("F",("damage","zero")),("S",("high","low"))):
        output=tables[policy]=dict(schema="stage39_pooled_v1",feature=policy,cells={})
        changes=sensitivity[policy]={}
        for label in labels:
            rows=[r for r in samples if r[policy]==label]
            cell=output["cells"][label]=_summary(rows)
            changes[label]={}
            for category in ("learner","opponent"):
                deleted={}
                for who in sorted({x[category] for x in samples}):
                    result=_summary([r for r in rows if r[category]!=who])
                    sign=(result["sum_cp"]>0)-(result["sum_cp"]<0)
                    deleted[who]=dict(n=result["n"],sum_cp=result["sum_cp"],action=result["action"],
                        sign=sign,same_sign=sign==((cell["sum_cp"]>0)-(cell["sum_cp"]<0)))
                changes[label][category]=deleted
    return tables,sensitivity


def _go(tables,n):
    cells=tables["F"]["cells"]
    return n==96 and {x["action"]for x in cells.values()}==set(PAIR)


def _weights(rows):
    rng=random.Random(SEED)
    a=sorted({r["learner"]for r in rows})
    b=sorted({r["opponent"]for r in rows})
    result=[]
    for _ in range(2500):
        s,t=Counter(rng.choices(a,k=len(a))),Counter(rng.choices(b,k=len(b)))
        w=[s[r["learner"]]*t[r["opponent"]]for r in rows]
        if sum(w):result.append(w)
    return result


def _paired(rows,contrast,cut,weights):
    result=old._paired(rows,contrast,cut,weights)
    if result["mean"] is None:return result
    l,h=contrast.split("-")
    vals=[]
    for r in rows:
        a,b=(r["arms"][k]["values"][cut] for k in (l,h))
        vals.append(round(a["score"]-b["score"],8) if a is not None else 0)
    assert round(sum(vals),8)==result["total"]
    i=max(range(len(vals)),key=lambda i:abs(vals[i]))
    omitted={r["id"]:old._avg(vals[:j]+vals[j+1:]) for j,r in enumerate(rows)}
    result.update(loo_room=omitted,influential=dict(id=rows[i]["id"],delta=vals[i],without=omitted[rows[i]["id"]]),
                  changed_outcomes=sum(x!=0 for x in vals),by_band=old._parts(rows,vals,"band")[0],
                  median_relative_duration=round(median(r["arms"][l]["values"]["whole"]["ticks"]/
                    max(1,r["arms"][h]["values"]["whole"]["ticks"])-1 for r in rows),8))
    return result


def _coverage(rows):
    return dict(n=len(rows),eligible=sum(x["eligible"]for x in rows),known=sum(x["F"] is not None for x in rows),
        unknown=sum(x["eligible"] and x["F"] is None for x in rows),
        feedback=dict(Counter(x["F"] or ("unknown" if x["eligible"] else "absent") for x in rows)),
        energy=dict(Counter(x["energy"] or "absent"for x in rows)),
        reasons=dict(Counter(x["channel"] or "absent" for x in rows)))


def _group(name,specs,records):
    rows=[records[s["id"]]for s in specs if s["id"]in records]
    absent=[s["id"]for s in specs if s["id"]not in records]
    result=dict(_coverage(rows),planned=len(specs),missing=absent,learners=len({r["learner"]for r in rows}),
                opponents=len({r["opponent"]for r in rows}),totals={},contrasts={},overrides={},behavior={},by_room={})
    if not rows:return result
    labels=LABELS[name]
    for label in labels:
        count=sum(r["arms"][label]["changed"]for r in rows)
        result["overrides"][label]=dict(decisions=count,cases=count)
    def subgroup(items):
        data=_coverage(items)
        data["disagree"]={key:sum(x["disagrees"][key] for x in items) for key in PAIRS}
        data["requests"]={k:dict(Counter(x["arms"][k]["request"] or "native" for x in items if x["eligible"]))
                           for k in labels}
        data["changes"]={k:sum(r["arms"][k]["changed"]for r in items) for k in labels}
        data["FS_agree"]=data["eligible"]-data["disagree"]["F-S"]
        data["F_abstained"]=data["requests"]["F"].get("native",0)
        data["S_abstained"]=data["requests"]["S"].get("native",0)
        return data
    result.update(all_behavior=subgroup(rows))
    for k,out in (("learner","behavior"),("opponent","opponent_behavior"),("band","bands"),
                  ("energy","energy_bands"),("F","feedback_groups")):
        result[out]={val:subgroup([x for x in rows if x[k]==val])for val in sorted({r[k]for r in rows if r[k] is not None})}
    weights=_weights(rows)
    for cut in CUTS[name]:
        totals=result["totals"][cut]={}
        for label in labels:
            vals=[x["arms"][label]["values"][cut]for x in rows if cut=="whole" or x["eligible"]]
            if not vals or any(x is None for x in vals):
                totals[label]=None
                continue
            totals[label]={k:round(sum(x[k] for x in vals),8)for k in vals[0] if k!="win"}
            totals[label].update(adjudicated=sum(x["win"] is not None for x in vals),wins=sum(x["win"]==1 for x in vals))
        result["contrasts"][cut]={key:_paired(rows,key,cut,weights)for key in PAIRS}
    for r in rows:
        result["by_room"][r["id"]]=dict(learner=r["learner"],opponent=r["opponent"],band=r["band"],F=r["F"],S=r["S"],
           eligible=r["eligible"],channel=r["channel"],energy=r["energy"],disagrees=r["disagrees"],
           decisions={k:{field:a[field] for field in ("request","selected","realized")} for k,a in r["arms"].items()},
           wins={k:a["values"]["whole"]["win"]for k,a in r["arms"].items()})
    return result


def _gate(group):
    if group["missing"] or group["n"]!=48:return dict(proceed=False,complete=False)
    m=group["contrasts"]["48"]
    requests=group["all_behavior"]["requests"]["F"]
    compared=[m[k]for k in ("F-N","F-A","F-B","F-S")]
    checks=dict(bands=len(group["bands"])==2 and all(x["eligible"]>=10 for x in group["bands"].values()),
                both=all(requests.get(k,0)>0 for k in PAIR),
                different=any(x["decisions"]["F"]["realized"]!=x["decisions"]["S"]["realized"]
                              for x in group["by_room"].values()),
                positive=all(x["mean"] is not None and x["mean"]>0 for x in compared),
                safe=all(x["safety"] for x in compared))
    return dict(proceed=all(checks.values()),complete=True,checks=checks)


def verify(e):
    if not __debug__:raise ValueError("assertions required")
    p=e["protocol"]
    assert old._digest(p)==e["protocol_sha256"] and p["bootstrap_seed"]==SEED
    limits=dict(min_offense_delta=-1,max_dodge_sta_delta=12,max_relative_duration_growth=.05,
        max_displaced=0,max_extra_stalls=0,max_extra_false=0,max_win_loss=0,efficacy_min_rooms=12,
        efficacy_min_students=6,efficacy_min_opponents=6,minimum_students_improved=4,gain_hp=1,positive_lower95_vs_both=True)
    assert all(p["thresholds"][k]==v for k,v in limits.items())
    specs=_specs(p)
    complete=old._index([r for r in e["records"] if r["status"]=="complete"],"id")
    assert set(complete)<={s["id"]for s in p["inputs"]}
    checked=Counter(inputs=len(p["inputs"]),complete=len(complete),later_overrides=0,extra_draws=0)
    samples=[]
    practice=[]
    excluded={}
    for spec in specs["practice"]:
        identity=spec["id"]
        if identity not in complete:
            excluded[identity]="missing"
            continue
        row=_one(spec,complete[identity],p,None,checked)
        practice.append(row)
        sample,why=_sample(row)
        if why:excluded[identity]=why
        else:samples.append(sample)
    assert e["samples"]==samples
    tables,sensitivity=_tables(samples)
    assert old._digest(tables)==old._digest(e["models"])
    serialized={key:json.dumps(x,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")) for key,x in tables.items()}
    assert e["serialized"]==serialized
    proceed=_go(tables,len(practice))
    assert e["practice_gate"]["proceed"]==proceed
    groups={}
    for g in ("short","full"):
        rows={}
        for spec in specs[g]:
            identity=spec["id"]
            if identity in complete:
                assert proceed
                rows[identity]=_one(spec,complete[identity],p,tables,checked)
        groups[g]=_group(g,specs[g],rows)
    admission=_gate(groups["short"])
    if e.get("admission") is not None:assert admission["proceed"]==e["admission"]["proceed"]
    if groups["full"]["n"]:assert admission["proceed"]
    practice_summary=dict(_coverage(practice),pairs=len(samples),exclusions=excluded,log_sha256=old._digest(samples),
        learners=dict(Counter(x["learner"]for x in samples)),proceed=proceed,
        bands={k:_coverage([r for r in practice if r["band"]==k]) for k in ("24-55","64-95")})
    return dict(checked=dict(checked),practice=practice_summary,tables=tables,sign_stability=sensitivity,
                model_hashes={k:old._digest(m)for k,m in tables.items()},groups=groups,
                admission=admission,full_gate=old._efficacy(groups["full"]))


if __name__=="__main__":
    print(json.dumps(verify(json.loads(Path(sys.argv[1]).read_bytes())),sort_keys=True,ensure_ascii=False))
