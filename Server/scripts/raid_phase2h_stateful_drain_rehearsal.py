"""Exercise a clone-only Raid admission close, terminal drain, and re-enable.

This is deliberately narrower than the full eleven-state policy matrix.  It
proves the highest-risk economic boundary: an outbox row already committed by
settlement must drain even after new player admission has closed.  It never
targets arena_test and never changes committed defaults.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import httpx
import asyncpg


SERVER = Path(__file__).resolve().parents[1]
PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"
JWT_SECRET = "arena-test-only-jwt-secret-not-for-deployment"


def _guard(url: str) -> str:
    database = urlparse(url.replace("postgresql+asyncpg://", "postgresql://", 1)).path.lstrip("/").split("?", 1)[0]
    if not (database.startswith("arena_raid_") and database.endswith("_test")):
        raise SystemExit(f"stateful rehearsal requires arena_raid_*_test, got {database!r}")
    return database


def _port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as handle:
        handle.bind(("127.0.0.1", 0))
        return int(handle.getsockname()[1])


def _env(url: str, *, drain_only: bool) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "APP_ENV": "testing", "DATABASE_URL": url, "ARENA_TEST_DATABASE_URL": url,
        "JWT_SECRET_KEY": JWT_SECRET, "REDIS_URL": "", "RUN_ALEMBIC_ON_STARTUP": "false",
        "RAID_WRITES_ENABLED": "true", "RAID_V2_ENABLED": "true", "RAID_ADMIN_ENABLED": "false",
        "RAID_WORKER_ENABLED": "true", "RAID_COMBAT_BRIDGE_ENABLED": "true",
        "RAID_COMBAT_BRIDGE_WORKER_ENABLED": "true", "RAID_SETTLEMENT_ENABLED": "true",
        "RAID_SETTLEMENT_WORKER_ENABLED": "true", "RAID_OUTBOX_WORKER_ENABLED": "true",
        "RAID_V2_DRAIN_ONLY_MODE": "true" if drain_only else "false",
        "COMBAT_V2_AUTHORITY_MODE": "full_authority",
        "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY": "false", "COMBAT_V2_ROOM_ALLOWLIST": "",
        "PYTHONUNBUFFERED": "1",
    })
    return env


async def _wait_ready(port: int, process: subprocess.Popen[str]) -> None:
    async with httpx.AsyncClient(timeout=2.0) as client:
        for _ in range(80):
            if process.poll() is not None:
                raise RuntimeError(f"drain-only web exited early: {process.returncode}")
            try:
                response = await client.get(f"http://127.0.0.1:{port}/health/ready")
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.25)
    raise TimeoutError("drain-only web readiness timed out")


async def _request(base: str, method: str, path: str, *, token: str | None = None, payload: dict | None = None) -> tuple[int, dict]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.request(method, base + path, headers=headers, json=payload)
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, {"raw": response.text[:1000]}


def _run(command: list[str], env: dict[str, str], *, timeout: int) -> dict[str, object]:
    completed = subprocess.run(command, cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {"command": command, "returncode": completed.returncode, "stdout": completed.stdout[-3000:], "stderr": completed.stderr[-3000:]}


def _reconcile(url: str, destination: Path) -> dict[str, object]:
    result = _run([str(PYTHON), "scripts/raid_readonly_reconciliation.py", "--output", str(destination)], _env(url, drain_only=True), timeout=120)
    return {**result, "payload": json.loads(destination.read_text(encoding="utf-8")) if destination.exists() else None}


async def _outbox_states(url: str) -> dict[str, int]:
    connection = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        rows = await connection.fetch("select state, count(*)::integer as count from raid_outbox group by state order by state")
        return {str(row["state"]): int(row["count"]) for row in rows}
    finally:
        await connection.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--label", default="stateful-outbox-drain")
    args = parser.parse_args()

    database = _guard(args.database_url)
    RESULTS.mkdir(parents=True, exist_ok=True)
    enabled = _env(args.database_url, drain_only=False)
    drain = _env(args.database_url, drain_only=True)
    output_dir = RESULTS / args.label
    output_dir.mkdir(parents=True, exist_ok=True)
    evidence: dict[str, object] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "database": database,
        "policy": {"new_player_work": "REJECT_NEW_WORK", "committed_terminal_work": "ALLOW_TERMINAL_DRAIN"},
    }

    # Create the real durable state with admission open, then stop at the
    # existing settlement-to-outbox boundary.
    seed_env = enabled.copy()
    seed_env["RAID_E2E_DATABASE_URL"] = args.database_url
    seed_env["RAID_E2E_RESULTS_DIR"] = str(output_dir / "seed-outbox-pending")
    evidence["seed_outbox_pending"] = _run([str(PYTHON), "scripts/raid_phase2f_http_e2e.py", "--recovery-stop-after", "outbox_pending"], seed_env, timeout=300)
    if evidence["seed_outbox_pending"]["returncode"] != 0:
        raise RuntimeError("could not create controlled OUTBOX_PENDING state")
    evidence["outbox_before_drain"] = asyncio.run(_outbox_states(args.database_url))
    if int(evidence["outbox_before_drain"].get("PENDING", 0)) < 1:
        raise RuntimeError("controlled state did not retain a pending outbox row")

    port = _port()
    log_path = output_dir / "drain-only-uvicorn.log"
    process = subprocess.Popen([str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], cwd=SERVER, env=drain, stdout=log_path.open("w", encoding="utf-8"), stderr=subprocess.STDOUT)
    try:
        asyncio.run(_wait_ready(port, process))
        base = f"http://127.0.0.1:{port}"
        user = f"phase2h_drain_{uuid4().hex[:12]}"
        _, registered = asyncio.run(_request(base, "POST", "/auth/register", payload={"email": f"{user}@example.com", "nickname": user, "password": "phase2h-password"}))
        status, login = asyncio.run(_request(base, "POST", "/auth/login", payload={"login": f"{user}@example.com", "password": "phase2h-password"}))
        if status != 200 or not login.get("access_token"):
            raise RuntimeError(f"drain-only auth failed: {status} {registered} {login}")
        status, denied = asyncio.run(_request(base, "POST", "/raid-v2/rooms", token=login["access_token"], payload={"incarnation_id": str(uuid4()), "category": "SOLO"}))
        evidence["new_room_while_drain_only"] = {"status_code": status, "body": denied}
        if status != 503 or denied.get("detail", {}).get("code") != "RAID_FEATURE_DISABLED":
            raise RuntimeError(f"drain-only admission was not fail-closed: {status} {denied}")

        # The worker starts in the same drain-only environment. It must be
        # able to deliver the row that was committed before admission closed.
        evidence["outbox_drain"] = [
            _run([str(PYTHON), "scripts/raid_reward_outbox_worker.py", "--once", "--worker-id", f"phase2h-drain-{index}"], drain, timeout=120)
            for index in range(1, 4)
        ]
        if any(row["returncode"] != 0 for row in evidence["outbox_drain"]):
            raise RuntimeError("outbox worker failed during drain-only mode")
        evidence["outbox_after_drain"] = asyncio.run(_outbox_states(args.database_url))
        if int(evidence["outbox_after_drain"].get("PENDING", 0)) != 0:
            raise RuntimeError("drain-only workers left pending outbox work")
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()

    evidence["post_drain_reconciliation"] = _reconcile(args.database_url, output_dir / "post-drain-reconciliation.json")
    if evidence["post_drain_reconciliation"].get("payload", {}).get("unexplained_conflicts") != 0:
        raise RuntimeError("post-drain reconciliation is not clean")

    # Re-enable only in this disposable clone and complete a new canonical
    # player journey. The child exits after its own clean process shutdown.
    reenable_env = enabled.copy()
    reenable_env["RAID_E2E_DATABASE_URL"] = args.database_url
    reenable_env["RAID_E2E_RESULTS_DIR"] = str(output_dir / "re-enabled-terminal-journey")
    evidence["re_enabled_new_raid"] = _run([str(PYTHON), "scripts/raid_phase2f_http_e2e.py"], reenable_env, timeout=600)
    if evidence["re_enabled_new_raid"]["returncode"] != 0:
        raise RuntimeError("re-enabled clone could not complete a new Raid")
    evidence["final_reconciliation"] = _reconcile(args.database_url, output_dir / "final-reconciliation.json")
    passed = evidence["final_reconciliation"].get("payload", {}).get("unexplained_conflicts") == 0
    evidence["passed"] = passed
    output = RESULTS / f"{args.label}-evidence.json"
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
