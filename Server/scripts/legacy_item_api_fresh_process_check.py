"""Read-only fresh-process contract check for retired item APIs."""

import asyncio
import json
import os
import sys
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def main() -> None:
    url = os.environ.get(
        "ARENA_TEST_DATABASE_URL",
        "postgresql+asyncpg://arena_test:arena_test@127.0.0.1:55432/arena_test",
    )
    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = await asyncpg.connect(dsn)
    try:
        database = await conn.fetchval("SELECT current_database()")
        revision = await conn.fetchval("SELECT version_num FROM alembic_version")
    finally:
        await conn.close()

    from app.main import app

    schema = app.openapi()
    paths = schema["paths"]
    required = schema["components"]["schemas"]
    deprecated = {
        path: sorted(
            method
            for method, operation in operations.items()
            if operation.get("deprecated")
        )
        for path, operations in paths.items()
        if any(operation.get("deprecated") for operation in operations.values())
    }
    assert database == "arena_test", database
    assert revision == "0031_crafting_operational_hardening", revision
    assert paths["/inventory/move"]["post"]["requestBody"]
    assert set(required["InventoryMoveIn"]["required"]) >= {
        "item_instance_id",
        "expected_version",
    }
    assert set(required["EquipmentCreate"]["required"]) >= {
        "item_instance_id",
        "expected_version",
    }
    assert "inputs" in required["CraftStartIn"]["required"]
    print(
        json.dumps(
            {
                "database": database,
                "revision": revision,
                "paths": len(paths),
                "deprecated_paths": deprecated,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
