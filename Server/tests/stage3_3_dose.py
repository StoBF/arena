"""Read-only, offline sensitivity of the existing personal v2 dodge fit.

The 96 prefix and locked 32/192 sets come from the shipping generator. Larger
prefixes are independent practice observations for a separate shadow refit,
not a longer public lesson. No unapproved artifact is passed to the server.
"""
from __future__ import annotations

from collections import Counter
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import sys
import time

SERVER = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(SERVER))
    os.environ.update(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://offline@127.0.0.1:1/disabled_test",
        JWT_SECRET_KEY=secrets.token_hex(32), REDIS_URL="", RUN_ALEMBIC_ON_STARTUP="false",
        ARENA_TRAINING_ENABLED="false", ARENA_LEARNED_DODGE_ENABLED="false")

from app.services.combat_v2 import dodge_curriculum as curriculum
from app.services.combat_v2 import dodge_learning as learner
from app.services.combat_v2 import dodge_policy as policy
from app.services.combat_v2.dodge_policy import digest
from tests.stage3_2_exchange import ordinary

VERSION = "personal_dose_sensitivity_v1"
DOSES = (0, 96, 192, 384)
PROBES = 48
STUDENTS = (0, 1, 2)
SOURCES = ("app/services/combat_v2/dodge_learning.py", "app/services/combat_v2/dodge_curriculum.py",
    "app/services/combat_v2/dodge_policy.py", "app/services/combat_v2/simulation_kernel.py",
    "app/services/combat_v2/guard_runtime.py", "app/services/combat_v2/damage_resolution.py",
    "tests/stage3_1_trace.py", "tests/stage3_2_exchange.py", "tests/stage3_3_dose.py")


def load(path):
    return json.loads(path.read_bytes())


def write(path, data):
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as file:
        file.write(raw)
    return hashlib.sha256(raw).hexdigest()


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def additional(template, fingerprint, split, index):
    # Training offsets in v2's prefix are -48..-1; the 288 extra entries
    # occupy -96..-49 and 0..95 once per reflection. The coaches remain
    # standard, no observation is imported from a different hero.
    entry = dict(template)
    seed = digest([VERSION, fingerprint, split, index])[:24]
    pattern = entry["pattern"]
    offset = index // 2
    if split == "train":
        offset = offset - 96 if offset < 48 else offset - 48
    else:
        offset += 132
        entry["family"] = "lateral"
    entry.update(split=split, seed=seed, offset=offset, reverse=bool(index % 2),
        distance=(1150 if pattern == "outside" else 175 + int(seed[:2], 16) % 71 if pattern == "approach"
                  else 137 + int(seed[:2], 16) % 35 if pattern == "step" else 120 + int(seed[:2], 16) % 11))
    return entry


def groups(snapshot):
    standard = curriculum.lesson_protocol(snapshot)
    assert (standard["train"], standard["selection"], standard["sealed"]) == (96, 32, 192)
    assert standard["comparator"] == "contact"
    origin = standard["episodes"]
    extra = [additional(origin[i % 96], digest(snapshot), "train", i) for i in range(288)]
    probes = [additional(origin[128 + i], digest(snapshot), "probe", i) for i in range(PROBES)]
    result = dict(train=origin[:96] + extra, selection=origin[96:128], sealed=origin[128:], probe=probes)
    seeds = [r["seed"] for batch in result.values() for r in batch]
    assert len(set(seeds)) == len(seeds) == 384 + 32 + 192 + PROBES
    # Check every mirrored geometry, not only UUID or seed exclusivity.
    positions = [(r["coach_pool"], r["pattern"] == "step", r["family"],
                  r["offset"], r["reverse"], r["distance"]) for batch in result.values() for r in batch]
    assert len(positions) == len(set(positions))
    return standard, result


def normalized(initial):
    return digest([p.model_dump(mode="json", exclude={"hero_id","user_id","display_name","combatant_id"})
                   for p in initial.participants])


