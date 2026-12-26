"""Run 20 fresh interpreter checks for the crafting completion contract."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import sys

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def child() -> dict:
    from app.database.session import AsyncSessionLocal
    from app.main import app

    async with AsyncSessionLocal() as db:
        database = str((await db.execute(text("select current_database()"))).scalar())
        revision = str((await db.execute(text("select version_num from alembic_version"))).scalar())
        tables = (await db.execute(text("""
            select to_regclass('craft_input_reservations'), to_regclass('craft_outputs'),
                   to_regclass('craft_completion_journal'), to_regclass('craft_disenchant_journal'),
                   to_regclass('craft_outbox'), to_regclass('craft_admin_actions')
        """))).one()
        columns = {str(row[0]) for row in (await db.execute(text("""
            select column_name from information_schema.columns
            where table_name='craft_queue' and column_name in ('next_attempt_at','max_attempts','failure_history','claim_expires_at')
        """))).all()}
    paths = app.openapi()["paths"]
    schema = app.openapi()["components"]["schemas"]["CraftStartIn"]["properties"]
    return {
        "database": database,
        "revision": revision,
        "reservation_table": tables[0] is not None,
        "output_table": tables[1] is not None,
        "completion_journal_table": tables[2] is not None,
        "disenchant_table": tables[3] is not None,
        "outbox_table": tables[4] is not None,
        "admin_actions_table": tables[5] is not None,
        "retry_columns": columns == {"next_attempt_at", "max_attempts", "failure_history", "claim_expires_at"},
        "canonical_paths": all(path in paths for path in ("/craft/start", "/craft/finish", "/craft/retry", "/craft/cancel", "/craft/disenchant")),
        "reconciliation_path": "/craft/reconciliation" in paths,
        "physical_inputs_schema": "inputs" in schema,
    }


if __name__ == "__main__":
    if "--child" in sys.argv:
        print(json.dumps(asyncio.run(child()), sort_keys=True))
        raise SystemExit(0)
    results = []
    for index in range(20):
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--child"], cwd=str(ROOT), capture_output=True, text=True)
        results.append({"process": index + 1, "returncode": proc.returncode, "result": json.loads(proc.stdout.strip()) if proc.returncode == 0 else {"stderr": proc.stderr[-1000:]}})
    summary = {
        "processes": len(results),
        "passed": sum(1 for row in results if row["returncode"] == 0),
        "all_contracts_match": all(
            row["returncode"] == 0 and row["result"].get("database", "").endswith("_test")
            and row["result"].get("revision") == "0031_crafting_operational_hardening"
            and all(row["result"].get(key) for key in ("reservation_table", "output_table", "completion_journal_table", "disenchant_table", "outbox_table", "admin_actions_table", "retry_columns", "canonical_paths", "reconciliation_path", "physical_inputs_schema"))
            for row in results
        ),
        "results": results,
    }
    destination = Path(sys.argv[1] if len(sys.argv) > 1 else "test-results/crafting-completion/fresh-process-summary.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    print(destination)
