"""Guarded clone-to-clone PostgreSQL restore evidence for Phase 2H.

It is intentionally limited to the isolated Phase 2H PostgreSQL cluster on
port 55433.  The source may be a terminal or controlled in-flight rehearsal
database, but neither this script nor its commands can target arena_test.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import asyncpg
import httpx


SERVER = Path(__file__).resolve().parents[1]
ROOT = SERVER.parent
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"
BIN = ROOT / ".codex-tools" / "postgresql15" / "bin"
PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"
PORT = 55433
ROLE = "arena_raid_rehearsal"
EXPECTED_REVISION = "0034_canonical_raid_contribution_reward"
TABLES = (
    "raid_catalog_versions", "raid_boss_identities", "raid_boss_incarnations", "raid_canonical_rooms",
    "raid_combat_linkages", "raid_contribution_snapshots", "raid_reward_settlements",
    "raid_settlement_effects", "raid_outbox", "raid_lifecycle_leases", "combat_v2_battles",
    "combat_v2_battle_events", "combat_v2_battle_checkpoints", "combat_v2_replay_manifests", "item_ownership",
)
FLAGS = ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_ADMIN_ENABLED", "RAID_WORKER_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED", "RAID_COMBAT_BRIDGE_WORKER_ENABLED", "RAID_SETTLEMENT_ENABLED", "RAID_SETTLEMENT_WORKER_ENABLED", "RAID_OUTBOX_WORKER_ENABLED", "RAID_V2_DRAIN_ONLY_MODE")


def _exe(name: str) -> str:
    return str(BIN / f"{name}.exe")


def _guard(database: str) -> None:
    if not (database.startswith("arena_raid_") and database.endswith("_test")):
        raise SystemExit(f"Phase 2H restore guard rejected database {database!r}")


def _url(database: str) -> str:
    _guard(database)
    return f"postgresql+asyncpg://{ROLE}:phase2h-local-trust@127.0.0.1:{PORT}/{database}"


def _environment(database: str) -> dict[str, str]:
    value = _url(database)
    env = os.environ.copy()
    env.update({"APP_ENV": "testing", "DATABASE_URL": value, "ARENA_TEST_DATABASE_URL": value, "JWT_SECRET_KEY": "arena-test-only-jwt-secret-not-for-deployment", "REDIS_URL": "", "RUN_ALEMBIC_ON_STARTUP": "false"})
    env.update({flag: "false" for flag in FLAGS})
    return env


def _run(command: list[str], env: dict[str, str], timeout: int = 300) -> dict[str, object]:
    finished = subprocess.run(command, cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {"command": command, "returncode": finished.returncode, "stdout_line_count": len(finished.stdout.splitlines()), "stdout": finished.stdout[-3000:], "stderr": finished.stderr[-3000:]}


async def _summary(database: str) -> dict[str, object]:
    conn = await asyncpg.connect(_url(database).replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        identity = await conn.fetchrow("select current_database() as database, current_user as role, inet_server_port() as port, version() as version")
        revision = await conn.fetchval("select version_num from alembic_version limit 1")
        rows = {}
        for table in TABLES:
            result = await conn.fetchrow(f"select count(*)::bigint as count, md5(coalesce(string_agg(to_jsonb(value)::text, E'\\n' order by to_jsonb(value)::text), '')) as digest from \"{table}\" value")
            rows[table] = {"count": int(result["count"]), "digest": result["digest"]}
        return {"identity": dict(identity), "revision": str(revision), "tables": rows}
    finally:
        await conn.close()


async def _create_destination(destination: str) -> None:
    _guard(destination)
    admin = await asyncpg.connect(host="127.0.0.1", port=PORT, user="raid_rehearsal_admin", database="postgres")
    try:
        existing = await admin.fetchval("select 1 from pg_database where datname=$1", destination)
        if existing:
            raise RuntimeError(f"Refusing to overwrite existing destination clone: {destination}")
        await admin.execute(f"create database {destination} owner {ROLE}")
    finally:
        await admin.close()
    admin = await asyncpg.connect(host="127.0.0.1", port=PORT, user="raid_rehearsal_admin", database=destination)
    try:
        await admin.execute(f"grant usage, create on schema public to {ROLE}")
    finally:
        await admin.close()


async def _drop_destination(destination: str) -> None:
    """Drop only an explicitly named guarded failed clone for a rerun."""
    _guard(destination)
    admin = await asyncpg.connect(host="127.0.0.1", port=PORT, user="raid_rehearsal_admin", database="postgres")
    try:
        owner = await admin.fetchval("select pg_get_userbyid(datdba) from pg_database where datname=$1", destination)
        if owner is None:
            return
        if owner != ROLE:
            raise RuntimeError(f"refusing to drop destination with unexpected owner: {owner}")
        await admin.execute(f"drop database {destination}")
    finally:
        await admin.close()


async def _probe(database: str, label: str) -> dict[str, object]:
    import socket
    with socket.socket() as socket_handle:
        socket_handle.bind(("127.0.0.1", 0))
        port = int(socket_handle.getsockname()[1])
    log = RESULTS / f"{label}-uvicorn.log"
    process = subprocess.Popen([str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], cwd=SERVER, env=_environment(database), stdout=log.open("w", encoding="utf-8"), stderr=subprocess.STDOUT)
    response_rows = {}
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            for _ in range(80):
                try:
                    result = await client.get(f"http://127.0.0.1:{port}/health/ready")
                    if result.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.25)
            for path in ("/health/live", "/health/ready", "/raid-v2/catalog"):
                result = await client.get(f"http://127.0.0.1:{port}{path}")
                response_rows[path] = {"status_code": result.status_code, "body_prefix": result.text[:300]}
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
    # Uvicorn on Windows may report a non-zero code after ``terminate`` even
    # though every readiness probe succeeded.  This harness deliberately
    # requested that termination, so keep the observed code as evidence but
    # do not mistake it for an application-readiness failure.
    return {
        "pid": process.pid,
        "exit_code": process.returncode,
        "shutdown_requested_by_harness": True,
        "responses": response_rows,
        "log": str(log),
    }


def _reconcile(database: str, output: Path) -> dict[str, object]:
    result = _run([str(PYTHON), "scripts/raid_readonly_reconciliation.py", "--output", str(output)], _environment(database), timeout=120)
    result["payload"] = json.loads(output.read_text(encoding="utf-8")) if output.exists() else None
    return result


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--destination", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--reset-destination", action="store_true", help="drop only the guarded destination clone before restore")
    args = parser.parse_args()
    _guard(args.source); _guard(args.destination)
    if args.source == args.destination:
        raise SystemExit("source and destination must differ")
    if args.reset_destination:
        await _drop_destination(args.destination)
    RESULTS.mkdir(parents=True, exist_ok=True)
    print(f"phase2h restore stage: fingerprint {args.source}", flush=True)
    source_before = await _summary(args.source)
    dump = RESULTS / f"{args.label}.dump"
    backup = _run([_exe("pg_dump"), "--host=127.0.0.1", f"--port={PORT}", f"--username={ROLE}", "--no-owner", "--no-privileges", "--format=custom", "--file", str(dump), args.source], os.environ.copy())
    archive = _run([_exe("pg_restore"), "--list", str(dump)], os.environ.copy(), timeout=120)
    if backup["returncode"] or archive["returncode"]:
        raise RuntimeError("backup/archive inspection failed")
    print(f"phase2h restore stage: create isolated destination {args.destination}", flush=True)
    await _create_destination(args.destination)
    print("phase2h restore stage: pg_restore", flush=True)
    restore = _run([_exe("pg_restore"), "--host=127.0.0.1", f"--port={PORT}", f"--username={ROLE}", "--no-owner", "--no-privileges", "--exit-on-error", "--dbname", args.destination, str(dump)], os.environ.copy())
    if restore["returncode"]:
        raise RuntimeError(f"pg_restore failed: {restore['stderr']}")
    print("phase2h restore stage: fingerprint, readiness, reconciliation", flush=True)
    destination_after = await _summary(args.destination)
    alembic = _run([str(PYTHON), "-m", "alembic", "-c", "alembic.ini", "current"], _environment(args.destination), timeout=120)
    probe = await _probe(args.destination, args.label)
    reconciliation = _reconcile(args.destination, RESULTS / f"{args.label}-reconciliation.json")
    source_after = await _summary(args.source)
    equal = source_before["revision"] == destination_after["revision"] and source_before["tables"] == destination_after["tables"]
    passed = source_before == source_after and equal and destination_after["revision"] == EXPECTED_REVISION and not backup["returncode"] and not restore["returncode"] and not alembic["returncode"] and all(row["status_code"] == 200 for row in probe["responses"].values()) and reconciliation.get("payload", {}).get("unexplained_conflicts") == 0
    evidence = {"generated_at_utc": datetime.now(timezone.utc).isoformat(), "source": source_before, "source_after": source_after, "destination": destination_after, "source_unchanged": source_before == source_after, "durable_identity_equal": equal, "backup": {**backup, "path": str(dump), "bytes": dump.stat().st_size, "archive_entries": archive["stdout_line_count"]}, "restore": restore, "alembic": alembic, "fresh_application": probe, "reconciliation": reconciliation.get("payload"), "passed": passed}
    output = RESULTS / f"{args.label}-evidence.json"
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
