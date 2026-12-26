"""One-shot Windows workload. From Server: python -B -m tests.stage34c_study freeze|run|audit RUN-ID."""
import time
START = time.perf_counter()
import datetime as dt
import gc
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import traceback

from tests.stage34c_census import A, ANCHORS, B, ROOT, census, unrelated
from tests.stage3_4b_study import locked, source_manifest

VERSION = "offline_two_threat_1v1_v1"
LIMITS = dict(full=36, short=1200, cpu_s=330, wall_s=1500, workers=1, retries=0)
LOCK = r"Local\ARENA_stage3_4b_learning_exclusive"
EVIDENCE = "learning_evidence.json"
VERIFY = "verification.json"
SERVER = ROOT / "Server"


def offline():
    os.environ.update(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://offline@127.0.0.1:1/disabled_test",
        JWT_SECRET_KEY=secrets.token_hex(32), REDIS_URL="", RUN_ALEMBIC_ON_STARTUP="false",
        ARENA_TRAINING_ENABLED="false", ARENA_LEARNED_DODGE_ENABLED="false",
        COMBAT_V2_TRACE_EXPORT_ENABLED="false", COMBAT_V2_DECISION_TRACE="false")


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def encode(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def sha(x):
    return hashlib.sha256(x).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, x):
    path.write_bytes(encode(x))


def sources():
    result = source_manifest()
    for path in (SERVER / "tests").glob("*stage34c*.py"):
        result[path.relative_to(ROOT).as_posix()] = sha(path.read_bytes())
    return {k:v for k,v in result.items() if not unrelated(k)}


def entry(initial, key, cohort, side, **extra):
    from app.services.combat_v2.dodge_policy import digest, _orders_allow
    me, other = sorted(initial.participants, key=lambda a: a.team_id != side)
    assert _orders_allow(me, other) and _orders_allow(other, me)
    assert not me.skills and not other.skills and initial.mode == "one_v_one" and initial.combat_profile is None
    data = initial.model_dump(mode="json")
    return dict(id=key, cohort=cohort, kind="full" if cohort == "history" else "short",
        own=me.combatant_id, enemy=other.combatant_id, side=side, cap=me.stamina_base,
        initial_sta=me.starting_stamina, roles=[p.primary_role for p in (me, other)],
        intervals=[p.basic_attack_interval_ticks for p in (me, other)], seed=initial.seed_fingerprint,
        battle=initial.battle_uuid, snapshot=initial.snapshot_checksum, input=digest(data), initial=data, **extra)


