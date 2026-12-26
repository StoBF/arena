"""Run the Phase 2H drain-only state matrix on one guarded local clone.

The script is deliberately an operational rehearsal harness, not a feature
toggle implementation.  It creates every state through the actual HTTP and
worker boundaries, starts a separate drain-only web process, proves a new
player write is rejected, lets only eligible workers make progress, and
reconciles the clone after each cleaned-up scenario.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import asyncpg
import httpx


SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"
JWT_SECRET = "arena-test-only-jwt-secret-not-for-deployment"
POLICIES = {
    "no_active_room": "REJECT_NEW_WORK",
    "open_lobby": "REQUIRE_OPERATOR_ACTION",
    "hero_reservations": "REQUIRE_OPERATOR_ACTION",
    "room_locked": "REQUIRE_OPERATOR_ACTION",
    "combat_pending": "ALLOW_TERMINAL_DRAIN",
    "combat_claimed_running": "ALLOW_TERMINAL_DRAIN",
    "combat_completed_contribution_pending": "ALLOW_TERMINAL_DRAIN",
    "contribution_completed_settlement_pending": "ALLOW_TERMINAL_DRAIN",
    "settlement_processing": "ALLOW_TERMINAL_DRAIN",
    "settlement_completed_outbox_pending": "ALLOW_TERMINAL_DRAIN",
    "fully_terminal_room": "REJECT_NEW_WORK",
}


def _guard(url: str) -> str:
    database = urlparse(url.replace("postgresql+asyncpg://", "postgresql://", 1)).path.lstrip("/").split("?", 1)[0]
    if not (database.startswith("arena_raid_") and database.endswith("_test")):
        raise SystemExit(f"Phase 2H state matrix requires arena_raid_*_test, got {database!r}")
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
        "RAID_WRITES_ENABLED": "true", "RAID_V2_ENABLED": "true", "RAID_V2_DRAIN_ONLY_MODE": "true" if drain_only else "false",
        "RAID_ADMIN_ENABLED": "false", "RAID_WORKER_ENABLED": "true", "RAID_COMBAT_BRIDGE_ENABLED": "true",
        "RAID_COMBAT_BRIDGE_WORKER_ENABLED": "true", "RAID_SETTLEMENT_ENABLED": "true",
        "RAID_SETTLEMENT_WORKER_ENABLED": "true", "RAID_OUTBOX_WORKER_ENABLED": "true",
        "RAID_COMBAT_BRIDGE_WORKER_LEASE_SECONDS": "1", "RAID_SETTLEMENT_WORKER_LEASE_SECONDS": "1",
        "RAID_OUTBOX_LEASE_SECONDS": "1", "RAID_WORKER_LEASE_SECONDS": "1",
        "COMBAT_V2_AUTHORITY_MODE": "full_authority", "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY": "false",
        "COMBAT_V2_ROOM_ALLOWLIST": "", "PYTHONUNBUFFERED": "1",
    })
    return env


def _run(command: list[str], env: dict[str, str], *, timeout: int = 180) -> dict[str, object]:
    done = subprocess.run(command, cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {"command": command, "returncode": done.returncode, "stdout": done.stdout[-3000:], "stderr": done.stderr[-3000:]}


async def _wait_ready(port: int, process: subprocess.Popen[str]) -> None:
    async with httpx.AsyncClient(timeout=2.0) as client:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError(f"web process exited early: {process.returncode}")
            try:
                response = await client.get(f"http://127.0.0.1:{port}/health/ready")
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.2)
    raise TimeoutError("Phase 2H state-matrix web readiness timed out")


def _start_web(env: dict[str, str], label: str) -> tuple[subprocess.Popen[str], str, Path]:
    port = _port()
    log = RESULTS / "stateful-matrix" / f"{label}-web.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        [str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=SERVER, env=env, stdout=log.open("w", encoding="utf-8"), stderr=subprocess.STDOUT,
        # The Phase 2H controller must be able to request Uvicorn's normal
        # Windows console shutdown rather than terminating it with a process
        # status that looks like an application crash in retained evidence.
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    asyncio.run(_wait_ready(port, process))
    return process, f"http://127.0.0.1:{port}", log


def _stop_web(process: subprocess.Popen[str]) -> int:
    if process.poll() is None:
        try:
            if hasattr(signal, "CTRL_BREAK_EVENT"):
                process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                process.terminate()
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
    return int(process.returncode or 0)


def _request(base: str, method: str, path: str, *, token: str | None = None, payload: dict | None = None, key: str | None = None) -> tuple[int, dict]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if key:
        headers["Idempotency-Key"] = key
    with httpx.Client(timeout=20.0) as client:
        response = client.request(method, base + path, headers=headers, json=payload)
    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text[:1000]}
    return response.status_code, body


def _register(base: str) -> tuple[str, int]:
    name = f"phase2h_matrix_{uuid4().hex[:12]}"
    email = f"{name}@example.com"
    status, body = _request(base, "POST", "/auth/register", payload={"email": email, "nickname": name, "password": "phase2h-password"})
    if status not in {200, 201}:
        raise RuntimeError(f"matrix register failed: {status} {body}")
    status, body = _request(base, "POST", "/auth/login", payload={"login": email, "password": "phase2h-password"})
    if status != 200 or not body.get("access_token"):
        raise RuntimeError(f"matrix login failed: {status} {body}")
    from app.utils.jwt import decode_access_token
    return str(body["access_token"]), int(decode_access_token(str(body["access_token"]))["sub"])


async def _seed(user_id: int) -> dict[str, str | int]:
    from raid_phase2f_http_e2e import _seed as seed
    return await seed(user_id)


def _claim(env: dict[str, str], incarnation_id: str, key: str) -> None:
    program = (
        "import asyncio\n"
        "from app.database.session import AsyncSessionLocal\n"
        "from app.services.raid_lifecycle import RaidRoomService\n"
        "async def main():\n"
        " async with AsyncSessionLocal() as session:\n"
        f"  room=await RaidRoomService(session).claim_next(None, incarnation_id={incarnation_id!r}, operation_key={key!r})\n"
        "  assert room is not None\n"
        "asyncio.run(main())\n"
    )
    result = _run([str(PYTHON), "-c", program], env, timeout=60)
    if result["returncode"] != 0:
        raise RuntimeError(f"challenge claim failed: {result}")


def _create_to(base: str, token: str, fixture: dict[str, str | int], env: dict[str, str], state: str) -> dict[str, object]:
    suffix = uuid4().hex
    status, room = _request(base, "POST", "/raid-v2/rooms", token=token, payload={"incarnation_id": str(fixture["incarnation_id"]), "category": "SOLO"}, key=f"matrix-room-{suffix}")
    if status != 200:
        raise RuntimeError(f"room create failed: {status} {room}")
    result: dict[str, object] = {"room_id": room["id"], "durable_state": "OPEN_LOBBY"}
    if state == "open_lobby":
        return result
    status, joined = _request(base, "POST", f"/raid-v2/rooms/{room['id']}/join", token=token, payload={"hero_id": fixture["hero_id"]}, key=f"matrix-join-{suffix}")
    if status != 200:
        raise RuntimeError(f"room join failed: {status} {joined}")
    result["durable_state"] = "HERO_RESERVATIONS"
    if state == "hero_reservations":
        return result
    status, queued = _request(base, "POST", f"/raid-v2/rooms/{room['id']}/queue", token=token, payload={}, key=f"matrix-queue-{suffix}")
    if status != 200:
        raise RuntimeError(f"room queue failed: {status} {queued}")
    _claim(env, str(fixture["incarnation_id"]), f"matrix-claim-{suffix}")
    status, locked = _request(base, "POST", f"/raid-v2/rooms/{room['id']}/lock", token=token, payload={}, key=f"matrix-lock-{suffix}")
    if status != 200:
        raise RuntimeError(f"room lock failed: {status} {locked}")
    result["durable_state"] = "ROOM_LOCKED"
    if state == "room_locked":
        return result
    status, observed = _request(base, "GET", f"/raid-v2/rooms/{room['id']}", token=token)
    assert status == 200 and observed["lock_id"] == locked["id"]
    member = next(p for p in observed["participants"] if p["hero_id"] == fixture["hero_id"])
    status, ready = _request(base, "POST", f"/raid-v2/rooms/{room['id']}/ready", token=token,
        payload={"hero_id": fixture["hero_id"], "ready": True, "expected_lock_id": observed["lock_id"],
                 "expected_readiness_version": member["readiness_state_version"]}, key=f"matrix-ready-{suffix}")
    if status != 200:
        raise RuntimeError(f"room ready failed: {status} {ready}")
    status, started = _request(base, "POST", f"/raid-v2/rooms/{room['id']}/start", token=token, payload={"early": True}, key=f"matrix-start-{suffix}")
    if status != 200:
        raise RuntimeError(f"room start failed: {status} {started}")
    result["linkage_id"] = started["id"]
    result["durable_state"] = "COMBAT_PENDING"
    return result


def _worker(env: dict[str, str], name: str, worker_id: str) -> dict[str, object]:
    return _run([str(PYTHON), f"scripts/{name}", "--once", "--worker-id", worker_id], env, timeout=180)


def _claim_then_die(env: dict[str, str], *, kind: str, worker_id: str) -> dict[str, object]:
    if kind == "combat":
        return _run([str(PYTHON), "scripts/raid_phase2h_fault_child.py", "--point", "combat_claim_acquired", "--worker-id", worker_id], env, timeout=60)
    program = (
        "import asyncio, os\n"
        "from app.database.session import AsyncSessionLocal\n"
        "from app.services.raid_settlement_worker import RaidSettlementWorkerService\n"
        "async def main():\n"
        " async with AsyncSessionLocal() as session:\n"
        f"  linkage=await RaidSettlementWorkerService(session, worker_id={worker_id!r}).claim_pending()\n"
        "  assert linkage is not None\n"
        "asyncio.run(main())\n"
        "os._exit(70)\n"
    )
    return _run([str(PYTHON), "-c", program], env, timeout=60)


def _project(env: dict[str, str], linkage_id: str) -> dict[str, object]:
    program = (
        "import asyncio\n"
        "from app.database.session import AsyncSessionLocal\n"
        "from app.services.raid_contribution import RaidContributionService\n"
        "async def main():\n"
        " async with AsyncSessionLocal() as session:\n"
        f"  await RaidContributionService(session).project({linkage_id!r}, commit=True)\n"
        "asyncio.run(main())\n"
    )
    return _run([str(PYTHON), "-c", program], env, timeout=180)


async def _room_snapshot(url: str, room_id: str | None) -> dict[str, object]:
    if room_id is None:
        return {"room": None}
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        room = await conn.fetchrow("select state, queue_status from raid_canonical_rooms where id=$1", room_id)
        linkage = await conn.fetchrow("select id,status,outcome,combat_battle_uuid from raid_combat_linkages where room_id=$1", room_id)
        settlement = await conn.fetchrow("select state from raid_reward_settlements where room_id=$1", room_id)
        contributions = await conn.fetchval("select count(*) from raid_contribution_snapshots where room_id=$1", room_id)
        outbox = await conn.fetch("select state,count(*)::int as count from raid_outbox where aggregate_id in (select id from raid_reward_settlements where room_id=$1) group by state order by state", room_id)
        return {"room": dict(room) if room else None, "linkage": dict(linkage) if linkage else None, "settlement": dict(settlement) if settlement else None, "contributions": int(contributions or 0), "outbox": [dict(row) for row in outbox]}
    finally:
        await conn.close()


def _reconcile(env: dict[str, str], output: Path) -> dict[str, object]:
    result = _run([str(PYTHON), "scripts/raid_readonly_reconciliation.py", "--output", str(output)], env, timeout=120)
    payload = json.loads(output.read_text(encoding="utf-8")) if output.exists() else None
    return {**result, "payload": payload}


def _clean_preterminal(base: str, token: str, room_id: str) -> dict[str, object]:
    status, body = _request(base, "POST", f"/raid-v2/rooms/{room_id}/cancel", token=token, payload={"reason": "phase2h-matrix-cleanup"}, key=f"matrix-cancel-{uuid4().hex}")
    if status != 200:
        raise RuntimeError(f"preterminal cleanup failed: {status} {body}")
    return {"status_code": status, "body": body}


def _drain(env: dict[str, str], state: str, row: dict[str, object]) -> list[dict[str, object]]:
    workers: list[dict[str, object]] = []
    if state in {"combat_claimed_running", "settlement_processing"}:
        time.sleep(1.35)
        workers.append(_worker(env, "raid_lifecycle_worker.py", f"matrix-lifecycle-{uuid4().hex[:8]}"))
    if state in {"combat_pending", "combat_claimed_running"}:
        workers.append(_worker(env, "raid_combat_bridge_worker.py", f"matrix-combat-{uuid4().hex[:8]}"))
    if state in {
        "combat_pending", "combat_claimed_running", "combat_completed_contribution_pending",
        "contribution_completed_settlement_pending", "settlement_processing",
    }:
        workers.append(_worker(env, "raid_settlement_worker.py", f"matrix-settlement-{uuid4().hex[:8]}"))
    if state in {
        "combat_pending", "combat_claimed_running", "combat_completed_contribution_pending",
        "contribution_completed_settlement_pending", "settlement_processing", "settlement_completed_outbox_pending",
    }:
        for index in range(3):
            workers.append(_worker(env, "raid_reward_outbox_worker.py", f"matrix-outbox-{index}-{uuid4().hex[:8]}"))
    return workers


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 2H clone-only drain-only state matrix")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--label", default="stateful-matrix")
    args = parser.parse_args()
    database = _guard(args.database_url)
    if not PYTHON.exists():
        raise SystemExit(f"canonical Python unavailable: {PYTHON}")
    RESULTS.mkdir(parents=True, exist_ok=True)
    enabled = _env(args.database_url, drain_only=False)
    draining = _env(args.database_url, drain_only=True)
    output_dir = RESULTS / args.label
    output_dir.mkdir(parents=True, exist_ok=True)
    evidence: dict[str, object] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(), "database": database,
        "default_drain_only_mode": False, "rehearsal_drain_only_mode": True,
        "states": [], "policy": POLICIES,
    }
    enabled_web, base, _ = _start_web(enabled, f"{args.label}-enabled")
    try:
        token, user_id = _register(base)
        for state, policy in POLICIES.items():
            row: dict[str, object] = {"state": state, "classification": policy}
            fixture = asyncio.run(_seed(user_id))
            created: dict[str, object] = {"room_id": None, "durable_state": "NO_ACTIVE_ROOM"}
            if state != "no_active_room":
                created = _create_to(base, token, fixture, enabled, state)
                room_id = str(created["room_id"])
                if state == "combat_claimed_running":
                    claimed = _claim_then_die(enabled, kind="combat", worker_id=f"matrix-combat-claim-{uuid4().hex[:8]}")
                    if claimed["returncode"] != 70:
                        raise RuntimeError(f"combat claim fault did not reach durable boundary: {claimed}")
                    created["durable_state"] = "COMBAT_CLAIMED_RUNNING"
                elif state in {"combat_completed_contribution_pending", "contribution_completed_settlement_pending", "settlement_processing", "settlement_completed_outbox_pending", "fully_terminal_room"}:
                    combat = _worker(enabled, "raid_combat_bridge_worker.py", f"matrix-seed-combat-{uuid4().hex[:8]}")
                    if combat["returncode"] != 0:
                        raise RuntimeError(f"combat seed failed: {combat}")
                    created["seed_combat"] = combat
                    created["durable_state"] = "COMBAT_COMPLETED_CONTRIBUTION_PENDING"
                    if state == "contribution_completed_settlement_pending":
                        projection = _project(enabled, str(created["linkage_id"]))
                        if projection["returncode"] != 0:
                            raise RuntimeError(f"contribution seed failed: {projection}")
                        created["seed_projection"] = projection
                        created["durable_state"] = "CONTRIBUTION_COMPLETED_SETTLEMENT_PENDING"
                    if state in {"settlement_processing", "settlement_completed_outbox_pending", "fully_terminal_room"}:
                        if state == "settlement_processing":
                            claimed = _claim_then_die(enabled, kind="settlement", worker_id=f"matrix-settlement-claim-{uuid4().hex[:8]}")
                            if claimed["returncode"] != 70:
                                raise RuntimeError(f"settlement claim fault did not reach durable boundary: {claimed}")
                            created["durable_state"] = "SETTLEMENT_PROCESSING"
                        else:
                            settlement = _worker(enabled, "raid_settlement_worker.py", f"matrix-seed-settlement-{uuid4().hex[:8]}")
                            if settlement["returncode"] != 0:
                                raise RuntimeError(f"settlement seed failed: {settlement}")
                            created["seed_settlement"] = settlement
                            created["durable_state"] = "SETTLEMENT_COMPLETED_OUTBOX_PENDING"
                            if state == "fully_terminal_room":
                                for index in range(3):
                                    completed = _worker(enabled, "raid_reward_outbox_worker.py", f"matrix-seed-outbox-{index}-{uuid4().hex[:8]}")
                                    if completed["returncode"] != 0:
                                        raise RuntimeError(f"outbox seed failed: {completed}")
                                created["durable_state"] = "FULLY_TERMINAL_ROOM"
                row["seed"] = created
                row["before_drain"] = asyncio.run(_room_snapshot(args.database_url, room_id))

            _stop_web(enabled_web)
            draining_web, drain_base, drain_log = _start_web(draining, f"{args.label}-{state}-drain")
            try:
                status, denied = _request(drain_base, "POST", "/raid-v2/rooms", token=token, payload={"incarnation_id": str(fixture["incarnation_id"]), "category": "SOLO"}, key=f"matrix-denied-{uuid4().hex}")
                row["new_player_write"] = {"status_code": status, "body": denied}
                if status != 503 or denied.get("detail", {}).get("code") != "RAID_FEATURE_DISABLED":
                    raise RuntimeError(f"drain-only admission was not typed fail-closed in {state}: {status} {denied}")
                row["allowed_workers"] = _drain(draining, state, created)
                if any(item["returncode"] != 0 for item in row["allowed_workers"]):
                    raise RuntimeError(f"allowed drain worker failed in {state}: {row['allowed_workers']}")
                row["after_drain"] = asyncio.run(_room_snapshot(args.database_url, str(created["room_id"]) if created["room_id"] else None))
                row["drain_web_log"] = str(drain_log)
            finally:
                _stop_web(draining_web)

            enabled_web, base, _ = _start_web(enabled, f"{args.label}-{state}-reenabled")
            if state in {"open_lobby", "hero_reservations", "room_locked"}:
                row["operator_action_required"] = _clean_preterminal(base, token, str(created["room_id"]))
            reconciliation = _reconcile(enabled, output_dir / f"{state}-reconciliation.json")
            row["reconciliation"] = reconciliation["payload"]
            if reconciliation.get("payload", {}).get("unexplained_conflicts") != 0:
                raise RuntimeError(f"reconciliation is not clean after {state}")
            row["passed"] = True
            evidence["states"].append(row)

        # A separate live journey after all state transitions proves re-enable
        # is limited to this clone and that no former lease stranded the next room.
        from raid_phase2f_http_e2e import _journey
        final_fixture = asyncio.run(_seed(user_id))
        evidence["post_matrix_reenabled_journey"] = _journey(base, token, final_fixture, enabled)
        final = _reconcile(enabled, output_dir / "final-reconciliation.json")
        evidence["final_reconciliation"] = final["payload"]
        if final.get("payload", {}).get("unexplained_conflicts") != 0:
            raise RuntimeError("final matrix reconciliation is not clean")
        evidence["passed"] = len(evidence["states"]) == len(POLICIES)
    finally:
        _stop_web(enabled_web)
    output = RESULTS / f"{args.label}-evidence.json"
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if evidence.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
