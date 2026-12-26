"""Recount exported follow-up records, without importing the engine or the study.

python -B -X utf8 tests/stage35_verify.py PATH/learning_evidence.json
"""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
from statistics import mean
import sys


STRIKES = ("jab", "cross", "hook")
CONSTANTS = {"choice": ("stop", *STRIKES), "variant": STRIKES}
COST = dict(stop=0, jab=6, cross=7, hook=8)
OFFSET = dict(jab=1, cross=2, hook=4)
RECOVER = dict(jab=4, cross=6, hook=9)


def _digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                             separators=(",", ":")).encode()).hexdigest()


def _index(rows, key):
    values = {key(r): r for r in rows}
    assert len(rows) == len(values), "duplicate identity"
    return values


def _draw(*parts):
    raw = sha256("|".join(map(str, parts)).encode()).digest()
    return raw.hex(), int.from_bytes(raw[:8], "big") / 2**64, int.from_bytes(raw[8:16], "big")


def _unpack(columns, records):
    return [dict(zip(columns, row, strict=True)) for row in records]


def _cut(rows, own, first_seq, until):
    """Events, not start ticks, determine what resolved within a window."""
    incoming = outgoing = lost = dealt = dodge = chain = spent = regen = starts = 0
    for r in rows["attacks"]:
        if r["actor"] == own and r["seq"] >= first_seq and r["start"] <= until:
            starts += 1
            if r["type"] == "chain":
                chain += r["cost"]
        if r["result_seq"] is None or r["result_seq"] < first_seq or r["result_tick"] is None or r["result_tick"] > until:
            continue
        if r["actor"] == own:
            outgoing += r["damage"]
            dealt += r["hp_loss"]
        else:
            assert r["target"] == own
            incoming += r["damage"]
            lost += r["hp_loss"]
    for r in rows["flow"]:
        if r["actor"] != own or r["seq"] < first_seq or r["tick"] > until:
            continue
        spent += max(0, -r["delta"])
        regen += max(0, r["delta"])
        if r["reason"] == "dodge_attempt":
            dodge -= r["delta"]
    return dict(incoming=incoming, outgoing=outgoing, hp_lost=lost, hp_dealt=dealt, margin=outgoing-incoming,
                hp_margin=dealt-lost, dodge_sta=round(dodge, 6), chain_sta=round(chain, 6), starts=starts,
                spent=round(spent, 6), regen=round(regen, 6), score=round(outgoing-incoming-.02*dodge, 6))