def freeze(root):
    roster = load(root/"roster.json")
    assert len(roster) == 12 and len({r["hero_id"] for r in roster}) == 12
    specs = []
    members = {}
    seeds = set()
    for i in STUDENTS:
        subject = roster[i]
        standard, sets = groups(subject)
        own = {r["seed"] for g in sets.values() for r in g}
        assert not seeds.intersection(own)
        seeds.update(own)
        members[str(i)] = dict(hero_id=subject["hero_id"], snapshot=digest(subject),
            public_protocol_sha256=digest(standard),
            public={k:v for k,v in standard.items() if k != "episodes"}, groups=sets,
            public_prefix_matches=sets["train"][:96]+sets["selection"]+sets["sealed"]==standard["episodes"])
        for j in (0, 1):
            spec = dict(room=333000 + 2*i+j, side="a" if j == 0 else "b", student=i, opponent=9+(i+j)%3)
            initial = ordinary(subject, roster[spec["opponent"]], spec)
            spec.update(seed=initial.seed_fingerprint, battle=initial.battle_uuid,
                        snapshot=initial.snapshot_checksum, frozen_input=digest(initial.model_dump(mode="json")),
                        normalized=normalized(initial))
            specs.append(spec)
    assert len({r["normalized"] for r in specs}) == len(specs) == 6
    assert len({s[:16] for s in seeds}|{x["seed"] for x in specs}) == len(seeds)+len(specs)
    # Detect accidental duplicate references, including earlier independent studies.
    old = set()
    for p in (root.parent/"stage3-20261219/learning-evaluation-1/result.json",
              *(root.parent/"stage3_1-20261219-1805/experiment-lessons").glob("*/pairs.json")):
        data = load(p)
        old.update(row["seed"][:16] for row in (data["rows"] if isinstance(data, dict) else data))
    assert not old.intersection(s[:16] for s in seeds)
    protocol = dict(schema=VERSION, created=utc(), source={k:sha(SERVER/k) for k in SOURCES},
        roster=sha(root/"roster.json"), master_protocol=sha(root/"protocol.json"), members=members, rooms=specs,
        chronology="Freeze roster, personal seed families, full pairs and thresholds. Collect unique nested train prefixes. Fit all thresholds at all doses. Select on the same personal 32, seal ALL students and doses. Then score the fixed 192. Seal ALL decisions before opening any untouched probe or full duel.",
        doses=DOSES, methods=dict(live="One authorized personal 96/32/192 introductory curriculum, finite quota. No extra fit on unpaired fights.",
            zero="No learning, mastery or protocol update; baseline and last approved are the ordinary policy on this fresh cohort.",
            extended="2× and 4× are independent offline refits on nested 192/384 prefixes, not downloadable or incremental and never published. Same unmodified fit, selection and promotion predicates. Each alternative extends only personal training; selection, promotion and new test identities remain fixed.",
            short_alias="Only identical legal outputs for every supported variant and timing, inclusive of ordinary for no supported states. Always compute real outcome again for distinct action maps. No cross-hero sharing.",
            short_credit="Production _episode_set valid and verified resolution with corresponding hit draw and baseline DAMAGE. No count for missing contact or unknown outcome.",
            long_credit="Count active saves only with a matched ordinary alternative: equal event prefix, pre-choice runtime/RNG, attack and hit draw, untreated damage. Show unpaired branch flags separately.",
            treatment="Rows 96/192/384 shadow per-dose policies are evaluated independently. Applied=approved if production dose and passes; otherwise last approved. Also report hypothetical pass accounting separately. Ordinary, last-approved, and restored A/A hashes enforced.",
            comparator="Fixed contact-only rule (as in v2). No comparator choice on new data. No attack fit, reward, quota, worker, account or settlement writes."),
        thresholds=dict(min_students=3, min_opponents=3, pairs=6, fresh_probes_each=PROBES,
            efficacy_min_students=6, efficacy_min_opponents=6, efficacy_min_rooms=12,
            minimum_students_improved=4, minimum_eligible_each_timing=10, gain_hp=1,
            positive_lower95_vs_both=True, min_offense_delta=-1, max_dodge_sta_delta=12,
            max_relative_duration_growth=.05, max_displaced=0, max_extra_stalls=0,
            max_extra_false=0, max_win_loss=0, support="unchanged v2 predicates per personal cell"),
        score="Full: outgoing HP - incoming HP - 0.02 × active-dodge STA. Short: paired damage prevented - 0.02 × extra defensive STA.",
        uncertainty="Per-cell Wilson 95% descriptive. Native paired utility normal 95% limits as specified in v2. Full fights: 2500 two-way independent cluster resamples (learners, opponents), product weights on observed rooms, omit empty draws, seed 331220. Leave one learner out. Pilot only.",
        budget=dict(cpu_s=330,wall_s=1500,short_max=11808,full_max=36,processes=1,
            stop="No fitting outside this sensitivity. Stop on first exhausted budget, invalid snapshot, lock, duplicate or digest mismatch. No replacements, repeats for wins or threshold edits. Unrepresentable (>256 in any v2 cell) dose: report sample growth, performance NOT RUN."),
        checks=dict(unique_episode_seeds=len(seeds), fresh_room_seeds=len(specs), distinct_from_historical_seed_prefixes=len(old)))
    checksum = write(root/"dose-protocol.json", protocol)
    (root/"dose-protocol.sha256").open("x").write(checksum+"  dose-protocol.json\n")
    print("Frozen", checksum, protocol["checks"], flush=True)


