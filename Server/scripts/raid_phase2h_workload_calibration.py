"""Bounded, clone-only Phase 2H mutating workload and latency evidence."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"


def _percentiles(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "min": 0.0, "max": 0.0}
    ordered = sorted(values)
    def pick(fraction: float) -> float:
        return ordered[min(len(ordered) - 1, max(0, round((len(ordered) - 1) * fraction)))]
    return {"count": len(ordered), "p50": pick(.50), "p95": pick(.95), "p99": pick(.99), "min": ordered[0], "max": ordered[-1], "mean": statistics.fmean(ordered)}


def _timed(command: list[str], env: dict[str, str], *, timeout: int = 120) -> tuple[dict[str, object], float]:
    began = time.perf_counter()
    done = subprocess.run(command, cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    elapsed_ms = (time.perf_counter() - began) * 1000.0
    return {"command": command, "returncode": done.returncode, "stdout": done.stdout[-1000:], "stderr": done.stderr[-1000:]}, elapsed_ms


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 2H bounded clone workload calibration")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--label", default="workload-calibration-v1")
    args = parser.parse_args()
    from raid_phase2h_fault_matrix import _counts, _database, _env, _new_room, _reconcile
    from raid_phase2h_stateful_matrix import _register, _request, _start_web, _stop_web

    database = _database(args.database_url)
    env = _env(args.database_url)
    os.environ.update(env)
    output_dir = RESULTS / args.label
    output_dir.mkdir(parents=True, exist_ok=True)
    output = RESULTS / f"{args.label}-evidence.json"
    evidence: dict[str, object] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "database": database,
        "environment": {"runtime": "local Windows / CPython 3.13 baseline", "workload_scope": "clone-only; 4 normal terminal journeys plus one controlled outbox timeout"},
        "samples_ms": {
            "http": [], "room_to_combat_pending": [], "combat": [], "settlement": [],
            "outbox": [], "outbox_retry_recovery": [], "combat_retry_recovery": [],
            "settlement_retry_recovery": [],
        },
        "journeys": [],
    }
    web = None
    try:
        web, base, _ = _start_web(env, args.label)
        token, user_id = _register(base)
        # Read/load baseline: catalog and readiness are actual HTTP paths from
        # the same enabled rehearsal web process, never a synthetic sleep.
        for index in range(24):
            path = "/raid-v2/catalog" if index % 2 == 0 else "/health/ready"
            began = time.perf_counter()
            status, _ = _request(base, "GET", path, token=token if path.startswith("/raid") else None)
            elapsed = (time.perf_counter() - began) * 1000.0
            if status != 200:
                raise RuntimeError(f"workload HTTP read failed: {path}={status}")
            evidence["samples_ms"]["http"].append(elapsed)

        pending: list[dict[str, object]] = []
        for index in range(4):
            began = time.perf_counter()
            seed = _new_room(base, token, user_id, env, stop="combat_pending")
            elapsed = (time.perf_counter() - began) * 1000.0
            evidence["samples_ms"]["room_to_combat_pending"].append(elapsed)
            pending.append(seed)
            evidence["journeys"].append({"index": index, "room_id": seed["room_id"], "linkage_id": seed["linkage_id"], "created_to_combat_pending_ms": elapsed})

        # Four queued Combat operations form a bounded backlog.  Each worker
        # invocation handles one durable claim so durations represent the real
        # bridge process boundary under the same schema as a deployment role.
        for index, seed in enumerate(pending):
            result, elapsed = _timed([str(PYTHON), "scripts/raid_combat_bridge_worker.py", "--once", "--worker-id", f"phase2h-workload-combat-{index}"], env)
            if result["returncode"] != 0:
                raise RuntimeError(f"combat workload worker failed: {result}")
            evidence["samples_ms"]["combat"].append(elapsed)
            evidence["journeys"][index]["combat_ms"] = elapsed

        # Four completed winner linkages form the settlement burst.
        for index, seed in enumerate(pending):
            result, elapsed = _timed([str(PYTHON), "scripts/raid_settlement_worker.py", "--once", "--worker-id", f"phase2h-workload-settlement-{index}"], env)
            if result["returncode"] != 0:
                raise RuntimeError(f"settlement workload worker failed: {result}")
            evidence["samples_ms"]["settlement"].append(elapsed)
            evidence["journeys"][index]["settlement_ms"] = elapsed

        for index, seed in enumerate(pending):
            elapsed_total = 0.0
            for delivery in range(2):
                result, elapsed = _timed([str(PYTHON), "scripts/raid_reward_outbox_worker.py", "--once", "--worker-id", f"phase2h-workload-outbox-{index}-{delivery}"], env)
                if result["returncode"] != 0:
                    raise RuntimeError(f"outbox workload worker failed: {result}")
                elapsed_total += elapsed
            evidence["samples_ms"]["outbox"].append(elapsed_total)
            durable = asyncio.run(_counts(args.database_url, str(seed["room_id"])))
            if not (durable["battle_count"] == 1 and durable["replay_count"] == 1 and durable["settlement_count"] == 1 and durable["physical_count"] >= 1 and all(row["state"] == "DELIVERED" for row in durable["outbox"])):
                raise RuntimeError(f"terminal workload counts incorrect: {durable}")
            evidence["journeys"][index]["outbox_drain_ms"] = elapsed_total
            evidence["journeys"][index]["durable"] = durable

        # A real bounded publication outage: the child leases an actual outbox
        # row, callback raises TimeoutError, it commits PENDING/next_retry,
        # then a replacement worker drains it.
        outage = _new_room(base, token, user_id, env, stop="outbox_pending")
        fault, _ = _timed([str(PYTHON), "scripts/raid_phase2h_fault_child.py", "--point", "outbox_publication_timeout", "--worker-id", "phase2h-workload-outage", "--linkage-id", outage["linkage_id"]], env)
        if fault["returncode"] != 0:
            raise RuntimeError(f"controlled outbox outage failed: {fault}")
        time.sleep(.2)
        began = time.perf_counter()
        for index in range(3):
            result, _ = _timed([str(PYTHON), "scripts/raid_reward_outbox_worker.py", "--once", "--worker-id", f"phase2h-workload-outage-recover-{index}"], env)
            if result["returncode"] != 0:
                raise RuntimeError(f"outbox outage recovery failed: {result}")
        retry_ms = (time.perf_counter() - began) * 1000.0
        evidence["samples_ms"]["outbox_retry_recovery"].append(retry_ms)
        outage_durable = asyncio.run(_counts(args.database_url, str(outage["room_id"])))
        if not outage_durable["outbox"] or not all(row["state"] == "DELIVERED" for row in outage_durable["outbox"]):
            raise RuntimeError(f"outbox outage did not drain: {outage_durable}")
        evidence["bounded_outbox_outage"] = {"fault": fault, "recovery_ms": retry_ms, "durable": outage_durable}

        # Two bounded retry paths exercise actual worker process loss after a
        # durable claim / inside settlement work.  The replacement role is a
        # normal one-shot worker, so this measures the real recovery command
        # rather than a synthetic retry loop.
        combat_loss = _new_room(base, token, user_id, env, stop="combat_pending")
        combat_fault, _ = _timed(
            [str(PYTHON), "scripts/raid_phase2h_fault_child.py", "--point", "combat_claim_acquired", "--worker-id", "phase2h-workload-combat-loss", "--linkage-id", combat_loss["linkage_id"]],
            env,
        )
        if combat_fault["returncode"] != 70:
            raise RuntimeError(f"controlled Combat loss did not reach durable claim: {combat_fault}")
        time.sleep(1.35)
        began = time.perf_counter()
        combat_recovery = [
            _timed([str(PYTHON), "scripts/raid_lifecycle_worker.py", "--once", "--worker-id", "phase2h-workload-combat-recover-lifecycle"], env)[0],
            _timed([str(PYTHON), "scripts/raid_combat_bridge_worker.py", "--once", "--worker-id", "phase2h-workload-combat-recover"], env)[0],
            _timed([str(PYTHON), "scripts/raid_settlement_worker.py", "--once", "--worker-id", "phase2h-workload-combat-recover-settlement"], env)[0],
            *[_timed([str(PYTHON), "scripts/raid_reward_outbox_worker.py", "--once", "--worker-id", f"phase2h-workload-combat-recover-outbox-{index}"], env)[0] for index in range(3)],
        ]
        combat_recovery_ms = (time.perf_counter() - began) * 1000.0
        combat_loss_durable = asyncio.run(_counts(args.database_url, str(combat_loss["room_id"])))
        if any(int(row["returncode"]) != 0 for row in combat_recovery) or not (combat_loss_durable["battle_count"] == 1 and combat_loss_durable["settlement_count"] == 1 and all(row["state"] == "DELIVERED" for row in combat_loss_durable["outbox"])):
            raise RuntimeError(f"Combat retry recovery did not converge: {combat_recovery} {combat_loss_durable}")
        evidence["samples_ms"]["combat_retry_recovery"].append(combat_recovery_ms)
        evidence["retryable_combat_failure"] = {"fault": combat_fault, "replacement_workers": combat_recovery, "recovery_ms": combat_recovery_ms, "durable": combat_loss_durable}

        settlement_loss = _new_room(base, token, user_id, env, stop="settlement_pending")
        settlement_fault_env = {**env, "RAID_PHASE2H_FAULT_POINT": "first_reward_effect", "RAID_PHASE2H_FAULT_ACTION": "exit"}
        settlement_fault, _ = _timed(
            [str(PYTHON), "scripts/raid_phase2h_fault_child.py", "--point", "first_reward_effect", "--worker-id", "phase2h-workload-settlement-loss", "--linkage-id", settlement_loss["linkage_id"]],
            settlement_fault_env,
        )
        if settlement_fault["returncode"] != 70:
            raise RuntimeError(f"controlled settlement loss did not reach first effect: {settlement_fault}")
        time.sleep(1.35)
        began = time.perf_counter()
        settlement_recovery = [
            _timed([str(PYTHON), "scripts/raid_lifecycle_worker.py", "--once", "--worker-id", "phase2h-workload-settlement-recover-lifecycle"], env)[0],
            _timed([str(PYTHON), "scripts/raid_settlement_worker.py", "--once", "--worker-id", "phase2h-workload-settlement-recover"], env)[0],
            *[_timed([str(PYTHON), "scripts/raid_reward_outbox_worker.py", "--once", "--worker-id", f"phase2h-workload-settlement-recover-outbox-{index}"], env)[0] for index in range(3)],
        ]
        settlement_recovery_ms = (time.perf_counter() - began) * 1000.0
        settlement_loss_durable = asyncio.run(_counts(args.database_url, str(settlement_loss["room_id"])))
        if any(int(row["returncode"]) != 0 for row in settlement_recovery) or not (settlement_loss_durable["battle_count"] == 1 and settlement_loss_durable["settlement_count"] == 1 and all(row["state"] == "DELIVERED" for row in settlement_loss_durable["outbox"])):
            raise RuntimeError(f"settlement retry recovery did not converge: {settlement_recovery} {settlement_loss_durable}")
        evidence["samples_ms"]["settlement_retry_recovery"].append(settlement_recovery_ms)
        evidence["retryable_settlement_failure"] = {"fault": settlement_fault, "replacement_workers": settlement_recovery, "recovery_ms": settlement_recovery_ms, "durable": settlement_loss_durable}

        evidence["distributions_ms"] = {name: _percentiles([float(value) for value in values]) for name, values in evidence["samples_ms"].items()}
        evidence["backlog_high_water"] = {"combat_pending": 4, "settlement_pending": 4, "outbox_pending": 2}
        reconciliation = _reconcile(env, output_dir / "final-reconciliation.json")["payload"]
        evidence["reconciliation"] = reconciliation
        evidence["passed"] = reconciliation["unexplained_conflicts"] == 0
    except Exception as exc:
        evidence["passed"] = False
        evidence["error_type"] = type(exc).__name__
        evidence["error"] = str(exc)
    finally:
        if web is not None:
            evidence["web_exit"] = _stop_web(web)
        output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")

    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if evidence.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
