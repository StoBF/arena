import json
from pathlib import Path

import pytest
from sqlalchemy import text

from app.database.models.models import ItemOwnership


@pytest.mark.asyncio
async def test_ownership_migration_head_and_constraints(async_session):
    revision = (await async_session.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
    from tests.migration_assertions import current_source_head
    assert revision == current_source_head()
    table = (await async_session.execute(text("SELECT to_regclass('item_ownership')"))).scalar_one()
    assert table == "item_ownership"
    indexes = {
        row[0]
        for row in (await async_session.execute(text("SELECT indexname FROM pg_indexes WHERE tablename='item_ownership'"))).all()
    }
    assert {"uq_item_ownership_instance", "uq_item_ownership_warehouse_cell", "uq_item_ownership_equipment_slot", "uq_item_ownership_active_auction_id", "ix_item_ownership_active_craft_job"} <= indexes


def test_legacy_audit_artifact_is_machine_readable():
    path = Path(__file__).resolve().parents[1] / "test-results" / "item-ownership" / "legacy-audit.json"
    assert path.exists()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["database_guard"] == "PASS"
    assert "conflicts" in payload and "classifications" in payload