class Budget:
    def __init__(self, plan):
        self.plan = plan
        self.cpu = time.process_time()
        self.start = time.perf_counter()
        self.short = self.full = 0

    def snapshot(self):
        return dict(cpu_s=time.process_time()-self.cpu,wall_s=time.perf_counter()-self.start,
                    short=self.short,full=self.full)

    def check(self, short=0, full=0):
        s=self.snapshot()
        if (s["cpu_s"] >= self.plan["cpu_s"] or s["wall_s"] >= self.plan["wall_s"]
                or self.short+short > self.plan["short_max"] or self.full+full > self.plan["full_max"]):
            raise TimeoutError("Frozen dose budget exhausted")
        self.short += short
        self.full += full


def mask(candidate):
    if not candidate:
        return ()
    return tuple(k for k in policy.TIMED_CELLS if policy.choose(candidate,
        dict(in_reach=True, reserve=True, variant=k.split(":")[0], ticks_to_contact=int(k[-1]))))


def validation(candidate):
    if any(cell["n"] > 256 for cell in candidate["parameters"].values()):
        return "cell_count_outside_v2_contract"
    if not policy.validate_policy(candidate, candidate["hero_id"]):
        raise ValueError("Invalid v2 candidate")
    return "valid"

def paired(initial, spec, arms, budget):
    budget.check(short=len(arms))
    return learner._episode_set(initial, spec, arms)


