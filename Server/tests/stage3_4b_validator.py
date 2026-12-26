"""Offline full-fight protocol checks. No simulator, database, fit or promotion.

An identity is (cohort, enrollment, immutable snapshot SHA-256). Room specs
reference this registry by alias, never by a database-local hero id. Each
timing row is (ordinary incoming ATTACK_START seq, ticks left at first legal
decision), not a count of callbacks, attacks from other arms or short drills.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from math import sqrt
from pathlib import Path
from statistics import NormalDist, stdev

from tests.stage3_3_dose_analysis import digest, paired


ROOT = Path(__file__).resolve().parents[2] / "artifacts/stage3_3_v2-20261220-0700"
VERIFICATION = "5817096ba529412c4b0e2415d2b4c0b2c4fc4c257e29b9ee5003ef7c1476b73b"
LIMITS = dict(min_students=3, min_opponents=3, pairs=6, fresh_probes_each=48,
              efficacy_min_students=6, efficacy_min_opponents=6, efficacy_min_rooms=12,
              minimum_students_improved=4, minimum_eligible_each_timing=10, gain_hp=1,
              positive_lower95_vs_both=True, min_offense_delta=-1, max_dodge_sta_delta=12,
              max_relative_duration_growth=.05, max_displaced=0, max_extra_stalls=0,
              max_extra_false=0, max_win_loss=0, support="unchanged v2 predicates per personal cell")


def validate_plan(identities, specs, *, purpose, required_improved=4):
    """Pre-run feasibility only: no observed results are needed or inferred."""
    if purpose not in {"exploratory_pilot", "efficacy"}:
        raise ValueError("explicit study purpose required")
    if type(required_improved) is not int or required_improved < LIMITS["minimum_students_improved"]:
        raise ValueError("cannot relax the four-learner requirement")
    students, opponents, rooms, inputs = set(), set(), set(), set()
    bindings = {}
    for spec in specs:
        for key, group in (("student", students), ("opponent", opponents)):
            cohort, index, snapshot = identities[spec[key]]
            identity = (cohort, index, snapshot)
            if not cohort or type(index) is not int or index < 0 or len(snapshot) != 64:
                raise ValueError("incomplete enrollment")
            for binding in ((cohort, index), snapshot):
                if bindings.setdefault(binding, identity) != identity:
                    raise ValueError("conflicting enrollment or reused snapshot")
            group.add(identity)
        if spec["room"] in rooms or spec["frozen_input"] in inputs:
            raise ValueError("duplicate room or paired input")
        rooms.add(spec["room"])
        inputs.add(spec["frozen_input"])
    if students & opponents:
        raise ValueError("overlapping learner and opponent registries")
    pilot = purpose == "exploratory_pilot"
    minimums = (("min_students", "min_opponents", "pairs") if pilot else
                ("efficacy_min_students", "efficacy_min_opponents", "efficacy_min_rooms"))
    counts = dict(learners=len(students), opponents=len(opponents), rooms=len(rooms))
    failures = [k for k, n in zip(minimums, counts.values()) if n < LIMITS[k]]
    possible = len(students) >= required_improved
    if not pilot and not possible:
        failures.append("required_improved_exceeds_enrollment")
    return dict(purpose=purpose, counts=counts, required_improved=required_improved,
                improvement_count_possible=possible, failures=failures, feasible=not failures,
                benefit_claim_planned=not pilot)


def _arm(room, name):
    seen = set()
    while name in room["aliases"]:
        if name in seen or name in room["arms"]:
            raise ValueError("ambiguous treatment alias")
        seen.add(name)
        name = room["aliases"][name]
    arm = room["arms"][name]
    if arm["input"] != room["spec"]["frozen_input"] or arm["duration_ticks"] <= 0:
        raise ValueError("unmatched or incomplete arm")
    return dict(arm, score=round(arm["outgoing"] - arm["incoming"] - .02 * arm["dodge_sta"], 6))


def _checks(result):
    # Same paired-mean guardrails as stage3_3_dose_analysis.paired, not
    # per-fight or per-drill gates. Leave-one-out is reported, not optimized.
    d = result["cost_delta"]
    return dict(effect=result["mean"] >= LIMITS["gain_hp"],
                positive_lower95=result["interval95"][0] > 0,
                leave_one_out=len(result["excluding_student"]) == result["students"],
                win=d["win"] >= -LIMITS["max_win_loss"],
                offense=d["outgoing"] >= LIMITS["min_offense_delta"],
                dodge_sta=d["dodge_sta"] <= LIMITS["max_dodge_sta_delta"],
                duration=d["relative_duration"] <= LIMITS["max_relative_duration_growth"],
                displaced=d["displaced"] <= LIMITS["max_displaced"],
                stalls=d["stall"] <= LIMITS["max_extra_stalls"],
                false_reactions=d["false_reactions"] <= LIMITS["max_extra_false"])


def _power_screen(result):
    # A sensitivity calculation, not joint power for the crossed design.
    means = list(result["by_student"].values())
    if len(means) < 2:
        return None
    sd = stdev(means)
    se = sd / sqrt(LIMITS["efficacy_min_students"])
    normal = NormalDist()
    critical = max(LIMITS["gain_hp"], normal.inv_cdf(.975) * se)
    return dict(pilot_learner_sd=round(sd, 6), learners=LIMITS["efficacy_min_students"],
                assumed_true_gain=1, probability_at_1=round(normal.cdf((1-critical)/se), 6) if se else None,
                gain_for_80pct=round(critical + normal.inv_cdf(.8) * se, 6) if se else None)


def assess(identities, rooms, *, treatment, previously_inspected):
    """Recompute both controls on ALL enrolled pairs; passing isn't a power claim."""
    spec = [r["spec"] for r in rooms]
    plan = validate_plan(identities, spec, purpose="efficacy")
    if not rooms:
        raise ValueError("no complete pairs")
    canonical = {key: i for i, key in enumerate(sorted(set(identities.values())))}
    pairs, timing = [], Counter()
    for room in rooms:
        s = room["spec"]
        keys = {k: canonical[identities[s[k]]] for k in ("student", "opponent")}
        arms = {k: _arm(room, k) for k in (treatment, "ordinary", "contact")}
        pairs.append(dict(spec=keys, arms=arms))
        first = {}
        for seq, remaining in room["timings"]:
            if remaining not in (0, 1) or first.setdefault(seq, remaining) != remaining:
                raise ValueError("invalid or conflicting timing")
        if len(first) != arms["ordinary"]["opportunities"]:
            raise ValueError("missing or inflated ordinary opportunity count")
        timing.update(first.values())
    failures = list(plan["failures"])
    if previously_inspected:
        failures.append("not_independent_confirmation")
    for k in (0, 1):
        if timing[k] < LIMITS["minimum_eligible_each_timing"]:
            failures.append(f"timing_{k}")
    improved, contrasts, power = {}, {}, {}
    for control in ("ordinary", "contact"):
        result = paired(pairs, treatment, control)
        checks = _checks(result)
        if not result["point_and_interval"] and checks["positive_lower95"]:
            checks["effect"] = False  # do not round a sub-threshold raw mean up to one
        failures.extend(control + ":" + key for key, passed in checks.items() if not passed)
        improved[control] = {k for k, gain in result["by_student"].items() if gain > 0}
        contrasts[control] = dict(result, checks=checks)
        power[control] = _power_screen(result)
    common = sorted(improved["ordinary"] & improved["contact"])
    if len(common) < LIMITS["minimum_students_improved"]:
        failures.append("minimum_students_improved")
    return dict(plan=plan, distinct_first_timing={str(k): timing[k] for k in (0, 1)},
                improved_vs_each={c: sorted(v) for c, v in improved.items()}, improved_vs_both=common,
                contrasts=contrasts, failures=failures, minimum_conditions_met=not failures,
                power_screen=power, joint_power="NOT ESTABLISHED")