def _focal(spec, w, tables, counts):
    own = spec["own"]
    t, prev = w["tick"], w["previous_seq"]
    assert w["own"] == own and tuple(w["candidates"]) == STRIKES and w["target"] != own
    parent = tables["attacks"][prev]
    assert parent["actor"] == own and parent["target"] == w["target"]
    assert parent["variant"] == "jab" and parent["type"] != "counter"
    assert parent["outcome"] == "hit" and parent["result_kind"] == "DAMAGE"
    assert parent["result_tick"] == parent["due"] == t-1
    assert parent["result_seq"] < w["prefix_length"] and w["sta"] >= 8
    assert w["prior_recovery"] == parent["start"] + RECOVER["jab"] == t + 2
    assert w["opened"] == t-1 and w["until"] > t and w["line"]
    assert w["view"]["sta"] == w["actors"][own]["sta"] == w["sta"]
    assert w["view"]["cap"] == w["actors"][own]["cap"]
    assert w["distance_sq"] <= w["actors"][own]["range"]**2
    threat = w.get("threat_diag")
    expected_signal = None
    if threat and threat["visible"] and threat["first_seen"] is not None and threat["first_seen"]+threat["delay"]<=t:
        if threat["remaining"] > 0:
            expected_signal = dict(variant=threat["variant"],remaining=threat["remaining"])
    assert expected_signal == w["view"].get("threat")
    counts["mature_signals"] += int(expected_signal is not None)
    h, roll, draw = _draw(spec["initial"]["seed_fingerprint"], own, prev, "chain")
    proposed = STRIKES[draw % 3]
    assert w["key_hash"] == h and w["roll"] == roll and w["proposed"] == proposed
    assert w["native"] == (proposed if roll < w["willingness"] else "stop")
    assert w["weights"][proposed] == w["willingness"]
    assert w["weights"]["jab"] == w["weights"]["cross"] >= w["weights"]["hook"]
    for key in STRIKES:
        expected = key if w["native"] != "stop" and roll < w["weights"][key] else "stop"
        assert w["variant_map"][key] == expected
    if w["realized"] is None:
        assert w["refusal"] and w["start_seq"] is None and not w["cost"]
        counts["late_refusals"] += 1
    elif w["realized"] == "stop":
        assert w["selected"] == "stop" and w["start_seq"] is None and w["charge_seq"] is None and not w["cost"]
        counts["physical_declines"] += 1
    else:
        name = w["realized"]
        assert name in STRIKES and w["selected"] == name
        attack = tables["attacks"][w["start_seq"]]
        charge = tables["flow"][w["charge_seq"]]
        assert w["prefix_length"] <= charge["seq"] < attack["seq"]
        assert attack["charge_seq"] == charge["seq"] and attack["type"] == "chain"
        assert attack["start"] == charge["tick"] == t and attack["actor"] == charge["actor"] == own
        assert charge["reason"] == "basic_attack_" + name and attack["variant"] == name
        assert attack["target"] == parent["target"] and attack["due"] == t + OFFSET[name]
        assert w["cost"] == attack["cost"] == COST[name] and isclose(-charge["delta"], COST[name])
        assert isclose(charge["before"], w["sta"], abs_tol=1e-8)
        cadence = tables["cadence"][attack["seq"]]
        assert cadence["authorized"] and cadence["previous"] == prev and cadence["tick"] == t
        assert cadence["deadline"] == t + cadence["interval"]
        assert cadence["startup"] + cadence["active"] + cadence["recovery"] == RECOVER[name]
        counts["physical_continuations"] += 1
    counts["windows"] += 1


def _physical(spec, branch, columns, counts, whole):
    own = spec["own"]
    assert branch["own"] == own and branch["input"] == spec["input"]
    seed, uid = (spec["initial"][k] for k in ("seed_fingerprint", "battle_uuid"))
    rows = {k: _unpack(columns[k], branch[k]) for k in ("attacks", "flow", "cadence", "draws",
                                                        "action_timing", "zones", "chains")}
    tables = {k: _index(rows[k], lambda x: x["seq"]) for k in ("attacks", "flow", "cadence")}
    for attack in rows["attacks"]:
        if not attack["hit_key"]:
            continue
        kind = "counter" if attack["type"]=="counter" else "basic"
        h, roll, _ = _draw(seed, uid, attack["result_tick"], attack["actor"], attack["target"], "basic", kind, "", "hit")
        assert h == attack["hit_key"] and round(roll, 12) == attack["hit_roll"]
        counts["hit_keys"] += 1
    for zone in rows["zones"]:
        seq=zone["seq"]
        namespace=branch["counter_sources"].get(str(seq),seq)
        h,roll,_=_draw(seed,uid,zone["tick"],zone["source"],zone["target"],namespace,
                       zone["variant"],"hit_location")
        assert zone["key"] == h and isclose(roll,zone["roll"],abs_tol=1.e-10)
        counts["zone_keys"] += 1
    for proposal in rows["chains"]:
        if proposal["key"] is not None:
            key,roll,_=_draw(seed,proposal["actor"],proposal["previous_seq"],"chain")
            assert (proposal["key"],proposal["roll"])==(key,roll)
            counts["chain_keys"] += 1
    for timing in rows["action_timing"]:
        move=tables["attacks"][timing["seq"]]
        if move["type"]=="chain":
            assert timing["initial_recovery"]==move["start"]+RECOVER[move["variant"]]
            assert timing["deadline"]>=timing["initial_recovery"]
            assert timing["previous_seq"] in tables["attacks"]
    for draw in rows["draws"]:
        h, roll, timing = _draw(seed, draw["actor"], draw["seq"], "parry")
        assert h == draw["parry_key"] and draw["roll"] == roll and draw["timing_roll"] == timing / 2**64
        counts["parry_keys"] += 1
    for window in branch["windows"]:
        _focal(spec, window, tables, counts)
    focal = branch.get("focal")
    if focal:
        assert focal in branch["windows"]
    if not whole:
        assert sum(bool(w["applied"]) for w in branch["windows"]) <= 1
    total = _cut(rows, own, 0, branch["ticks"])
    for key in ("incoming", "outgoing", "dodge_sta", "score", "starts"):
        assert isclose(total[key], branch[key], abs_tol=1e-6), key
    measures = {"whole": total}
    if focal:
        for delta in (12, 24):
            measures[str(delta)] = _cut(rows, own, focal["prefix_length"], focal["tick"]+delta)
    metrics = dict(total if whole or not focal else measures["24"])
    metrics.update(ticks=branch["ticks"], win=branch.get("win"), stalls=branch.get("stalls", 0),
                   displaced=branch.get("displaced", 0),
                   false_reactions=branch.get("ledger", {}).get("false_reactions", 0))
    counts["physical"] += 1
    return metrics


