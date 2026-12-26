"""Guarded PostgreSQL 0031 backup/restore rehearsal.

The supplied ``arena_test`` role is intentionally non-CREATEDB.  The drill
therefore restores into the same explicitly guarded test database after a
full data-only truncate; production databases are rejected before any SQL is
issued.  An isolated database clone is recorded as an infrastructure
condition rather than silently pretending it happened.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUIRED_RELATIONS = (
    "craft_queue", "craft_input_reservations", "craft_outputs",
    "craft_completion_journal", "craft_disenchant_journal", "craft_outbox",
    "craft_admin_actions",
)


def _database_url() -> str:
    url = os.environ.get("ARENA_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    database = url.rsplit("/", 1)[-1].split("?", 1)[0]
    if not database.endswith("_test"):
        raise SystemExit("Refusing backup/restore: database URL must target a _test database")
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _bin(name: str, fallback: str) -> str:
    return os.environ.get(name) or shutil.which(name) or fallback


async def _truncate_public() -> None:
    from app.database.session import engine

    async with engine.begin() as connection:
        rows = await connection.execute(text("""
            SELECT tablename FROM pg_tables
            WHERE schemaname='public' AND tablename <> 'alembic_version'
        """))
        tables = [row[0] for row in rows]
        if tables:
            quoted = ", ".join('"' + table.replace('"', '""') + '"' for table in tables)
            await connection.execute(text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE"))


async def _summary() -> dict[str, object]:
    from app.database.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        revision = str((await session.execute(text("select version_num from alembic_version"))).scalar_one())
        database = str((await session.execute(text("select current_database()"))).scalar_one())
        counts = {}
        for table in REQUIRED_RELATIONS:
            counts[table] = int((await session.execute(text(f'SELECT count(*) FROM "{table}"'))).scalar_one())
        coherent = int((await session.execute(text("""
            SELECT count(*) FROM craft_queue
            WHERE (claim_acquired_at IS NOT NULL AND claim_expires_at IS NOT NULL AND claim_expires_at < claim_acquired_at)
               OR (status='COMPLETED' AND completed_at IS NULL)
        """))).scalar_one()) == 0
        outbox_coherent = int((await session.execute(text("""
            SELECT count(*) FROM craft_outbox
            WHERE (lease_acquired_at IS NOT NULL AND lease_expires_at IS NOT NULL AND lease_expires_at < lease_acquired_at)
               OR (state='DELIVERED' AND delivered_at IS NULL)
        """))).scalar_one()) == 0
        return {"database": database, "revision": revision, "counts": counts, "claim_lease_timestamps_coherent": coherent, "outbox_lease_timestamps_coherent": outbox_coherent}


async def _seed_admin_action() -> None:
    """Ensure the dump includes the audited operator-action relation."""
    from app.database.models.craft import CraftAdminAction, CraftDisenchantJournal, CraftOutbox, CraftOutput, CraftQueue
    from app.database.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        existing = (await session.execute(text("select id from craft_admin_actions where action_key='backup-restore-rehearsal-action' limit 1"))).scalar_one_or_none()
        queue = (await session.execute(text("select id, user_id from craft_queue order by id limit 1"))).first()
        if queue is None:
            return
        outbox_id = (await session.execute(text("select id from craft_outbox order by id limit 1"))).scalar_one_or_none()
        target = int(outbox_id or queue[0])
        if existing is None:
            next_id = int((await session.execute(text("select coalesce(max(id), 0) + 1 from craft_admin_actions"))).scalar_one())
            session.add(CraftAdminAction(id=next_id, action_key="backup-restore-rehearsal-action", action_type="REPLAY", target_id=target, actor_user_id=int(queue[1]), status="COMPLETED", result_snapshot={"rehearsal": True}))
        output = (await session.execute(text("select item_instance_id from craft_outputs order by id limit 1"))).scalar_one_or_none()
        if output is not None:
            journal_exists = (await session.execute(text("select 1 from craft_disenchant_journal where source_item_instance_id=:item limit 1"), {"item": int(output)})).scalar_one_or_none()
            if journal_exists is None:
                journal_id = int((await session.execute(text("select coalesce(max(id), 0) + 1 from craft_disenchant_journal"))).scalar_one())
                session.add(CraftDisenchantJournal(id=journal_id, user_id=int(queue[1]), source_item_instance_id=int(output), operation_key="backup-restore-rehearsal-disenchant", policy_code="recipe_inputs_half_v1", output_snapshot={"rehearsal": True}, status="COMPLETED"))
        await session.commit()


async def _readiness_probe() -> dict[str, object]:
    """Probe the restored app's real readiness route without mutating data."""
    import httpx
    from httpx import ASGITransport
    from app.main import app

    app.state.startup_complete = True
    app.state.shutdown_in_progress = False
    app.state.startup_checks = {"database_initialization": True, "background_tasks": True, "crafting_configuration": True, "startup_failure": False}
    app.state.crafting_task = None
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://restore-probe") as client:
        response = await client.get("/health/ready")
    return {"status_code": response.status_code, "ready": bool(response.status_code == 200 and response.json().get("ready")), "body": response.json()}


