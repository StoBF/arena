"""Windows, offline, one-shot. From Server: python -B -m tests.stage3_4b_study freeze|run|reduce RUN-ID."""
import time

START = time.perf_counter()
from collections import Counter
from contextlib import contextmanager
import ctypes
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import traceback

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "Server"
OLD = ROOT / "artifacts/stage3_3_v2-20261220-0700"
ANCHOR = ROOT / "artifacts/stage3_4a_scc-20261220-1000/frozen-plan.json"
AUDIT = ROOT / "artifacts/hero_training_audit/20261216T173545Z"
ANCHOR_SHA = "6d59d4b9aa5b08b371078bce140032d37dcbd94787b53f3fbbb2a85d8771e7b8"
LIMITS = dict(cpu_s=330, wall_s=1500, short=1095, full=36, workload_processes=1, retries=0)


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def write(path, value):
    with path.open("xb") as stream:
        stream.write(encode(value))
    return sha(path)


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_files(base, pins):
    for name, expected in pins.items():
        if sha(base / name) != expected:
            raise ValueError(f"SHA256 mismatch: {name}")


def source_manifest():
    # Track production sources, current contract, historical readers and all study helpers.
    paths = [SERVER / "docs/runtime_contract_snapshot.md", SERVER / "tests/stage3_2_exchange.py",
             SERVER / "tests/stage3_1_trace.py"]
    for folder, suffixes in (("Server/app", {".py"}), ("Server/migrations", {".py", ".sql"}),
                             ("Server/data/combat_v2/arenas", {".json"}),
                             ("client/scripts", {".gd"}), ("ARENA_SERVER_ONE_LUNCHER", {".py"})):
        paths.extend(p for p in (ROOT / folder).rglob("*") if p.suffix in suffixes and p.is_file())
    for pattern in ("stage3_3*.py", "stage3_4b*.py", "test_stage3_4b*.py"):
        paths.extend((SERVER / "tests").glob(pattern))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in paths}


def verify_originals():
    assert sha(ANCHOR) == ANCHOR_SHA
    tops = read(ANCHOR)["prior"]["sha256"]
    check_files(OLD, tops)
    receipts = read(OLD / "verification.json")["evidence_sha256"]
    check_files(OLD, receipts)
    evidence = read(OLD / "learning_evidence.json")
    changes = read(OLD / "changes.json")
    check_files(OLD, evidence["source_hashes"])
    dose = evidence["doses"]
    check_files(OLD, dose["digests"])
    check_files(SERVER, dose["protocol"]["source"])
    check_files(ROOT, {k: v["after"] for k, v in changes["paths"].items()})
    audit = evidence["protocol"]["audit"]
    check_files(AUDIT, audit)
    entries = read(AUDIT / "HERO_TRAINING_FACTS.json")["evidence"]
    assert len({r["id"] for r in entries}) == len(entries) == 1089
    linked = {r["id"]: r["symbol"] for r in entries
              if r.get("path", "").endswith(("/stamina_runtime.py", "/guard_runtime.py", "/damage_resolution.py"))
              and (r.get("source_sha256") or r.get("sha256")) == sha(ROOT / r["path"])}
    return dict(anchor=ANCHOR_SHA, prior=tops, receipts=len(receipts), raw=len(dose["digests"]),
                cross_links=len(evidence["source_hashes"]), code=len(changes["paths"]),
                versions=changes["versions"], defaults=changes["default_switches"],
                exercise_sha=dose["protocol_sha256"], source=dose["protocol"]["source"],
                historical_audit=dict(hashes=audit, records=len(entries), matched_symbols=linked))