def status_checks(train, selection, held, report, plan):
    before, after, rule = (report[k] for k in ("before", "after", "rule"))
    first = Counter(r["base"]["detail"]["active_tick"]-r["base"]["detail"]["opportunity_tick"]
                    for r in held if r["valid"] and r["base"]["eligible"])
    selected = sum(r["base"]["eligible"] for r in selection if r["valid"])
    gains = report["paired"]
    delivery = dict(training_coverage=report["training_opportunities"] >= plan["min_training"],
        eligible_coverage=before["eligible"] >= plan["min_opportunities"],
        negative_controls=before["controls"] >= plan["min_controls"])
    guards = dict(no_false=after["false_reactions"] == 0, no_stalls=after["stalled"] == 0,
        damage_vs_normal=after["damage"] <= before["damage"],
        damage_vs_contact=after["damage"] <= rule["damage"],
        max_extra_sta=after["stamina"] <= plan["max_extra_stamina"]*before["eligible"],
        no_displaced_defense=not any(r["after"]["guarded"] < r["base"]["guarded"]
                                     for r in held if r["valid"]))
    gains_required = dict(min_saves=after["confirmed"] >= plan["minimum_confirmed"],
        saves_gt_normal=after["confirmed"] > before["confirmed"],
        saves_gt_contact=after["confirmed"] > rule["confirmed"], selection_opportunity=selected > 0,
        contact_support=first[0] >= plan["minimum_timing_support"],
        early_support=first[1] >= plan["minimum_timing_support"])
    for key, g in gains.items():
        gains_required[key+"_gain"] = g["mean"] is not None and g["mean"] >= plan["minimum_gain"]
        gains_required[key+"_positive_lower"] = g["ci95"] is not None and g["ci95"][0] > 0
    all_checks = {**delivery, **guards, **gains_required}
    assert report["delivered"] == all(delivery.values())
    assert report["promoted"] == all(all_checks.values())
    return dict(passed=all_checks, failed=[k for k, v in all_checks.items() if not v],
                first_remaining_timing={k:first[k] for k in (0,1)}, selected_opportunities=selected)


def collect_training(root, i, hero, plan, groups, budget):
    prefix = []
    directory = root/"dose-raw"/str(i)
    for index, spec in enumerate(groups["train"]):
        initial = learner.drill_initial(hero, spec)
        result = paired(initial, spec, [("base","baseline",None),("explore","explore",None)], budget)
        prefix.append(result)
        if len(prefix) % 32 == 0:
            write(directory/f"train-{index//32:02}.json",prefix[-32:])
    assert len({r["input_digest"] for r in prefix}) == len(prefix) == 384
    variants = {"0":dict(status="untrained", selected=None, candidates=[], tags=[])}
    for n in DOSES[1:]:
        data = prefix[:n]
        # Never pass a widened plan to the production run_block path or alter its
        # provenance. Only the exact public dose uses that plan's genuine digest.
        identity = digest(plan) if n==96 else digest([VERSION, digest(plan), n, groups["train"][:n]])
        models = [curriculum.fit(data, hero["hero_id"], digest(data), t, identity)
                  for t in plan["thresholds"]]
        states = [validation(p) for p in models]
        variants[str(n)] = dict(status=states[0], selected=None, candidates=models, tags=[mask(p) for p in models])
        assert len(set(states))==1
    write(directory/"fitted.json",variants)
    return prefix


def selection_pass(root, i, hero, plan, seeds, budget):
    directory = root/"dose-raw"/str(i)
    models = load(directory/"fitted.json")
    samplers = [learner.drill_initial(hero, spec) for spec in seeds]
    outputs = {}
    choices = {}
    for n, state in models.items():
        if state["status"]!="valid":
            continue
        policies = state["candidates"]
        signatures = tuple(mask(p) for p in policies)
        # Native selection masks and all legal observations coincide for an
        # identical tuple. The student and the 32 scenarios cannot change here.
        if signatures not in outputs:
            arms = [("base","baseline",None),("v0","candidate",policies[0]),("v1","candidate",policies[1])]
            rows = [paired(initial, spec, arms, budget) for initial, spec in zip(samplers, seeds, strict=True)]
            outputs[signatures] = (n, rows)
        ref, rows = outputs[signatures]
        values = [learner._selection_score(rows,k) for k in ("v0","v1")]
        winner = int(values[1] > values[0])
        assert policies[winner]["parameters"] == state["candidates"][winner]["parameters"]
        state.update(scores=values, selected=policies[winner], winner=winner, materialized=ref,
                    disagreement=sum(r["v0"]["event_digest"] != r["v1"]["event_digest"] for r in rows),
                    support=mask(policies[winner]))
        choices[n] = rows
    write(directory/"selection.json", choices)
    write(directory/"candidates.json", models)
    return models


