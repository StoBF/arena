"""Independent stage 3.6 receipt reader: standard library and exported rows only.

python -B -X utf8 tests/stage36_verify.py <learning_evidence.json>
"""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import random
from statistics import mean
import sys


COST = {"jab": 6, "cross": 7, "hook": 8}
LAGS = {"jab": 1, "cross": 2, "hook": 4}
CUTS = {"U": ("4", "12", "24", "71", "whole"), "fresh": ("24", "48", "whole"), "full": ("whole",)}
PREFIX = ("tick", "own", "target", "previous_seq", "prefix_length", "prefix", "state",
          "rng", "key_hash", "roll", "native", "proposed", "sta", "candidates", "view", "actors")
STAMP = ("events", "terminal", "rng", "ticks", "end", "event_count")
LIMITS = dict(min_offense_delta=-1, max_dodge_sta_delta=12, max_relative_duration_growth=.05,
              max_displaced=0, max_extra_stalls=0, max_extra_false=0, max_win_loss=0,
              efficacy_min_rooms=12, efficacy_min_students=6, efficacy_min_opponents=6,
              minimum_students_improved=4, gain_hp=1, positive_lower95_vs_both=True)


def _digest(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def _draw(*fields):
    value = sha256("|".join(map(str, fields)).encode()).digest()
    return value.hex(), int.from_bytes(value[:8], "big") / 2**64, int.from_bytes(value[8:16], "big")


def _unique(rows, key):
    index = {key(r): r for r in rows}
    assert len(index) == len(rows), "duplicate identity"
    return index


def _resolve(record, arm):
    seen = set()
    while arm in record["aliases"]:
        assert arm not in seen and arm not in record["arms"], "ambiguous alias"
        seen.add(arm)
        arm = record["aliases"][arm]
    assert arm in record["arms"], "dangling alias"
    return arm


def _replay_keys(row, decoded, spec, counts):
    seed, uuid = spec["initial"]["seed_fingerprint"], spec["initial"]["battle_uuid"]
    for shot in decoded["attacks"]:
        if shot["hit_key"] is None:
            continue
        category = "counter" if shot["type"] == "counter" else "basic"
        k, roll, _ = _draw(seed, uuid, shot["result_tick"], shot["actor"], shot["target"],
                            "basic", category, "", "hit")
        assert k == shot["hit_key"] and round(roll, 12) == shot["hit_roll"]
        counts["hit_keys"] += 1
    for z in decoded["zones"]:
        seq = row.get("counter_sources", {}).get(str(z["seq"]), z["seq"])
        k, roll, _ = _draw(seed, uuid, z["tick"], z["source"], z["target"], seq, z["variant"], "hit_location")
        assert z["key"] == k and math.isclose(z["roll"], roll, abs_tol=1e-10)
        counts["zone_keys"] += 1
    for z in decoded["draws"]:
        k, roll, timing = _draw(seed, z["actor"], z["seq"], "parry")
        assert (z["parry_key"], z["roll"], z["timing_roll"]) == (k, roll, timing / 2**64)
        counts["parry_keys"] += 1
    for z in decoded["chains"]:
        if not z["key"]:
            continue
        k, roll, index = _draw(seed, z["actor"], z["previous_seq"], "chain")
        assert z["available"] and z["key"] == k and z["roll"] == roll
        offer = z["candidates"][index % len(z["candidates"])]
        assert z["selected"] == (offer if roll < z["willingness"] else None)
        counts["chain_keys"] += 1


def _masked(approved, reason, proposed, sta, applied):
    # J uses the original proposal price, never the cheaper jab price.
    return bool(applied and not approved and reason == "tactical_preference" and
                proposed in COST and sta - COST[proposed] >= 12)


def _action(native, proposed, applies, arm):
    assert arm in ("N", "F", "J")
    if not applies or native != "stop" or arm == "N":
        return native
    return proposed if arm == "F" else "jab"


def _windows(row, decoded, spec, counts):
    own = spec["own"]
    attacks = _unique(decoded["attacks"], lambda t: t["seq"])
    debits = _unique(decoded["flow"], lambda t: t["seq"])
    cadence = _unique(decoded["cadence"], lambda t: t["seq"])
    native = _unique(decoded["chains"], lambda t: (t["tick"], t["actor"], t["target"], t["previous_seq"]))
    all_triples = set()
    for key, c in native.items():
        tick, actor, target, prev = key
        if actor != own or not c["available"] or tuple(c["candidates"]) != tuple(COST):
            continue
        parent = attacks[prev]
        if (parent["variant"] == "jab" and parent["outcome"] == "hit" and parent["target"] == target
                and parent["actor"] == own and parent["result_tick"] == tick-1):
            all_triples.add(key)
    windows = row["windows"]
    assert len(windows) == len(all_triples)
    observed = set()
    masks = []
    for i,w in enumerate(windows):
        t, prev = w["tick"], w["previous_seq"]
        key = (t,w["own"],w["target"],prev)
        assert key in all_triples and key not in observed
        observed.add(key)
        c, parent = native[key], attacks[prev]
        assert w["own"] == own and w["target"] == spec["enemy"] and w["line"]
        assert tuple(w["candidates"]) == tuple(COST) and w["sta"] == c["sta"] >= 8
        assert parent["result_kind"] == "DAMAGE" and parent["result_seq"] < w["prefix_length"]
        assert w["opened"] == t-1 and w["until"] > t and w["prior_recovery"] == t+2
        k, roll, word = _draw(spec["initial"]["seed_fingerprint"],own,prev,"chain")
        proposed = tuple(COST)[word % 3]
        assert (k,roll,proposed) == (w["key_hash"],w["roll"],w["proposed"])
        approved = roll < c["willingness"]
        assert c["willingness"] == w["willingness"]
        assert w["native"] == (proposed if approved else "stop")
        assert w["native"] == (c["selected"] or "stop")
        assert w["actors"][own]["sta"] == w["view"]["sta"] == w["sta"]
        assert w["applied"] == (spec["group"] == "full" or (i == 0 and t <= 47))
        mask = _masked(approved,c["reason"],proposed,w["sta"],w["applied"])
        masks.append(mask)
        if "mask" in w:
            assert w["mask"] == mask
        if not mask:
            assert w["selected"] == w["native"]
        if w["realized"] is None:
            assert w["refusal"] and w["start_seq"] is None and not w["cost"]
            counts["late_refusals"] += 1
        elif w["realized"] == "stop":
            assert w["selected"] == "stop" and w["start_seq"] is None and w["charge_seq"] is None and not w["cost"]
        else:
            name = w["realized"]
            shot, payment = attacks[w["start_seq"]], debits[w["charge_seq"]]
            assert shot["type"] == "chain" and shot["variant"] == w["selected"] == name
            assert shot["actor"] == payment["actor"] == own and shot["target"] == w["target"]
            assert payment["tick"] == shot["start"] == t and shot["due"] == t + LAGS[name]
            assert payment["seq"] == shot["charge_seq"] and w["prefix_length"] <= payment["seq"] < shot["seq"]
            assert payment["reason"] == "basic_attack_" + name and math.isclose(payment["before"],w["sta"])
            assert shot["cost"] == w["cost"] == COST[name] and math.isclose(-payment["delta"], COST[name])
            assert cadence[shot["seq"]]["previous"] == prev and cadence[shot["seq"]]["authorized"]
            counts["commits"] += 1
        counts["windows"] += 1
    chosen = next((w for w in windows if w["applied"]), None)
    assert row["focal"] == chosen and observed == all_triples
    return masks


def _cut(rows, own, edge, start, end):
    """Inclusive through the requested tick, but nothing earlier in the decision tick."""
    sent = taken = lost = dealt = starts = counters = blocks = perfect = parries = interrupted = 0
    chain = spent = restored = dodge = 0.
    for x in rows["attacks"]:
        if x["actor"] == own and x["seq"] >= edge and x["start"] <= end:
            starts += 1
            counters += x["type"] == "counter"
            if x["type"] == "chain":
                chain += x["cost"]
        if (x["result_seq"] is None or x["result_seq"] < edge or x["result_tick"] is None
                or x["result_tick"] > end):
            continue
        if x["actor"] == own:
            sent += x["damage"]
            dealt += x["hp_loss"]
            interrupted += x["outcome"] in ("interrupted","prior_ko","target_left_contact")
        else:
            assert x["target"] == own
            taken += x["damage"]
            lost += x["hp_loss"]
            blocks += x["outcome"] == "block"
            perfect += x["outcome"] == "perfect_block"
            parries += x["outcome"] == "parried"
    for f in rows["flow"]:
        if f["actor"] != own or f["seq"] < edge or f["tick"] > end:
            continue
        spent += max(0,-f["delta"])
        restored += max(0,f["delta"])
        if f["reason"] == "dodge_attempt":
            dodge -= f["delta"]
    denied = sum(p["actor"] == own and p["reason"] == "insufficient_sta" and start <= p["tick"] <= end
                 for p in rows["proposals"])
    return dict(outgoing=sent,incoming=taken,hp_lost=lost,hp_dealt=dealt,score=round(sent-taken-.02*dodge,8),
                hp_margin=dealt-lost,margin=sent-taken,dodge_sta=round(dodge,8),chain_sta=round(chain,8),
                spent=round(spent,8),regen=round(restored,8),starts=starts,denied=denied,counters=counters,
                blocks=blocks,perfect=perfect,parries=parries,interrupted=interrupted)


def _bounds(group, cut, ticks, end, window):
    last = ticks-1 if end == "time_limit" else ticks
    if cut == "whole":
        return 0,0,last
    if not window:
        return None
    t = window["tick"]
    requested = 71 if group=="U" and cut=="71" else t+int(cut)
    if requested > last and end != "elimination":
        return None
    return window["prefix_length"],t,min(last,requested)


def _physical(spec, branch, columns, counts):
    assert branch["input"] == spec["input"] and branch["own"] == spec["own"]
    group, own = spec["group"], spec["own"]
    limit = spec["execution_horizon"]
    assert limit == {"U":72,"fresh":96,"full":1200}[group]
    assert branch.get("execution_horizon",limit)==limit
    rows = {k: [dict(zip(columns[k],row,strict=True)) for row in branch[k]] for k in (
        "attacks","flow","cadence","chains","proposals","zones","draws","timeline")}
    _replay_keys(branch,rows,spec,counts)
    masks = _windows(branch,rows,spec,counts)
    values={}
    for cut in CUTS[group]:
        bound = _bounds(group,cut,branch["ticks"],branch["end"],branch["focal"])
        values[cut] = None if bound is None else _cut(rows,own,*bound)
    total=values["whole"]
    for field in ("outgoing","incoming","score","starts","dodge_sta"):
        assert math.isclose(total[field],branch[field],abs_tol=1.e-6)
    if branch["end"] == "time_limit":
        assert branch["ticks"] == limit
        assert rows["timeline"][-1]["tick"] == branch["ticks"]-1
        if group != "full":
            assert branch["win"] is None
    if branch["end"] == "elimination":
        assert rows["timeline"][-1]["tick"] == branch["ticks"]
        assert (branch["final_hp"][own]>0)==bool(branch["win"])
        assert min(branch["final_hp"].values())==0
    initial = next(a for a in spec["initial"]["participants"] if a["combatant_id"]==own)
    assert math.isclose(initial["starting_stamina"]+total["regen"]-total["spent"],branch["end_sta"],abs_tol=.00001)
    assert initial["starting_hp"]-total["hp_lost"]==branch["final_hp"][own]
    assert branch["stalls"]==int(group=="full" and branch["end"] in ("timeout","time_limit","max_ticks","technical_failure"))
    assert branch["false_reactions"]==branch["ledger"]["false_reactions"]
    assert branch["displaced"]==sum(w["start_seq"] is not None and
        (w["actors"][own]["guard"] or w["actors"][own]["parry"] is not None or
         w["actors"][own]["dodge"]>w["tick"]) for w in branch["windows"])
    for label,metric in values.items():
        if metric is not None:
            metric.update(ticks=branch["ticks"],win=branch["win"],stalls=branch["stalls"],
                          displaced=branch["displaced"],false_reactions=branch["false_reactions"])
    counts["physical"]+=1
    return dict(values=values,masks=masks)


def _prior(spec,label,branch,counts):
    old=spec.get("archive",{}).get(label)
    if old is None:
        return
    assert all(branch[k]==old[k] for k in STAMP+("prefix48","n48","state48","rng48"))
    w=branch["focal"] or {}
    for orig,actual in (("action","realized"),("charge","charge_seq"),("prefix","prefix"),
                        ("state","state"),("decision_rng","rng"),("start","start_seq"),("price","cost")):
        assert old[orig]==w.get(actual)
    counts["archive_matches"]+=1


def _one(spec,record,columns,counts):
    assert record["input"]==spec["input"]
    for k in ("own","group","learner","opponent","side","role"):
        assert record[k]==spec[k]
    verified={k:_physical(spec,b,columns,counts) for k,b in record["arms"].items()}
    reference=record["arms"]["N"]
    focus=reference["focal"]
    assert record["tick"]==(focus["tick"] if focus else None)
    if spec["group"]=="U":
        assert spec["key"]==({k:focus[k] for k in ("tick","own","target","previous_seq")} if focus else None)
        assert spec["planned_override"]==any(verified["N"]["masks"])
    for check in record.get("controls",{}).values():
        if not isinstance(check,dict) or not check.get("events"):
            continue
        assert all(check.get(k) is None or check[k]==reference[k] for k in STAMP)
        counts["controls"]+=1
    labels=record["arms"].keys() | record["aliases"].keys()
    assert labels <= {"N","F","J"}
    resolved={}
    for label in sorted(labels):
        k=_resolve(record,label)
        branch=record["arms"][k]
        assert branch["rng"]["initial"]==reference["rng"]["initial"]
        if focus:
            w=branch["focal"]
            assert w and all(w[field]==focus[field] for field in PREFIX)
        else:
            assert not branch["focal"]
        masks=verified[k]["masks"]
        for decision,allowed in zip(branch["windows"],masks,strict=True):
            assert decision["selected"]==_action(decision["native"],decision["proposed"],allowed,label)
            if "override" in decision:
                replaced=decision["selected"]!=decision["native"]
                assert decision["override"]==replaced
                assert decision["proposal_cost"]==COST[decision["proposed"]]
                assert decision["requested_cost"]==(COST[decision["selected"]] if replaced else 0)
                assert decision["request"]==(decision["selected"] if replaced else None)
        changes=sum(w["selected"]!=w["native"] for w in branch["windows"])
        if changes==0:
            assert all(branch[field]==reference[field] for field in STAMP)
        if spec["group"]=="U":
            _prior(spec,label,branch,counts)
        resolved[label]=dict(values=verified[k]["values"],changed=changes,mask=sum(masks))
    counts["aliases"]+=len(record["aliases"])
    return dict(id=record["id"],learner=spec["learner"],opponent=spec["opponent"],role=spec["role"],side=spec["side"],
                eligible=bool(focus),proposed=focus["proposed"] if focus else None,
                baseline_decline=bool(focus and focus["native"]=="stop"),activated=bool(verified["N"]["masks"]
                and any(verified["N"]["masks"])),arms=resolved)


def _bootstrap(rows):
    if not rows:return []
    people=sorted({r["learner"] for r in rows})
    opponents=sorted({r["opponent"] for r in rows})
    rng=random.Random(36001220)
    weights=[]
    for _ in range(2500):
        i=Counter(rng.choices(people,k=len(people)))
        j=Counter(rng.choices(opponents,k=len(opponents)))
        w=[i[row["learner"]]*j[row["opponent"]] for row in rows]
        if sum(w):
            weights.append(w)
    return weights


def _means(rows,deltas,field):
    per=defaultdict(list)
    for r,d in zip(rows,deltas,strict=True):
        per[r[field]].append(d)
    return {str(k):round(mean(v),8) for k,v in sorted(per.items())}


def _paired(rows,arm,ref,cut,weights):
    diffs=[]
    lost_wins=[]
    ratios=[]
    for row in rows:
        lhs,rhs=(row["arms"][k]["values"] for k in (arm,ref))
        a,b=lhs[cut],rhs[cut]
        if not row["eligible"] and cut!="whole":
            assert a is b is None and lhs["whole"]==rhs["whole"]
            a,b=lhs["whole"],rhs["whole"]
        if a is None or b is None:
            return dict(n=len(rows),unresolved=True,mean=None,total=None,safety=False,lost_wins=None)
        if rhs["whole"]["win"]==1 and lhs["whole"]["win"]!=1:
            lost_wins.append(row["id"])
        ratios.append(lhs["whole"]["ticks"]/max(1,rhs["whole"]["ticks"])-1)
        diffs.append({k:round(a[k]-b[k],8) for k in a if k!="win"})
    delta=[r["score"] for r in diffs]
    eligible=[d for r,d in zip(rows,delta) if r["eligible"]]
    overridden=[d for r,d in zip(rows,delta) if r["arms"][arm]["changed"] or r["arms"][ref]["changed"]]
    samples=sorted(sum(w*d for w,d in zip(ws,delta))/sum(ws) for ws in weights)
    limits=[round(samples[round((len(samples)-1)*q)],8) for q in (.025,.975)] if samples else None
    ids=sorted({r["learner"] for r in rows})
    omit={str(i):round(mean(d for r,d in zip(rows,delta) if r["learner"]!=i),8) for i in ids if len(ids)>1}
    means={k:round(mean(z[k] for z in diffs),8) for k in diffs[0]}
    checks=dict(offense=means["outgoing"]>=-1,extra_active_sta=means["dodge_sta"]<=12,
                duration=mean(ratios)<=.05,no_lost_win=not lost_wins,stalls=means["stalls"]<=0,
                no_displacement=means["displaced"]<=0,no_false=means["false_reactions"]<=0)
    return dict(n=len(rows),mean=means["score"],total=round(sum(delta),8),means=means,
                eligible_n=len(eligible),eligible_mean=round(mean(eligible),8) if eligible else None,
                override_n=len(overridden),override_mean=round(mean(overridden),8) if overridden else None,
                better=sum(x>0 for x in delta),tied=delta.count(0),worse=sum(x<0 for x in delta),
                by_learner=_means(rows,delta,"learner"),by_opponent=_means(rows,delta,"opponent"),
                by_role=_means(rows,delta,"role"),by_side=_means(rows,delta,"side"),
                loo=omit,boot=len(samples),ci95=limits,checks=checks,safety=all(checks.values()),
                lost_wins=lost_wins,relative_duration=round(mean(ratios),8),
                material=means["score"]>=1 and bool(limits and limits[0]>0))


def _group(group,specs,records):
    rows=[records[s["id"]] for s in specs if s["id"] in records]
    absent=[s["id"] for s in specs if s["id"] not in records]
    result=dict(n=len(rows),planned=len(specs),missing=absent,eligible=sum(r["eligible"] for r in rows),
                native_mask=sum(r["activated"] for r in rows),
                counts=pack_labels(rows),learners=len({r["learner"] for r in rows}),
                opponents=len({r["opponent"] for r in rows}),overrides={},totals={},contrasts={})
    if not rows:return result
    arms=set.intersection(*(set(r["arms"]) for r in rows))
    assert {"N"} <= arms and (group=="full" or arms=={"N","F","J"})
    assert all(arms==set(r["arms"]) for r in rows)
    for label in sorted(arms):
        result["overrides"][label]=dict(decisions=sum(r["arms"][label]["changed"] for r in rows),
            cases=sum(bool(r["arms"][label]["changed"]) for r in rows))
    weights=_bootstrap(rows)
    for cut in CUTS[group]:
        out=result["totals"][cut]={}
        for label in sorted(arms):
            vals=[r["arms"][label]["values"][cut] for r in rows if cut=="whole" or r["eligible"]]
            if not vals or any(x is None for x in vals):
                out[label]=None
                continue
            out[label]={k:round(sum(x[k] for x in vals),8) for k in vals[0] if k!="win"}
            out[label].update(adjudicated=sum(x["win"] is not None for x in vals),wins=sum(x["win"]==1 for x in vals))
        result["contrasts"][cut]={a+"-"+b:_paired(rows,a,b,cut,weights)
            for a,b in (("F","N"),("J","N"),("J","F")) if {a,b}<=arms}
    return result


def pack_labels(rows):
    return dict(Counter(r["proposed"] if r["baseline_decline"] else "native_approval" if r["eligible"] else "no_window"
                        for r in rows))


def _admission(group,arm):
    key=arm+"-N"
    if group["n"]!=96 or group["missing"]:
        return dict(pass_gate=False,incomplete=True)
    lo,hi=(group["contrasts"][k][key] for k in ("24","48"))
    if lo["mean"] is None or hi["mean"] is None:
        return dict(pass_gate=False,unresolved=True)
    improved=sorted(k for k,v in hi["by_learner"].items() if v>0)
    return dict(pass_gate=bool(lo["mean"]>0 and hi["mean"]>0 and len(improved)>=3
                          and lo["safety"] and hi["safety"]),
                improved=improved,short_mean=lo["mean"],long_mean=hi["mean"],
                safe_24=lo["safety"],safe_48=hi["safety"])


def _effect(group):
    result={}
    if not group["n"]:return result
    for name,pair in group["contrasts"]["whole"].items():
        if not name.endswith("-N") or pair["mean"] is None:continue
        better=sum(v>0 for v in pair["by_learner"].values())
        tests=dict(complete=not group["missing"],rooms=group["n"]>=12,learners=group["learners"]>=6,
                   opponents=group["opponents"]>=6,improved=better>=4,
                   effect=pair["material"],safety=pair["safety"])
        result[name]=dict(checks=tests,improved=better,minima_met=all(tests.values()))
    return result


def _audit(audit,prior,completed):
    rows=_unique(audit["old_u"],lambda x:x["id"])
    assert len(rows)==len(prior)==144 and set(rows)=={r["id"] for r in prior}
    by_proposal=Counter()
    u=Counter()
    for spec in prior:
        row=rows[spec["id"]]
        assert spec["input"]==row["input"]
        def old(label,cut):
            return row["physical"][row["paths"][label]]["metrics"][cut]["score"]
        if row["tick"] is None:
            assert all(x==0 for x in row["delta_rule_N"])
            u["empty"]+=1
        else:
            declined=row["native"]=="stop"
            u["declined" if declined else "paid"]+=1
            u["decline_gain" if declined else "paid_gain"]+=old("rule","24")-old("N","24")
            u["vs_jab_24"]+=old("rule","24")-old("jab","24")
            u["vs_jab_end"]+=old("rule","t71")-old("jab","t71")
            if declined:
                by_proposal[row["proposed"]]+=1
                if row["paths"]["F"] is not None:
                    u["available"]+=1
                    u["partial_24"]+=old("F","24")-old("N","24")
                    u["partial_end"]+=old("F","t71")-old("N","t71")
            if row["id"] in completed:
                arms=completed[row["id"]]["arms"]
                for label in ("N","F","J"):
                    if row["paths"][label] is None:continue
                    for k,old_cut in (("4","4"),("12","12"),("24","24"),("71","t71")):
                        assert old(label,old_cut)==arms[label]["values"][k]["score"]
    assert u==dict(empty=85,declined=25,paid=34,decline_gain=150,paid_gain=-31,vs_jab_24=3,
                   vs_jab_end=-16,available=13,partial_24=66,partial_end=-11)
    assert by_proposal==dict(jab=7,cross=6,hook=12)
    dev=audit["dev"]["rows"]
    assert len(dev)==15
    vals=[(x["proposed"],x["physical"][x["paths"]["F"]]["metrics"]["24"]["score"]
          -x["physical"][x["paths"]["N"]]["metrics"]["24"]["score"])for x in dev]
    assert sum(v for _,v in vals)==-23 and sum(v for k,v in vals if k=="hook")==-38
    p=audit["full"]
    assert p["template_kind"]=="short" and p["unplayed"]=="P:011"
    assert len(p["terminal_rows"])==33 and len(p["rule_rows"])==58
    assert all(x["end"]=="elimination" and x["elapsed_ticks"]==x["terminal_tick"]+1
               and x["lethal_tick"] and (x["final_hp"][0]>0)==bool(x["win"]) for x in p["terminal_rows"])
    stops=mature=0
    for x in p["rule_rows"]:
        warning=x["warning"]
        ready=bool(warning and warning["visible"] and warning["first_seen"] is not None
                   and warning["first_seen"]+warning["delay"]<=x["tick"] and warning["remaining"]>0)
        assert ready==x["mature"]
        assert not (ready and warning["variant"] in ("heavy","hook") and warning["remaining"] in (2,3))
        mature+=ready
        action="stop" if x["sta"]-6<12 else "jab" if x["sta"]-7<12 or (x["sta"]-7)/x["cap"]<.60 else "cross"
        assert x["actual"]==action
        stops+=action=="stop"
    assert stops==8 and p["unplayed_learner"] in p["improved"] and len(p["improved"])==3
    return dict(old_u=dict(u),proposals=dict(by_proposal),dev_declines=15,dev_gain=-23,
                full_3_5=33,full_actions=58,stamina_declines=stops,mature=mature)


def verify(e):
    if not __debug__:raise ValueError("assertions required")
    plan=e["protocol"]
    assert _digest(plan)==e["protocol_sha256"]
    assert _digest(e["audit"])==plan["audit_sha256"]
    assert plan["prior_protocol"]=="06e25fd148b7540b62ddb55c47a6bb68eab01afd35c5a21e2996dd8fa7a26981"
    assert plan["bootstrap_seed"]==36001220
    assert plan["mask"]["reserve"]==12 and plan["mask"]["cost"]==COST
    assert all(plan["thresholds"][key]==v for key,v in LIMITS.items())
    specs=_unique(plan["inputs"],lambda s:s["id"])
    groups=defaultdict(list)
    for spec in specs.values():
        assert _digest(spec["initial"])==spec["input"]
        assert spec["seed"]==spec["initial"]["seed_fingerprint"] and spec["battle"]==spec["initial"]["battle_uuid"]
        groups[spec["group"]].append(spec)
    assert {k:len(v) for k,v in groups.items()}==dict(U=144,fresh=96,full=12)
    for k in ("seed","battle","input"):
        assert len({x[k] for x in specs.values()})==len(specs)
    participants={k:{p["hero_id"] for x in cases for p in x["initial"]["participants"]} for k,cases in groups.items()}
    assert len(participants["fresh"])==24 and len(participants["full"])==12
    assert sum(map(len,participants.values()))==len(set.union(*participants.values()))
    counts=Counter(inputs=len(specs))
    completed={}
    for rec in e["records"]:
        if rec["status"]!="complete":continue
        key=rec["id"]
        assert key not in completed
        completed[key]=_one(specs[key],rec,plan["columns"],counts)
    by_group={g:_group(g,groups[g],completed)for g in CUTS}
    admission={a:_admission(by_group["fresh"],a)for a in ("F","J")}
    if e.get("admission"):
        for name,value in admission.items():
            assert value["pass_gate"]==e["admission"][name]["pass_gate"]
    for rec in completed.values():
        if rec["id"] in {s["id"] for s in groups["full"]}:
            assert set(rec["arms"])=={"N"}|{k for k,g in admission.items() if g["pass_gate"]}
    return dict(checked=dict(counts),groups=by_group,admission=admission,full_gate=_effect(by_group["full"]),
                audit=_audit(e["audit"],groups["U"],completed),missing=sorted(set(specs)-set(completed)))


if __name__=="__main__":
    print(json.dumps(verify(json.loads(Path(sys.argv[1]).read_bytes())),sort_keys=True,ensure_ascii=False))
