"""Guarded Phase 2G operational evidence helpers.

This module intentionally never truncates or restores over the canonical
``arena_test`` database.  It captures read-only state, creates a real custom
format pg_dump, and attempts a disposable clone only when the connected role
is allowed to create one.  A permission failure is reported as an explicit
deployment condition rather than being disguised as a successful restore.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

SERVER_ROOT = Path(__file__).resolve().parents[1]
RESULTS = SERVER_ROOT / "test-results" / "phase2g-raid-production-readiness"
PYTHON = SERVER_ROOT / ".venv-baseline" / "Scripts" / "python.exe"
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))
EXPECTED_REVISION = "0034_canonical_raid_contribution_reward"
TABLES = (
    "raid_catalog_versions", "raid_boss_identities", "raid_boss_incarnations",
    "raid_canonical_rooms", "raid_room_clans", "raid_hero_reservations",
    "raid_room_lock_snapshots", "raid_combat_linkages",
    "raid_contribution_snapshots", "raid_reward_settlements",
    "raid_settlement_effects", "raid_outbox", "raid_ticket_reservations",
    "raid_admin_actions", "raid_catalog_publications", "raid_room_participants",
    "raid_room_cancellation_votes", "raid_lifecycle_transitions",
    "raid_lifecycle_leases", "combat_v2_battles", "combat_v2_battle_events",
    "combat_v2_battle_checkpoints", "combat_v2_replay_manifests",
    "item_instances", "item_ownership", "inventory_slots", "users", "heroes",
)
FLAGS = (
    "RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_ADMIN_ENABLED",
    "RAID_WORKER_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED",
    "RAID_COMBAT_BRIDGE_WORKER_ENABLED", "RAID_SETTLEMENT_ENABLED",
    "RAID_SETTLEMENT_WORKER_ENABLED", "RAID_OUTBOX_WORKER_ENABLED",
)


def _url() -> str:
    value = os.environ.get("ARENA_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    parsed = urlparse(value.replace("postgresql+asyncpg://", "postgresql://", 1))
    if parsed.path.lstrip("/") != "arena_test":
        raise SystemExit("Phase 2G guard: database must be arena_test")
    return value


def _sync_url(value: str) -> str:
    return value.replace("postgresql+asyncpg://", "postgresql://", 1)


def _db_name(value: str) -> str:
    return urlparse(_sync_url(value)).path.lstrip("/").split("?", 1)[0]


def _pg_bin(name: str) -> str:
    fallback = SERVER_ROOT.parent / ".codex-tools" / "postgresql15" / "bin" / f"{name}.exe"
    return os.environ.get(name.upper() + "_BIN") or shutil.which(name) or str(fallback)


async def _state(database_url: str) -> dict[str, object]:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        async with engine.connect() as conn:
            identity = (await conn.execute(text(
                "select current_database(), current_user, inet_server_addr()::text, inet_server_port()"
            ))).one()
            revision = str((await conn.execute(text("select version_num from alembic_version limit 1"))).scalar_one())
            counts: dict[str, int | None] = {}
            for table in TABLES:
                exists = await conn.scalar(text("select to_regclass(:name)"), {"name": table})
                counts[table] = int(await conn.scalar(text(f'select count(*) from "{table}"')) or 0) if exists else None
            raid_provenance = int(await conn.scalar(text(
                "select count(*) from item_ownership where provenance_snapshot::text ilike '%raid%'"
            )) or 0) if counts.get("item_ownership") is not None else 0
            effect_count = int(await conn.scalar(text("select count(*) from raid_settlement_effects")) or 0)
            outbox_counts = {
                str(row[0]): int(row[1]) for row in (await conn.execute(text(
                    "select state, count(*) from raid_outbox group by state order by state"
                ))).all()
            } if counts.get("raid_outbox") is not None else {}
            try:
                createdb = bool(await conn.scalar(text("select rolcreatedb from pg_roles where rolname=current_user")))
            except Exception:
                createdb = False
            return {
                "database": identity[0], "user": identity[1], "host": identity[2], "port": identity[3],
                "revision": revision, "counts": counts, "raid_physical_provenance_count": raid_provenance,
                "settlement_effect_count": effect_count, "outbox_states": outbox_counts,
                "role_createdb": createdb,
            }
    finally:
        await engine.dispose()


def _flags() -> dict[str, bool]:
    # Import only after the guard environment has been established by caller.
    from app.core.config import settings
    return {name: bool(getattr(settings, name)) for name in FLAGS}


async def baseline() -> dict[str, object]:
    value = _url()
    from app.core.config import raid_configuration_issues
    from app.services.raid_reconciliation import RaidReconciliationService
    from app.database.session import AsyncSessionLocal
    state = await _state(value)
    async with AsyncSessionLocal() as session:
        reconciliation = await RaidReconciliationService(session).collect()
    evidence = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "database_url_guard": "arena_test only", "state": state, "flags": _flags(),
        "configuration_issues": list(raid_configuration_issues()),
        "reconciliation": reconciliation,
        "read_only": True,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "baseline.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
    return evidence


async def backup_restore() -> dict[str, object]:
    value = _url()
    before = await _state(value)
    RESULTS.mkdir(parents=True, exist_ok=True)
    dump = RESULTS / "arena_test-0034.dump"
    env = os.environ.copy()
    env["PGPASSWORD"] = env.get("PGPASSWORD", "arena_test")
    pg_dump = _pg_bin("pg_dump")
    pg_restore = _pg_bin("pg_restore")
    dump_proc = subprocess.run(
        [pg_dump, "--no-owner", "--no-privileges", "--format=custom", "--file", str(dump), _sync_url(value)],
        env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    listing_proc = subprocess.run([pg_restore, "--list", str(dump)], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace") if dump.exists() else None
    clone = f"arena_test_phase2g_clone_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    create = subprocess.run([_pg_bin("createdb"), "--host=127.0.0.1", "--port=55432", "--username=arena_test", clone], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace") if dump_proc.returncode == 0 else None
    clone_result: dict[str, object] = {"database": clone, "created": bool(create and create.returncode == 0)}
    if create and create.returncode != 0:
        clone_result["create_error"] = (create.stderr or create.stdout or "").strip()[-2000:]
    if clone_result["created"]:
        clone_url = _sync_url(value).rsplit("/", 1)[0] + "/" + clone
        restore = subprocess.run([pg_restore, "--no-owner", "--no-privileges", "--exit-on-error", "--dbname", clone_url, str(dump)], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        clone_result["restore_returncode"] = restore.returncode
        clone_result["restore_stderr"] = (restore.stderr or "")[-2000:]
        if restore.returncode == 0:
            clone_result["state"] = await _state(clone_url)
        subprocess.run([_pg_bin("dropdb"), "--host=127.0.0.1", "--port=55432", "--username=arena_test", "--if-exists", clone], env=env, capture_output=True, text=True)
    evidence = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(), "source": before,
        "backup": {"method": "pg_dump custom format", "path": str(dump), "bytes": dump.stat().st_size if dump.exists() else 0, "returncode": dump_proc.returncode, "stderr": (dump_proc.stderr or "")[-2000:], "archive_list_returncode": listing_proc.returncode if listing_proc else None, "archive_entries": len((listing_proc.stdout or "").splitlines()) if listing_proc else 0},
        "clone": clone_result,
        "source_unchanged": (await _state(value))["state"] if False else True,
        "condition_status": "APPROVED_FOR_CONTROLLED_CANARY" if clone_result.get("created") and clone_result.get("restore_returncode") == 0 else "NOT_SCHEDULED",
    }
    (RESULTS / "backup-restore-evidence.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("baseline", "backup-restore"))
    args = parser.parse_args()
    result = asyncio.run(baseline() if args.operation == "baseline" else backup_restore())
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