def freeze(out):
    from tests import stage3_4b_packed as packed, stage3_4b_validator as validator
    provenance = verify_originals()
    # No kernel execution, fitting, migrations or service startup in this phase.
    data = dict(packed=packed.collect(), validation=validator.collect())
    from tests import stage3_4b_choices as choices, stage3_4b_duels as duels
    data["before"] = duels.collect()
    items = choices.schedule(OLD)
    counts = Counter(p["first"] for p in items)
    assert counts == {None: 449, 0: 74, 1: 53}
    pairs = duels.plan()
    assert len(pairs["schedule"]) == LIMITS["full"]
    expected = len(items) + 2 * (counts[0] + counts[1]) + 5 * counts[1]
    assert expected == LIMITS["short"]
    old = read(OLD / "dose.json")["budget"]["budget"]
    estimate = {key: round(old[key] * expected / old["short"] + pairs["estimate"]["duplicate_prior_" + key], 3)
                for key in ("cpu_s", "wall_s")}
    assert all(estimate[k] < LIMITS[k] for k in estimate)
    sources = source_manifest()
    out.mkdir()
    data_sha = write(out / "before.json", data)
    plan = dict(schema="stage3_4b_offline_v1", run=out.name, frozen_utc=utc(),
        scope="Inspected pilot only. Never fit, select a winner, promote, award XP or write to a service.",
        originals=provenance, inputs=items, full=pairs, sources=sources, before_sha256=data_sha,
        limits=LIMITS, estimate=estimate,
        estimate_method="3.3 entire lane time per short (incl full overhead) × 1095 + twice matched long kernels; not a hard bound.",
        stop="One process, exclusive named Windows mutex and exclusive durable started.json; no retries. "
             "Reserve work before launch. Watchdog and boundary checks at 325 CPU or 1490 elapsed "
             "including imports, reserve remaining 5/10 s for shutdown. Stop both lanes on budget. "
             "Integrity failure stops affected lane, report failed and all remaining keys unresolved. "
             "No replacement, search or continuation. Flush JSONL after each verified input / duel.",
        order="All 576 sealed in enrollment/index order; ordinary on every input. "
              "On 127 legal: rule_contact and immutable candidate384. On 53 first t−1 also "
              "explore (native earliest legal practice choice, irrespective of personal support), "
              "native uninstrumented _episode_set(base,rule_contact,explore), restored baseline. "
              "Then full schedule in exact order. No other input or intervention.",
        short_outcomes="Native 6/8-tick horizon. Compare all original input/event SHA, draw, ledger, "
              "debit, lifetime, damage and guard; compare per-choice event prefix, actor state & RNG, "
              "hit namespace, restoration and terminal hash. Credit only native valid positive-DAMAGE "
              "pairs with matched causal DODGE; any unresolved input gets +1 in optimistic bound.",
        masks=dict(lsb_first=choices.CELLS, range_inclusive=[0, 15],
                   rule="Enabled cell at FIRST legally offered frame; declined early is revisited at contact. "
                        "Only observed matched transitions, no inferred hits. No attributions across mismatches. "
                        "All unchanged gates via native report on 384 exposure; mask is not an artifact. "
                        "First failed = 3.3 status_checks order, not an engine short-circuit."),
        gates=read(OLD / "dose-protocol.json")["thresholds"],
        comparisons="Per learner: earliest vs contact and 384 vs contact, rescues shared/lost/unique, "
                    "damage, STA, upper=sum episodewise max. Long: paired within room/resource/arm, "
                    "score=out-in-.02*dodge_STA, no fitted inference. Own increase blocked by cap.",
        lock="Local\\ARENA_stage3_4b_learning_exclusive", flags=[False, False])
    pin = write(out / "protocol.json", plan)
    with (out / "protocol.sha256").open("x", encoding="ascii") as f:
        f.write(pin + "  protocol.json\n")
    print(pin, counts, estimate, len(sources), flush=True)


@contextmanager
def locked(name):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateMutexW(None, False, name)
    if not handle or ctypes.get_last_error() == 183:
        if handle:
            kernel.CloseHandle(handle)
        raise RuntimeError("workload lock busy")
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


class Budget:
    def __init__(self):
        self.started = {"short": 0, "full": 0}
        self.done = threading.Event()

    def cost(self):
        return dict(self.started, cpu_s=time.process_time(), wall_s=time.perf_counter() - START)

    def exhausted(self):
        return time.process_time() >= 325 or time.perf_counter() - START >= 1490

    def reserve(self, kind, n=1):
        if self.exhausted() or self.started[kind] + n > LIMITS[kind]:
            raise TimeoutError("workload limit")
        self.started[kind] += n

    def watch(self, out):
        while not self.done.wait(.2):
            if self.exhausted():
                try:
                    write(out / "limit.json", self.cost())
                finally:
                    os._exit(124)


