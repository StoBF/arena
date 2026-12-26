"""Recount prior receipts, without importing the game, fitting or simulating.

The unit is (cohort, snapshot, enrollment, split, index), never an arm,
threshold, nested prefix, trial replay or unscoped hero number.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
from statistics import mean, stdev


SERVER = Path(__file__).resolve().parents[1]
ROOT = SERVER.parent / "artifacts" / "stage3_3_v2-20261220-0700"
VERIFICATION = "5817096ba529412c4b0e2415d2b4c0b2c4fc4c257e29b9ee5003ef7c1476b73b"
DOSES = ("96", "192", "384")
CELLS = ("hook:0", "hook:1", "heavy:0", "heavy:1")
SIZES = dict(train=384, selection=32, sealed=192, probe=48)


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def unpack(names, row):
    return dict(zip(names, row, strict=True))


def read(name, expected):
    content = (ROOT / name).read_bytes()
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError(f"SHA256: {name}")
    return json.loads(content)


def draw(spec, uuid, detail):
    """Audit the stored roll *after* the fact, not an input to a decision."""
    at = detail["outcome_tick"]
    key = "|".join((spec["seed"][:16], uuid, str(at), "coach", "student", "basic", "basic", "", "hit"))
    raw = hashlib.sha256(key.encode()).digest()
    roll = round(int.from_bytes(raw[:8], "big") / 2**64, 12)
    assert digest([detail["attack_seq"], "coach", "student", at, roll]) == detail["draw_hash"]
    return roll


def decode(columns, packed, index, spec):
    row = unpack(columns["episode"], packed)
    assert row["index"] == index and all(row["valid_for_dose"].values())
    values = []
    for vector in row["values"]:
        arm = unpack(columns["values"], vector)
        if arm["detail"] is not None:
            arm["detail"] = unpack(columns["detail"], arm["detail"])
        values.append(arm)
    assert set(row["arms"].values()) == set(range(len(values)))
    arms = {name: values[i] for name, i in row["arms"].items()}
    base = arms["base"]
    view = base["detail"]
    assert base["eligible"] == int(view is not None) and not base["attempts"]
    result = dict(i=index, spec=spec, uuid=row["uuid"], sha=row["input_sha"], arms=arms)
    if view:
        result["roll"] = draw(spec, row["uuid"], view)
        result["first"] = view["active_tick"] - view["opportunity_tick"]
        assert result["first"] in (0, 1)
    for a in values:
        assert a["activated"] == a["attempts"] and not a["unknown"] and not a["stalled"]
        if not a["attempts"]:
            assert a == base
            continue
        x = a["detail"]
        assert all(x[k] == view[k] for k in ("attack_seq", "variant", "signal_tick", "observed_tick",
                   "reaction_delay", "opportunity_tick", "active_tick", "outcome_tick", "draw_hash"))
        assert x["decision"] == "dodge" and x["debit_tick"] == x["decision_tick"]
        assert x["cost"] == a["stamina"] == 6 and x["active_tick"] == x["outcome_tick"]
        assert x["opportunity_tick"] <= x["debit_tick"] <= x["active_tick"] < x["until_exclusive"]
        assert a["confirmed"] == int(x["causal"]) == int(
            view["outcome"] == "DAMAGE" and view["outcome_damage"] > 0 and x["outcome"] == "DODGE")
    return result


def gain(control, arm, price):
    return round(control["damage"] - arm["damage"] - price * (arm["stamina"] - control["stamina"]), 6)


def trials(rows, plan):
    samples = []
    for row in rows:
        a = row["arms"]
        if a["base"]["eligible"] and a["explore"]["attempts"]:
            x = a["explore"]["detail"]
            cell = f"{x['variant']}:{x['active_tick'] - x['decision_tick']}"
            samples.append([row["i"], cell, gain(a["base"], a["explore"], plan["stamina_price"]),
                            a["explore"]["confirmed"]])
    return samples


def contexts(samples, plan, threshold):
    result = {}
    for cell in CELLS:
        pairs = [(gain, save) for _, key, gain, save in samples if key == cell]
        n = len(pairs)
        saves = sum(v for _, v in pairs)
        scores = [v for v, _ in pairs]
        score = round((sum(scores) - max(scores)) / (n - 1 + 8), 6) if n else None
        # Strict >, after rounding to six decimals. Marginal gaps at the
        # observed score; not a prediction of how many new trials would pass.
        missing = dict(n=max(0, plan["minimum_cell"] - n),
                       saves=max(0, plan["minimum_saves"] - saves),
                       score=max(0, round(threshold + .000001 - score, 6)) if n else None)
        veto = [k for k, v in missing.items() if v or v is None]
        result[cell] = dict(n=n, saves=saves, score=score, missing=missing, veto=veto)
    return result


def aggregate(rows, key):
    arms = [r["arms"][key] for r in rows]
    metrics = {k: sum(x[k] for x in arms) for k in ("eligible", "attempts", "confirmed", "damage",
               "stamina", "late", "insufficient_stamina", "blocked", "stalled", "guarded", "activated", "truncated")}
    controls = [r["arms"][key] for r in rows if r["spec"]["pattern"] == "outside"]
    return dict(metrics, controls=len(controls), false_reactions=sum(a["activated"] for a in controls),
                success_rate=metrics["confirmed"] / metrics["attempts"] if metrics["attempts"] else None,
                episodes=len(rows), excluded=0)


def paired(rows, control, key, price):
    gains = [gain(r["arms"][control], r["arms"][key], price) for r in rows if r["arms"]["base"]["eligible"]]
    m = mean(gains)
    half = 1.96 * stdev(gains) / math.sqrt(len(gains))
    return dict(n=len(gains), mean=round(m, 6), ci95=[round(m - half, 6), round(m + half, 6)])


def gates(rows, n, plan, fit, training, selection):
    key = "after:" + n
    before, after, rule = (aggregate(rows, k) for k in ("base", key, "rule"))
    gains = {k: paired(rows, k, key, plan["stamina_price"]) for k in ("base", "rule")}
    timing = Counter(r["first"] for r in rows if "first" in r)
    passed = dict(training_coverage=training >= plan["min_training"],
                  eligible_coverage=before["eligible"] >= plan["min_opportunities"],
                  negative_controls=before["controls"] >= plan["min_controls"],
                  no_false=after["false_reactions"] == 0, no_stalls=after["stalled"] == 0,
                  damage_vs_normal=after["damage"] <= before["damage"],
                  damage_vs_contact=after["damage"] <= rule["damage"],
                  max_extra_sta=after["stamina"] <= plan["max_extra_stamina"] * before["eligible"],
                  no_displaced_defense=all(r["arms"][key]["guarded"] >= r["arms"]["base"]["guarded"] for r in rows),
                  min_saves=after["confirmed"] >= plan["minimum_confirmed"],
                  saves_gt_normal=after["confirmed"] > before["confirmed"],
                  saves_gt_contact=after["confirmed"] > rule["confirmed"], selection_opportunity=selection > 0,
                  contact_support=timing[0] >= plan["minimum_timing_support"],
                  early_support=timing[1] >= plan["minimum_timing_support"])
    for control, g in gains.items():
        passed[control + "_gain"] = g["mean"] >= plan["minimum_gain"]
        passed[control + "_positive_lower"] = g["ci95"][0] > 0
    failed = [k for k, passed_one in passed.items() if not passed_one]
    report = fit["report"]
    assert report["before"] == before and report["after"] == after and report["rule"] == rule
    assert report["paired"] == gains and report["training_opportunities"] == training
    assert fit["criteria"]["passed"] == passed and set(fit["criteria"]["failed"]) == set(failed)
    assert report["promoted"] == (not failed) == fit["shadow_eligible"]
    return dict(paired=gains, failed=failed, reason=report["reason"], promoted=not failed)


def check_choices(rows, arm, supported):
    """Check all stored decisions, including a declined early and later contact."""
    for row in rows:
        a = row["arms"][arm]
        if "first" not in row:
            assert not a["attempts"]
            continue
        x = a["detail"]
        choices = range(row["first"], -1, -1)
        pick = next((k for k in choices if f"{x['variant']}:{k}" in supported), None)
        assert a["attempts"] == int(pick is not None)
        assert x["decision_tick"] == x["active_tick"] - (pick or 0)


def short(rows):
    names = ["base", "rule", *("after:" + n for n in DOSES)]
    totals = {k: aggregate(rows, k) for k in names}
    pairs = []
    counts = Counter()
    for row in rows:
        arms = row["arms"]
        assert arms["after:0"] == arms["base"]
        if "first" not in row:
            continue
        x = arms["base"]["detail"]
        rule, other = (arms[k] for k in ("rule", "after:384"))
        assert rule["attempts"] and rule["detail"]["debit_tick"] == x["active_tick"]
        diff = x["active_tick"] - other["detail"]["debit_tick"] if other["attempts"] else None
        counts[{None: "no_attempt", 0: "simultaneous", 1: "earlier"}[diff]] += 1
        counts[f"{x['variant']}:{row['first']}"] += 1
        counts["same_draw"] += 1  # equality and namespace verified by decode()
        counts["shared"] += int(bool(other["confirmed"] and rule["confirmed"]))
        counts["lost"] += int(bool(rule["confirmed"] and not other["confirmed"]))
        counts["unique"] += int(bool(other["confirmed"] and not rule["confirmed"]))
        pairs.append([row["i"], row["spec"]["coach_pool"], row["spec"]["pattern"], x["variant"],
                      x["opportunity_tick"], x["active_tick"], row["roll"], x["draw_hash"],
                      *[[arms[k]["detail"]["debit_tick"], arms[k]["detail"]["outcome"],
                         arms[k]["damage"], arms[k]["confirmed"]] for k in names]])
    counts["unavailable"] = len(rows) - len(pairs)
    return dict(totals=totals, contact_vs_384=dict(counts), rows=pairs,
                damage_without_opportunity=sum(r["arms"]["base"]["damage"] for r in rows if "first" not in r))


def learner(d, i, seen):
    student = d["students"][i]
    member = d["protocol"]["members"][i]
    plan = member["public"]
    groups = member["groups"]
    standard = groups["train"][:96] + groups["selection"] + groups["sealed"]
    assert digest(dict(plan, episodes=standard)) == member["public_protocol_sha256"]
    assert student["enrollment"] == int(i) and student["hero_id"] == member["hero_id"]
    batches = {}
    for split, size in SIZES.items():
        source = student["episodes"][split]
        assert len(source) == len(groups[split]) == size
        batch = [decode(d["columns"], p, j, groups[split][j]) for j, p in enumerate(source)]
        for r in batch:
            for name, val in (("seed", r["spec"]["seed"][:16]), ("uuid", r["uuid"]), ("sha", r["sha"])):
                assert val not in seen[name]
                seen[name].add(val)
        batches[split] = batch
    training = trials(batches["train"], plan)
    selection = batches["selection"]
    n_selection = sum("first" in r for r in selection)
    doses = {}
    for n in DOSES:
        fit = student["curves"][n]["fit"]
        take = [x for x in training if x[0] < int(n)]
        useful = sum("first" in r for r in batches["train"][:int(n)])
        scores = []
        tables = []
        for j, cut in enumerate(plan["thresholds"]):
            candidate = fit["candidates"][j]
            assert candidate["checksum"] == digest({k: v for k, v in candidate.items() if k != "checksum"})
            table = contexts(take, plan, cut)
            for cell, c in table.items():
                assert candidate["parameters"][cell] == dict(n=c["n"], saves=c["saves"],
                                                             threshold=cut, score=c["score"])
            tables.append(table)
            arm = f"v{j}:{n}"
            check_choices(selection, arm, [k for k, v in table.items() if not v["veto"]])
            scores.append(sum(gain(r["arms"]["base"], r["arms"][arm], plan["stamina_price"]) for r in selection))
        winner = int(scores[1] > scores[0])
        assert scores == fit["scores"] and winner == fit["winner"] and fit["selected"] == fit["candidates"][winner]
        cells = tables[winner]
        supported = [k for k, v in cells.items() if not v["veto"]]
        assert supported == fit["support"]
        for split in ("sealed", "probe"):
            check_choices(batches[split], "after:" + n, supported)
        result = gates(batches["sealed"], n, plan, fit, useful, n_selection)
        doses[n] = dict(training_opportunities=useful, samples=len(take), cells=cells, support=supported,
                        cut=plan["thresholds"][winner], scores=scores, policy=fit["selected"]["checksum"],
                        selection_alias=fit["materialized"], evaluation_alias=fit["evaluation_source"], **result)
    for n, result in doses.items():
        assert result["support"] == doses[result["evaluation_alias"]]["support"]
        assert result["scores"] == doses[result["selection_alias"]]["scores"]
    return dict(doses=doses, training_rows=training, selection_opportunities=n_selection,
                selection_rows=[[r["i"], *[gain(r["arms"]["base"], r["arms"][f"v{j}:{n}"], plan["stamina_price"])
                                for n in DOSES for j in (0, 1)]] for r in selection if "first" in r],
                sealed=short(batches["sealed"]), probe=short(batches["probe"]))


def same_prefix(paid, other):
    return all(paid[k] == other[k] for k in ("tick", "prefix", "state", "rng", "event_count", "sta"))


def receipts(mapping, arm, supported):
    """Recheck full-duel credit. A causal label alone is insufficient."""
    rows = []
    for slot in mapping[arm]["eligible"]:
        result = slot["outcome"]
        for f in slot["frames"]:
            assert f["normal"] == "no_guard" and f["visible"] and f["legal"] and f["reserve"]
            cell = f"{slot['variant']}:{f['remaining']}"
            wanted = cell in supported
            assert wanted == (f["choice"] == "dodge")
            debit = slot["start"] if wanted else None
            matched = None
            if debit:
                assert debit["policy"] and debit["tick"] == f["tick"] and debit["cost"] == 6
                for other in mapping.values():
                    witness = next((w for w in other["eligible"] if w["seq"] == slot["seq"] and not w["start"]
                                    and any(same_prefix(f, v) for v in w["frames"])), None)
                    if witness and result.get("hit_key") and all(witness["outcome"].get(k) == result[k]
                                                               for k in ("tick", "hit_key", "hit_roll")):
                        matched = witness["outcome"]
                        break
            saved = bool(matched and result["causal"] and matched["event"] == "DAMAGE" and matched["damage"] > 0)
            unpaired = bool(debit and result["causal"] and not matched)
            rows.append([slot["seq"], f["tick"], cell, f["choice"], debit["cost"] if debit else 0,
                         result["event"], result["damage"], saved, unpaired])
    return rows


def full_room(d, room, names, learners):
    spec, arms = room["spec"], room["arms"]
    traces = d["paired_actions"][str(spec["room"])]
    mapping = traces["mapping"]
    student, opponent = names[spec["student"]], names[spec["opponent"]]
    doses = learners[student]["doses"]
    assert spec in d["protocol"]["rooms"]
    assert all(arms[target] == arms["ordinary"] for target in room["aliases"].values())
    assert all(room["aliases"]["applied_" + n] == "ordinary" for n in DOSES)
    assert all(arms["96"][k] == arms["ordinary"][k] == room["restored_no_tracer"][k]
               for k in ("input", "events", "terminal", "rng", "event_count", "duration_ticks", "win"))
    assert all(arms["192"][k] == arms["384"][k] for k in ("input", "events", "terminal", "rng", "charges"))
    assert mapping["192"]["trace_key"] == mapping["384"]["trace_key"]
    assert mapping["192"]["eligible"] == mapping["384"]["eligible"]
    metrics, decisions = {}, {}
    for name, arm in arms.items():
        key = mapping[name]["trace_key"]
        trace = traces["traces"][key]
        assert digest(trace) == key and arm["input"] == spec["frozen_input"]
        if name in doses:
            assert arm["policy"] == doses[name]["policy"] and arm["selector_invoked"]
            support = doses[name]["support"]
        else:
            support = ["hook:0", "heavy:0"] if name == "contact" else []
        observed = receipts(mapping, name, support)
        assert len(mapping[name]["eligible"]) == arm["opportunities"]
        assert sum(r[4] > 0 for r in observed) == arm["attempts"]
        assert sum(r[4] for r in observed) == arm["dodge_sta"]
        assert sum(r[7] for r in observed) == arm["paired_saves"]
        assert sum(r[8] for r in observed) == arm["unpaired_branch_flags"]
        if name in DOSES and name != "192":
            decisions[name] = observed
        metrics[name] = {k: arm[k] for k in ("opportunities", "attempts", "paired_saves", "unpaired_branch_flags",
                                            "dodge_sta", "incoming", "outgoing", "win", "score", "events", "terminal")}
    # Unlike eligible[], the two-sided trace includes incoming heavy attacks
    # that were not legal policy choices at either of the two relevant ticks.
    trace = traces["traces"][mapping["384"]["trace_key"]]
    incoming = [a for a in trace["attacks"] if a["target"] == arms["384"]["own"]]
    heavy = []
    for a in incoming:
        if a["variant"] != "heavy":
            continue
        for vector in a["frames"]:
            f = unpack(d["columns"]["action"]["frames"], vector)
            if f["remaining_to_contact"] in (0, 1):
                heavy.append([a["seq"], f["tick"], f["remaining_to_contact"], f["own_phase"], f["own_start_seq"],
                              f["can_dodge"], f["guard_active"], f["decision"], a["outcome"]])
    return dict(room=spec["room"], student=student, opponent=opponent, side=spec["side"],
                aliases=room["aliases"], metrics=metrics, decisions=decisions, heavy=heavy,
                incoming_variants=dict(Counter(x["variant"] for x in incoming)),
                trace_192_equals_384=mapping["384"]["trace_key"])


def separate(e, verification):
    usage = e["committed_usage"]
    v1 = usage["saved_policy"]
    assert v1["checksum"] == e["training_effects"]["historical_v1"] == digest(
        {k: v for k, v in v1.items() if k != "checksum"})
    archive = []
    for room in usage["rooms"]:
        hero = next(x for x in room["actors"] if x["alias"] == "H1")
        archive.append(dict(room=room["room"], epoch=hero["epoch"], snapshot=digest(hero["sample"]),
                            input=room["input"], origin=room["origin"], support=room["allowed"],
                            invoked=room["selector_invoked"], opportunities=room["opportunities"],
                            changes=room["policy_changes"], saves=room["causal_saves"]))
    committed = e["training_effects"]["recovered_v2"]
    runs = verification["lesson_timelines"]["runs"]
    v2 = runs["delayed"]["run"]
    assert runs["control"]["run"]["hashes"] == v2["hashes"]
    report = v2["final"]["report"]
    assert report["policy_checksum"] == committed["candidate_digest"]
    assert report["evidence_digest"] == v2["hashes"]["episodes"]
    assert not report["promoted"] and not committed["approved"]
    return dict(H1=dict(cohort=usage["session"], enrollment="H1", policy=v1["checksum"], rooms=archive),
                committed_v2=dict(cohort=v2["database"], enrollment=committed["id"],
                                  hero_id=committed["hero_id"], snapshot=v2["hashes"]["snapshot"],
                                  owner_epoch=committed["owner_epoch"], revision=committed["policy_revision"],
                                  mastery=committed["mastery"], battle_xp=committed["battle_xp"], report=report))


def collect():
    if not __debug__:
        raise RuntimeError("Run without -O: verification needs assertions")
    receipt = read("verification.json", VERIFICATION)
    pinned = receipt["evidence_sha256"]
    e = read("learning_evidence.json", pinned["learning_evidence.json"])
    d = e["doses"]
    assert d == read("dose.json", pinned["dose.json"])
    assert d["protocol_sha256"] == digest(d["protocol"]) == pinned["dose-protocol.json"]
    assert d["protocol"] == read("dose-protocol.json", pinned["dose-protocol.json"])
    assert d["protocol"]["roster"] == pinned["roster.json"]
    roster = read("roster.json", pinned["roster.json"])
    assert roster == e["cohorts"]["frozen_snapshots"]
    for path, sha in d["protocol"]["source"].items():
        assert hashlib.sha256((SERVER / path).read_bytes()).hexdigest() == sha, path
    for path, sha in d["digests"].items():
        assert pinned[path] == sha == hashlib.sha256((ROOT / path).read_bytes()).hexdigest(), path
    for lock in d["chronology"]:
        path = f"dose-lock-{lock['phase']}.json"
        assert read(path, pinned[path]) == lock and lock["protocol"] == d["protocol_sha256"]
        assert all(d["digests"][p] == h for p, h in lock["hashes"].items())
    names, identities = {}, {}
    for meta in e["cohorts"]["fresh"]:
        i = meta["enrollment"]
        name = meta["alias"]
        assert i not in names and name not in identities
        assert meta["snapshot_digest"] == digest(roster[i])
        names[i] = name
        identities[name] = {k: meta[k] for k in ("database", "snapshot_digest", "enrollment", "hero_id",
                                                 "primary_role", "owner_epoch", "policy_revision")}
    seen = {k: set() for k in ("seed", "sha", "uuid")}
    learners = {}
    for i, member in d["protocol"]["members"].items():
        name = names[int(i)]
        assert member["snapshot"] == identities[name]["snapshot_digest"]
        learners[name] = learner(d, i, seen)
    full = [full_room(d, room, names, learners) for room in d["full"]]
    counts = {split: len(learners) * n for split, n in SIZES.items()}
    assert len(full) == len({x["room"] for x in full}) == 6
    assert all(len(s) == sum(counts.values()) for s in seen.values())
    totals = {}
    for split in ("sealed", "probe"):
        counts_by_arm = {}
        for arm in ("base", "rule", *("after:" + n for n in DOSES)):
            vals = [x[split]["totals"][arm] for x in learners.values()]
            counts_by_arm[arm] = {k: sum(v[k] for v in vals) for k in ("eligible", "attempts", "confirmed",
                                                                      "damage", "stamina")}
        totals[split] = dict(arms=counts_by_arm, contact_vs_384=dict(sum(
            (Counter(x[split]["contact_vs_384"]) for x in learners.values()), Counter())))
    for n in DOSES:
        totals[n] = dict(rejected=sum(not x["doses"][n]["promoted"] for x in learners.values()),
                         training_opportunities=sum(x["doses"][n]["training_opportunities"] for x in learners.values()),
                         zero_full=[k for k in learners if not any(r["metrics"][n]["attempts"] for r in full
                                                                    if r["student"] == k)],
                         zero_probe=[k for k, x in learners.items() if not x["probe"]["totals"]["after:" + n]["attempts"]],
                         zero_sealed=[k for k, x in learners.items() if not x["sealed"]["totals"]["after:" + n]["attempts"]])
    return dict(source=ROOT.name, verification_sha256=VERIFICATION,
                packed_sha256=pinned["dose.json"], raw_files_verified=len(d["digests"]),
                protocol_sha256=d["protocol_sha256"], independent_confirmation=False,
                identities=identities, prior=separate(e, receipt), counts=counts, totals=totals,
                learners=learners, full=full, columns=dict(
                    index="Нумерація від нуля у відповідній групі protocol.members[enrollment].groups; усі записи дійсні.",
                    training_rows=["index", "variant:remaining", "gain", "confirmed"],
                    selection_rows=["index", "96:.20", "96:.08", "192:.20", "192:.08", "384:.20", "384:.08"],
                    rows=["index", "coach_pool", "pattern", "variant", "first", "contact", "hit_roll", "draw_hash",
                          "base", "rule", "96", "192", "384"],
                    arm=["debit_tick", "outcome", "damage", "confirmed"],
                    decisions=["seq", "tick", "variant:remaining", "choice", "STA", "outcome", "damage", "saved", "unpaired"],
                    heavy=["seq", "tick", "remaining", "own_phase", "own_seq", "can_dodge", "guard_active", "decision", "outcome"],
                    notes="Лише законні спостереження у коротких рядках; STA = 6 за спробу. Інші входи не змінилися. "
                          "Пороги застосовано після округлення: missing.score — мінімальний приріст до першого значення > порога "
                          "з кроком 0,000001, не прогноз кількості нових вправ. decisions.384 також відповідає 192."),
                references=["Server/app/services/combat_v2/dodge_curriculum.py:54,81",
                            "Server/app/services/combat_v2/dodge_learning.py:205,246,255,284",
                            "Server/app/services/combat_v2/dodge_policy.py:73,114,203",
                            "Server/app/services/combat_v2/damage_resolution.py:654",
                            "Server/tests/stage3_3_dose.py:183,202,287",
                            "Server/tests/stage3_3_dose_analysis.py:68,201,281",
                            "Server/tests/stage3_3_dose_run.py:26", "Server/tests/stage3_3_strikes.py:135"])


if __name__ == "__main__":
    print(json.dumps(collect()["totals"], sort_keys=True))
