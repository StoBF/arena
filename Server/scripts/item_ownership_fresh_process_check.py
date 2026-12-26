"""Read-only fresh-process check for the canonical item ownership gate."""

import asyncio
import json
import os

import asyncpg


async def main() -> None:
    url = os.environ.get(
        "ARENA_TEST_DATABASE_URL",
        "postgresql+asyncpg://arena_test:arena_test@127.0.0.1:55432/arena_test",
    )
    # asyncpg uses the PostgreSQL URL form (without the SQLAlchemy driver).
    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = await asyncpg.connect(dsn)
    try:
        database = await conn.fetchval("SELECT current_database()")
        revision = await conn.fetchval("SELECT version_num FROM alembic_version")
        table_exists = await conn.fetchval(
            "SELECT to_regclass('public.item_ownership') IS NOT NULL"
        )
        unique_indexes = await conn.fetchval(
            """SELECT count(*) FROM pg_indexes
               WHERE schemaname='public' AND tablename='item_ownership'
                 AND indexname IN (
                   'uq_item_ownership_warehouse_cell',
                   'uq_item_ownership_equipment_slot',
                   'uq_item_ownership_active_auction_id',
                   'uq_item_ownership_active_auction_lot',
                   'uq_item_ownership_active_craft')"""
        )
        print(
            json.dumps(
                {
                    "database": database,
                    "revision": revision,
                    "item_ownership_table": bool(table_exists),
                    "canonical_unique_indexes": int(unique_indexes),
                },
                sort_keys=True,
            )
        )
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
