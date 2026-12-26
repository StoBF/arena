"""Read the previously frozen exchange rows. Never import or execute a game."""
from collections import Counter
import argparse
import hashlib
import json
from math import fsum, isclose
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ledger(flow, opening, terminal):
    balance = opening
    totals = Counter()
    seen = set()
    for tick, seq, sign, reason, amount, before, after in flow:
        assert seq not in seen and sign in (-1, 1) and amount >= 0
        seen.add(seq)
        assert isclose(before, balance, abs_tol=1e-5), (tick, seq, balance, before)
        assert isclose(after-before, sign*amount, abs_tol=1e-5)
        totals[sign, reason] += sign*amount
        balance = after
    assert isclose(balance, terminal, abs_tol=1e-5)
    assert isclose(fsum(totals.values()), terminal-opening, abs_tol=1e-5)
    return {f"{sign:+d}:{reason}": round(value, 6)
            for (sign, reason), value in sorted(totals.items())}


def resolve(name, arms, seen=()):
    if name in seen:
        raise ValueError("cyclic alias")
    row = arms[name]
    return resolve(row["alias"], arms, seen+(name,)) if "alias" in row else name


def parts(arm, opening):
    signed = Counter()
    for row in arm:
        signed.update(row["ledger"])
    gross = -fsum(v for v in signed.values() if v < 0)
    restored = fsum(v for v in signed.values() if v > 0)
    terminal = fsum(r["end"] for r in arm)
    assert isclose(opening-gross+restored, terminal, abs_tol=1e-4)
    dodge = -signed["-1:dodge_attempt"]
    return dict(opening=opening, dodge=dodge, other=round(gross-dodge, 6),
                gross=round(gross, 6), regenerated=round(restored, 6),
                end=round(terminal, 6), net=round(terminal-opening, 6),
                by_reason={k:round(v, 6) for k,v in signed.items()})