def _verified(path, expected):
    raw = (ROOT / path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"source digest mismatch: {path}")
    return json.loads(raw)


def collect():
    hashes = _verified("verification.json", VERIFICATION)["evidence_sha256"]
    data = _verified("learning_evidence.json", hashes["learning_evidence.json"])
    dose, cohort = data["doses"], data["cohorts"]
    if (digest(dose["protocol"]) != hashes["dose-protocol.json"]
            or dose["protocol"]["thresholds"] != LIMITS
            or [r["spec"] for r in dose["full"]] != dose["protocol"]["rooms"]):
        raise ValueError("protocol drift")
    identities = {}
    for meta, snapshot in zip(cohort["fresh"], cohort["frozen_snapshots"], strict=True):
        key = (meta["database"], meta["enrollment"], digest(snapshot))
        if key[2] != meta["snapshot_digest"] or meta["alias"] != snapshot["display_name"]:
            raise ValueError("cohort binding drift")
        identities[meta["alias"]] = identities[meta["enrollment"]] = key
    rooms = []
    for row in dose["full"]:
        mapping = dose["paired_actions"][str(row["spec"]["room"])]["mapping"]
        timings = [(t["seq"], t["active"] - t["first"]) for t in mapping["ordinary"]["eligible"]]
        rooms.append(dict(row, timings=timings))
    specs = [r["spec"] for r in rooms]
    candidate = assess(identities, rooms, treatment="384", previously_inspected=True)
    archived = dose["estimates"]["384"]["subsets"]["enrolled"]["contrasts"]["384"]
    for control, result in candidate["contrasts"].items():
        if {k: v for k, v in result.items() if k != "checks"} != archived[control]:
            raise ValueError("contrast differs from frozen estimate")
    return dict(thresholds=LIMITS, sources=["protocol.json:minimums,threshold",
                "dose-protocol.json:thresholds,uncertainty", "Server/tests/stage3_3_dose_analysis.py:241"],
                pilot=validate_plan(identities, specs, purpose="exploratory_pilot"),
                pilot_probes={k: len(v["episodes"]["probe"]) for k, v in dose["students"].items()},
                impossible_benefit_plan=candidate["plan"], unpublished_384=candidate,
                applied_384=assess(identities, rooms, treatment="applied_384", previously_inspected=True),
                ordinary_timings={str(r["spec"]["room"]): r["timings"] for r in rooms},
                separate_free_attack_warnings=[[r["id"], c["attack"], c["own"]]
                    for r in data["attacks"]["rooms"] if r["cohort"] == "fresh" and r["arm"] == "ordinary"
                    for c in r["classification"] if c["classify"] == "actionable_at_normal_start"],
                interpretation_uk="Пілот — опис, не перевірка користі. Номери кластерів — порядок зарахування R01–R12 від нуля. "
                    "Поліпшення — додатний середній парний виграш учня проти обох контролів. Перші законні "
                    "можливості ухилення за штатного захисту не є вільними стартами атаки. Окремий аналіз "
                    "атаки не додає пар чи сигналів. Персональні пороги публікації не замінено.",
                power_uk="Чутливість для одного контролю: незалежні нормальні середні учнів, σ за трьома "
                    "учнями пілота, SE=σ/√6. Поріг max(1,1.96×SE), ефект для 80% = поріг + 0.8416×SE. "
                    "Це не потужність спільного тесту: невідома дисперсія, перехресні суперники, дві "
                    "перевірки, безпека та розріджені сигнали потребують окремого перспективного розрахунку.")
