"""Read-only legacy ownership audit for the isolated PostgreSQL database.

The command is intentionally independent of the application session so it can
run before the ownership migration and produce evidence operators can review.
It refuses non-test databases and never mutates schema or rows.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


OUT = Path(__file__).resolve().parents[1] / "test-results" / "item-ownership" / "legacy-audit.json"


CHECKS = {
    "item_without_user_owner": "SELECT id FROM item_instances WHERE owner_user_id IS NULL",
    "item_in_multiple_stash_rows": "SELECT user_id,item_id,count(*) AS count FROM stash GROUP BY user_id,item_id HAVING count(*) > 1",
    "item_in_multiple_stash_cells": "SELECT item_instance_id,count(*) AS count FROM inventory_slots WHERE item_instance_id IS NOT NULL GROUP BY item_instance_id HAVING count(*) > 1",
    "item_equipped_multiple_times": "SELECT item_instance_id,count(*) AS count FROM equipment WHERE item_instance_id IS NOT NULL GROUP BY item_instance_id HAVING count(*) > 1",
    "item_both_equipped_and_stored": "SELECT DISTINCT e.item_instance_id FROM equipment e JOIN inventory_slots s ON s.item_instance_id=e.item_instance_id WHERE e.item_instance_id IS NOT NULL",
    "item_linked_to_multiple_heroes": "SELECT item_instance_id,count(DISTINCT hero_id) AS count FROM equipment WHERE item_instance_id IS NOT NULL GROUP BY item_instance_id HAVING count(DISTINCT hero_id)>1",
    "cross_user_equipment": "SELECT e.item_instance_id,e.hero_id,i.owner_user_id,h.owner_id FROM equipment e JOIN item_instances i ON i.id=e.item_instance_id JOIN heroes h ON h.id=e.hero_id WHERE e.item_instance_id IS NOT NULL AND i.owner_user_id<>h.owner_id",
    "duplicate_grid_coordinates": "SELECT user_id,slot_index,count(*) AS count FROM inventory_slots GROUP BY user_id,slot_index HAVING count(*)>1",
    "out_of_bounds_grid_positions": "SELECT id,user_id,slot_index FROM inventory_slots WHERE slot_index<0 OR slot_index>=100",
    "active_auction_and_warehouse": "SELECT a.id,a.item_instance_id FROM auctions a JOIN inventory_slots s ON s.item_instance_id=a.item_instance_id WHERE a.item_instance_id IS NOT NULL AND a.status='active'",
    "active_auction_and_equipment": "SELECT a.id,a.item_instance_id FROM auctions a JOIN equipment e ON e.item_instance_id=a.item_instance_id WHERE a.item_instance_id IS NOT NULL AND a.status='active'",
    "completed_auction_still_active_link": "SELECT a.id,a.item_instance_id FROM auctions a WHERE a.item_instance_id IS NOT NULL AND a.status<>'active' AND EXISTS (SELECT 1 FROM inventory_slots s WHERE s.item_instance_id=a.item_instance_id OR EXISTS (SELECT 1 FROM equipment e WHERE e.item_instance_id=a.item_instance_id))",
    "consumed_deleted_item_still_active": "SELECT id FROM item_instances WHERE stack_qty<=0",
    "dangling_equipment_instance_fk": "SELECT e.id,e.item_instance_id FROM equipment e LEFT JOIN item_instances i ON i.id=e.item_instance_id WHERE e.item_instance_id IS NOT NULL AND i.id IS NULL",
    "dangling_inventory_instance_fk": "SELECT s.id,s.item_instance_id FROM inventory_slots s LEFT JOIN item_instances i ON i.id=s.item_instance_id WHERE s.item_instance_id IS NOT NULL AND i.id IS NULL",
    "duplicate_item_ids": "SELECT id,count(*) AS count FROM item_instances GROUP BY id HAVING count(*)>1",
}


async def main() -> None:
    url = os.environ.get("ARENA_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
    if "_test" not in url.split("/")[-1].split("?")[0]:
        raise SystemExit("Refusing ownership audit: database URL is not a _test database")
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            database = str(await conn.scalar(text("SELECT current_database()")))
            if "_test" not in database:
                raise SystemExit(f"Refusing ownership audit for database {database!r}")
            table_counts = {}
            for table in ("item_instances", "inventory_slots", "equipment", "auctions", "auction_lots", "craft_queue", "crafted_items", "stash", "heroes", "users", "items"):
                table_counts[table] = int(await conn.scalar(text(f"SELECT count(*) FROM {table}")))
            conflicts = {}
            for name, query in CHECKS.items():
                rows = (await conn.execute(text(query))).mappings().all()
                conflicts[name] = {"count": len(rows), "rows": [dict(row) for row in rows[:100]]}
    finally:
        await engine.dispose()

    classifications = {}
    for name, value in conflicts.items():
        count = value["count"]
        if count == 0:
            classifications[name] = "none"
        elif name in {"item_in_multiple_stash_cells", "item_equipped_multiple_times", "item_both_equipped_and_stored", "cross_user_equipment", "active_auction_and_warehouse", "active_auction_and_equipment", "dangling_equipment_instance_fk", "dangling_inventory_instance_fk"}:
            classifications[name] = "quarantine_required"
        elif name in {"duplicate_grid_coordinates", "out_of_bounds_grid_positions", "item_without_user_owner"}:
            classifications[name] = "migration_blocker"
        else:
            classifications[name] = "deterministically_resolvable"

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database": database,
        "database_guard": "PASS",
        "scope": "read_only_pre_migration_legacy_ownership_audit",
        "table_counts": table_counts,
        "conflicts": conflicts,
        "classifications": classifications,
        "policy": {
            "ambiguous_live_locations": "preserve all legacy rows and project the instance as QUARANTINED",
            "stash_aggregates": "materialize into ItemInstance rows during 0028 while retaining zeroed legacy rows",
            "economically_meaningful_conflicts": "never silently choose a winner",
        },
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"database": database, "output": str(OUT), "conflict_counts": {k: v["count"] for k, v in conflicts.items()}}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