def audit(source):
    raw = json.loads((source/"exchange.json").read_bytes())
    heroes = json.loads((source/"development-heroes.json").read_bytes())
    groups = []
    points = []
    counts = Counter()
    hooks = Counter()
    shorter = []
    hashes = {}
    for case in raw["cases"]:
        spec = case["spec"]
        key = spec["key"]
        ordinary = spec["kind"] == "ordinary"
        profile = heroes[spec["student"]]
        opening = profile["starting_stamina"]
        variants = {}
        for arm in [*raw["protocol"]["arms"], "restore"]:
            path = source/"exchange-raw"/f"{key}-{arm}.json"
            hashes[path.name] = sha(path)
            assert hashes[path.name] == raw["kernels"][path.name]
            variants[arm] = json.loads(path.read_bytes())
        assert variants["restore"]["totals"] == variants["ordinary"]["totals"]
        linked = {k:resolve(k, variants) for k in variants}
        proof = {}
        for name in set(linked.values()):
            sample = variants[name]
            assert sample["input"] == case["input"]
            end = sample["totals"]["end_sta"]
            signed = ledger(sample["flow"], opening, end)
            assert isclose(-fsum(v for v in signed.values() if v<0), sample["totals"]["spent"], abs_tol=1e-5)
            assert isclose(fsum(v for v in signed.values() if v>0), sample["totals"]["restored"], abs_tol=1e-5)
            proof[name] = dict(ledger=signed, end=end, signed_rows=sample["flow"],
                               event_hash=sample["totals"]["public_digest"])
        roots = set()
        for name in ("now", "low_now"):
            first = next((f for f in variants[linked[name]]["decisions"] if f["paid"]), None)
            if first:
                roots.add((key,first["seq"],first["tick"]))
        points.extend(sorted(roots))
        sample = variants["ordinary"]
        room = dict(key=key, student=spec["student"], hero_id=profile["hero_id"], kind=spec["kind"],
                    input=case["input"], battle=case["battle"], opening=opening, references=linked, arms=proof)
        groups.append(room)
        if not ordinary:
            continue
        charges = [x for x in sample["flow"] if x[2] == -1 and x[3].startswith("basic_attack_")]
        counters = [x for x in sample["flow"] if x[2] == -1 and x[3]=="counter_punch"]
        counts.update(basics=len(charges), counters=len(counters), outgoing=sample["totals"]["student_attacks"])
        assert len(charges)+len(counters)==sample["totals"]["student_attacks"]
        for prior, current in zip(charges, charges[1:]):
            counts["intervals"] += 1
            if current[0]-prior[0]<profile["basic_attack_interval_ticks"]:
                shorter.append([key,prior[0],current[0],prior[1],current[1],profile["basic_attack_interval_ticks"]])
        rows = sample["rows"]
        assert len({r["attack_seq"] for r in rows})==len(rows)==sample["totals"]["threats"]
        counts["incoming"] += len(rows)
        counts["frames"] += sum(len(r["frames"]) for r in rows)
        room["incoming"] = case["raw"]["ordinary"]["rows"]
        assert [len(r["frames"]) for r in room["incoming"]]==[len(r["frames"]) for r in rows]
        room["last_frame_attack_lock"] = []
        for r in rows:
            if r["variant"] != "hook":
                continue
            counts["hooks"] += 1
            frames = r["frames"]
            if not frames or frames[-1]["lock"]!="attack":
                continue
            seen = r["observed_tick"]
            first = next(f for f in frames if f["tick"]==seen)
            due = seen+r["reaction_delay"]
            paid = [x[0] for x in charges if seen<=x[0]<r["active_tick"]]
            legal = next((f for f in frames if f["tick"]==due), None)
            if first["lock"]=="attack":
                label="locked_when_seen"
            elif any(t<due for t in paid):
                label="paid_before_reaction"
            elif legal and not legal["lock"] and due in paid:
                label="free_at_reaction_then_paid"
            else:
                label="ambiguous"
            hooks[label] += 1
            room["last_frame_attack_lock"].append([r["attack_seq"],seen,due,r["active_tick"],paid,label])
    natural = [g for g in groups if g["kind"]=="ordinary"]
    energy = {name:parts([g["arms"][g["references"][name]] for g in natural],
                         sum(g["opening"] for g in natural)) for name in ("ordinary","reserve","contact")}
    diff = {k:round(energy["reserve"][k]-energy["contact"][k],6) for k in energy["reserve"] if k!="by_reason"}
    diverged = [g["key"] for g in natural if g["arms"][g["references"]["reserve"]]["event_hash"] !=
                g["arms"][g["references"]["contact"]]["event_hash"]]
    return dict(schema="s33_raw_audit_v1", cases=len(groups), natural=len(natural), drills=len(groups)-len(natural),
                points=points,scenarios_with_points=len({x[0] for x in points}),unique_simulations=sum(len(x["arms"]) for x in groups),
                attack_counts=counts,hook_partition=hooks,short_intervals=shorter,
                totals=energy,reserve_minus_contact=diff,changed=diverged,raw_sha256=hashes,
                columns=dict(flow=raw["flow_columns"],frame=raw["frame_columns"],
                             locks=["attack_seq","seen","reaction_due","contact_due","charge_ticks","classification"],
                             roots=["case","incoming_start_seq","intervention_tick"],
                             short=["case","prior_tick","tick","prior_debit_seq","debit_seq","profile_interval"]),
                caveat="Payment timestamp classification only. Causal commitment is checked against the separate within-tick observer.",
                groups=groups)


def verify(result):
    assert [result[k] for k in ("natural","drills","scenarios_with_points")]==[12,36,32]
    assert len(result["points"])==35
    assert [result["reserve_minus_contact"][k] for k in ("dodge","other","gross","regenerated","end")]==[-18,44,26,32.48,6.48]
    assert sorted(result["changed"])==["room-2-0","room-3-1"]
    assert [result["attack_counts"][k] for k in ("outgoing","basics","counters","intervals","incoming","hooks")]==[402,389,13,377,347,97]
    assert len(result["short_intervals"])==86
    assert result["hook_partition"]==dict(locked_when_seen=26,paid_before_reaction=13,free_at_reaction_then_paid=2)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("source",type=Path)
    cli.add_argument("output",type=Path)
    args=cli.parse_args()
    result=audit(args.source)
    verify(result)
    with args.output.open("x",encoding="utf-8") as file:
        json.dump(result,file,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":"))
    print(result["attack_counts"],result["hook_partition"],result["reserve_minus_contact"])
