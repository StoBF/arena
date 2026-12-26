"""Real PostgreSQL tests in a unique schema; never modify public application data.

Keep ARENA_TEST_DATABASE_URL set to SQLite: the repository conftest truncates
public tables otherwise. This fixture owns only its generated m0_health_* schema.
"""
import asyncio
import importlib.util
import os
from pathlib import Path
from uuid import uuid4
from datetime import timedelta
from decimal import Decimal
import pytest
import pytest_asyncio
from sqlalchemy import text, select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.pool import NullPool
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.database.base import Base
from app.database.models.user import User
from app.database.models.hero import Hero, HeroBodyPart, BodyPartStatus
from app.database.models.game_systems import HeroHealOrder, HeroHealingOperation, HealStatus
from app.database.models.currency_transaction import CurrencyTransaction
from app.services.hero_healing_service import HeroHealingService
from app.services.accounting import AccountingService
from fastapi import HTTPException
from tests.test_m0_legacy_healing import seed, NOW
from tests.database_isolation import disposable_database_url

@pytest_asyncio.fixture
async def pg(monkeypatch):
    url = disposable_database_url(os.environ.get("M0_POSTGRES_URL") or os.environ.get("ARENA_TEST_DATABASE_URL"), postgres_only=True)
    schema = "m0_health_" + uuid4().hex
    admin = create_async_engine(url, poolclass=NullPool)
    async with admin.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(url, poolclass=NullPool,
            connect_args={"server_settings": {"search_path": schema, "lock_timeout": "10000", "statement_timeout": "30000"}})
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        monkeypatch.setattr("app.services.hero_healing_service.utcnow_naive", lambda: NOW)
        yield engine, async_sessionmaker(engine, expire_on_commit=False), schema
    finally:
        await engine.dispose()
        assert schema.startswith("m0_health_") and len(schema) == len("m0_health_") + 32
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()

async def setup(factory):
    async with factory() as db:
        user = User(username=uuid4().hex, email=uuid4().hex+"@example.com", balance=1000, reserved=0)
        db.add(user); await db.commit()
        hero = await seed(db, user.id)
        return user.id, hero.id

@pytest.mark.asyncio
@pytest.mark.parametrize("same_key", [False, True])
async def test_concurrent_start_one_charge(pg, same_key):
    engine, factory, schema = pg
    uid, hid = await setup(factory)
    async def run(key):
        async with factory() as db:
            order = await HeroHealingService(db).start_heal(hid, uid, "head", operation_id=key)
            oid = order.id
            await db.commit()
            return oid
    ids = await asyncio.gather(run("one"), run("one" if same_key else "two"))
    assert ids[0] == ids[1]
    async with factory() as db:
        assert (await db.get(User, uid)).balance == Decimal("950")
        assert await db.scalar(select(func.count()).select_from(CurrencyTransaction)) == 1
        assert await db.scalar(select(func.count()).select_from(HeroHealingOperation)) == (1 if same_key else 2)

@pytest.mark.asyncio
@pytest.mark.parametrize("same_key", [False, True])
async def test_concurrent_speedup(pg, same_key):
    engine, factory, schema = pg
    uid, hid = await setup(factory)
    async with factory() as db:
        order = await HeroHealingService(db).start_heal(hid, uid, "head")
        order.completes_at = NOW+timedelta(hours=4)
        oid = order.id
        await db.commit()
    async def run(key):
        async with factory() as db:
            result = await HeroHealingService(db).speedup_with_gold(uid, oid, 1, operation_id=key)
            receipt = dict(result._command_result)
            await db.commit()
            return receipt
    receipts = await asyncio.gather(run("one"), run("one" if same_key else "two"))
    async with factory() as db:
        assert (await db.get(User, uid)).balance == Decimal("850" if same_key else "750")
        assert (await db.get(HeroHealOrder, oid)).completes_at == NOW+timedelta(hours=3 if same_key else 2)
    if same_key: assert receipts[0] == receipts[1]

@pytest.mark.asyncio
async def test_pg_caller_rollback_and_enum_rows(pg):
    engine, factory, schema = pg
    uid, hid = await setup(factory)
    async with factory() as db:
        await HeroHealingService(db).start_heal(hid, uid, "head")
        await db.rollback()
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(HeroHealOrder)) == 0
        assert (await db.get(User, uid)).balance == Decimal("1000")
        parts = (await db.scalars(select(HeroBodyPart).order_by(HeroBodyPart.id))).all()
        for part, status in zip(parts, BodyPartStatus): part.status = status
        await db.commit()
    async with factory() as db:
        values = (await db.scalars(select(HeroBodyPart.status).order_by(HeroBodyPart.id))).all()
        assert set(values) == set(BodyPartStatus)

@pytest.mark.asyncio
async def test_canonical_writer_race(pg):
    engine, factory, schema = pg
    uid, hid = await setup(factory)
    async def healing():
        async with factory() as db:
            try:
                await HeroHealingService(db).start_heal(hid, uid, "head")
                await db.commit()
                return True
            except HTTPException:
                await db.rollback()
                return False
    async def other_debit():
        async with factory() as db:
            try:
                await AccountingService(db).adjust_balance(uid, Decimal("-980"), "test_other", business_id="fixture")
                await db.commit()
                return True
            except HTTPException:
                await db.rollback()
                return False
    results = await asyncio.gather(healing(), other_debit())
    assert sum(results) == 1
    async with factory() as db:
        balance = (await db.get(User, uid)).balance
        assert balance == (Decimal("950") if results[0] else Decimal("20"))
        assert await db.scalar(select(func.count()).select_from(HeroHealOrder)) == int(results[0])
        assert await db.scalar(select(func.count()).select_from(CurrencyTransaction)) == 1

