"""Recount an exported 3.4D evidence object. Standard library only, no simulator or live inputs."""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
from statistics import mean
import sys


ARMS = ("ordinary", "contact", "reserve", "earliest", "readiness")


def _digest(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest()


def _unpack(columns, rows):
    return [dict(zip(columns, row, strict=True)) for row in rows]


def _unique(rows, key):
    result = {key(x): x for x in rows}
    assert len(result) == len(rows)
    return result


def _signature(a):
    return (a["actor"], a["target"], "counter" if a["type"] == "counter" else "basic",
            a["variant"], a["start"], a["due"])


def _draw(text):
    raw = sha256(text.encode()).digest()
    return raw.hex(), int.from_bytes(raw[:8], "big") / 2**64, int.from_bytes(raw[8:16], "big") / 2**64


def _history_before(records, tick):
    candidates = [r for r in records if r["tick"] < tick and r["type"] == "basic"]
    prior = max(candidates, key=lambda x:(x["tick"], x["seq"]), default={})
    interval = prior.get("interval")
    risk = prior["tick"]+interval <= tick if type(interval) is int and interval > 0 else None
    return prior, risk


def _matrix(rows):
    result = {"status":dict(Counter(z[0] for z in rows))}
    for i, key in enumerate(("history", "deadline"), 1):
        counts = dict(TP=0, TN=0, FP=0, FN=0, unknown=0, censored=0, excluded=0)
        for row in rows:
            label, risk = row[0], row[i]
            if label == "censored":
                counts["censored"] += 1
            elif label not in ("closed","retained"):
                counts["excluded"] += 1
            elif risk is None:
                counts["unknown"] += 1
            elif label == "closed":
                counts["TP" if risk else "FN"] += 1
            else:
                counts["FP" if risk else "TN"] += 1
        result[key] = counts
    return result


def _history(data):
    units = _unique(data["units"],lambda z:z["id"])
    sample = []
    for c in data["choices"]:
        unit = units[c["id"]]
        if c["t"] not in c["legal"]:
            assert c["legal"] == [c["T"]] and c["status"] == "contact_only"
            continue
        starts = _unpack(data["columns"]["own_starts"],unit["own_starts"])
        prior = [a for a in starts if a["kind"]!="counter" and a["start"]<c["t"]]
        risk = prior[-1]["start"] + unit["interval"] <= c["t"] if prior and unit["interval"] else None
        kernel = c["previous_deadline"] <= c["t"] if c["previous_deadline"] is not None else None
        assert risk == c["risk"] and kernel == c["diagnostic"]
        if c["T"] in c["legal"]:
            label = "retained"
        elif not c["T_state"]:
            assert c["T"] == 48 and c["result"] == "truncated"
            label = "censored"
        else:
            assert c["T_state"]["phase"] == "startup" and not c["T_state"]["dodge"]
            shot, = (x for x in starts if x["start"] == c["t"])
            assert shot == c["strike"] and c["T_state"]["own_seq"] == shot["seq"]
            label = "closed"
        assert label == c["status"]
        sample.append((label, risk, kernel))
    pairs = _unpack(data["columns"]["early_vs_11"],data["early_vs_11"])
    assert all(r["debit_early"]==r["t"] and r["damage_early"]==r["damage_11"] for r in pairs)
    return dict(_matrix(sample), early_first_pairs=len(pairs), inputs=len(units),
                incoming=sum(z["incoming"] for z in units.values()), choices=len(data["choices"]))


def _parry(plan, cases):
    specs = {z["spec"]["id"]:z for z in plan["inputs"]}
    results = {}
    for r in cases:
        meta = specs[r["id"]]
        assert r["id"] not in results and len(set(r["sequence"])) == 2
        assert _digest(meta["spec"]["initial"]) == meta["spec"]["input"]
        assert not r["credit_for_later_parry"]
        for k, ctrl in r["other_controls"].items():
            assert all(ctrl[s]==meta["original"]["00"][s] for s in ("events","terminal","ticks"))
        rates = []
        for j, name in enumerate(("01","11")):
            arm = r["arms"][name]
            assert arm["stamp"] == meta["original"][name]
            view = arm["preview"]
            assert view["tick"]==meta["decision"] and view["attack"]["seq"]==r["sequence"][j]
            assert arm["first_frame"][25]==arm["first_event"][0]==r["first_event_seq"]
            for seq, d in zip(r["sequence"],arm["detached"],strict=True):
                text = f'{meta["spec"]["seed"]}|{view["actor"]}|{seq}|parry'
                assert d["key"]==text and _draw(text)==(d["sha256"],d["parry_roll"],d["parry_timing_roll"])
                assert d["parry_available"] and d["selected"]==(d["parry_roll"]<d["parry_willingness"])
                assert d["parry_willingness"] == view["preview"]["parry_willingness"]
            assert [x["selected"] for x in arm["detached"]]==[False,True]
            actual = arm["detached"][j]
            assert all(actual[k]==v for k,v in view["preview"].items())
            rates.append([actual["parry_roll"],actual["parry_willingness"]])
        assert rates[0][1] == rates[1][1]
        assert sum(r["net_intervening_events"].values()) == r["sequence"][1]-r["sequence"][0]
        results[r["id"]] = dict(sequence=r["sequence"], draw_and_willingness=rates, credit=False)
    return results


def _physical(spec, branch, columns, count):
    """Rebuild actual attacks, charge receipts, opportunity history, draw identities and outcomes."""
    own = spec["own"]
    assert branch["own"] == own and branch["input"] == spec["input"]
    rows = {k:_unpack(columns[k],branch[k]) for k in (
        "attacks","frames","choices","timeline","flow","payments","cadence","draws","chains")}
    att = _unique(rows["attacks"],lambda x:x["seq"])
    offers = _unique(rows["choices"],lambda x:(x["seq"],x["tick"]))
    frames = _unique(rows["frames"],lambda x:(x["seq"],x["tick"]))
    timeline = _unique(rows["timeline"],lambda x:x["tick"])
    payments = _unique(rows["payments"],lambda x:x["seq"])
    paid = _unique([x for x in rows["flow"] if x["reason"]=="dodge_attempt" and x["actor"]==own],lambda x:x["seq"])
    assert set(offers) == {key for key, f in frames.items() if f["legal"]}
    assert {d["charge"] for d in payments.values()} == set(paid)
    for d in payments.values():
        event = paid[d["charge"]]
        assert event["tick"]==d["tick"] and isclose(-event["delta"],d["cost"]) and d["cost"]==6
        assert d["until_exclusive"]==d["tick"]+2 and d["cooldown_until"]==d["tick"]+12
        # Public STAMINA_SPENT serializes to three decimals; the ledger retains binary64.
        assert all(isclose(d[k],event[k],abs_tol=.000501) for k in ("before","after"))
        if d["policy"]:
            assert offers[d["seq"],d["tick"]]["paid"] and att[d["seq"]]["policy_payment_tick"]==d["tick"]
    for key,c in offers.items():
        frame = frames[key]
        t = c["tick"]
        assert frame["visible"] and frame["dodge_ok"] and not frame["parry_veto"] and not frame["vetoes"]
        assert frame["normal"]=="no_guard" and frame["sta"]==c["sta"]>=12
        assert att[c["seq"]]["variant"]==c["variant"] in ("heavy","hook")
        assert c["remaining"]==att[c["seq"]]["due"]-t in (0,1)
        last, risk = _history_before(rows["cadence"],t)
        assert (last.get("tick"),last.get("interval"),last.get("seq"))==(c["last_start"],c["interval"],c["last_seq"])
        assert c["risk"]==risk and c["previous_deadline"]==timeline.get(t-1,{}).get("next_basic")
        previous = c["previous_deadline"]
        assert c["previous_risk"]==(None if previous is None else previous<=t)
        debit = payments.get(c["seq"])
        assert c["paid"]==bool(debit and debit["policy"] and debit["tick"]==t)
        assert c["prior_paid"]==bool(debit and debit["tick"]<t)
        assert not c["paid"] or c["wanted"]
    by_key = defaultdict(list)
    for a in att.values():
        by_key[_signature(a)].append(a)
        if a["hit_key"]:
            material = (spec["seed"],spec["battle"],str(a["result_tick"]),a["actor"],a["target"],"basic","basic","","hit")
            value, roll, _ = _draw("|".join(material))
            assert value==a["hit_key"] and round(roll,12)==a["hit_roll"]
            count["hit_keys"] += 1
    for x in rows["draws"]:
        assert _draw(f'{spec["seed"]}|{x["actor"]}|{x["seq"]}|parry') == (x["parry_key"],x["roll"],x["timing_roll"])
        count["parry_keys"] += 1
    for x in rows["chains"]:
        if x["key"]:
            assert _draw(f'{spec["seed"]}|{x["actor"]}|{x["previous_seq"]}|chain')[:2] == (x["key"],x["roll"])
            count["chain_keys"] += 1
    outgoing = sum(a["damage"] for a in att.values() if a["actor"]==own)
    incoming = sum(a["damage"] for a in att.values() if a["target"]==own)
    self_flow = [r for r in rows["flow"] if r["actor"]==own]
    metrics = dict(incoming=incoming,outgoing=outgoing,dodge_sta=6*len(paid),
        starts=sum(a["actor"]==own for a in att.values()),
        guards=sum(f["reason"]=="guard_enter" for f in self_flow),
        parries=sum(f["reason"]=="parry" for f in self_flow),
        displaced=sum(f["legal"] and f["decision"]=="dodge" and (f["parry_veto"] or f["normal"]!="no_guard")
                      for f in frames.values()),
        stalls=int(spec["kind"]=="full" and branch["end"] in ("time_limit","max_ticks","timeout","technical_failure")))
    metrics["score"] = round(outgoing-incoming-.02*metrics["dodge_sta"],6)
    assert all(isclose(branch[k],v,abs_tol=1e-6) for k,v in metrics.items())
    metrics.update(ticks=branch["ticks"],win=int(branch["win"] or 0),adjudicated=int(branch["win"] is not None),
                   false_reactions=branch["ledger"]["false_reactions"],attempts=sum(c["paid"] for c in offers.values()),
                   early_paid=sum(c["paid"] and c["remaining"]==1 for c in offers.values()),
                   incoming_starts=sum(a["target"]==own for a in att.values()),opportunities=len({k[0] for k in offers}))
    count.update(physical=1,offers=len(offers),payments=len(paid))
    return dict(att=att,by_key=by_key,offers=offers,frames=frames,payments=payments,
                last=max(timeline,default=-1),metrics=metrics)


def _behavior(label, record):
    for c in record["offers"].values():
        if c["prior_paid"] or label=="ordinary":
            wanted = False
        elif c["remaining"]==0:
            wanted = label!="reserve" or c["sta"]>=24
        else:
            wanted = label=="earliest" or (label=="readiness" and c["risk"] is True)
        assert c["wanted"]==wanted


def _status(arm,a):
    seq, T = a["seq"],a["due"]
    if T > arm["last"] or a["outcome"]=="truncated":
        return "censored"
    if a["outcome"]=="parried":
        return "parried"
    if a["result_kind"] not in ("DAMAGE","MISS","DODGE") or a["result_tick"]!=T:
        return a["outcome"] or "unresolved"
    if (seq,T) in arm["offers"]:
        return "retained"
    frame = arm["frames"].get((seq,T))
    if not frame or not frame["visible"]:
        return "unobserved"
    fired = [r for r in arm["att"].values() if r["actor"]==a["target"] and r["start"]==T-1 and r["type"]!="counter"]
    if len(fired)==1 and "committed" in frame["vetoes"] and not frame["dodge_ok"]:
        return "closed"
    return "other_veto"


def _strict(arms,a):
    sig = _signature(a)
    group = [arms[k] for k in ("ordinary","contact","readiness")]
    match = [r["by_key"].get(sig,[]) for r in group]
    if not all(len(m)==1 for m in match):
        return "missing_or_colliding"
    x,y,z = [m[0] for m in match]
    t = x["due"]-1
    f = [r["frames"].get((m["seq"],t)) for r,m in zip(group,(x,y,z))]
    if not all(q and q["legal"] and q["normal"]=="no_guard" and not q["parry_veto"] for q in f):
        return "different_offer"
    if any(not f[0][k] or len({q[k] for q in f})!=1 for k in ("prefix","state","rng")):
        return "different_prefix"
    if _status(group[0],x)!="closed" or _status(group[1],y)!="closed":
        return "no_matched_closure"
    if not all(q["hp_loss"]>0 and q["result_kind"]=="DAMAGE" for q in (x,y)):
        return "no_positive_control_loss"
    d = group[2]["payments"].get(z["seq"])
    if not (d and d["policy"] and d["tick"]==z["policy_payment_tick"]==t and t<=x["due"]<d["until_exclusive"]):
        return "no_early_payment"
    if not x["hit_key"] or len({(q["hit_key"],q["hit_roll"]) for q in (x,y,z)})!=1:
        return "different_draw"
    if not (z["in_active_window"] and z["result_kind"]=="DODGE" and z["result_tick"]==z["due"]
            and z["hp_loss"]==0 and z["hit_roll"]<z["passive_threshold"]):
        return "not_saved"
    return "strict"


def _group(specs, completed, gates):
    records = [(s,completed[s["id"]]) for s in specs if s["id"] in completed]
    result = dict(planned=len(specs),completed=len(records),learners=len({s["learner"] for s,_ in records}),
                  opponents=len({s["opponent"] for s,_ in records}),missing=[s["id"] for s in specs if s["id"] not in completed])
    if not records:
        return result
    totals = {arm:Counter() for arm in ARMS}
    prediction, witnesses, reasons = [], [], Counter()
    for s, arms in records:
        for arm,value in arms.items():
            totals[arm].update(value["metrics"])
        base = arms["ordinary"]
        for c in base["offers"].values():
            if c["remaining"]!=1:
                continue
            a = base["att"][c["seq"]]
            prediction.append((_status(base,a),c["risk"],c["previous_risk"]))
            status = _strict(arms,a)
            reasons[status] += 1
            if status=="strict":
                witnesses.append([s["id"],a["seq"],a["hp_loss"]])
    for value in totals.values():
        value["score"] = round(value["score"],6)
    comparisons = {}
    for arm in ("contact","ordinary","reserve","earliest"):
        av = {k:round((v-totals[arm][k])/len(records),6) for k,v in totals["readiness"].items()}
        deltas = [(s["learner"],a["readiness"]["metrics"]["score"]-a[arm]["metrics"]["score"]) for s,a in records]
        by = {str(h):round(mean(v for i,v in deltas if h==i),6) for h in sorted({i for i,_ in deltas})}
        leave = {str(h):round(mean(v for i,v in deltas if h!=i),6) for h in sorted({i for i,_ in deltas})} if len(by)>1 else {}
        duration = mean(a["readiness"]["metrics"]["ticks"]/max(1,a[arm]["metrics"]["ticks"])-1 for _,a in records)
        checks = dict(effect=av["score"]>=gates["gain_hp"], offense=av["outgoing"]>=gates["min_offense_delta"],
            active_cost=av["dodge_sta"]<=gates["max_dodge_sta_delta"],duration=duration<=gates["max_relative_duration_growth"],
            wins=av["win"]>=-gates["max_win_loss"] if totals[arm]["adjudicated"]==len(records) else None,
            displaced=av["displaced"]<=gates["max_displaced"], stalls=av["stalls"]<=gates["max_extra_stalls"],
            false_reactions=av["false_reactions"]<=gates["max_extra_false"])
        comparisons[arm] = dict(mean=av,relative_duration=round(duration,6),by_learner=by,leave_one_out=leave,
                                 improved=sum(x>0 for x in by.values()), checks=checks)
    result.update(arms=totals,ordinary=_matrix(prediction),readiness_minus=comparisons,
                  direct=dict(strict_rescues=len(witnesses),hp=sum(x[2] for x in witnesses),
                              reasons=reasons,witnesses=witnesses))
    return result


def verify(evidence):
    if not __debug__:
        raise ValueError("assertions required")
    plan = evidence["protocol"]
    assert _digest(plan)==evidence["protocol_sha256"]
    assert _digest(evidence["history"])==plan["history_sha256"]
    spec = _unique(plan["cases"],lambda x:x["id"])
    for s in spec.values():
        assert _digest(s["initial"])==s["input"]
    completed, count = {}, Counter()
    for case in evidence["cases"]:
        if case.get("status")!="complete":
            continue
        key = case["id"]
        assert key not in completed
        s = spec[key]
        aliases = case["aliases"]
        assert not set(aliases).intersection(case["arms"])
        actual = {name:_physical(s,branch,plan["columns"],count) for name,branch in case["arms"].items()}
        arms = {}
        for name in ARMS:
            target = aliases.get(name,name)
            arms[name] = actual[target]
            _behavior(name,arms[name])
            count["alias_arms"] += int(name!=target)
        base = case["arms"][aliases.get("ordinary","ordinary")]
        for control in (case.get("controls") or {}).values():
            if not isinstance(control,dict) or not control:
                continue
            for k in ("events","ticks","terminal","rng"):
                if control.get(k) is not None:
                    assert control[k]==base[k]
            count["controls"]+=1
        if "proof" in s:
            assert all(base[k]==v for k,v in s["proof"].items())
        completed[key]=arms
    groups=defaultdict(list)
    for item in spec.values():
        groups[item["cohort"]].append(item)
    return dict(checked=dict(count),history=_history(evidence["history"]),
                parry=_parry(plan["parry"],evidence["parry"]),
                by_group={name:_group(items,completed,plan["gates"]) for name,items in groups.items()},
                incomplete=[name for name in spec if name not in completed])


if __name__=="__main__":
    print(json.dumps(verify(json.loads(Path(sys.argv[1]).read_bytes())),ensure_ascii=False,sort_keys=True))
