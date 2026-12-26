"""Run fresh interpreter checks for the auction cutover."""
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
        db_name = str((await db.execute(text("select current_database()"))).scalar())
        revision = str((await db.execute(text("select version_num from alembic_version"))).scalar())
        tables = (await db.execute(text("select to_regclass('auction_settlements'), to_regclass('auction_outbox')"))).one()
    paths = app.openapi()["paths"]
    return {
        "database": db_name,
        "revision": revision,
        "settlement_table": tables[0] is not None,
        "outbox_table": tables[1] is not None,
        "canonical_path": "/auctions/" in paths,
        "settlement_path": "/auctions/{auction_id}/settlement" in paths,
        "reconciliation_path": "/auctions/reconciliation" in paths,
    }


if __name__ == "__main__":
    if "--child" in sys.argv:
        print(json.dumps(asyncio.run(child()), sort_keys=True))
        raise SystemExit(0)
    results = []
    for index in range(20):
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--child"],
            cwd=str(ROOT), capture_output=True, text=True,
        )
        results.append({
            "process": index + 1,
            "returncode": proc.returncode,
            "result": json.loads(proc.stdout.strip()) if proc.returncode == 0 else {"stderr": proc.stderr[-1000:]},
        })
    summary = {
        "processes": len(results),
        "passed": sum(1 for row in results if row["returncode"] == 0),
        "all_contracts_match": all(
            row["returncode"] == 0 and row["result"].get("database", "").endswith("_test")
            and row["result"].get("revision") == "0031_crafting_operational_hardening"
            and row["result"].get("settlement_table") and row["result"].get("outbox_table")
            and row["result"].get("canonical_path") and row["result"].get("settlement_path")
            and row["result"].get("reconciliation_path")
            for row in results
        ),
        "results": results,
    }
    destination = Path(sys.argv[1] if len(sys.argv) > 1 else "test-results/auction-settlement/fresh-process-summary.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    print(destination)