def _request(focus, key, surface):
    if not focus or key == "native":
        return focus["native"] if focus else None
    view = focus["view"]
    # Re-express as exact non-rounded eligibility sets, independent of the study implementation.
    if key in ("rule", "stamina"):
        warning = view.get("threat") if key == "rule" else None
        if ((warning and warning["variant"] in ("heavy", "hook") and warning["remaining"] in (2, 3))
                or view["sta"] - 6 < 12):
            key = "stop" if surface == "choice" else "jab"
        elif view["sta"] - 7 < 12 or key == "rule" and (view["sta"]-7)/view["cap"] < .60:
            key = "jab"
        else:
            key = "cross"
    assert key in CONSTANTS[surface]
    return focus["variant_map"][key] if surface == "variant" else key


def _scoreboard(rows, constants):
    if not rows:
        return dict(n=0, constant=None, gate=None)
    actions = ("native", *constants)
    values = {k: sum(r[k]["score"] for r in rows) for k in actions}
    best = max(constants, key=lambda x: round(values[x], 8))
    ceiling = sum(max(r[k]["score"] for k in constants) for r in rows)
    ties = sum(sum(r[k]["score"] == max(r[t]["score"] for t in constants) for k in constants) > 1 for r in rows)
    gain = {k: round((ceiling-values[k])/len(rows), 9) for k in ("native",best)}
    return dict(n=len(rows),constant=best,means={k:round(x/len(rows),8) for k,x in values.items()},
                ceiling_mean=round(ceiling/len(rows),8),ties=ties,gain=gain,gate=min(gain.values()) >= 1)


def _paired(rows, control):
    pairs = [(r, x["rule"], x[control]) for r, x in rows if "rule" in x and control in x]
    if not pairs:
        return None
    delta = [round(a["score"]-b["score"], 8) for _,a,b in pairs]
    by_hero = defaultdict(list)
    by_enemy = defaultdict(list)
    conditional = []
    for (spec,_,_), value in zip(pairs,delta):
        by_hero[spec["learner"]].append(value)
        by_enemy[spec["opponent"]].append(value)
        if spec["has_window"]:
            conditional.append(value)
        else:
            assert value == 0
    return dict(n=len(delta),windows=len(conditional),paired_mean=round(mean(delta),8),
                conditional_mean=round(mean(conditional),8) if conditional else None,
                by_learner={str(i):round(mean(v),8) for i,v in by_hero.items()},
                by_opponent={str(i):round(mean(v),8) for i,v in by_enemy.items()},
                omit={str(i):round(mean(v for k,vals in by_hero.items() if k != i for v in vals),8)
                      for i in by_hero if len(by_hero)>1})