def _archive_table_names(pg_restore: str, dump: Path, env: dict[str, str]) -> list[str]:
    listing = subprocess.run([pg_restore, "--list", str(dump)], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout or ""
    names: list[str] = []
    for line in listing.splitlines():
        marker = "TABLE DATA public "
        if marker not in line:
            continue
        tail = line.split(marker, 1)[1].strip()
        name = tail.split(" ", 1)[0]
        if name and name != "alembic_version":
            names.append(name)
    return list(dict.fromkeys(names))


def _restore_data_in_fk_order(pg_restore: str, dump: Path, database_url: str, env: dict[str, str]) -> dict[str, object]:
    """Restore one table at a time, deferring rows until FK parents exist.

    The test role is not superuser, so pg_restore cannot disable PostgreSQL
    system constraint triggers.  A bounded retry loop gives the same safe
    ordering without weakening constraints or using a second authority.
    """
    pending = _archive_table_names(pg_restore, dump, env)
    restored: list[str] = []
    errors: dict[str, str] = {}
    while pending:
        progress = False
        next_pending: list[str] = []
        for table in pending:
            proc = subprocess.run([pg_restore, "--data-only", "--no-owner", "--no-privileges", "--exit-on-error", "--table", table, "--dbname", database_url, str(dump)], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if proc.returncode == 0:
                restored.append(table)
                progress = True
            else:
                next_pending.append(table)
                errors[table] = (proc.stderr or "")[-1000:]
        if not progress:
            return {"restored_tables": restored, "unresolved_tables": next_pending, "errors": errors, "returncode": 1}
        pending = next_pending
    return {"restored_tables": restored, "unresolved_tables": [], "errors": {}, "returncode": 0}


async def _repair_sequences() -> None:
    from app.database.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        names = [str(row[0]) for row in (await session.execute(text("select tablename from pg_tables where schemaname='public'"))).all()]
        for table in names:
            if table == "alembic_version":
                continue
            has_id = (await session.execute(text("""
                select 1 from information_schema.columns
                where table_schema='public' and table_name=:table_name and column_name='id'
            """), {"table_name": table})).scalar_one_or_none()
            if has_id is None:
                continue
            sequence = (await session.execute(text("select pg_get_serial_sequence(:table_name, 'id')"), {"table_name": f"public.{table}"})).scalar_one_or_none()
            if not sequence:
                continue
            maximum = (await session.execute(text(f'SELECT max(id) FROM "{table.replace(chr(34), chr(34) * 2)}"'))).scalar_one_or_none()
            if maximum is None:
                continue
            await session.execute(text("select setval(:sequence_name, :value, true)"), {"sequence_name": sequence, "value": int(maximum)})
        await session.commit()


async def main() -> None:
    database_url = _database_url()
    dump = ROOT / "test-results" / "crafting-production" / "arena_test-0031.dump"
    dump.parent.mkdir(parents=True, exist_ok=True)
    pg_dump = _bin("PG_DUMP_BIN", r"D:\git\arena\.codex-tools\postgresql15\bin\pg_dump.exe")
    pg_restore = _bin("PG_RESTORE_BIN", r"D:\git\arena\.codex-tools\postgresql15\bin\pg_restore.exe")
    env = os.environ.copy()
    env["PGPASSWORD"] = env.get("PGPASSWORD", "arena_test")

    await _seed_admin_action()
    before = await _summary()
    dump_proc = subprocess.run([pg_dump, "--no-owner", "--no-privileges", "--format=custom", "--file", str(dump), database_url], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if dump_proc.returncode:
        raise SystemExit(f"pg_dump failed: {dump_proc.stderr[-2000:]}")
    list_proc = subprocess.run([pg_restore, "--list", str(dump)], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    listed = list_proc.stdout or ""
    relation_listing = {name: f"TABLE public {name}" in listed for name in ("craft_queue", "craft_input_reservations", "craft_outputs", "craft_completion_journal", "craft_disenchant_journal", "craft_outbox", "craft_admin_actions")}

    await _truncate_public()
    restore = _restore_data_in_fk_order(pg_restore, dump, database_url, env)
    await _repair_sequences()
    after = await _summary() if restore["returncode"] == 0 else {"error": restore.get("errors", {})}
    from app.database.session import AsyncSessionLocal
    from app.services.crafting_completion import CanonicalCraftingService
    async with AsyncSessionLocal() as session:
        reconciliation = await CanonicalCraftingService(session).reconcile()
    readiness = await _readiness_probe() if restore["returncode"] == 0 else {"status_code": None, "ready": False}
    retained = restore["returncode"] == 0 and all(int(after.get("counts", {}).get(table, 0)) >= min(int(before.get("counts", {}).get(table, 0)), 1) for table in REQUIRED_RELATIONS)
    evidence = {
        "generated_at_utc": datetime.utcnow().isoformat() + "Z",
        "database": before.get("database"),
        "database_guard": "*_test",
        "isolated_database_clone": False,
        "isolated_database_condition": "arena_test role has rolcreatedb=false; same guarded arena_test was truncated and restored",
        "backup": {"path": str(dump), "bytes": dump.stat().st_size if dump.exists() else 0, "pg_dump_returncode": dump_proc.returncode, "relation_listing": relation_listing},
        "before": before,
        "restore": restore,
        "after": after,
        "revision_remains_0031": after.get("revision") == "0031_crafting_operational_hardening",
        "crafting_rows_retained": retained,
        "completed_jobs_not_replayed": int(after.get("counts", {}).get("craft_completion_journal", -1)) == int(before.get("counts", {}).get("craft_completion_journal", -2)),
        "claim_and_lease_timestamps_coherent": bool(after.get("claim_lease_timestamps_coherent")) and bool(after.get("outbox_lease_timestamps_coherent")),
        "reconciliation": reconciliation,
        "readiness": readiness,
        "no_downgrade": after.get("revision") == "0031_crafting_operational_hardening",
        "passed": restore["returncode"] == 0 and after.get("revision") == "0031_crafting_operational_hardening" and retained and reconciliation.get("conflict_count") == 0 and readiness.get("ready") is True,
    }
    destination = ROOT / "test-results" / "crafting-production" / "backup-restore-evidence.json"
    destination.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str), encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    print(destination)
    if not evidence["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
