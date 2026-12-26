"""Run the guarded Phase 2H PostgreSQL-disconnect authority scenario.

This is deliberately a separate bounded harness.  The complete fault matrix
retains a checkpoint after every point; keeping the one disruptive PostgreSQL
restart in its own fresh restore lets the evidence distinguish an application
recovery failure from a controller-process shutdown issue.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from raid_phase2h_fault_matrix import (  # noqa: E402
    RESULTS,
    _all_ok,
    _counts,
    _database,
    _env,
    _new_room,
    _reconcile,
    _recovery,
    _start_cluster,
    _stop_cluster,
    _terminal_ok,
)
from raid_phase2h_stateful_matrix import _request, _start_web, _stop_web  # noqa: E402


PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"


def _stage(name: str) -> None:
    print(f"phase2h database-disconnect stage: {name}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 2H guarded PostgreSQL disconnect")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--label", default="database-disconnect-v1")
    args = parser.parse_args()
    database = _database(args.database_url)
    output_dir = RESULTS / args.label
    output_dir.mkdir(parents=True, exist_ok=True)
    output = RESULTS / f"{args.label}-evidence.json"
    env = _env(args.database_url)
    # _new_room seeds fixture state in this controller process, so its
    # SQLAlchemy settings must match every guarded child process.
    os.environ.update(env)
    evidence: dict[str, object] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "database": database,
        "injected_point": "database_disconnect",
        "stages": [],
    }
    web = None
    child = None
    try:
        _stage("start_web")
        evidence["stages"].append("start_web")
        web, base, _ = _start_web(env, args.label)
        name = f"p2hdb_{uuid4().hex[:12]}"
        email = f"{name}@example.com"
        status, body = _request(base, "POST", "/auth/register", payload={"email": email, "nickname": name, "password": "phase2h-password"})
        if status not in {200, 201}:
            raise RuntimeError(f"registration failed: {status} {body}")
        status, body = _request(base, "POST", "/auth/login", payload={"login": email, "password": "phase2h-password"})
        token = str(body.get("access_token") or "")
        if status != 200 or not token:
            raise RuntimeError(f"login failed: {status} {body}")
        decode = subprocess.run(
            [str(PYTHON), "-c", "from app.utils.jwt import decode_access_token; import os; print(decode_access_token(os.environ['PHASE2H_TOKEN'])['sub'])"],
            cwd=SERVER,
            env={**env, "PHASE2H_TOKEN": token},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
        if decode.returncode != 0:
            raise RuntimeError(f"token decode failed: {decode.stderr[-1000:]}")
        user_id = int(decode.stdout.strip())

        _stage("seed_settlement_pending")
        evidence["stages"].append("seed_settlement_pending")
        seed = _new_room(base, token, user_id, env, stop="settlement_pending")
        marker = output_dir / "database-disconnect.marker"
        continuation = output_dir / "database-disconnect.continue"
        marker.unlink(missing_ok=True)
        continuation.unlink(missing_ok=True)
        child_env = _env(
            args.database_url,
            fault="contribution_calculation_claim",
            action="wait",
            marker=marker,
            continuation=continuation,
        )
        _stage("start_flushed_uncommitted_child")
        evidence["stages"].append("start_flushed_uncommitted_child")
        child = subprocess.Popen(
            [str(PYTHON), "scripts/raid_phase2h_fault_child.py", "--point", "contribution_calculation_claim", "--worker-id", "fault-database", "--linkage-id", seed["linkage_id"]],
            cwd=SERVER,
            env=child_env,
            stdout=(output_dir / "database-disconnect.stdout.log").open("w", encoding="utf-8"),
            stderr=(output_dir / "database-disconnect.stderr.log").open("w", encoding="utf-8"),
        )
        deadline = time.monotonic() + 45
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not marker.exists():
            child.kill()
            child.wait(timeout=15)
            raise RuntimeError("child did not reach flushed transaction boundary")

        _stage("immediate_postgres_stop")
        evidence["stages"].append("immediate_postgres_stop")
        stopped = _stop_cluster()
        continuation.write_text("continue", encoding="utf-8")
        disconnect_exit = child.wait(timeout=45)
        _stage("postgres_start_and_readiness")
        evidence["stages"].append("postgres_start_and_readiness")
        started = _start_cluster()
        if not bool(started.get("accepting_connections")):
            raise RuntimeError(f"PostgreSQL did not become ready: {started}")

        _stage("fresh_worker_recovery")
        evidence["stages"].append("fresh_worker_recovery")
        recovery = _recovery(env, seed["room_id"])
        _stage("durable_count_and_reconciliation")
        evidence["stages"].append("durable_count_and_reconciliation")
        post = asyncio.run(_counts(args.database_url, seed["room_id"]))
        reconciliation = _reconcile(env, output_dir / "database-disconnect-reconciliation.json")["payload"]
        evidence.update({
            "fault_process_exit": disconnect_exit,
            "postgres_stop": stopped,
            "postgres_start": started,
            "recovery": recovery,
            "post_state": post,
            "reconciliation": reconciliation,
        })
        evidence["passed"] = (
            stopped["returncode"] == 0
            and started["returncode"] == 0
            and bool(started.get("accepting_connections"))
            and disconnect_exit != 0
            and _all_ok(recovery)
            and _terminal_ok(post)
            and reconciliation["unexplained_conflicts"] == 0
        )
    except Exception as exc:  # keep an inspectable failure artifact
        evidence["passed"] = False
        evidence["error_type"] = type(exc).__name__
        evidence["error"] = str(exc)
    finally:
        if child is not None and child.poll() is None:
            child.kill()
            child.wait(timeout=15)
        if web is not None:
            evidence["web_exit"] = _stop_web(web)
        output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")

    print(json.dumps(evidence, indent=2, sort_keys=True, default=str), flush=True)
    return 0 if evidence.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
