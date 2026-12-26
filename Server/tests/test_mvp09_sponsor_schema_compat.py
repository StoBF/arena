"""Actual owned UNIT schema guards: reviewed 0050 accepted, unknown rejected.

Unknown revisions exist only in the checking connection's rolled-back
transaction. No gameplay, worker or committed Alembic change is performed.
"""
import pytest
import asyncpg
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.mvp_raid_profile import OWNED_DATA, require_owned
from app.services.battle_execution.contract import ExecutionError, ExecutionPolicy
from app.services.battle_execution.database import DatabaseTarget
from app.services.battle_execution.notifications import SchedulingListener
from app.services.battle_execution.store import ExecutionStore
from app.services.raid_settlement_worker import RaidSettlementWorkerService
from tests.test_mvp07_raid_activation import local_settings

HEAD = "0050_raid_sponsorship_context"
UNKNOWN = "9999_unqualified_mvp09"


@pytest.mark.asyncio
@pytest.mark.parametrize("guard", ["local_profile", "execution_store", "execution_listener", "raid_settlement"])
@pytest.mark.parametrize("unknown", [False, True], ids=["reviewed-0050", "unknown-rejected"])
async def test_actual_revision_compatibility_keeps_unknown_rejection(async_session, monkeypatch, guard, unknown):
    local_settings(monkeypatch)
    for name in ("RAID_V2_ENABLED", "RAID_WRITES_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED",
                 "RAID_SETTLEMENT_ENABLED", "RAID_SETTLEMENT_WORKER_ENABLED"):
        monkeypatch.setattr(settings,name,True)
    if guard == "execution_listener":
        parsed = make_url(settings.DATABASE_URL)
        target = DatabaseTarget(parsed.host,parsed.port,parsed.database,parsed.username)
        assert target.database == "arena_gate2ec_unit_test" and target.port == 55465
        listener = SchedulingListener(database_url=settings.DATABASE_URL,database_target=target,
            on_wakeup=lambda reason:None,expected_data_directory=str(OWNED_DATA))
        connection = await asyncpg.connect(**listener._connect_kwargs)
        transaction = connection.transaction()
        await transaction.start()
        try:
            assert await connection.fetchval("SELECT version_num FROM alembic_version") == HEAD
            if unknown:
                await connection.execute("UPDATE alembic_version SET version_num=$1",UNKNOWN)
                with pytest.raises(ExecutionError) as rejected:
                    await listener._verify(connection)
                assert rejected.value.code == "EXECUTION_SCHEMA_UNAVAILABLE"
            else:
                await listener._verify(connection)
                assert listener.snapshot()["data_directory_verified"] is True
        finally:
            await transaction.rollback()
            await connection.close()
    else:
        assert await async_session.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
        if unknown:
            await async_session.execute(text("UPDATE alembic_version SET version_num=:revision"),{"revision":UNKNOWN})
        try:
            if guard == "local_profile":
                if unknown:
                    with pytest.raises(HTTPException) as rejected:
                        await require_owned(async_session)
                    assert rejected.value.status_code == 503
                    assert rejected.value.detail["code"] == "MVP_RAID_PROFILE_REJECTED"
                else:
                    result = await require_owned(async_session)
                    assert result["schema_revision"] == HEAD
                    assert result["production_launch_approved"] is result["whole_combat_proven"] is False
            elif guard == "execution_store":
                store = ExecutionStore(async_session,ExecutionPolicy())
                if unknown:
                    with pytest.raises(ExecutionError) as rejected:
                        await store.ensure_schema()
                    assert rejected.value.code == "EXECUTION_SCHEMA_UNAVAILABLE"
                else:
                    await store.ensure_schema()
            else:
                result = await RaidSettlementWorkerService(async_session).readiness()
                assert result["ready"] is (not unknown)
                assert result["revision"] == (UNKNOWN if unknown else HEAD)
                assert bool(result["issues"]) is unknown
        finally:
            await async_session.rollback()
    # Every check leaves the real migration marker at its reviewed head.
    assert await async_session.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
    await async_session.rollback()