def _audit(audit, specs):
    """Recount eligibility, exposure and paid archival starts from the export alone."""
    windows = defaultdict(list)
    for w in audit["windows"]:
        spec = specs[w["id"]]
        assert spec["input"] == w["input"] and spec["own"] == w["own"] and spec["enemy"] == w["target"]
        assert w["parent"][1] == w["tick"]-1 and tuple(w["candidates"]) == STRIKES and w["sta"]>=8
        h,roll,word=_draw(spec["initial"]["seed_fingerprint"], w["own"], w["previous_seq"], "chain")
        assert (h, roll, STRIKES[word%3]) == (w["key"], w["roll"], w["proposed"])
        assert w["native"] == (w["proposed"] if roll < w["willingness"] else "stop")
        assert (w["native"]=="stop") == (w["child_seq"] is None)
        for warning in w["incoming"]:
            assert warning["due"] - w["tick"] in (2,3) and warning["variant"] in ("heavy","hook")
            assert warning["mature"] == (warning["seen"] + warning["delay"] <= w["tick"])
        windows[w["id"]].append(w)
    fights = _index(audit["fights"],lambda f:f["id"])
    result={}
    for group in ("fresh","mechanics"):
        rows=[f for f in fights.values() if f["cohort"]==group]
        selected=[w for f in rows for w in windows[f["id"]]]
        counts=Counter()
        agility=defaultdict(Counter)
        for r in rows:
            spec=specs[r["id"]]
            people=_index(spec["initial"]["participants"],lambda p:p["combatant_id"])
            a,b=people[spec["own"]],people[spec["enemy"]]
            assert a["team_id"]==spec["side"] and a["team_id"]!=b["team_id"]
            n=len(windows[r["id"]])
            assert sorted(w["index"] for w in windows[r["id"]])==list(range(n)) and n==r["triple"]
            counts.update(cases=1, eligible=r["eligible"],triple=n,with_triple=int(n>0))
            for name in ("speed_base","agility_base","basic_attack_interval_ticks"):
                relation="higher" if a[name]>b[name] else "lower" if a[name]<b[name] else "equal"
                counts[name+":"+relation]+=1
                if name=="agility_base":
                    agility[relation].update(n=1, with_triple=int(n>0))
        total=dict(counts)
        total.update(native=Counter(w["native"] for w in selected),
                     visible_2_3=sum(len(w["incoming"]) for w in selected),
                     mature_2_3=sum(q["mature"] for w in selected for q in w["incoming"]),
                     below24=sum(w["sta"]<24 for w in selected),in18_20=sum(18<=w["sta"]<20 for w in selected),
                     missing_12=sum(w["tick"]+12>47 for w in selected),missing_4=sum(w["tick"]+4>47 for w in selected),
                     missing_24=sum(w["tick"]+24>47 for w in selected),agility=dict(agility))
        for k in ("native","triple","eligible","with_triple","visible_2_3","mature_2_3","in18_20","below24",
                  "missing_12","missing_4","missing_24"):
            assert total[k]==audit["summary"][group][k],(group,k)
        result[group]=total
    old=audit["history"]
    history=defaultdict(Counter)
    stops=0
    assert len({d["input"] for d in old["duels"].values()})==len(old["duels"])
    for d in old["duels"].values():
        by_seq=_index(_unpack(old["columns"],d["starts"]),lambda x:x["seq"])
        paid=[]
        for x in by_seq.values():
            if x["kind"]=="chain":
                p=by_seq[x["previous"]]
                if p["outcome"]=="hit" and p["variant"]=="jab" and x["sta_before"]>=8:
                    assert p["contact"]==x["start"]-1 and x["cost"]==COST[x["variant"]]
                    history[x["variant"]].update(n=1,damage=x["damage"],zero_damage=int(not x["damage"]))
                    paid.append(x["seq"])
        assert set(paid)==set(d["paid"])
        for stop in d["stops"] or []:
            p=by_seq[stop[1]]
            assert p["outcome"]=="hit" and p["variant"]=="jab" and p["contact"]==stop[0]-1
            stops+=1
    assert stops==old["extra_stops"]
    for key,vals in history.items():
        assert all(v==old["per_variant"][key][k] for k,v in vals.items())
    result["history"]=dict(duels=len(old["duels"]),paid=dict(history), extra_stops=stops)
    return result