def migration(connection, direction):
    spec = importlib.util.spec_from_file_location("m0_migration", Path(__file__).resolve().parents[1]/"migrations/versions/0037_legacy_healing_foundation.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()

@pytest.mark.asyncio
async def test_migration_upgrade_downgrade_and_guard(pg):
    engine, factory, schema = pg
    uid, hid = await setup(factory)
    async with engine.begin() as connection:
        await connection.run_sync(lambda sync: migration(sync, "downgrade"))
        await connection.execute(text("INSERT INTO hero_heal_orders(hero_id,user_id,part_name,severity,heal_duration_sec,started_at,completes_at,gold_spent,status) VALUES (:h,:u,'head','severely_injured',3600,:now,:now,150,'completed')"), dict(h=hid,u=uid,now=NOW))
        await connection.run_sync(lambda sync: migration(sync, "upgrade"))
        assert (await connection.execute(text("SELECT severity,gold_spent FROM hero_heal_orders"))).one() == ("severely_injured", Decimal("150"))
        await connection.run_sync(lambda sync: migration(sync, "downgrade"))
        await connection.run_sync(lambda sync: migration(sync, "upgrade"))
    async with factory() as db:
        await HeroHealingService(db).start_heal(hid, uid, "head")
        await db.commit()
    with pytest.raises(RuntimeError, match="receipts"):
        async with engine.begin() as connection:
            await connection.run_sync(lambda sync: migration(sync, "downgrade"))
    async with engine.connect() as connection:
        assert (await connection.execute(text("SELECT count(*) FROM hero_heal_orders"))).scalar() == 2
        index = (await connection.execute(text("SELECT indexdef FROM pg_indexes WHERE schemaname=:s AND indexname='uq_heal_order_active_part'"), {"s":schema})).scalar()
        assert "UNIQUE" in index and "WHERE" in index and "in_progress" in index

@pytest.mark.asyncio
async def test_transfer_lock_rechecks_current_owner(pg):
    engine, factory, schema = pg
    uid, hid = await setup(factory)
    async with factory() as setup_db:
        new_owner = User(username=uuid4().hex, email=uuid4().hex+"@example.com", balance=1000, reserved=0)
        setup_db.add(new_owner); await setup_db.commit()
        new_uid = new_owner.id
    locked, requested = asyncio.Event(), asyncio.Event()
    async def transfer():
        async with factory() as db:
            hero = await db.scalar(select(Hero).where(Hero.id==hid).with_for_update(of=Hero))
            locked.set()
            await requested.wait()
            hero.owner_id = new_uid
            await db.commit()
    async def start():
        await locked.wait()
        async with factory() as db:
            requested.set()
            with pytest.raises(HTTPException) as error:
                await HeroHealingService(db).start_heal(hid, uid, "head")
            assert error.value.status_code == 403
            await db.rollback()
    await asyncio.gather(transfer(), start())
    async with factory() as db:
        assert (await db.get(User, uid)).balance == Decimal("1000")
        assert await db.scalar(select(func.count()).select_from(HeroHealOrder)) == 0

@pytest.mark.asyncio
async def test_partial_index_rejects_second_active_row(pg):
    from sqlalchemy.exc import IntegrityError
    engine, factory, schema = pg
    uid, hid = await setup(factory)
    async with factory() as db:
        await HeroHealingService(db).start_heal(hid, uid, "head")
        await db.commit()
    with pytest.raises(IntegrityError):
        async with engine.begin() as connection:
            await connection.execute(text("INSERT INTO hero_heal_orders(hero_id,user_id,part_name,severity,heal_duration_sec,started_at,completes_at,gold_spent,status) VALUES (:h,:u,'head','injured',3600,:now,:now,50,'queued')"), dict(h=hid,u=uid,now=NOW))
    async with engine.connect() as connection:
        assert (await connection.execute(text("SELECT count(*) FROM hero_heal_orders"))).scalar() == 1

@pytest.mark.asyncio
async def test_completion_refreshes_previously_loaded_anatomy(pg, monkeypatch):
    engine, factory, schema = pg
    uid, hid = await setup(factory)
    async with factory() as first:
        order = await HeroHealingService(first).start_heal(hid, uid, "head")
        oid = order.id
        await first.commit()
        stale = await first.scalar(select(HeroBodyPart).where(HeroBodyPart.hero_id==hid, HeroBodyPart.part_name=="head"))
        assert stale.status == BodyPartStatus.INJURED
        async with factory() as second:
            part = await second.scalar(select(HeroBodyPart).where(HeroBodyPart.hero_id==hid, HeroBodyPart.part_name=="head"))
            part.status = BodyPartStatus.BROKEN
            await second.commit()
        monkeypatch.setattr("app.services.hero_healing_service.utcnow_naive", lambda: NOW+timedelta(hours=2))
        await HeroHealingService(first).resolve_for_hero(hid, uid)
        await first.commit()
    async with factory() as db:
        part = await db.scalar(select(HeroBodyPart).where(HeroBodyPart.hero_id==hid, HeroBodyPart.part_name=="head"))
        assert part.status == BodyPartStatus.BROKEN
        assert (await db.get(HeroHealOrder, oid)).completion_review_reason == "body_status_changed_review"
