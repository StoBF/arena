"""Read-only PostgreSQL crafting completion reconciliation audit."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


URL = os.environ.get("ARENA_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")


async def main() -> None:
    if not URL or "_test" not in URL.rsplit("/", 1)[-1].split("?", 1)[0]:
        raise SystemExit("Refusing crafting audit: database URL is not a _test database")
    engine = create_async_engine(URL)
    async with engine.connect() as conn:
        async def ids(sql: str) -> list[int]:
            return [int(v) for v in (await conn.execute(text(sql))).scalars().all()]

        active_missing = await ids("""
            SELECT q.id FROM craft_queue q
            WHERE q.status IN ('PENDING','IN_PROGRESS','COMPLETION_PENDING','FAILED_RETRYABLE')
              AND NOT EXISTS (SELECT 1 FROM craft_input_reservations r WHERE r.craft_job_id=q.id)
        """)
        reservation_without_job = await ids("""
            SELECT r.id FROM craft_input_reservations r
            LEFT JOIN craft_queue q ON q.id=r.craft_job_id
            WHERE q.id IS NULL OR q.status IN ('COMPLETED','CANCELLED','FAILED_TERMINAL','QUARANTINED') AND r.state='RESERVED'
        """)
        completed_missing_journal = await ids("""
            SELECT q.id FROM craft_queue q
            WHERE q.status='COMPLETED' AND NOT EXISTS (SELECT 1 FROM craft_completion_journal j WHERE j.craft_job_id=q.id)
        """)
        completed_missing_output = await ids("""
            SELECT q.id FROM craft_queue q
            WHERE q.status='COMPLETED' AND NOT EXISTS (SELECT 1 FROM craft_outputs o WHERE o.craft_job_id=q.id)
        """)
        output_without_completed = await ids("""
            SELECT o.id FROM craft_outputs o JOIN craft_queue q ON q.id=o.craft_job_id
            WHERE q.status <> 'COMPLETED'
        """)
        consumed_without_completion = await ids("""
            SELECT r.id FROM craft_input_reservations r
            JOIN craft_queue q ON q.id=r.craft_job_id
            WHERE r.state='CONSUMED' AND q.status <> 'COMPLETED'
        """)
        terminal_holding = await ids("""
            SELECT r.id FROM craft_input_reservations r
            JOIN craft_queue q ON q.id=r.craft_job_id
            WHERE r.state='RESERVED' AND q.status IN ('COMPLETED','CANCELLED','FAILED_TERMINAL','QUARANTINED')
        """)
        duplicate_active = [dict(row) for row in (await conn.execute(text("""
            SELECT reserved_item_instance_id AS item_instance_id, count(*) AS count
            FROM craft_input_reservations WHERE state='RESERVED'
            GROUP BY reserved_item_instance_id HAVING count(*) > 1
        """))).mappings().all()]
        crafted_legacy = int((await conn.execute(text("""
            SELECT count(*) FROM crafted_items WHERE output_item_instance_id IS NULL
        """))).scalar_one())
        negative_stack = await ids("SELECT id FROM item_instances WHERE stack_qty < 0")
        conflicts = []
        for code, values in {
            "ACTIVE_JOB_WITHOUT_RESERVATION": active_missing,
            "RESERVATION_WITHOUT_ACTIVE_JOB": reservation_without_job,
            "COMPLETED_JOB_WITHOUT_JOURNAL": completed_missing_journal,
            "COMPLETED_JOB_WITHOUT_OUTPUT": completed_missing_output,
            "OUTPUT_WITHOUT_COMPLETED_JOB": output_without_completed,
            "CONSUMED_INPUT_WITHOUT_COMPLETION": consumed_without_completion,
            "TERMINAL_JOB_HOLDING_RESERVATION": terminal_holding,
            "NEGATIVE_ITEM_STACK": negative_stack,
        }.items():
            conflicts.extend({"code": code, "id": int(value)} for value in values)
        result = {
            "database_scope": URL.rsplit("/", 1)[-1].split("?", 1)[0],
            "active_jobs": int((await conn.execute(text("SELECT count(*) FROM craft_queue WHERE status IN ('PENDING','IN_PROGRESS','COMPLETION_PENDING','FAILED_RETRYABLE')"))).scalar_one()),
            "reservation_rows": int((await conn.execute(text("SELECT count(*) FROM craft_input_reservations"))).scalar_one()),
            "output_rows": int((await conn.execute(text("SELECT count(*) FROM craft_outputs"))).scalar_one()),
            "completion_journals": int((await conn.execute(text("SELECT count(*) FROM craft_completion_journal"))).scalar_one()),
            "outbox_rows": int((await conn.execute(text("SELECT count(*) FROM craft_outbox"))).scalar_one()),
            "legacy_crafted_history_without_physical_output": crafted_legacy,
            "duplicate_active_input_groups": duplicate_active,
            "quarantined_conflicts": conflicts,
            "audit_interpretation": "Read-only audit; legacy crafted history without physical provenance is preserved and not guessed into a disenchant source.",
        }
    await engine.dispose()
    output = Path(ROOT) / "test-results" / "crafting-completion" / "legacy-audit.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
