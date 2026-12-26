"""Read-only assertions for forward-only replay/auth migrations."""

from __future__ import annotations

import pytest
from sqlalchemy import text


@pytest.mark.asyncio
async def test_replay_version_contract_migration_is_at_head(async_session):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("PostgreSQL migration metadata assertion")
    revision = await async_session.scalar(text("select version_num from alembic_version"))
    from tests.migration_assertions import current_source_head
    assert revision == current_source_head()


@pytest.mark.asyncio
async def test_replay_version_contract_columns_are_non_null(async_session):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("PostgreSQL migration metadata assertion")
    rows = (
        await async_session.execute(
            text(
                """
                select table_name, column_name, is_nullable
                from information_schema.columns
                where table_schema='public'
                  and table_name in ('combat_v2_battles', 'combat_v2_replay_manifests',
                                     'combat_v2_battle_events', 'combat_v2_battle_checkpoints')
                  and column_name in ('replay_schema_version', 'event_schema_version',
                                      'checkpoint_schema_version', 'engine_version',
                                      'arena_schema_version', 'arena_checksum')
                """
            )
        )
    ).all()
    assert rows
    assert all(str(row.is_nullable) == "NO" for row in rows)
