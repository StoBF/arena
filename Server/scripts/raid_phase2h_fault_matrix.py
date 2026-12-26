"""Execute all Phase 2H authority fault points on guarded PostgreSQL clones.

The harness never connects to ``arena_test``.  Every disruptive boundary is a
real process loss, real rollback, or real PostgreSQL availability loss on the
disposable port-55433 cluster.  Durable row counts and read-only
reconciliation—not worker logs—decide the result.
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
from urllib.parse import urlparse
from uuid import uuid4

import asyncpg


SERVER = Path(__file__).resolve().parents[1]
ROOT = SERVER.parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"
BIN = ROOT / ".codex-tools" / "postgresql15" / "bin"
CLUSTER = RESULTS / "postgresql15-cluster"

POINTS = (
    "lifecycle_lease_acquired",
    "room_locked_before_combat_claim",
    "combat_claim_acquired",
    "battle_persisted_before_terminalization",
    "replay_persisted_before_bridge_marker",
    "contribution_calculation_claim",
    "settlement_lease_acquired",
    "first_reward_effect",
    "physical_item_materialization",
    "settlement_before_commit",
    "after_settlement_commit",
    "outbox_lease_acquired",
    "outbox_publication_timeout",
    "web_process_restart",
    "database_disconnect",
)


def _database(value: str) -> str:
    parsed = urlparse(value.replace("postgresql+asyncpg://", "postgresql://", 1))
    database = parsed.path.lstrip("/").split("?", 1)[0]
    if parsed.hostname != "127.0.0.1" or parsed.port != 55433 or not (database.startswith("arena_raid_") and database.endswith("_test")):
        raise SystemExit(f"fault matrix requires guarded clone 127.0.0.1:55433/arena_raid_*_test, got {value!r}")
    return database


def _env(url: str, *, fault: str | None = None, action: str = "exit", marker: Path | None = None, continuation: Path | None = None) -> dict[str, str]:
    from raid_phase2h_stateful_matrix import _env as matrix_env

    result = matrix_env(url, drain_only=False)
    result.update({
        "RAID_COMBAT_BRIDGE_WORKER_LEASE_SECONDS": "1",
        "RAID_SETTLEMENT_WORKER_LEASE_SECONDS": "1",
        "RAID_OUTBOX_LEASE_SECONDS": "1",
        "RAID_SETTLEMENT_RETRY_BASE_SECONDS": "0.1",
    })
    if fault:
        result.update({"RAID_PHASE2H_FAULT_POINT": fault, "RAID_PHASE2H_FAULT_ACTION": action})
    if marker is not None:
        result["RAID_PHASE2H_FAULT_MARKER"] = str(marker)
    if continuation is not None:
        result["RAID_PHASE2H_FAULT_CONTINUE_FILE"] = str(continuation)
    return result


def _run(command: list[str], env: dict[str, str], *, timeout: int = 240) -> dict[str, object]:
    completed = subprocess.run(command, cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {"command": command, "returncode": completed.returncode, "stdout": completed.stdout[-3000:], "stderr": completed.stderr[-3000:]}


def _worker(env: dict[str, str], script: str, worker_id: str) -> dict[str, object]:
    return _run([str(PYTHON), f"scripts/{script}", "--once", "--worker-id", worker_id], env)


async def _counts(url: str, room_id: str | None = None) -> dict[str, object]:
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        scope = "" if room_id is None else " where room_id=$1"
        values: list[object] = [] if room_id is None else [room_id]
        linkage = await conn.fetchrow("select id,status,outcome,combat_battle_uuid from raid_combat_linkages" + scope + (" order by created_at desc limit 1" if room_id is None else ""), *values)
        linkage_id = str(linkage["id"]) if linkage else ""
        settlement_id = await conn.fetchval("select id from raid_reward_settlements where combat_linkage_id=$1", linkage_id) if linkage else None
        battle = int(await conn.fetchval("select count(*) from combat_v2_battles where battle_uuid=$1", linkage["combat_battle_uuid"]) or 0) if linkage and linkage["combat_battle_uuid"] else 0
        replay = int(await conn.fetchval("select count(*) from combat_v2_replay_manifests where battle_id in (select id from combat_v2_battles where battle_uuid=$1)", linkage["combat_battle_uuid"]) or 0) if linkage and linkage["combat_battle_uuid"] else 0
        contribution = int(await conn.fetchval("select count(*) from raid_contribution_snapshots where combat_linkage_id=$1", linkage_id) or 0) if linkage else 0
        settlement = int(await conn.fetchval("select count(*) from raid_reward_settlements where combat_linkage_id=$1", linkage_id) or 0) if linkage else 0
        effects = int(await conn.fetchval("select count(*) from raid_settlement_effects where settlement_id=$1", settlement_id) or 0) if settlement_id else 0
        physical = int(await conn.fetchval("select count(*) from raid_settlement_effects where settlement_id=$1 and effect_type='PHYSICAL_ITEM'", settlement_id) or 0) if settlement_id else 0
        outbox = [dict(row) for row in await conn.fetch("select state,count(*)::int as count from raid_outbox where aggregate_id=$1 group by state order by state", str(settlement_id))] if settlement_id else []
        return {"linkage": dict(linkage) if linkage else None, "battle_count": battle, "replay_count": replay, "contribution_count": contribution, "settlement_count": settlement, "effect_count": effects, "physical_count": physical, "outbox": outbox}
    finally:
        await conn.close()


def _reconcile(env: dict[str, str], path: Path) -> dict[str, object]:
    result = _run([str(PYTHON), "scripts/raid_readonly_reconciliation.py", "--output", str(path)], env, timeout=120)
    result["payload"] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    return result


def _recovery(env: dict[str, str], room_id: str | None, *, settlement: bool = True, outbox: bool = True) -> list[dict[str, object]]:
    time.sleep(1.35)
    rows = [_worker(env, "raid_lifecycle_worker.py", f"phase2h-fault-lifecycle-{uuid4().hex[:8]}")]
    if room_id:
        rows.append(_worker(env, "raid_combat_bridge_worker.py", f"phase2h-fault-combat-{uuid4().hex[:8]}"))
        if settlement:
            rows.append(_worker(env, "raid_settlement_worker.py", f"phase2h-fault-settlement-{uuid4().hex[:8]}"))
        if outbox:
            rows.extend(_worker(env, "raid_reward_outbox_worker.py", f"phase2h-fault-outbox-{index}-{uuid4().hex[:8]}") for index in range(3))
    return rows


def _new_room(base: str, token: str, user_id: int, env: dict[str, str], *, stop: str) -> dict[str, object]:
    from raid_phase2h_stateful_matrix import _create_to, _seed

    fixture = asyncio.run(_seed(user_id))
    created = _create_to(base, token, fixture, env, "combat_pending")
    if stop in {"settlement_pending", "outbox_pending"}:
        assert _worker(env, "raid_combat_bridge_worker.py", f"fault-seed-combat-{uuid4().hex[:8]}")["returncode"] == 0
    if stop == "outbox_pending":
        assert _worker(env, "raid_settlement_worker.py", f"fault-seed-settlement-{uuid4().hex[:8]}")["returncode"] == 0
    return {"fixture": fixture, "created": created, "room_id": str(created["room_id"]), "linkage_id": str(created["linkage_id"])}


def _fault_child(env: dict[str, str], point: str, worker_id: str, *, linkage_id: str | None = None, incarnation_id: str | None = None, base: str | None = None, token: str | None = None, room_id: str | None = None) -> dict[str, object]:
    command = [str(PYTHON), "scripts/raid_phase2h_fault_child.py", "--point", point, "--worker-id", worker_id]
    if linkage_id:
        command.extend(["--linkage-id", linkage_id])
    if incarnation_id:
        command.extend(["--incarnation-id", incarnation_id])
    if base:
        command.extend(["--base", base])
    if token:
        command.extend(["--token", token])
    if room_id:
        command.extend(["--room-id", room_id, "--idempotency-key", f"fault-lock-{uuid4().hex}"])
    return _run(command, env)


def _all_ok(rows: list[dict[str, object]]) -> bool:
    return all(int(row["returncode"]) == 0 for row in rows)


def _terminal_ok(counts: dict[str, object]) -> bool:
    linkage = counts.get("linkage") or {}
    return (
        linkage.get("status") == "COMPLETED"
        and int(counts["battle_count"]) == 1
        and int(counts["replay_count"]) == 1
        and int(counts["settlement_count"]) == 1
        and int(counts["contribution_count"]) >= 1
        and int(counts["effect_count"]) >= 1
        and int(counts["physical_count"]) >= 1
        and bool(counts["outbox"])
        and all(row["state"] == "DELIVERED" for row in counts["outbox"])
    )


def _stop_cluster() -> dict[str, object]:
    return _run([str(BIN / "pg_ctl.exe"), "-D", str(CLUSTER), "-w", "stop", "-m", "immediate"], os.environ.copy(), timeout=90)


def _start_cluster() -> dict[str, object]:
    log = RESULTS / "postgresql15-cluster.log"
    # On Windows ``pg_ctl -w start`` can remain attached to the launcher
    # after PostgreSQL is already accepting connections.  Do not delegate
    # readiness to that process: launch without its wait and use the bounded,
    # role-neutral pg_isready loop below as the actual readiness contract.
    command = [str(BIN / "pg_ctl.exe"), "-D", str(CLUSTER), "-l", str(log), "-o", "-p 55433 -h 127.0.0.1", "-W", "start"]
    # ``postgres.exe`` inherits stdout/stderr from ``pg_ctl`` on Windows.
    # Capturing those pipes makes ``subprocess.run`` wait for the server
    # process itself, even with pg_ctl's no-wait option.  Redirect them to
    # DEVNULL and retain the durable cluster log plus bounded readiness probe.
    completed = subprocess.run(
        command,
        cwd=SERVER,
        env=os.environ.copy(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=120,
    )
    result: dict[str, object] = {"command": command, "returncode": completed.returncode, "stdout": "", "stderr": ""}
    ready = False
    deadline = time.monotonic() + 60.0
    while time.monotonic() < deadline:
        probe = subprocess.run(
            [str(BIN / "pg_isready.exe"), "-h", "127.0.0.1", "-p", "55433", "-d", "postgres"],
            capture_output=True, text=True,
        )
        if probe.returncode == 0:
            ready = True
            break
        time.sleep(0.25)
    result["accepting_connections"] = ready
    return result


def _write_checkpoint(evidence: dict[str, object], output: Path) -> None:
    """Retain completed rows even if a later real fault interrupts a run."""
    snapshot = dict(evidence)
    snapshot["executed_total"] = len(snapshot["matrix"])
    snapshot["passed_total"] = sum(bool(row.get("passed")) for row in snapshot["matrix"])
    snapshot["failed_points"] = [str(row["injected_point"]) for row in snapshot["matrix"] if not row.get("passed")]
    snapshot["in_progress"] = True
    output.write_text(json.dumps(snapshot, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 2H guarded authority fault matrix")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--label", default="fault-matrix-v1")
    args = parser.parse_args()
    database = _database(args.database_url)
    if not PYTHON.exists() or not CLUSTER.is_dir():
        raise SystemExit("canonical Python or guarded PostgreSQL cluster unavailable")
    from raid_phase2h_stateful_matrix import _seed, _start_web, _stop_web

    output_dir = RESULTS / args.label
    output_dir.mkdir(parents=True, exist_ok=True)
    env = _env(args.database_url)
    # Fixture helpers import the application's session factory in this
    # controller process.  Give that factory the same guarded clone
    # environment as every child; without this, a controller launched from a
    # normal shell would accidentally retain an unrelated DATABASE_URL.
    os.environ.update(env)
    web, base, _ = _start_web(env, args.label)
    evidence: dict[str, object] = {"generated_at_utc": datetime.now(timezone.utc).isoformat(), "database": database, "authority_points": list(POINTS), "matrix": []}
    output = RESULTS / f"{args.label}-evidence.json"

    def record(row: dict[str, object]) -> None:
        evidence["matrix"].append(row)
        _write_checkpoint(evidence, output)

    try:
        # The web subprocess has its own settings singleton.  Decode the
        # login token in a short child process with exactly the same guarded
        # environment instead of using this controller's inherited config.
        from raid_phase2h_stateful_matrix import _request
        name = f"phase2h_fault_{uuid4().hex[:12]}"
        email = f"{name}@example.com"
        registration, registration_body = _request(base, "POST", "/auth/register", payload={"email": email, "nickname": name, "password": "phase2h-password"})
        if registration not in {200, 201}:
            raise RuntimeError(f"fault matrix registration failed: {registration} {registration_body}")
        login, login_body = _request(base, "POST", "/auth/login", payload={"login": email, "password": "phase2h-password"})
        token = str(login_body.get("access_token") or "")
        if login != 200 or not token:
            raise RuntimeError(f"fault matrix login failed: {login} {login_body}")
        decode = _run([str(PYTHON), "-c", "from app.utils.jwt import decode_access_token; import os; print(decode_access_token(os.environ['PHASE2H_TOKEN'])['sub'])"], {**env, "PHASE2H_TOKEN": token})
        if decode["returncode"] != 0:
            raise RuntimeError(f"fault matrix token decode failed: {decode}")
        user_id = int(str(decode["stdout"]).strip())

        # Lifecycle claim loss: one real durable lease and one recovered open.
        lifecycle_fixture = asyncio.run(_seed(user_id))
        lifecycle = {"injected_point": "lifecycle_lease_acquired", "worker": "lifecycle"}
        lifecycle["fault"] = _fault_child(env, lifecycle["injected_point"], "fault-lifecycle", incarnation_id=str(lifecycle_fixture["incarnation_id"]))
        lifecycle["recovery"] = _recovery(env, None, settlement=False, outbox=False)
        lifecycle["reconciliation"] = _reconcile(env, output_dir / "lifecycle-reconciliation.json")["payload"]
        lifecycle["passed"] = lifecycle["fault"]["returncode"] == 70 and _all_ok(lifecycle["recovery"]) and lifecycle["reconciliation"]["unexplained_conflicts"] == 0
        record(lifecycle)

        # Lock then web/worker-loss: operator-style cancellation clears a
        # non-terminal locked room; no worker may claim it as Combat.
        lock_fixture = asyncio.run(_seed(user_id))
        from raid_phase2h_stateful_matrix import _create_to, _request
        lock_created = _create_to(base, token, lock_fixture, env, "hero_reservations")
        _request(base, "POST", f"/raid-v2/rooms/{lock_created['room_id']}/queue", token=token, payload={}, key=f"fault-lock-queue-{uuid4().hex}")
        program = (
            "import asyncio\nfrom app.database.session import AsyncSessionLocal\nfrom app.services.raid_lifecycle import RaidRoomService\n"
            "async def main():\n async with AsyncSessionLocal() as s:\n"
            f"  assert await RaidRoomService(s).claim_next(None, incarnation_id={str(lock_fixture['incarnation_id'])!r}, operation_key='fault-lock-claim') is not None\n"
            "asyncio.run(main())\n"
        )
        assert _run([str(PYTHON), "-c", program], env)["returncode"] == 0
        lock_row = {"injected_point": "room_locked_before_combat_claim", "worker": "web"}
        lock_row["fault"] = _fault_child(env, lock_row["injected_point"], "fault-web", base=base, token=token, room_id=str(lock_created["room_id"]))
        status, body = _request(base, "POST", f"/raid-v2/rooms/{lock_created['room_id']}/cancel", token=token, payload={"reason": "phase2h fault recovery"}, key=f"fault-lock-cancel-{uuid4().hex}")
        lock_row["recovery"] = {"cancel_status": status, "cancel_body": body}
        lock_row["reconciliation"] = _reconcile(env, output_dir / "lock-reconciliation.json")["payload"]
        lock_row["passed"] = lock_row["fault"]["returncode"] == 70 and status == 200 and lock_row["reconciliation"]["unexplained_conflicts"] == 0
        record(lock_row)

        def terminal_fault(point: str, *, stop: str, child: bool = False, initial_recovery: bool = True) -> dict[str, object]:
            seed = _new_room(base, token, user_id, env, stop=stop)
            row: dict[str, object] = {"injected_point": point, "worker": "combat" if stop == "combat_pending" else "settlement", "pre_state": asyncio.run(_counts(args.database_url, seed["room_id"]))}
            fault_env = _env(args.database_url, fault=point)
            if child:
                row["fault"] = _fault_child(fault_env, point, f"fault-{point}", linkage_id=seed["linkage_id"])
            elif stop == "combat_pending":
                row["fault"] = _worker(fault_env, "raid_combat_bridge_worker.py", f"fault-{point}")
            else:
                row["fault"] = _worker(fault_env, "raid_settlement_worker.py", f"fault-{point}")
            row["recovery"] = _recovery(env, seed["room_id"]) if initial_recovery else []
            row["post_state"] = asyncio.run(_counts(args.database_url, seed["room_id"]))
            row["reconciliation"] = _reconcile(env, output_dir / f"{point}-reconciliation.json")["payload"]
            row["passed"] = row["fault"]["returncode"] == 70 and _all_ok(row["recovery"]) and _terminal_ok(row["post_state"]) and row["reconciliation"]["unexplained_conflicts"] == 0
            return row

        record(terminal_fault("combat_claim_acquired", stop="combat_pending", child=True))
        record(terminal_fault("battle_persisted_before_terminalization", stop="combat_pending"))
        record(terminal_fault("replay_persisted_before_bridge_marker", stop="combat_pending"))
        record(terminal_fault("contribution_calculation_claim", stop="settlement_pending", child=True))
        record(terminal_fault("settlement_lease_acquired", stop="settlement_pending", child=True))
        record(terminal_fault("first_reward_effect", stop="settlement_pending", child=True))
        record(terminal_fault("physical_item_materialization", stop="settlement_pending", child=True))
        record(terminal_fault("settlement_before_commit", stop="settlement_pending", child=True))

        # Commit acknowledgement ambiguity: the settlement process reaches a
        # marker immediately after *the real commit*, then dies before it can
        # return a success acknowledgement.  A retry of the same linkage must
        # observe the original business key and produce no second effect.
        ack_seed = _new_room(base, token, user_id, env, stop="settlement_pending")
        ack_marker = output_dir / "after-settlement-commit.marker"; ack_continue = output_dir / "after-settlement-commit.continue"
        ack_marker.unlink(missing_ok=True); ack_continue.unlink(missing_ok=True)
        ack_env = _env(args.database_url, fault="after_settlement_commit", action="wait_exit", marker=ack_marker, continuation=ack_continue)
        ack_proc = subprocess.Popen([str(PYTHON), "scripts/raid_phase2h_fault_child.py", "--point", "after_settlement_commit", "--worker-id", "fault-after-commit", "--linkage-id", ack_seed["linkage_id"]], cwd=SERVER, env=ack_env, stdout=(output_dir / "after-settlement-commit.stdout.log").open("w", encoding="utf-8"), stderr=(output_dir / "after-settlement-commit.stderr.log").open("w", encoding="utf-8"))
        ack_deadline = time.monotonic() + 60
        while not ack_marker.exists() and time.monotonic() < ack_deadline:
            time.sleep(0.05)
        if not ack_marker.exists():
            ack_proc.kill(); ack_proc.wait(timeout=15)
            raise RuntimeError("commit-ack child did not reach post-commit boundary")
        ack_durable_before_retry = asyncio.run(_counts(args.database_url, ack_seed["room_id"]))
        ack_continue.write_text("terminate before acknowledgement", encoding="utf-8")
        ack_exit = ack_proc.wait(timeout=45)
        ack_recovery = _recovery(env, ack_seed["room_id"])
        ack_post = asyncio.run(_counts(args.database_url, ack_seed["room_id"]))
        ack_row = {"injected_point": "after_settlement_commit", "worker": "settlement", "fault_process_exit": ack_exit, "durable_before_retry": ack_durable_before_retry, "recovery": ack_recovery, "post_state": ack_post}
        ack_row["reconciliation"] = _reconcile(env, output_dir / "after-settlement-commit-reconciliation.json")["payload"]
        ack_row["passed"] = ack_exit == 70 and ack_durable_before_retry["settlement_count"] == 1 and ack_durable_before_retry["effect_count"] >= 1 and _all_ok(ack_recovery) and _terminal_ok(ack_post) and ack_row["reconciliation"]["unexplained_conflicts"] == 0
        record(ack_row)

        # Outbox claim loss and actual callback timeout both preserve the
        # original durable notification and drain on a later worker.
        for point, child in (("outbox_lease_acquired", True), ("outbox_publication_timeout", True)):
            seed = _new_room(base, token, user_id, env, stop="outbox_pending")
            row: dict[str, object] = {"injected_point": point, "worker": "outbox", "pre_state": asyncio.run(_counts(args.database_url, seed["room_id"]))}
            row["fault"] = _fault_child(_env(args.database_url), point, f"fault-{point}", linkage_id=seed["linkage_id"])
            row["recovery"] = _recovery(env, seed["room_id"], settlement=False)
            row["post_state"] = asyncio.run(_counts(args.database_url, seed["room_id"]))
            row["reconciliation"] = _reconcile(env, output_dir / f"{point}-reconciliation.json")["payload"]
            expected = 70 if point == "outbox_lease_acquired" else 0
            row["passed"] = row["fault"]["returncode"] == expected and _all_ok(row["recovery"]) and _terminal_ok(row["post_state"]) and row["reconciliation"]["unexplained_conflicts"] == 0
            record(row)

        # Uvicorn is a real web process; its restart never owns durable Raid
        # work, so verify a terminal room remains unchanged across it.
        web_seed = _new_room(base, token, user_id, env, stop="outbox_pending")
        _recovery(env, web_seed["room_id"])
        before = asyncio.run(_counts(args.database_url, web_seed["room_id"]))
        web_exit = _stop_web(web)
        web, base, _ = _start_web(env, f"{args.label}-web-restarted")
        after = asyncio.run(_counts(args.database_url, web_seed["room_id"]))
        web_row = {"injected_point": "web_process_restart", "worker": "web", "process_exit": web_exit, "pre_state": before, "post_state": after}
        web_row["reconciliation"] = _reconcile(env, output_dir / "web-restart-reconciliation.json")["payload"]
        web_row["passed"] = _terminal_ok(after) and before == after and web_row["reconciliation"]["unexplained_conflicts"] == 0
        record(web_row)

        # PostgreSQL process stop during a real flushed-but-uncommitted
        # contribution transaction; controller then starts the same cluster,
        # reruns the business command and checks idempotent durable counts.
        db_seed = _new_room(base, token, user_id, env, stop="settlement_pending")
        marker = output_dir / "database-disconnect.marker"; continuation = output_dir / "database-disconnect.continue"
        marker.unlink(missing_ok=True); continuation.unlink(missing_ok=True)
        db_env = _env(args.database_url, fault="contribution_calculation_claim", action="wait", marker=marker, continuation=continuation)
        proc = subprocess.Popen([str(PYTHON), "scripts/raid_phase2h_fault_child.py", "--point", "contribution_calculation_claim", "--worker-id", "fault-database", "--linkage-id", db_seed["linkage_id"]], cwd=SERVER, env=db_env, stdout=(output_dir / "database-disconnect.stdout.log").open("w", encoding="utf-8"), stderr=(output_dir / "database-disconnect.stderr.log").open("w", encoding="utf-8"))
        deadline = time.monotonic() + 45
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not marker.exists():
            proc.kill(); proc.wait(timeout=15)
            raise RuntimeError("database disconnect child did not reach flushed transaction boundary")
        stopped = _stop_cluster()
        continuation.write_text("continue", encoding="utf-8")
        disconnect_exit = proc.wait(timeout=45)
        started = _start_cluster()
        recovery = _recovery(env, db_seed["room_id"])
        post = asyncio.run(_counts(args.database_url, db_seed["room_id"]))
        db_row = {"injected_point": "database_disconnect", "worker": "settlement/contribution", "fault_process_exit": disconnect_exit, "postgres_stop": stopped, "postgres_start": started, "recovery": recovery, "post_state": post}
        db_row["reconciliation"] = _reconcile(env, output_dir / "database-disconnect-reconciliation.json")["payload"]
        db_row["passed"] = stopped["returncode"] == 0 and started["returncode"] == 0 and disconnect_exit != 0 and _all_ok(recovery) and _terminal_ok(post) and db_row["reconciliation"]["unexplained_conflicts"] == 0
        record(db_row)
    finally:
        _stop_web(web)

    evidence["executed_total"] = len(evidence["matrix"])
    evidence["passed_total"] = sum(bool(row.get("passed")) for row in evidence["matrix"])
    evidence["failed_points"] = [str(row["injected_point"]) for row in evidence["matrix"] if not row.get("passed")]
    evidence["passed"] = evidence["executed_total"] == len(POINTS) and evidence["passed_total"] == len(POINTS)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if evidence["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