def build(c):
    from tests.stage3_2_exchange import ordinary
    from app.services.combat_v2.dodge_curriculum import coach
    from app.services.combat_v2.dodge_learning import drill_initial
    from app.services.combat_v2.runtime_models import CombatantSnapshot
    roster = read(A / "roster.json")
    out = []
    for (name, first, second) in ANCHORS:
        r, = [d for d in c["duels"] if d["id"] == name]
        spec = r["spec"]
        original = ordinary(roster[spec["student"]], roster[spec["opponent"]], spec)
        attacks = {a[0]: [a[1], a[2], a[4], a[5], a[7]] for a in r["incoming"]}
        item = entry(original, name+":"+str(first), "history", spec["side"], prior=name,
            anchors=[attacks[first], attacks[second]], expected=[first, second],
            proof={k:r[k] for k in ("events", "terminal", "rng")})
        assert all(item[k] == r[k] for k in ("input", "battle", "snapshot", "seed"))
        out.append(item)

    # All coaches and learners are canonical projections, not edited stat blocks.
    # No learner ID shared with history or between constructed and untouched inputs.
    # Each tuple fixes coach approach, learner template, pool, and starting resource.
    strata = [(False, False, 0, None), (True, False, 1, None), (False, True, 2, None),
              (True, True, 0, None), (False, False, 2, 19), (True, False, 1, 18),
              (False, False, 1, 20), (True, True, 0, 19), (False, False, 0, 21),
              (True, False, 2, 20), (False, False, 2, 22), (False, True, 0, 23),
              (False, False, 1, 99), (True, False, 0, 99)]
    for cohort, count in (("control", 112), ("untouched", 48)):
        for i in range(count):
            if cohort == "control":
                moving, fast, pool, start = strata[i % len(strata)]
                learner_id = 1_710_000_000 + i % len(strata)
            else:
                moving, fast, pool, start = bool(i % 2), bool(i // 2 % 2), i % 3, None
                learner_id = 1_720_000_000 + i
            student = coach(pool, fast, learner_id, learner_id).model_dump(mode="json")
            if start is not None:
                student = CombatantSnapshot.model_validate({**student, "starting_stamina": start}).model_dump(mode="json")
            key = f"{cohort}:{i:03}"
            seed = sha((VERSION + "/" + key).encode())[:24]
            # Fresh inputs: alternate stock step and unfiltered approach.
            pattern = ("step" if moving else "contact") if cohort == "control" else (
                "step" if moving else "approach")
            gap = (137 + i % 28) if moving else (120 + i % 11 if cohort == "control" else 175 + i % 70)
            drill = dict(seed=seed, coach_pool=pool, pattern=pattern, distance=gap,
                         offset=(i*17)%95-47, reverse=bool(i//2%2), family="horizontal")
            initial = drill_initial(student, drill)
            out.append(entry(initial, key, cohort, "a", drill=drill, constructed_sta=start is not None))
    old = {d["seed"] for d in c["duels"]}
    fresh = out[len(ANCHORS):]
    assert not old.intersection(x["seed"] for x in fresh)
    for k in ("seed", "battle", "input"):
        assert len({x[k] for x in fresh}) == len(fresh)
    assert len({x["initial"]["participants"][0]["hero_id"] for x in fresh}) == 14 + 48
    return out


class Meter:
    def __init__(self):
        self.used = dict(full=0, short=0)
        self.done = threading.Event()

    def cost(self):
        return dict(self.used, cpu_s=time.process_time(), wall_s=time.perf_counter() - START)

    def reserve(self, kind):
        cost = self.cost()
        if (self.used[kind] >= LIMITS[kind] or cost["cpu_s"] >= 288 or cost["wall_s"] >= 1390):
            raise TimeoutError("cleanup reserve or branch ceiling")
        self.used[kind] += 1

    def watch(self):
        while not self.done.wait(.2):
            c = self.cost()
            if c["cpu_s"] >= 320 or c["wall_s"] >= 1480:
                os._exit(124)


def freeze(out):
    c = census()
    from tests.stage34c_kernel import ARMS, COLUMNS
    manifest = sources()
    old = read(B / "protocol.json")["sources"]
    drift = {p: [h, sha((ROOT/p).read_bytes())] for p,h in old.items()
             if unrelated(p) and (ROOT/p).exists() and sha((ROOT/p).read_bytes()) != h}
    assert all(unrelated(k) or manifest[k] == h for k,h in old.items())
    plan = dict(version=VERSION, run=out.name, frozen=now(), lock=LOCK, limits=LIMITS, sources=manifest,
        prior=c["pins"], prior_drift=drift, census_sha256=sha(encode(c)), cases=build(c), arms=list(ARMS),
        cohort_order="Six inspected anchors in listed order (333002 repeated), 112 mechanics controls, 48 new inputs. "
        "No outcome filtering. Historical actor/specimen references, synthetic lower starts and untouched full starts separate. "
        "Disjoint learner IDs across sets, shared coach templates/IDs and correlated openings, not independent samples.",
        opening="drill_initial exactly, including its stock <=128 opening-variant-only preview for contact/step; "
        "unfiltered approach otherwise. No resolution, timing roll, damage or winner screening. "
        "All seeds fixed; no retries, seed substitution, fittings or promoted policies.",
        rule="Prior anchors: only the two pre-inspected visible (start,due,actor,target,variant) signatures. "
        "New: first native legal visible hook/heavy signal at T-1 or T, then FIRST already visible announced hook/heavy "
        "after it regardless of readiness; both due <=35. Do not act on a changed second reference. "
        "Retain interrupted, vanished, divergent, zero, delayed, unaffordable, blocked, dead and censored cases. "
        "Next incoming and next hook/heavy are also counted regardless of visibility or eligibility.",
        requests="00=ordinary, 01/10/11 focal contact-only requests, never displace a selected defense. "
        "All other events normal. Probe slot is diagnostic, not model input. contact=all legal contacts; "
        "reserve=stage3.2 contact when numeric STA>=24 (offline). Extra early on short only: request first at T-1 "
        "only and second at T. No future inputs to the decision. Counterfactual best pattern would be an oracle bound only.",
        order="Within case 00,01,10,11,contact,reserve; short also early. Alias ONLY by matching every legal choice "
        "along a complete observed path, including nonfocal decisions. Rebind same battle to second anchor without replay. "
        "On first history and first short also execute uninstrumented ordinary and restore 00 after alternatives.",
        horizon="Historical full kernel 1200 or terminal; new 48 ticks [0,47], never infer a win from truncation. "
        "Paired exchange from initial state through ordinary second due+12 inclusive or 47 if none; earlier death retained.",
        estimand="Score=outgoing-incoming-.02*all dodge STA. Raw damage, actual HP loss, wins, time, offense, "
        "guard, parry, spending and credited recovery. Pair each pattern with ordinary, contact and reserve. No STA bonus.",
        proof="Only 11 first paid vs 01 unpaid on identical pre-state/prefix/RNG; compare matching second signature, "
        "nonresource body, intervening actions, applicable parry keys and hit keys; no legal spending frame, sole STA "
        "barrier at due. Verify 00 hit vs paid 01 avoidance and actual positive HP saved; 10 vs 11 likewise. "
        "Net requires superior exchange score vs BOTH 10 and 11. Separate path, missing, alternative, cooldown, mixed, no effect.",
        stopping="One serial kernel process; count before entry incl bare and restoration. Soft stop CPU 288 or wall 1390; "
        "watchdog 320/1480. Durably checkpoint each branch. Stop at errors, never retry selected seeds or replace a missing run. "
        "Data-only checks separate from the pilot. 6*6 minus >=3 historical aliases + 2 controls <=35 full; "
        "160*7+2<=1122 short, aliases not executed.",
        columns=COLUMNS, units="Ticks at 10 Hz. seq local to one branch. Prefix = SHA256 of canonical ordered events "
        "strictly before decision, state = runtime repr digest, rng = generator state digest. Flow = native binary64 "
        "deltas from event-time actor state, offered adjusted for injury. Clipping includes full suppression. "
        "Timeline after each tick; frames before defense. basic_state_ready is only can_basic_attack; see planner proposals "
        "for cadence, distance, line, chosen variant and spending. No skills in any snapshot. No win for short timeouts.")
    # The protocol itself and its canonical digest are committed before any new simulation.
    out.mkdir(exist_ok=False)
    pin = sha(encode(plan))
    write(out / EVIDENCE, dict(protocol=plan, protocol_sha256=pin, census=c, cases=[]))
    write(out / VERIFY, dict(frozen=plan["frozen"], protocol_sha256=pin, status="frozen",
                             freeze_cpu=time.process_time(), freeze_wall=time.perf_counter()-START))
    print(pin, len(plan["cases"]), c["summary"], flush=True)


def rebind(row, fixed):
    """Reuse a completed path under a different historic pair, never reuse labels."""
    by_identity = {tuple(r[1:6]): r[0] for r in row["attacks"]}
    seen = {f[0] for f in row["frames"] if f[13]}
    ids = [by_identity.get(tuple(k)) for k in fixed]
    return dict(row, focal=[i if i in seen else None for i in ids])


def run(out):
    from app.schemas.combat_v2_replay import InitialBattleState
    from tests.stage34c_analysis import equivalent, identities, summarize
    from tests.stage34c_kernel import ARMS, run as simulate
    meter = Meter()
    status = read(out / VERIFY)
    if status["status"] != "frozen":
        raise RuntimeError("Not a new frozen study; no restart")
    doc = read(out / EVIDENCE)
    plan = doc["protocol"]
    assert doc.pop("cases") == [] and plan["run"] == out.name
    assert sha(encode(plan)) == status["protocol_sha256"] == doc["protocol_sha256"]
    assert sha(encode(doc["census"])) == plan["census_sha256"]
    assert plan["sources"] == sources() and plan["limits"] == LIMITS and plan["lock"] == LOCK
    status.update(status="running", pid=os.getpid(), start=now(), python=sys.version, budget=meter.cost(),
                  started=[], controls=[], failures=[], completed=0, aliases=0, cross_case=[])
    write(out / VERIFY, status)
    watchdog = threading.Thread(target=meter.watch, daemon=True)
    watchdog.start()
    cache = {}
    try:
        # Keep a parseable completed prefix including the current partial case.
        with (out / EVIDENCE).open("r+b") as stream:
            stream.write(encode(doc)[:-1] + b',"cases":[')
            offset = stream.tell()
            stream.write(b"]}")
            stream.truncate()
            stream.flush()

            def persist(case):
                stream.seek(offset)
                stream.write((b"," if status["completed"] else b"") + encode(case))
                end = stream.tell()
                stream.write(b"]}")
                stream.truncate()
                stream.flush()
                status["budget"] = meter.cost()
                write(out / VERIFY, status)
                return end

            for n, spec in enumerate(plan["cases"]):
                case = {k:v for k, v in spec.items() if k != "initial"}
                case.update(arms={}, aliases={}, reused={})
                kind, key, uid = case["kind"], case["id"], case["battle"]
                full = kind == "full"
                initial = InitialBattleState.model_validate(spec["initial"])
                assert sha(encode(initial.model_dump(mode="json"))) == spec["input"]
                def execute(arm):
                    meter.reserve(kind)
                    status["started"].append([key, arm, kind])
                    status["budget"] = meter.cost()
                    write(out / VERIFY, status)
                    r = simulate(initial, case, arm)
                    assert sha(encode(initial.model_dump(mode="json"))) == spec["input"]
                    return r
                prior = cache.get(uid)
                for arm in (*ARMS, *(() if full else ("early",))):
                    matched = None
                    if arm != "00":
                        matched = next((name for name, row in case["arms"].items()
                            if equivalent(row, arm, case["reference"])), None)
                    if matched is not None:
                        case["aliases"][arm] = matched
                        status["aliases"] += 1
                        continue
                    row = None
                    if prior:
                        for name, candidate in prior["arms"].items():
                            candidate = rebind(candidate, case["anchors"])
                            if equivalent(candidate, arm, case["anchors"]):
                                case["reused"][arm] = [prior["id"], name]
                                status["cross_case"].append([key, arm, prior["id"], name])
                                row = candidate
                                break
                    if row is None:
                        row = execute(arm)
                    case["arms"][arm] = row
                    if arm == "00":
                        case["reference"] = identities(row)
                        if full:
                            assert row["focal"] == case["expected"]
                            assert all(row[k] == v for k, v in case["proof"].items())
                    assert equivalent(row, arm, case["reference"])
                    persist(case)
                summarize(case)
                if n in (0, len(ANCHORS)):
                    base = case["arms"]["00"]
                    for check in ("bare", "restore"):
                        actual = execute("bare" if check == "bare" else "00")
                        keys = ("events", "ticks", "terminal") if check == "bare" else ("events","ticks","terminal","rng")
                        proof = {k:actual[k] for k in keys}
                        assert all(base[k] == v for k, v in proof.items())
                        if check == "restore":
                            assert actual == base
                        status["controls"].append(dict(id=key, check=check, **proof))
                if case.get("prior") == "333002":
                    cache[uid] = case
                offset = persist(case)
                status["completed"] += 1
                if full or n % 10 == 5:
                    print(n+1, key, meter.cost(), flush=True)
                    gc.collect()
        status["status"] = "complete"
    except Exception as exc:
        status["status"] = "limited" if isinstance(exc, TimeoutError) else "failed"
        status["failures"].append(traceback.format_exc())
        print(status["failures"][-1], flush=True)
    finally:
        cache.clear()
        gc.collect()
        status.update(finished=now(), budget=meter.cost(), exclusive=True)
        write(out / VERIFY, status)
        meter.done.set()
        watchdog.join()
        print(status["status"], status["budget"], flush=True)
    return status


def check_export_sources(data, status):
    # The simulation manifest remains immutable. Only the test suite and this
    # read-only audit entry point may have separately pinned post-run revisions.
    expected = data["protocol"]["sources"].copy()
    for path, pin in status.get("post_run_helpers", {}).items():
        assert path in ("Server/tests/stage34c_study.py", "Server/tests/test_stage34c_study.py")
        assert expected[path] == pin["during_run"]
        expected[path] = pin["after"]
    assert sources() == expected
    return expected


def audit(out):
    from tests.stage34c_verify import verify
    data = read(out / EVIDENCE)
    status = read(out / VERIFY)
    assert status["protocol_sha256"] == data["protocol_sha256"]
    assert data["census"] == census()
    manifest = check_export_sources(data, status)
    result = verify(data)
    if status.get("sealed"):
        assert status["independent"] == result
        assert sha((out / EVIDENCE).read_bytes()) == status["evidence_sha256"]
        print(json.dumps(result, indent=2))
        return
    status.update(independent=result, checked=now(), evidence_sha256=sha((out / EVIDENCE).read_bytes()),
        unchanged_sha256=sha(encode(manifest)), source_count=len(manifest),
        data_only_cpu=time.process_time(), data_only_wall=time.perf_counter()-START)
    write(out / VERIFY, status)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    if not __debug__ or not sys.dont_write_bytecode:
        raise RuntimeError("Use python -B without optimization")
    command, identifier = sys.argv[1:]
    assert re.fullmatch(r"[0-9]{8}-[0-9]{4,6}", identifier)
    folder = ROOT / "artifacts" / ("stage3_4c-" + identifier)
    offline()
    with locked(LOCK):
        result = {"freeze":freeze, "run":run, "audit":audit}[command](folder)
    if command == "run":
        result["including_cleanup"] = dict(cpu_s=time.process_time(), wall_s=time.perf_counter()-START)
        write(folder / VERIFY, result)
        sys.exit(0 if result["status"] == "complete" else 1)
