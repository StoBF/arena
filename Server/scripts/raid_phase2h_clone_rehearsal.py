"""Provision an isolated PostgreSQL restore clone for the Phase 2H rehearsal.

The source is guarded strictly as ``arena_test``.  This script never issues a
destructive command against that database: it creates a new local PostgreSQL
15 cluster on loopback port 55433, gives its application role no CREATEDB or
superuser capability, and restores the source custom archive into the fixed
``arena_raid_restore_test`` database.  The cluster is deliberately retained
for the subsequent worker/fault/rollback rehearsals.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import asyncpg
import httpx


SERVER = Path(__file__).resolve().parents[1]
ROOT = SERVER.parent
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"
POSTGRES_BIN = ROOT / ".codex-tools" / "postgresql15" / "bin"
PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"
SOURCE_DATABASE = "arena_test"
CLONE_DATABASE = "arena_raid_restore_test"
CLONE_ROLE = "arena_raid_rehearsal"
CLUSTER_DIR = RESULTS / "postgresql15-cluster"
CLUSTER_PORT = 55433
EXPECTED_REVISION = "0034_canonical_raid_contribution_reward"
FLAGS = (
    "RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_ADMIN_ENABLED",
    "RAID_WORKER_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED",
    "RAID_COMBAT_BRIDGE_WORKER_ENABLED", "RAID_SETTLEMENT_ENABLED",
    "RAID_SETTLEMENT_WORKER_ENABLED", "RAID_OUTBOX_WORKER_ENABLED",
    "RAID_V2_DRAIN_ONLY_MODE",
)
IDENTITY_TABLES = (
    "raid_catalog_versions", "raid_boss_identities", "raid_boss_incarnations",
    "raid_canonical_rooms", "raid_room_clans", "raid_hero_reservations",
    "raid_room_lock_snapshots", "raid_combat_linkages",
    "raid_contribution_snapshots", "raid_reward_settlements",
    "raid_settlement_effects", "raid_outbox", "raid_ticket_reservations",
    "raid_lifecycle_leases", "combat_v2_battles", "combat_v2_battle_events",
    "combat_v2_battle_checkpoints", "combat_v2_replay_manifests",
    "item_instances", "item_ownership", "inventory_slots", "users", "heroes",
)


def _bin(name: str) -> str:
    candidate = POSTGRES_BIN / f"{name}.exe"
    return os.environ.get(f"RAID_PHASE2H_{name.upper()}_BIN") or shutil.which(name) or str(candidate)


def _source_url() -> str:
    value = os.environ.get("ARENA_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    parsed = urlparse(value.replace("postgresql+asyncpg://", "postgresql://", 1))
    if parsed.hostname != "127.0.0.1" or parsed.port != 55432 or parsed.path.lstrip("/") != SOURCE_DATABASE:
        raise SystemExit("Phase 2H source guard requires 127.0.0.1:55432/arena_test")
    return value


def _clone_url(password: str) -> str:
    return f"postgresql+asyncpg://{CLONE_ROLE}:{password}@127.0.0.1:{CLUSTER_PORT}/{CLONE_DATABASE}"


def _clone_guard() -> None:
    if not (CLONE_DATABASE.startswith("arena_raid_") and CLONE_DATABASE.endswith("_test")):
        raise SystemExit("Phase 2H destination guard rejected clone name")
    if CLUSTER_PORT == 55432:
        raise SystemExit("Phase 2H destination guard rejected source port")


def _environment(database_url: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "APP_ENV": "testing",
        "ARENA_TEST_DATABASE_URL": database_url,
        "DATABASE_URL": database_url,
        "JWT_SECRET_KEY": "arena-test-only-jwt-secret-not-for-deployment",
        "REDIS_URL": "",
        "RUN_ALEMBIC_ON_STARTUP": "false",
    })
    env.update({flag: "false" for flag in FLAGS})
    return env


async def _fingerprint(database_url: str) -> dict[str, object]:
    connection = await asyncpg.connect(database_url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        identity = await connection.fetchrow(
            "select current_database() as database, current_user as role, "
            "inet_server_addr()::text as host, inet_server_port() as port, version() as version"
        )
        revision = await connection.fetchval("select version_num from alembic_version limit 1")
        roles = await connection.fetchrow(
            "select rolcreatedb, rolsuper from pg_roles where rolname=current_user"
        )
        tables: dict[str, object] = {}
        for name in IDENTITY_TABLES:
            exists = await connection.fetchval("select to_regclass($1)", name)
            if not exists:
                tables[name] = {"exists": False, "count": None, "digest": None}
                continue
            row = await connection.fetchrow(
                f"select count(*)::bigint as count, "
                f"md5(coalesce(string_agg(to_jsonb(value)::text, E'\\n' order by to_jsonb(value)::text), '')) as digest "
                f"from \"{name}\" value"
            )
            tables[name] = {"exists": True, "count": int(row["count"]), "digest": row["digest"]}
        return {
            "identity": dict(identity),
            "revision": str(revision),
            "role_createdb": bool(roles["rolcreatedb"]),
            "role_superuser": bool(roles["rolsuper"]),
            "tables": tables,
        }
    finally:
        await connection.close()


def _run(command: list[str], *, env: dict[str, str], timeout: int = 120) -> dict[str, object]:
    completed = subprocess.run(command, cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {
        "command": command,
        "returncode": completed.returncode,
        "stdout_line_count": len((completed.stdout or "").splitlines()),
        "stdout": completed.stdout[-4000:],
        "stderr": completed.stderr[-4000:],
    }


def _cluster_status() -> int:
    return subprocess.run([_bin("pg_ctl"), "-D", str(CLUSTER_DIR), "status"], capture_output=True, text=True).returncode


def _initialise_cluster() -> dict[str, object]:
    if CLUSTER_DIR.exists():
        raise RuntimeError(f"Refusing to reuse or delete existing Phase 2H cluster: {CLUSTER_DIR}")
    CLUSTER_DIR.parent.mkdir(parents=True, exist_ok=True)
    init = _run(
        [_bin("initdb"), "-D", str(CLUSTER_DIR), "-U", "raid_rehearsal_admin", "--encoding=UTF8", "--auth-local=trust", "--auth-host=trust"],
        env=os.environ.copy(), timeout=120,
    )
    if init["returncode"] != 0:
        raise RuntimeError(f"initdb failed: {init['stderr']}")
    logfile = RESULTS / "postgresql15-cluster.log"
    start = _run(
        [_bin("pg_ctl"), "-D", str(CLUSTER_DIR), "-l", str(logfile), "-o", f"-p {CLUSTER_PORT} -h 127.0.0.1", "-w", "start"],
        env=os.environ.copy(), timeout=120,
    )
    if start["returncode"] != 0:
        raise RuntimeError(f"pg_ctl start failed: {start['stderr']}")
    return {"initdb": init, "start": start, "log": str(logfile)}


async def _create_clone(password: str) -> dict[str, object]:
    _clone_guard()
    admin = await asyncpg.connect(host="127.0.0.1", port=CLUSTER_PORT, user="raid_rehearsal_admin", database="postgres")
    try:
        exists = await admin.fetchval("select 1 from pg_roles where rolname=$1", CLONE_ROLE)
        if exists:
            role = await admin.fetchrow("select rolcreatedb, rolsuper, rolcreaterole from pg_roles where rolname=$1", CLONE_ROLE)
            if role["rolcreatedb"] or role["rolsuper"] or role["rolcreaterole"]:
                raise RuntimeError(f"Clone application role is over-privileged: {CLONE_ROLE}")
        else:
            await admin.execute(f"create role {CLONE_ROLE} login password '{password}' nosuperuser nocreatedb nocreaterole noinherit")
        existing_db = await admin.fetchval("select 1 from pg_database where datname=$1", CLONE_DATABASE)
        if existing_db:
            owner = await admin.fetchval("select pg_get_userbyid(datdba) from pg_database where datname=$1", CLONE_DATABASE)
            if owner != CLONE_ROLE:
                raise RuntimeError(f"Clone database owner mismatch: {owner}")
        else:
            await admin.execute(f"create database {CLONE_DATABASE} owner {CLONE_ROLE}")
    finally:
        await admin.close()
    return {
        "creating_role": "raid_rehearsal_admin",
        "clone_owner": CLONE_ROLE,
        "clone_role_createdb": False,
        "clone_role_superuser": False,
        "destination_database": CLONE_DATABASE,
        "host": "127.0.0.1",
        "port": CLUSTER_PORT,
    }


async def _grant_clone_access() -> None:
    admin = await asyncpg.connect(host="127.0.0.1", port=CLUSTER_PORT, user="raid_rehearsal_admin", database=CLONE_DATABASE)
    try:
        # PostgreSQL 15's fresh public schema is not implicitly creatable by a
        # database owner.  Grant only the DDL capability needed to restore
        # this disposable clone; the normal source application role is never
        # changed.
        await admin.execute(f"grant usage, create on schema public to {CLONE_ROLE}")
        await admin.execute(f"grant all privileges on all tables in schema public to {CLONE_ROLE}")
        await admin.execute(f"grant all privileges on all sequences in schema public to {CLONE_ROLE}")
    finally:
        await admin.close()


async def _reset_failed_clone() -> None:
    """Drop only the explicitly guarded, failed disposable destination."""
    _clone_guard()
    admin = await asyncpg.connect(host="127.0.0.1", port=CLUSTER_PORT, user="raid_rehearsal_admin", database="postgres")
    try:
        owner = await admin.fetchval("select pg_get_userbyid(datdba) from pg_database where datname=$1", CLONE_DATABASE)
        if owner is None:
            return
        if owner != CLONE_ROLE:
            raise RuntimeError(f"Refusing to drop clone with unexpected owner: {owner}")
        await admin.execute(f"drop database {CLONE_DATABASE}")
    finally:
        await admin.close()


async def _http_probe(database_url: str) -> dict[str, object]:
    env = _environment(database_url)
    log = RESULTS / "clone-uvicorn.log"
    process = subprocess.Popen(
        [str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "55434"],
        cwd=SERVER, env=env, stdout=log.open("w", encoding="utf-8"), stderr=subprocess.STDOUT,
    )
    responses: dict[str, object] = {}
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            for _ in range(30):
                try:
                    ready = await client.get("http://127.0.0.1:55434/health/ready")
                    if ready.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.25)
            for path in ("/health/live", "/health/ready", "/raid-v2/catalog", "/health/metrics"):
                response = await client.get(f"http://127.0.0.1:55434{path}")
                responses[path] = {"status_code": response.status_code, "body_prefix": response.text[:500]}
    finally:
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
    return {"pid": process.pid, "exit_code": process.returncode, "responses": responses, "log": str(log)}


def _reconciliation(database_url: str, output: Path) -> dict[str, object]:
    result = _run([str(PYTHON), "scripts/raid_readonly_reconciliation.py", "--output", str(output)], env=_environment(database_url), timeout=120)
    if output.exists():
        result["payload"] = json.loads(output.read_text(encoding="utf-8"))
    return result


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume-isolated-cluster", action="store_true", help="resume only the isolated Phase 2H cluster after a previous outer command timeout")
    parser.add_argument("--reset-failed-clone", action="store_true", help="drop and recreate only the guarded failed destination clone before restore")
    args = parser.parse_args()
    source_url = _source_url()
    _clone_guard()
    RESULTS.mkdir(parents=True, exist_ok=True)
    print("phase2h clone stage: source fingerprint", flush=True)
    source_before = await _fingerprint(source_url)
    if source_before["identity"]["database"] != SOURCE_DATABASE:
        raise RuntimeError("source database identity changed after guard")
    source_reconciliation = _reconciliation(source_url, RESULTS / "source-pre-restore-reconciliation.json")
    if source_reconciliation["returncode"] != 0:
        raise RuntimeError("source reconciliation failed")
    print("phase2h clone stage: source backup", flush=True)
    dump = RESULTS / "arena_test-phase2h-0034.dump"
    dump_environment = os.environ.copy()
    dump_environment["PGPASSWORD"] = urlparse(source_url.replace("postgresql+asyncpg://", "postgresql://", 1)).password or ""
    backup = _run([_bin("pg_dump"), "--no-owner", "--no-privileges", "--format=custom", "--file", str(dump), source_url.replace("postgresql+asyncpg://", "postgresql://", 1)], env=dump_environment, timeout=300)
    if backup["returncode"] != 0:
        raise RuntimeError(f"pg_dump failed: {backup['stderr']}")
    archive = _run([_bin("pg_restore"), "--list", str(dump)], env=dump_environment, timeout=120)
    if archive["returncode"] != 0:
        raise RuntimeError(f"pg_restore --list failed: {archive['stderr']}")
    if CLUSTER_DIR.exists():
        if not args.resume_isolated_cluster:
            raise RuntimeError(f"Refusing to reuse isolated cluster without explicit resume: {CLUSTER_DIR}")
        if _cluster_status() != 0:
            raise RuntimeError("Phase 2H isolated cluster exists but is not running")
        cluster = {"resumed": True, "log": str(RESULTS / "postgresql15-cluster.log")}
    else:
        print("phase2h clone stage: isolated cluster initialization", flush=True)
        cluster = _initialise_cluster()
    clone_password = os.environ.get("RAID_PHASE2H_CLONE_PASSWORD") or secrets.token_urlsafe(24)
    if args.reset_failed_clone:
        print("phase2h clone stage: guarded failed-clone reset", flush=True)
        await _reset_failed_clone()
    print("phase2h clone stage: clone role/database provisioning", flush=True)
    provisioning = await _create_clone(clone_password)
    await _grant_clone_access()
    print("phase2h clone stage: pg_restore", flush=True)
    restore = _run(
        [_bin("pg_restore"), "--no-owner", "--no-privileges", "--exit-on-error", "--dbname", f"postgresql://{CLONE_ROLE}@127.0.0.1:{CLUSTER_PORT}/{CLONE_DATABASE}", str(dump)],
        env=os.environ.copy(), timeout=300,
    )
    if restore["returncode"] != 0:
        raise RuntimeError(f"pg_restore failed: {restore['stderr']}")
    clone_url = _clone_url(clone_password)
    print("phase2h clone stage: clone fingerprint and Alembic", flush=True)
    clone_after = await _fingerprint(clone_url)
    if clone_after["identity"]["database"] != CLONE_DATABASE:
        raise RuntimeError("destination database identity mismatch")
    alembic = _run([str(PYTHON), "-m", "alembic", "-c", "alembic.ini", "current"], env=_environment(clone_url), timeout=120)
    print("phase2h clone stage: fresh application readiness", flush=True)
    http = await _http_probe(clone_url)
    print("phase2h clone stage: reconciliation and source comparison", flush=True)
    clone_reconciliation = _reconciliation(clone_url, RESULTS / "clone-post-restore-reconciliation.json")
    source_after = await _fingerprint(source_url)
    source_unchanged = source_before == source_after
    identity_equal = source_before["revision"] == clone_after["revision"] and source_before["tables"] == clone_after["tables"]
    evidence = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": source_before,
        "source_after": source_after,
        "source_unchanged": source_unchanged,
        "source_guard": "127.0.0.1:55432/arena_test",
        "destination_guard": f"127.0.0.1:{CLUSTER_PORT}/{CLONE_DATABASE}",
        "cluster": cluster,
        "provisioning": provisioning,
        "backup": {**backup, "path": str(dump), "bytes": dump.stat().st_size, "archive_entries": archive["stdout_line_count"]},
        "restore": restore,
        "clone": clone_after,
        "source_clone_durable_identity_equal": identity_equal,
        "alembic": alembic,
        "http": http,
        "source_reconciliation": source_reconciliation.get("payload"),
        "clone_reconciliation": clone_reconciliation.get("payload"),
        "representative_canonical_rows": {
            "note": "The source contains no canonical Raid rows; controlled terminal and in-flight rows are created only in the isolated clone during subsequent Phase 2H drills.",
            "rooms": clone_after["tables"]["raid_canonical_rooms"]["count"],
            "linkages": clone_after["tables"]["raid_combat_linkages"]["count"],
            "contributions": clone_after["tables"]["raid_contribution_snapshots"]["count"],
            "settlements": clone_after["tables"]["raid_reward_settlements"]["count"],
            "effects": clone_after["tables"]["raid_settlement_effects"]["count"],
            "outbox": clone_after["tables"]["raid_outbox"]["count"],
        },
        "passed": (
            source_unchanged and identity_equal and clone_after["revision"] == EXPECTED_REVISION
            and backup["returncode"] == 0 and restore["returncode"] == 0
            and alembic["returncode"] == 0 and all(item["status_code"] == 200 for item in http["responses"].values())
            and clone_reconciliation.get("payload", {}).get("unexplained_conflicts") == 0
        ),
    }
    destination = RESULTS / "restore-clone-evidence.json"
    destination.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if evidence["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
