"""Read-only admission after the desktop's serialized database preparation."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.services.schema_version import application_alembic_head


def managed_startup() -> bool:
    return os.getenv("ARENA_CONTROL_MANAGED", "").strip().lower() in {"1", "true", "yes"}


async def verify_existing_database(engine, database_url: str) -> None:
    """Never create a missing SQLite file, database, table, seed or revision."""
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite":
        database = url.database
        if not database or database == ":memory:" or not Path(database).is_file():
            raise RuntimeError("CONTROL_DATABASE_MISSING: existing database required")
    expected = application_alembic_head()
    if expected is None:
        raise RuntimeError("CONTROL_SOURCE_REVISION_INVALID: a single Alembic head is required")

    async def probe():
        async with engine.connect() as connection:
            if connection.dialect.name == "postgresql":
                await connection.execute(text("SET TRANSACTION READ ONLY"))
                await connection.execute(text("SET LOCAL statement_timeout = '2000ms'"))
            await connection.execute(text("SELECT 1"))
            revisions = list((await connection.execute(text("SELECT version_num FROM alembic_version LIMIT 2"))).scalars())
            if revisions != [expected]:
                raise RuntimeError("CONTROL_SCHEMA_MISMATCH: launcher database preparation is incomplete")

    await asyncio.wait_for(probe(), timeout=5.0)
