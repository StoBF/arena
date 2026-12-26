"""Standalone Stage 3.4C recount. No app, kernel, model selection or DB imports."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parents[2]
A = ROOT / "artifacts/stage3_3_v2-20261220-0700"
B = ROOT / "artifacts/stage3_4b_learning-20261220-1126"
PIN = "a0c569f17b1c62f68daf3b23f0d6ce831265e9176a5ce0eea9424e4aea56d47e"
COLUMNS = ["seq", "tick", "due", "contact", "actor", "target", "kind", "variant",
           "outcome", "damage", "terminal_seq", "result_event", "hit_roll"]
PROOF = ("input", "events", "terminal", "rng", "event_count", "end", "win",
         "incoming", "outgoing", "dodge_sta", "score")
ANCHORS = {
    ("fresh-3-1", 312, 344): 0, ("fresh-4-0", 245, 277): 0,
    ("fresh-2-0", 460, 741): 7, ("333000", 393, 1161): 23,
    ("333002", 101, 581): 15, ("333002", 581, 651): 2,
}


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


def _verify(root, hashes):
    for name, expected in hashes.items():
        path = root / name
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"prior drift: {path} {actual} != {expected}")


def _read(path):
    return json.loads(path.read_bytes())


def unrelated(path):
    # Concurrent launcher work is outside this pilot. Never import it; record,
    # rather than roll back, drift. Combat, schema and harness pins stay strict.
    return path.startswith(("ARENA_SERVER_ONE_LUNCHER/", "Server/app/services/control_center"))


def _prior():
    # 3.4B verification → changes.originals → 3.3 verification → raw records.
    _verify(B, {"verification.json": PIN})
    v = _read(B / "verification.json")
    _verify(B, v["sha256"])
    plan = _read(B / "protocol.json")
    assert v["protocol_sha256"] == v["sha256"]["protocol.json"]
    assert (B / "protocol.sha256").read_text().split()[0] == v["protocol_sha256"]
    _verify(ROOT, {k:v for k,v in plan["sources"].items() if not unrelated(k)})
    originals = _read(B / "changes.json")["originals"]
    _verify(A, originals)
    records = _read(A / "verification.json")["evidence_sha256"]
    _verify(A, records)
    tools = {k: entry["after"] for k, entry in _read(A / "changes.json")["paths"].items()}
    _verify(ROOT, tools)
    evidence = _read(A / "learning_evidence.json")
    _verify(A, evidence["source_hashes"])
    strike, dose = evidence["attacks"], evidence["doses"]
    assert strike == _read(A / "strike.json") and dose == _read(A / "dose.json")
    assert strike["plan_sha256"] == records["strike-plan.json"]
    assert dose["protocol_sha256"] == records["dose-protocol.json"]
    assert strike["plan"] == _read(A / "strike-plan.json")
    assert dose["protocol"] == _read(A / "dose-protocol.json")
    for group in (strike["plan"]["hashes"], dose["protocol"]["source"]):
        _verify(ROOT / "Server", group)
    assert records["roster.json"] == dose["protocol"]["roster"] == strike["plan"]["rosters"]["fresh"]
    evidence_b = _read(B / "learning_evidence.json")
    assert evidence_b["protocol_sha256"] == v["protocol_sha256"]
    rows = evidence_b["duels"]["rows"]
    assert rows == [json.loads(line)["row"] for line in (B / "full.jsonl").read_bytes().splitlines()]
    pins = dict(stage34b={"verification.json": PIN, **v["sha256"]}, stage33=originals,
                records33=len(records), links33=evidence["source_hashes"], roster=records["roster.json"],
                sources34b=len(plan["sources"]), sources34b_digest=_digest(plan["sources"]),
                tools33=tools, strike_sources=strike["plan"]["hashes"],
                dose_sources=dose["protocol"]["source"],
                provenance="All combat pins strict. Concurrent launcher hashes separately in protocol.prior_drift.")
    return strike, dose, rows, plan["full"]["inputs"], pins


def resolve(full, name):
    """Aliases are references to one observed arm, never additional units."""
    seen = set()
    while name in full["aliases"]:
        if name in seen or name in full["arms"]:
            raise ValueError("ambiguous/cyclic alias")
        seen.add(name)
        name = full["aliases"][name]
    if name not in full["arms"] or full["arms"][name]["arm"] != name:
        raise ValueError(f"unbound arm {name}")
    return name


def _crosswalk(dose, rows, inputs):
    matches = []
    original = [row for row in rows if row["resource"] == "original"]
    assert len(original) == 18
    for full in dose["full"]:
        spec = full["spec"]
        key = str(spec["room"])
        fixture, = [f for f in inputs if f["room"] == spec["room"]]
        assert all(fixture[k] == v for k, v in spec.items())
        for arm in ("ordinary", "384", "contact"):
            old = full["arms"][resolve(full, arm)]
            new, = [r for r in original if str(r["room"]) == key and r["arm"] == arm]
            raw_file = f"dose-raw/room-{key}-{arm}.json"
            _verify(A, {raw_file: fixture["control_sha256"][arm]})
            raw = _read(A / raw_file)
            a, b = ({k: row[k] for k in PROOF} for row in (old, new))
            assert a == b == {k: raw[k] for k in PROOF}
            assert old["own"] == new["learner"]["id"] == raw["own"]
            assert raw["trace"]["battle"] == spec["battle"] and raw["trace"]["order"] == new["order"]
            assert new["snapshot"] == spec["snapshot"] and a["input"] == spec["frozen_input"]
            assert old["duration_ticks"] == new["ticks"]
            matches.append(dict(room=key, arm=arm, battle=spec["battle"], learner=old["own"],
                                seed=spec["seed"], stage33=a, stage34b=b, raw=fixture["control_sha256"][arm]))
    assert len(matches) == len(original)
    return matches


def _strike_data(strike):
    for room in strike["rooms"]:
        key = room["id"]
        if room["arm"] != "ordinary" or not key.startswith(("room-", "fresh-")):
            continue
        fixture, = [f for f in strike["plan"]["fixtures"] if f["spec"] == room["spec"]]
        assert fixture["battle"] == room["battle"] and fixture["input"] == room["sha256"]
        assert fixture["actors"] == room["identity"] and key == fixture["spec"]["key"]
        assert room["instrumented"] == room["control"]["proof"]
        rows = [dict(zip(room["actions"]["columns"], row, strict=True))
                for row in room["actions"]["rows"]]
        frames = {}
        for f in room["decisions"]:
            assert f["new"] == (f["seq"] not in frames) and not f["paid"]
            frames.setdefault(f["seq"], []).append(f)
        yield key, fixture, room["student"], rows, frames, room, room["instrumented"], {}, None


def _dose_data(dose):
    for full in dose["full"]:
        spec = full["spec"]
        assert spec in dose["protocol"]["rooms"]
        key = str(spec["room"])
        arm = resolve(full, "ordinary")
        aliases = {k: resolve(full, k) for k in full["aliases"]}
        proof = full["arms"][arm]
        assert proof["input"] == spec["frozen_input"]
        paired = dose["paired_actions"][key]
        mapping = paired["mapping"][arm]
        trace = paired["traces"][mapping["trace_key"]]
        assert mapping["run"] == f"dose:{key}:{arm}" and _digest(trace) == mapping["trace_key"]
        assert trace["battle"] == spec["battle"] and trace["rng"] == proof["rng"]
        frames = {}
        for item in mapping["eligible"]:
            seq = item["seq"]
            assert seq not in frames and item["start"] is None
            event, = [z for z in trace["attacks"] if z["seq"] == seq]
            assert event["actor"] == item["source"] and event["variant"] == item["variant"]
            assert event["due"] == item["active"] == item["outcome"]["tick"]
            assert event["terminal_seq"] == item["outcome"]["seq"]
            assert event["hit_roll"] == item["outcome"]["hit_roll"]
            assert item["first"] == item["frames"][0]["tick"]
            assert all(f["visible"] and f["legal"] and f["reserve"] and f["choice"] == "baseline"
                       for f in item["frames"])
            frames[seq] = [dict(f, ttl=f["remaining"]) for f in item["frames"]]
        assert len(frames) == proof["opportunities"]
        fixture = dict(spec=spec, input=proof["input"], battle=spec["battle"],
                       snapshot=spec["snapshot"], seed=spec["seed"])
        yield (key, fixture, proof["own"], trace["attacks"], frames, trace, proof,
               aliases, mapping["trace_key"])


def _duel(key, fixture, own, rows, frames, trace, proof, aliases, trace_key):
    order = trace["order"]
    assert sorted(order) == sorted(trace["actors"]) and len(order) == 2
    assert trace["actors"][own]["side"] == fixture["spec"]["side"]
    other, = [cid for cid in order if cid != own]
    assert all({z["actor"], z["target"]} == {own, other} for z in rows)
    attacks = [z for z in rows if z["target"] == own]
    seqs = [z["seq"] for z in attacks]
    assert seqs == sorted(set(seqs)) and len(seqs) == trace["actors"][other]["starts"]
    choices = []
    for z in attacks:
        if z["seq"] not in frames:
            continue
        decisions = frames[z["seq"]]
        assert z["contact"] == z["due"] and z["terminal_seq"] > z["seq"]
        assert z["result_event"] in ("DAMAGE", "MISS", "DODGE")
        assert z["actor"] == other and z["variant"] in ("hook", "heavy")
        for f in decisions:
            sample, = [r for r in z["frames"] if r[0] == f["tick"]]
            assert sample[1] and sample[7] and sample[17] == f["event_count"]
            assert sample[3] == z["due"] - f["tick"] == f["ttl"] in (0, 1)
            assert abs(f["sta"] - sample[5]) < 1e-5
        first = decisions[0]
        assert first["tick"] == min(r["tick"] for r in decisions)
        choices.append(dict(seq=z["seq"], tick=first["tick"], sta=first["sta"],
                            event_count=first["event_count"], prefix=first["prefix"],
                            state=first["state"], rng=first["rng"], debit=None,
                            frames=[[f["tick"], f["sta"], f["ttl"]] for f in decisions]))
    assert [c["seq"] for c in choices] == list(frames)
    pairs = []
    for a, b in zip(choices, choices[1:]):
        i, j = seqs.index(a["seq"]), seqs.index(b["seq"])
        first, second = attacks[i], attacks[j]
        pair = dict(id=key, first=a["seq"], second=b["seq"], between=j-i-1,
                    sta1=a["sta"], sta2=b["sta"], due_gap=second["due"]-first["due"],
                    decision_gap=b["tick"]-a["tick"], debit_gap=None)
        if (key, a["seq"], b["seq"]) in ANCHORS:
            # Distinct event positions, not inclusive ticks: regen after the first
            # decision counts; regen on the second tick after the decision does not.
            lo, hi = a["event_count"], b["event_count"]
            pair["flow"] = [[seq, tick, reason, delta, before, after]
                            for seq, tick, actor, reason, delta, before, after in trace["stamina"]
                            if actor == own and lo <= seq < hi]
            pair["offense"] = [[z.get(k) for k in COLUMNS] for z in rows
                               if z["actor"] == own and lo <= z["seq"] < hi]
            assert abs(a["sta"] + sum(r[3] for r in pair["flow"]) - b["sta"]) < 1e-4
        pairs.append(pair)
    duel = dict(id=key, learner=own, order=order, choices=choices, aliases=aliases, trace_key=trace_key,
                incoming=[[z.get(k) for k in COLUMNS] for z in attacks],
                **{k: fixture[k] for k in ("spec", "input", "battle", "seed", "snapshot")},
                **{k: proof[k] for k in ("events", "terminal", "rng")})
    return duel, pairs


def census():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    strike, dose, rows, inputs, pins = _prior()
    matches = _crosswalk(dose, rows, inputs)
    duels, pairs = [], []
    for item in (*_strike_data(strike), *_dose_data(dose)):
        duel, neighbors = _duel(*item)
        duels.append(duel)
        pairs.extend(neighbors)
    for field in ("battle", "input", "id"):
        assert len({d[field] for d in duels}) == len(duels) == 30
    zero = [d["id"] for d in duels if not d["choices"]]
    incoming = [r for d in duels for r in d["incoming"]]
    variants = Counter(r[7] for d in duels for r in d["incoming"]
                       if r[0] in {f["seq"] for f in d["choices"]})
    gaps = [p["due_gap"] for p in pairs]
    immediate = [p for p in pairs if not p["between"]]
    low = [p for p in pairs if 12 <= p["sta2"] < 18]
    assert {(p["id"], p["first"], p["second"]): p["between"] for p in immediate + low} == ANCHORS
    last, = [p for p in low if p["id"] == "333002" and p["first"] == 581]
    assert [r[1:4] for r in last["flow"] if r[3] < 0] == [
        [233, "basic_attack_tired_light", -4], [244, "parry", -12], [251, "basic_attack_jab", -6]]
    summary = dict(duels=len(duels), incoming=len(incoming), with_choice=len(duels)-len(zero),
                   with_pair=len({p["id"] for p in pairs}), zero=zero, choices=sum(variants.values()),
                   variants=dict(variants), pairs=len(pairs), immediate=len(immediate), low=len(low),
                   min_gap=min(gaps), median_gap=median(gaps), outcomes=dict(Counter(r[8] for r in incoming)),
                   decision_frames=sum(len(f["frames"]) for d in duels for f in d["choices"]),
                   min_decision_gap=min(p["decision_gap"] for p in pairs),
                   median_decision_gap=median(p["decision_gap"] for p in pairs),
                   duels_immediate=len({p["id"] for p in immediate}), duels_low=len({p["id"] for p in low}))
    return dict(pins=pins, matches=matches, duels=duels, pairs=pairs, summary=summary,
                incoming_columns=COLUMNS, offense_columns=COLUMNS,
                frame_columns=["tick", "sta", "ticks_to_due"],
                flow_columns=["seq", "tick", "reason", "delta", "before", "after"],
                notes="Historical ordinary only. First eligible per start; no active payment (null debit). "
                      "Order = initiative actor IDs. Flow/offense: six anchors, learner only, "
                      "[first decision prefix length, second decision prefix length), archived event precision. "
                      "Frames are eligible decisions, not all observation ticks. Unresolved starts retained.")


if __name__ == "__main__":
    print(json.dumps(census()["summary"], indent=2))
