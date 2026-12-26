"""Generation's additive schema head retains the real execution contract.

Run only with the guarded disposable unit database. Dispatcher verification is
read-only and launches no worker; transport doubles cover unknown-head refusal.
"""
import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.database.session import AsyncSessionLocal
from app.services.battle_execution.contract import ExecutionError, ExecutionPolicy
from app.services.battle_execution.database import DatabaseTarget
from app.services.battle_execution.dispatcher import Dispatcher
from app.services.battle_execution.notifications import SchedulingListener
from app.services.battle_execution.scheduling import SchedulingPolicy
from app.services.battle_execution.store import ExecutionStore

HEAD = "0047_hero_generation_operations"


@pytest.mark.asyncio
async def test_real_postgresql_store_accepts_generation_head():
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
        await ExecutionStore(db, ExecutionPolicy()).ensure_schema()
        assert "execution_schema_transaction" in db.info


@pytest.mark.asyncio
async def test_real_dispatcher_and_listener_admit_generation_head():
    # Reuse the established positive ownership capability, never discover .env.
    import os
    from sqlalchemy.engine import make_url
    from tests.database_isolation import disposable_database_url
    from tests import manual_control_startup_pg15 as fixture
    import asyncpg
    url = disposable_database_url(os.environ.get("ARENA_TEST_DATABASE_URL"), postgres_only=True)
    parsed = make_url(url)
    if parsed.port == fixture.PORT:
        fixture.checked_root()
        DATA, HOST, PORT, USER = fixture.DATA, "127.0.0.1", fixture.PORT, fixture.ROLE
        database = parsed.database
        from contextlib import closing
        with closing(fixture.connect(database, readonly=True)) as connection, connection.cursor() as cur:
            cur.execute("SELECT current_user, current_database(), inet_server_port()")
            assert cur.fetchone() == (USER, database, PORT)
    else:
        from demo_owned import DATA, HOST, PORT, USER, verify_process
        verify_process()
        database = "arena_gate2ec_unit_test"
    assert (parsed.host, parsed.port, parsed.username, parsed.database) == (HOST, PORT, USER, database)
    target = DatabaseTarget(HOST, PORT, database, USER)
    dispatcher = Dispatcher(database_url=url, database_target=target,
        policy=ExecutionPolicy(enabled=True), scheduling_policy=SchedulingPolicy(enabled=True), expected_data_directory=str(DATA))
    try:
        await dispatcher.verify()
        listener = SchedulingListener(database_url=url, database_target=target,
            on_wakeup=lambda reason: None, expected_data_directory=str(DATA))
        connection = await asyncpg.connect(host=HOST, port=PORT, user=USER, database=database,
            password=parsed.password, timeout=5)
        try:
            await listener._verify(connection)
            assert listener.snapshot()["data_directory_verified"]
        finally:
            await connection.close()
        assert not dispatcher.active and not dispatcher.pending
    finally:
        await dispatcher.shutdown()


@pytest.mark.asyncio
async def test_real_fences_prefix_and_indexes_remain_installed():
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(text("""SELECT tgname,tgdeferrable,tginitdeferred,tgenabled::text
            FROM pg_trigger WHERE tgname IN ('combat_execution_job_invariants',
            'combat_execution_artifact_invariants','combat_execution_outbox_invariants',
            'combat_execution_job_commit_fence','combat_execution_artifact_commit_fence',
            'combat_execution_schedule_insert','combat_execution_schedule_transition')"""))).all()
        triggers = {row[0]: row[1:] for row in rows}
        assert len(triggers) == 7 and all(row[2] == "O" for row in triggers.values())
        for name in ("combat_execution_job_commit_fence", "combat_execution_artifact_commit_fence"):
            assert triggers[name][:2] == (True, True)
        indexes = set((await db.scalars(text("""SELECT indexname FROM pg_indexes
            WHERE schemaname='public' AND tablename='combat_execution_jobs'"""))).all())
        assert {"ix_execution_pending_fifo", "ix_execution_light_pending_fifo", "ix_execution_claim"} <= indexes
        definition = await db.scalar(text("SELECT pg_get_functiondef('combat_execution_job_invariants()'::regprocedure)"))
        assert "jsonb_array_elements" in definition and "durable execution prefix cannot change" in definition


class StoreSession:
    def __init__(self, revisions):
        self.revisions = revisions
        self.info = {}
        self.transaction = object()
        self.sync_session = SimpleNamespace(get_transaction=lambda: self.transaction)

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    async def scalar(self, query):
        return "public.alembic_version"

    async def scalars(self, query):
        return SimpleNamespace(all=lambda: self.revisions)


@pytest.mark.parametrize("revisions,accepted", [
    (["0043_execution_prefix_guard"], True), (["0044_execution_claim_indexes"], True),
    (["0045_execution_notifications"], True), (["0046_sponsorship_domain"], True), ([HEAD], True), (["0061_stage1_finality"], True), (["0060_stage1_items"], False),
    (["0042_execution_planning_quarantine"], False), (["0048_unknown"], False),
    ([], False), (["0046_sponsorship_domain", HEAD], False),
])
def test_store_keeps_exact_known_heads_and_refuses_unknown(revisions, accepted):
    session = StoreSession(revisions)
    subject = ExecutionStore(session, ExecutionPolicy())
    if accepted:
        asyncio.run(subject.ensure_schema())
        assert session.info["execution_schema_transaction"] is session.transaction
    else:
        with pytest.raises(ExecutionError, match="EXECUTION_SCHEMA_UNAVAILABLE"):
            asyncio.run(subject.ensure_schema())
        assert "execution_schema_transaction" not in session.info


@pytest.mark.parametrize("revisions,accepted", [
    (["0045_execution_notifications"], True), (["0046_sponsorship_domain"], True), ([HEAD], True), (["0061_stage1_finality"], True), (["0060_stage1_items"], False),
    (["0044_execution_claim_indexes"], False), (["0048_unknown"], False),
    ([], False), (["0046_sponsorship_domain", HEAD], False),
])
def test_listener_keeps_exact_notification_heads_and_refuses_unknown(revisions, accepted):
    target = DatabaseTarget("127.0.0.1", 55465, "arena_gate2ec_unit_test", "arenaecdemo")
    class Connection:
        async def fetchrow(self, query):
            return target.database, target.username, target.port
        async def fetch(self, query):
            return [(revision,) for revision in revisions]
    subject = SchedulingListener(database_url="postgresql+asyncpg://arenaecdemo@127.0.0.1:55465/arena_gate2ec_unit_test",
        database_target=target, on_wakeup=lambda reason: None)
    if accepted:
        asyncio.run(subject._verify(Connection()))
    else:
        with pytest.raises(ExecutionError, match="EXECUTION_SCHEMA_UNAVAILABLE"):
            asyncio.run(subject._verify(Connection()))
