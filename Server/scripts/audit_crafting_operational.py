"""Read-only operational crafting reconciliation for a guarded PostgreSQL test DB."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


async def main() -> None:
    url = os.environ.get("ARENA_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    database = url.rsplit("/", 1)[-1].split("?", 1)[0]
    if not database.endswith("_test"):
        raise SystemExit("Refusing crafting audit: database URL must target a _test database")

    from app.database.session import AsyncSessionLocal, engine
    from app.services.crafting_completion import CanonicalCraftingService
    from app.services.crafting_metrics import snapshot

    async with AsyncSessionLocal() as session:
        database_name = str((await session.execute(text("select current_database()"))).scalar_one())
        revision = str((await session.execute(text("select version_num from alembic_version"))).scalar_one())
        result = await CanonicalCraftingService(session).reconcile()
        result.update({
            "database_scope": database_name,
            "alembic_revision": revision,
            "metrics_snapshot": snapshot(),
        })
    await engine.dispose()

    destination = ROOT / "test-results" / "crafting-operational" / "final-reconciliation.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, indent=2, sort_keys=True, default=str), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    print(destination)


if __name__ == "__main__":
    asyncio.run(main())