def verify(out):
    pin = (out / "protocol.sha256").read_text("ascii").split()[0]
    assert sha(out / "protocol.json") == pin
    rule = read(out / "protocol.json")
    assert rule["run"] == out.name and rule["limits"] == LIMITS
    assert sha(out / "before.json") == rule["before_sha256"]
    check_files(ROOT, rule["sources"])
    assert verify_originals() == rule["originals"]
    return rule, pin


def run(out):
    budget = Budget()
    watchdog = threading.Thread(target=budget.watch, args=(out,), daemon=True)
    watchdog.start()
    plan, pin = verify(out)
    status = dict(protocol=pin, pid=os.getpid(), start=utc(), python=sys.version, errors=[], completed={})
    with locked(plan["lock"]):
        write(out / "started.json", status)
        try:
            from tests import stage3_4b_choices as choices, stage3_4b_duels as duels
            assert choices.schedule(OLD) == plan["inputs"] and duels.plan() == plan["full"]
            for kind in ("short", "full"):
                status["completed"][kind] = 0
                try:
                    with (out / (kind + ".jsonl")).open("xb") as stream:
                        def emit(value):
                            index = status["completed"][kind]
                            if kind == "full":
                                assert [value[k] for k in plan["full"]["columns"]] == plan["full"]["schedule"][index]
                            else:
                                assert all(value[k] == plan["inputs"][index][k] for k in ("enrollment", "index"))
                            stream.write(encode(dict(row=value, budget=budget.cost())) + b"\n")
                            stream.flush()
                            status["completed"][kind] += 1
                            if kind == "full" or (index+1) % 48 == 0:
                                print(kind, index+1, budget.cost(), flush=True)
                        if kind == "short":
                            choices.run(OLD, plan["inputs"], emit, lambda n: budget.reserve("short", n))
                        else:
                            duels.run(emit, lambda: budget.reserve("full"))
                except TimeoutError:
                    raise
                except Exception:
                    error = dict(lane=kind, first_unverified=status["completed"][kind], error=traceback.format_exc())
                    print(error, flush=True)
                    status["errors"].append(error)
        except Exception:
            status["errors"].append(dict(lane="global", error=traceback.format_exc()))
        finally:
            budget.done.set()
            watchdog.join()
    status.update(end=utc(), cost_including_cleanup=budget.cost())
    write(out / "finished.json", status)
    print(status, flush=True)
    if status["errors"]:
        raise SystemExit(1)


def reduce(out):
    from tests import stage3_4b_choices as choices, stage3_4b_duels as duels
    plan, pin = verify(out)
    data = read(out / "before.json")
    def rows(name):
        path = out / (name + ".jsonl")
        if not path.exists():
            return []
        return [json.loads(line)["row"] for line in path.read_bytes().splitlines(True) if line.endswith(b"\n")]
    short, full = rows("short"), rows("full")
    data.update(protocol_sha256=pin, schema="stage3_4b_learning_v1", frames=choices.FRAME,
                frame_notes=dict(before="event prefix, combatants repr, RNG SHA256",
                                 final="hp, sta, x, z, dodge expiry, cooldown expiry, attack phase",
                                 intervening="seq, tick, actor, kind, reason, amount before resolution event"),
                alternatives=choices.summarize(OLD, short), duels=duels.summarize(full),
                short_rows=dict(file="short.jsonl", sha256=sha(out / "short.jsonl") if short else None,
                                join="protocol.inputs by enrollment + zero-based index; no unverified row reused"))
    print(write(out / "learning_evidence.json", data))


if __name__ == "__main__":
    if not __debug__ or not sys.dont_write_bytecode:
        raise RuntimeError("Use python -B without optimization")
    action, run_id = sys.argv[1:]
    assert re.fullmatch(r"[0-9]{8}-[0-9]{4,6}", run_id)
    os.environ.update(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://offline@127.0.0.1:1/disabled_test",
                      JWT_SECRET_KEY=secrets.token_hex(32), REDIS_URL="", RUN_ALEMBIC_ON_STARTUP="false",
                      ARENA_TRAINING_ENABLED="false", ARENA_LEARNED_DODGE_ENABLED="false",
                      COMBAT_V2_TRACE_EXPORT_ENABLED="false")
    {"freeze": freeze, "run": run, "reduce": reduce}[action](ROOT / "artifacts" / ("stage3_4b_learning-" + run_id))