def verify(e):
    if not __debug__:
        raise ValueError("assertions required")
    protocol = e["protocol"]
    assert _digest(protocol) == e["protocol_sha256"]
    assert _digest(e["audit"]) == protocol["audit_sha256"]
    columns = protocol["columns"]
    specs = _index(protocol["inputs"], lambda s: s["id"])
    for spec in specs.values():
        assert _digest(spec["initial"]) == spec["input"]
    counts = Counter(inputs=len(specs))
    deliveries = defaultdict(list)
    missing,seen = [],set()
    for record in e["records"]:
        if record.get("status") != "complete":
            missing.append(record["id"])
            continue
        group = record["group"]
        spec = specs[record["case_id"]]
        own = record["own"]
        assert own == spec["own"]
        unique = (group,record["case_id"],record.get("tick"))
        assert unique not in seen
        seen.add(unique)
        arms = record["arms"]
        actual = {k:_physical(spec, arm, columns, counts, group=="full") for k,arm in arms.items()}
        native = arms["native"]
        focal = native.get("focal")
        if group in ("dev","grid","fresh") and record.get("tick") is not None:
            assert focal and focal["tick"] == record["tick"]
        for label,stamp in record.get("controls",{}).items():
            if not isinstance(stamp,dict) or not stamp.get("events"):
                continue
            if label == "original48":
                assert all(stamp[k]==v for k,v in spec["old_stamp"].items())
                for k in ("prefix48","n48","state48","rng48"):
                    assert stamp[k]==native[k]
                counts["extension_receipts"]+=1
            if stamp.get("ticks") == native["ticks"]:
                assert stamp["events"] == native["events"] and stamp["terminal"] == native["terminal"]
                if stamp.get("rng"):
                    assert stamp["rng"] == native["rng"]
            elif stamp.get("prefix48") and native.get("prefix48"):
                assert stamp["prefix48"] == native["prefix48"]
            counts["controls"] += 1
        for key, branch in arms.items():
            assert branch["rng"]["initial"] == native["rng"]["initial"]
            if focal:
                w = branch["focal"]
                assert w and all(w[n] == focal[n] for n in ("tick","own","target","previous_seq","prefix_length",
                                                             "prefix","state","rng","sta","candidates","view"))
            if key != "native" and group != "full" and focal and branch["focal"]["realized"] == focal["realized"]:
                assert all(branch[k] == native[k] for k in ("events","terminal","rng"))
        for surface,links in record.get("surfaces",{}).items():
            assert surface in CONSTANTS
            for label,key in links.items():
                assert key in actual
                request = e["selection"][surface]["constant"] if label=="constant" else label
                if request is None:
                    continue
                focus = arms[key].get("focal")
                if focus:
                    if group == "full":
                        for w in arms[key]["windows"]:
                            assert _request(w,request,surface) == w["selected"]
                    else:
                        assert _request(focus,request,surface) == focus["selected"]
                else:
                    assert arms[key]["events"] == native["events"]
                counts["resolved_aliases"] += 1
            deliveries[group,surface].append((dict(learner=spec["learner"],opponent=spec["opponent"],
                case=record["case_id"],first=bool(record["first"]),has_window=bool(focal)),
                {k:actual[value] for k,value in links.items()}))
        counts["records"]+=1
    result=dict(checked=dict(counts),audit=_audit(e["audit"],specs),incomplete=missing,discovery={},groups={})
    for (group,surface),pairs in deliveries.items():
        first=[(r,x) for r,x in pairs if r["first"]]
        assert len({r["case"] for r,_ in first}) == len(first)
        names=sorted({k for _,x in pairs for k in x})
        output=dict(n=len(pairs),first=len(first),n_decisions=sum(r["has_window"] for r,_ in pairs),
                    totals={k:round(sum(x[k]["score"] for _,x in pairs if k in x),8) for k in names},
                    differences={k:_paired(pairs,k) for k in ("native","constant")})
        result["groups"].setdefault(group,{})[surface]=output
        if group=="dev":
            candidates=CONSTANTS[surface]
            chosen=[x for _,x in first]
            d=dict(n_first=len(chosen),n_all=len(pairs),first=_scoreboard(chosen,candidates),
                   all=_scoreboard([x for _,x in pairs],candidates))
            d.update(constant=d["first"]["constant"],gate=d["first"]["gate"])
            decision=e.get("selection",{}).get(surface,{})
            if decision and not missing and len(chosen)==sum(k["group"]=="dev" and k["first"] for k in protocol["focal_keys"]):
                assert d["constant"]==decision["constant"] and d["gate"]==decision["gate"]
            result["discovery"][surface]=d
    return result


if __name__=="__main__":
    print(json.dumps(verify(json.loads(Path(sys.argv[1]).read_bytes())),ensure_ascii=False,sort_keys=True))