def control_rows(specs, hero, models, budget):
    """Reuse only when equality of the complete legal action map is provable.

    Apply the native exclusion predicate to each distinct candidate vs both
    controls, never to the union of exclusions across different policies.
    """
    refs = {}
    signature = {}
    for n in ("96", "192", "384", "0"):
        selected = models[n]["selected"]
        if n=="0" or selected:
            signature[n] = mask(selected)
            refs.setdefault(signature[n], n)
    by_dose = {n: [] for n in signature}
    for spec in specs:
        initial = learner.drill_initial(hero,spec)
        baseline = None
        for sign,n in refs.items():
            selected = models[n]["selected"]
            row = paired(initial,spec,[("base","baseline",None),("rule","rule_contact",None),
                                       ("after","candidate" if selected else "baseline",selected)],budget)
            if baseline is not None:
                assert row["base"]==baseline["base"] and row["rule"]==baseline["rule"]
            baseline = row
            if not sign:
                assert row["after"]==row["base"]
            for key, other in signature.items():
                if other==sign:
                    by_dose[key].append(row)
    for n,sign in signature.items():
        models[n]["evaluation_source"] = refs[sign]
    return by_dose


def promotion_pass(root, i, hero, plan, seeds, prefix, budget):
    directory=root/"dose-raw"/str(i)
    models=load(directory/"candidates.json")
    selection=load(directory/"selection.json")
    held = control_rows(seeds,hero,models,budget)
    for n, state in models.items():
        if state["status"]=="valid":
            training = prefix[:int(n)]
            data = training + selection[n] + held[n]
            assert state["selected"]["training_digest"] == digest(training)
            report = learner._report(data, state["selected"], plan)
            checks = status_checks(training, selection[n], held[n], report, plan)
            state.update(report=report, criteria=checks, shadow_eligible=report["promoted"],
                deliverable_in_reference=report["delivered"], legally_promotable_dose=(n=="96" and report["promoted"]))
        else:
            state.update(shadow_eligible=False, legally_promotable_dose=False)
    write(directory/"promotion.json",held)
    write(directory/"decisions.json",models)
    return models


def check_pins(root, plan, people):
    for i, member in plan["members"].items():
        assert digest(people[int(i)])==member["snapshot"]
        standard=curriculum.lesson_protocol(people[int(i)])
        assert digest(standard)==member["public_protocol_sha256"]
        assert member["public_prefix_matches"]
    for room in plan["rooms"]:
        assert room["seed"] and room["frozen_input"]
    assert sha(root/"roster.json")==plan["roster"]
    for f,h in plan["source"].items():
        assert sha(SERVER/f)==h, f


def seal(root, tag, paths, budget):
    record = dict(phase=tag,utc=utc(),budget_at_seal=budget.snapshot(),
                  protocol=sha(root/"dose-protocol.json"), hashes={p.relative_to(root).as_posix():sha(p) for p in paths})
    result = write(root/(f"dose-lock-{tag}.json"), record)
    print(tag,result,record["budget_at_seal"],flush=True)


def verify_seal(root, tag):
    record=load(root/(f"dose-lock-{tag}.json"))
    assert record["phase"]==tag and record["protocol"]==sha(root/"dose-protocol.json")
    assert all(sha(root/p)==h for p,h in record["hashes"].items())


if __name__=="__main__":
    root=Path(sys.argv[1]).resolve()
    assert root.parent==SERVER.parent/"artifacts" and root.name.startswith("stage3_3_v2-")
    assert (root/"roster-lock.json").is_file() and not (root/"dose-protocol.json").exists()
    sys.path.insert(0,str(root))
    from workload import acquire
    acquire("dose-freeze")
    freeze(root)
