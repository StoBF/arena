"""Prove Windows CTRL_BREAK drain while each Raid worker owns real work.

The hooks used here are guarded by ``raid_phase2h_faults`` and can activate
only for an explicit local Phase 2H clone.  They pause *after* the durable
claim.  The supervisor then requests CTRL_BREAK, releases the pause, and the
worker must finish its bounded operation and exit zero without accepting a
new claim.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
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
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def _guard(url: str) -> None:
    from raid_phase2h_fault_matrix import _database
    _database(url)


def _run(command: list[str], env: dict[str, str], *, timeout: int = 120) -> dict[str, object]:
    done = subprocess.run(command, cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {"command": command, "returncode": done.returncode, "stdout": done.stdout[-2000:], "stderr": done.stderr[-2000:]}


def _wait(path: Path, process: subprocess.Popen[str], seconds: float = 45.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.exists():
            return
        if process.poll() is not None:
            raise RuntimeError(f"worker exited before active checkpoint: {process.returncode}")
        time.sleep(0.05)
    raise TimeoutError(f"active checkpoint did not arrive: {path.name}")


def _drain_active(*, env: dict[str, str], script: str, point: str, label: str) -> dict[str, object]:
    marker = RESULTS / f"active-drain-{label}.marker"
    continuation = RESULTS / f"active-drain-{label}.continue"
    ready = RESULTS / f"active-drain-{label}.ready"
    log = RESULTS / f"active-drain-{label}.log"
    for path in (marker, continuation, ready):
        path.unlink(missing_ok=True)
    worker_env = {
        **env,
        "RAID_PHASE2H_FAULT_POINT": point,
        "RAID_PHASE2H_FAULT_ACTION": "wait",
        "RAID_PHASE2H_FAULT_MARKER": str(marker),
        "RAID_PHASE2H_FAULT_CONTINUE_FILE": str(continuation),
        "RAID_WORKER_READY_FILE": str(ready),
        "PYTHONUNBUFFERED": "1",
    }
    worker_id = f"phase2h-active-drain-{label}-{uuid4().hex[:8]}"
    process = subprocess.Popen(
        [str(PYTHON), f"scripts/{script}", "--worker-id", worker_id],
        cwd=SERVER,
        env=worker_env,
        stdout=log.open("w", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        creationflags=CREATE_NEW_PROCESS_GROUP,
    )
    _wait(ready, process, 30.0)
    _wait(marker, process)
    began = time.perf_counter()
    process.send_signal(signal.CTRL_BREAK_EVENT)
    continuation.write_text("complete active operation then drain", encoding="utf-8")
    try:
        exit_code = process.wait(timeout=45)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)
        raise RuntimeError(f"active worker drain timed out ({label})")
    return {
        "worker_id": worker_id,
        "pid": process.pid,
        "checkpoint": point,
        "signal": "CTRL_BREAK_EVENT",
        "exit_code": exit_code,
        "duration_ms": (time.perf_counter() - began) * 1000.0,
        "log": str(log),
        "ready_marker": str(ready),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 2H active-transaction Windows drain rehearsal")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--label", default="active-drain-v1")
    args = parser.parse_args()
    _guard(args.database_url)
    from raid_phase2h_fault_matrix import _counts, _env, _new_room, _reconcile
    from raid_phase2h_stateful_matrix import _register, _seed, _start_web, _stop_web
    from raid_phase2h_replica_serialization import _role_counts, _set_incarnation_scheduled

    RESULTS.mkdir(parents=True, exist_ok=True)
    env = _env(args.database_url)
    os.environ.update(env)
    evidence: dict[str, object] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "database": args.database_url.rsplit("/", 1)[-1],
        "policy": "CTRL_BREAK after durable claim; permit the bounded active operation to finish; worker must exit 0 before another claim.",
        "roles": {},
    }
    web = None
    try:
        web, base, _ = _start_web(env, args.label)
        token, user_id = _register(base)

        lifecycle_fixture = asyncio.run(_seed(user_id))
        lifecycle_id = str(lifecycle_fixture["incarnation_id"])
        asyncio.run(_set_incarnation_scheduled(args.database_url, lifecycle_id))
        lifecycle = _drain_active(env=env, script="raid_lifecycle_worker.py", point="lifecycle_lease_acquired_drain", label="lifecycle")
        # The active claim uses a normal lifecycle lease.  Advance the
        # recovery clock rather than sleeping a minute; this is the service's
        # ordinary expired-lease path and keeps the rehearsal bounded.
        lifecycle_recovery_clock = _run(
            [str(PYTHON), "-c", (
                "import asyncio\n"
                "from datetime import timedelta\n"
                "from app.database.session import AsyncSessionLocal\n"
                "from app.services.raid_lifecycle import RaidLifecycleWorkerService, now_utc\n"
                "async def main():\n"
                " async with AsyncSessionLocal() as s:\n"
                "  n=await RaidLifecycleWorkerService(s, worker_id='phase2h-active-recover-lifecycle').recover_expired_leases(at=now_utc()+timedelta(seconds=61))\n"
                "  await s.commit(); print(n)\n"
                "asyncio.run(main())"
            )],
            env,
        )
        lifecycle_recovery = _run([str(PYTHON), "scripts/raid_lifecycle_worker.py", "--once", "--worker-id", "phase2h-active-recover-lifecycle"], env)
        lifecycle_after = asyncio.run(_role_counts(args.database_url, incarnation_id=lifecycle_id))
        lifecycle["recovery"] = lifecycle_recovery
        lifecycle["recovery_clock"] = lifecycle_recovery_clock
        lifecycle["after"] = lifecycle_after
        lifecycle["passed"] = lifecycle["exit_code"] == 0 and lifecycle_recovery["returncode"] == 0 and lifecycle_after["incarnation_state"] == "ALIVE" and lifecycle_after["open_transitions"] == 1
        evidence["roles"]["lifecycle"] = lifecycle

        combat_seed = _new_room(base, token, user_id, env, stop="combat_pending")
        combat = _drain_active(env=env, script="raid_combat_bridge_worker.py", point="combat_claim_acquired_drain", label="combat")
        combat_after = asyncio.run(_counts(args.database_url, str(combat_seed["room_id"])))
        combat["after"] = combat_after
        combat["passed"] = combat["exit_code"] == 0 and int(combat_after["battle_count"]) == 1 and int(combat_after["replay_count"]) == 1
        evidence["roles"]["combat"] = combat

        # Complete and drain the preceding Combat candidate so the settlement
        # role sees exactly one eligible operation.
        _run([str(PYTHON), "scripts/raid_settlement_worker.py", "--once", "--worker-id", "phase2h-active-isolate-settlement"], env)
        for index in range(3):
            _run([str(PYTHON), "scripts/raid_reward_outbox_worker.py", "--once", "--worker-id", f"phase2h-active-isolate-outbox-{index}"], env)
        settlement_seed = _new_room(base, token, user_id, env, stop="settlement_pending")
        settlement = _drain_active(env=env, script="raid_settlement_worker.py", point="settlement_lease_acquired_drain", label="settlement")
        settlement_after = asyncio.run(_counts(args.database_url, str(settlement_seed["room_id"])))
        settlement["after"] = settlement_after
        settlement["passed"] = settlement["exit_code"] == 0 and int(settlement_after["settlement_count"]) == 1 and int(settlement_after["effect_count"]) >= 1
        evidence["roles"]["settlement"] = settlement

        # Likewise settle/drain the prior scenario before selecting the one
        # outbox candidate whose active claim is being drained.
        for index in range(3):
            _run([str(PYTHON), "scripts/raid_reward_outbox_worker.py", "--once", "--worker-id", f"phase2h-active-isolate-outbox-pre-{index}"], env)
        outbox_seed = _new_room(base, token, user_id, env, stop="outbox_pending")
        outbox = _drain_active(env=env, script="raid_reward_outbox_worker.py", point="outbox_lease_acquired_drain", label="outbox")
        # The role processes one event per bounded poll.  A normal one-shot
        # replacement drains its sibling notification and proves the lease was
        # coherent after the graceful stop.
        outbox_replacement = _run([str(PYTHON), "scripts/raid_reward_outbox_worker.py", "--once", "--worker-id", "phase2h-active-recover-outbox"], env)
        outbox_after = asyncio.run(_counts(args.database_url, str(outbox_seed["room_id"])))
        outbox["replacement"] = outbox_replacement
        outbox["after"] = outbox_after
        outbox["passed"] = outbox["exit_code"] == 0 and outbox_replacement["returncode"] == 0 and bool(outbox_after["outbox"]) and all(row["state"] == "DELIVERED" for row in outbox_after["outbox"])
        evidence["roles"]["outbox"] = outbox

        reconciliation = _reconcile(env, RESULTS / f"{args.label}-reconciliation.json")["payload"]
        evidence["reconciliation"] = reconciliation
        evidence["passed"] = all(bool(row["passed"]) for row in evidence["roles"].values()) and reconciliation["unexplained_conflicts"] == 0
    except Exception as exc:
        evidence["passed"] = False
        evidence["error_type"] = type(exc).__name__
        evidence["error"] = str(exc)
    finally:
        if web is not None:
            evidence["web_exit"] = _stop_web(web)
        output = RESULTS / f"{args.label}-evidence.json"
        output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")

    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if evidence.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
