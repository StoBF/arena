"""Stage 1: independent PostgreSQL transactions, no application training endpoint."""
import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.database.models.hero import Hero, HeroStats
from app.database.models.models import Item, ItemOwnership
from app.database.models.raid_canonical import RaidCatalogVersion, RaidBossIdentity
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services.item_ownership import ItemOwnershipService
from tests.test_equipment_physical_integrity import headers

pytestmark = pytest.mark.asyncio


async def seed(db, balance=100):
    tag = uuid4().hex
    user = User(username=tag[:12], email=tag+"@example.invalid", balance=balance)
    other = User(username=tag[12:24], email="b"+tag+"@example.invalid", balance=100)
    db.add_all([user, other])
    await db.flush()
    heroes = [Hero(name="Test", owner_id=user.id, primary_role="STRIKER", current_hp=140)
              for _ in range(2)]
    db.add_all(heroes)
    await db.flush()
    for hero in heroes:
        db.add(HeroStats(hero_id=hero.id))
    await db.commit()
    return user.id, other.id, heroes[0].id, heroes[1].id


async def call(fn, *args, **kwargs):
    async with AsyncSessionLocal.begin() as db:
        await db.execute(text("SET LOCAL lock_timeout='12s'"))
        return await fn(db, *args, **kwargs)


async def race(*commands):
    barrier = asyncio.Barrier(len(commands))
    connections = set()

    async def compete(command):
        async with AsyncSessionLocal.begin() as db:
            await db.execute(text("SET LOCAL lock_timeout='12s'"))
            connections.add(await db.scalar(text("SELECT pg_backend_pid()")))
            await barrier.wait()
            return await command(db)

    results = await asyncio.wait_for(asyncio.gather(
        *(compete(command) for command in commands), return_exceptions=True), 45)
    assert len(connections) == len(commands)
    for result in results:
        if isinstance(result, Exception) and not isinstance(result, HTTPException):
            raise result
    return results


async def test_legacy_life_writes_are_closed_and_status_is_owner_only(async_session, test_client):
    owner, stranger, hero, _ = await seed(async_session)
    assert (await test_client.get(f"/resurrection/{hero}/status", headers=headers(stranger))).status_code == 404
    for url, body in [(f"/heroes/{hero}/resurrect", {"artifact_code": "phoenix_core"}),
                      (f"/resurrection/{hero}/attempt", {})]:
        response = await test_client.post(url, headers=headers(owner), json=body)
        assert response.status_code == 410, response.text
        assert response.json()["detail"]["code"] == "LEGACY_LIFE_WRITE_RETIRED"
    async with AsyncSessionLocal() as reader:
        assert not (await reader.get(Hero, hero)).is_dead


async def test_two_heroes_one_intro_and_failure_recovery(async_session):
    from app.services.service_delivery import reserve_intro, start_delivery, finalize_delivery, retry_delivery
    owner, _, first, second = await seed(async_session, balance=0)
    args = [(owner, "intro-A", first, 1), (owner, "intro-B", second, 1)]
    results = await race(*(lambda db, values=a: reserve_intro(db, *values) for a in args))
    assert [(r.status_code, r.detail["code"]) for r in results if isinstance(r, HTTPException)] == [
        (409, "INTRO_ALREADY_CLAIMED")
    ]
    winner = next(i for i, r in enumerate(results) if isinstance(r, dict))
    receipt = results[winner]
    assert await call(reserve_intro, *args[winner]) == receipt
    operation = receipt["operation_id"]
    assert (await call(finalize_delivery, operation, 1, "cancel", actor_id=owner))["state"] == "CANCELLED"
    current = await call(reserve_intro, owner, "again", second, 1)
    operation = current["operation_id"]
    await call(start_delivery, operation, 1)
    await call(retry_delivery, operation, 1)
    with pytest.raises(HTTPException):
        await call(finalize_delivery, operation, 1, "delivered")
    await call(finalize_delivery, operation, 2, "technical", reason="worker_failed")
    current = await call(reserve_intro, owner, "last", first, 1)
    operation = current["operation_id"]
    await call(start_delivery, operation, 1)
    success = await call(finalize_delivery, operation, 1, "delivered", result_id="lesson-ok")
    assert await call(finalize_delivery, operation, 1, "delivered", result_id="lesson-ok") == success
    with pytest.raises(HTTPException):
        await call(reserve_intro, owner, "another", second, 1)
    async with AsyncSessionLocal() as reader:
        assert (await reader.get(User, owner)).reserved == 0
        assert await reader.scalar(text("select count(*) from hero_activity_claims where hero_id in (:a,:b)"), {"a":first,"b":second}) == 0
        assert await reader.scalar(text("select count(*) from introductory_claims where account_id=:a and state='CONSUMED'"), {"a":owner}) == 1
        assert await reader.scalar(text("select count(*) from service_outbox where operation_id=:op and event_type='DELIVERED'"), {"op":operation}) == 1


@pytest.mark.parametrize("terminal", ["cancel", "delivered"])
async def test_paid_independent_reserve_and_one_capture(async_session, terminal):
    from app.services.wallet import Wallet
    from app.services.service_delivery import reserve_paid, start_delivery, finalize_delivery, retry_delivery
    owner, other, hero, _ = await seed(async_session)
    async with AsyncSessionLocal.begin() as db:
        await Wallet(db).hold(owner, "external", "training:T", "training:T", 7000)
        for key in ["capture:training:T", "capture:craft:C"]:
            await Wallet(db).spend(other, "shop", key, 100)
    receipt = await call(reserve_paid, owner, "T", hero, 1, 2000, "q1")
    assert await call(reserve_paid, owner, "T", hero, 1, 2000, "q1") == receipt
    with pytest.raises(HTTPException):
        await call(reserve_paid, owner, "T", hero, 1, 2100, "q1")
    async with AsyncSessionLocal.begin() as db:
        with pytest.raises(HTTPException):
            await Wallet(db).spend(owner, "shop", "cannot", 1500)
        await db.rollback()
    op = receipt["operation_id"]
    if terminal == "cancel":
        result = await call(finalize_delivery, op, 1, "cancel", actor_id=owner)
    else:
        await call(start_delivery, op, 1)
        await call(retry_delivery, op, 1)
        with pytest.raises(HTTPException):
            await call(finalize_delivery, op, 1, "technical", reason="stale")
        kwargs = dict(result_id="validated-delivery", policy_accepted=False)
        with pytest.raises(RuntimeError):
            async with AsyncSessionLocal.begin() as db:
                await finalize_delivery(db, op, 2, terminal, **kwargs)
                raise RuntimeError("before commit")
        async with AsyncSessionLocal() as reader:
            user = await reader.get(User, owner)
            assert (user.balance, user.reserved) == (100, 90)
        result = await call(finalize_delivery, op, 2, terminal, **kwargs)
        assert result == await call(finalize_delivery, op, 2, terminal, **kwargs)
        assert result["policy_accepted"] is False
    async with AsyncSessionLocal() as reader:
        user = await reader.get(User, owner)
        assert (user.balance, user.reserved) == (80 if terminal == "delivered" else 100, 70)
        assert await reader.scalar(text("select count(*) from wallet_reconciliation")) == 0
        assert await reader.scalar(text("select count(*) from service_outbox where operation_id=:op and event_type=:event"), {"op":op,"event":result["state"]}) == 1


async def lethal_fixture(db, owner, hero):
    from app.services.fatal_cases import freeze_participant
    catalog = RaidCatalogVersion(catalog_key=uuid4().hex, version=1)
    db.add(catalog)
    await db.flush()
    boss = RaidBossIdentity(catalog_version_id=catalog.id, canonical_code=uuid4().hex,
                            display_name="Test", category="SOLO", max_clans=1,
                            arena_family="test", balance_policy_version="test")
    template = Item(name="Test revival", type="consumable", slot_type="artifact")
    db.add_all([boss, template])
    await db.flush()
    item = await ItemOwnershipService(db).create_reward_item(owner, template.id)
    battle = uuid4().hex
    await freeze_participant(db, battle, hero, owner, 1, boss.id, template.id)
    await db.commit()
    return battle, boss.id, item.item_instance_id


async def confirmed(db, battle, hero, boss, *, age=0, attempt=1, mode="LETHAL_RAID", outcome="DEATH"):
    from app.services.fatal_cases import confirm_result
    event_time = await db.scalar(text("select clock_timestamp()")) - timedelta(seconds=age)
    return await confirm_result(db, battle, hero, attempt, boss, event_time, mode=mode, outcome=outcome)


@pytest.mark.parametrize("return_to_owner", [False, True])
async def test_old_fatal_delivery_after_transfer_and_return(async_session, return_to_owner):
    from app.services.fatal_cases import apply_fatal_result
    from app.services.hero_activity import release_claim
    owner, other, hero, _ = await seed(async_session)
    battle, boss, _ = await lethal_fixture(async_session, owner, hero)
    await confirmed(async_session, battle, hero, boss)
    await release_claim(async_session, hero_id=hero, owner_epoch=1, kind="lethal_raid_test",
                        operation_id=battle, attempt=1)
    await async_session.commit()
    for buyer in ([other, owner] if return_to_owner else [other]):
        async with AsyncSessionLocal.begin() as writer:
            await writer.execute(text("UPDATE heroes SET owner_id=:uid WHERE id=:hid"), {"uid":buyer,"hid":hero})
    with pytest.raises(HTTPException) as exc:
        await call(apply_fatal_result, battle, hero, 1)
    assert exc.value.detail["code"] == "STALE_FATAL_AUTHORITY"
    async with AsyncSessionLocal() as reader:
        h = await reader.get(Hero, hero)
        assert not h.is_dead and h.owner_epoch == (3 if return_to_owner else 2)
        assert await reader.scalar(text("SELECT count(*) FROM fatal_cases WHERE hero_id=:h"), {"h":hero}) == 0


async def test_one_fatal_result_one_revival_no_duplicate_death(async_session):
    from app.services.fatal_cases import apply_fatal_result, revive, finalize_expired
    owner, stranger, hero, _ = await seed(async_session)
    battle, boss, item = await lethal_fixture(async_session, owner, hero)
    with pytest.raises(HTTPException):
        await call(apply_fatal_result, battle, hero, 1)
    for kwargs in ({"mode":"TRAINING"}, {"outcome":"KNOCKOUT"}, {"attempt":2}):
        with pytest.raises(HTTPException):
            await call(confirmed, battle, hero, boss, **kwargs)
    await call(confirmed, battle, hero, boss)
    case = await call(apply_fatal_result, battle, hero, 1)
    with pytest.raises(HTTPException):
        await call(revive, stranger, "foreign", case["case_id"], 1, item, 1)
    with pytest.raises(HTTPException):
        await call(revive, owner, "stale", case["case_id"], 1, item, 99)
    async def attempt(db):
        return await revive(db, owner, "revive", case["case_id"], 1, item, 1)
    results = await race(attempt, attempt, lambda db: finalize_expired(db, case["case_id"]))
    assert results[0] == results[1] and results[0]["state"] == "REVIVED"
    assert (await call(apply_fatal_result, battle, hero, 1))["state"] == "REVIVED"
    async with AsyncSessionLocal() as reader:
        h = await reader.get(Hero, hero)
        assert not h.is_dead and not h.is_permadead and h.resurrection_count == 1
        assert h.life_version == 3
        assert await reader.scalar(select(ItemOwnership.location_type).where(ItemOwnership.item_instance_id==item)) == "CONSUMED"
        assert not await reader.scalar(text("select count(*) from fatal_absorptions where case_id=:id"), {"id":case["case_id"]})


async def test_expired_fatal_case_frozen_permanent_vector_once(async_session):
    from app.services.fatal_cases import apply_fatal_result, revive, finalize_expired
    owner, _, hero, _ = await seed(async_session)
    battle, boss, item = await lethal_fixture(async_session, owner, hero)
    await call(confirmed, battle, hero, boss, age=168*3600+1)
    case = await call(apply_fatal_result, battle, hero, 1)
    async with AsyncSessionLocal.begin() as db:
        await db.execute(text("update hero_stats set health=50000 where hero_id=:id"), {"id":hero})
    async def finish(db):
        return await finalize_expired(db, case["case_id"])
    results = await race(finish, finish, lambda db: revive(db, owner, "late", case["case_id"], 1, item, 1))
    assert results[0]==results[1] and results[0]["state"]=="ABSORBED"
    assert isinstance(results[2], HTTPException)
    async with AsyncSessionLocal() as db:
        assert (await db.get(Hero, hero)).is_permadead
        assert await db.scalar(select(ItemOwnership.version).where(ItemOwnership.item_instance_id==item))==1
        assert await db.scalar(text("SELECT count(*) FROM fatal_absorptions WHERE boss_id=:b"), {"b":boss})==1
        assert await db.scalar(text("SELECT (vector->>'health')::int FROM fatal_absorptions WHERE boss_id=:b"), {"b":boss})==100


@pytest.mark.parametrize("offset_us", [-1, 0, 1])
async def test_exact_time_and_two_distinct_revival_requests(async_session, monkeypatch, offset_us):
    """PG locking and real mutations. Only this three-point test fixes the clock."""
    from app.services import fatal_cases as life
    owner, _, hero, _ = await seed(async_session)
    battle, boss, item = await lethal_fixture(async_session, owner, hero)
    await call(confirmed, battle, hero, boss)
    opened = await call(life.apply_fatal_result, battle, hero, 1)
    cid = opened["case_id"]

    async def fixed_clock(db):
        return await db.scalar(text("""
            SELECT deadline + CAST(:us AS int)*interval '1 microsecond' FROM fatal_cases WHERE id=:cid
        """),dict(us=offset_us,cid=cid))

    monkeypatch.setattr(life,"_decision_time",fixed_clock)
    outcomes = await race(
        lambda db: life.revive(db, owner, "first", cid, 1, item, 1),
        lambda db: life.revive(db, owner, "second", cid, 1, item, 1),
        lambda db: life.finalize_expired(db, cid))
    assert sum(isinstance(v,dict) for v in outcomes[:2]) == int(offset_us < 0)
    async with AsyncSessionLocal() as reader:
        assert await reader.scalar(text("select state from fatal_cases where id=:cid"),{"cid":cid}) == (
            "REVIVED" if offset_us < 0 else "ABSORBED")
        assert await reader.scalar(text("select count(*) from fatal_absorptions where case_id=:cid"),{"cid":cid}) == int(offset_us >= 0)
        assert await reader.scalar(text("select count(*) from revival_receipts where case_id=:cid"),{"cid":cid}) == int(offset_us < 0)
        assert await reader.scalar(select(ItemOwnership.version).where(ItemOwnership.item_instance_id==item)) == (2 if offset_us < 0 else 1)
        assert not await reader.scalar(text("select count(*) from fatal_case_reconciliation"))


async def test_lock_waiter_reads_server_clock_after_deadline(async_session):
    """No clock patch/sleep: observe a real wait edge, then release after the DB deadline."""
    from app.services import fatal_cases as life
    owner, _, hero, _ = await seed(async_session)
    battle, boss, item = await lethal_fixture(async_session, owner, hero)
    async with AsyncSessionLocal() as holder, AsyncSessionLocal() as waiting:
        other_pid = await waiting.scalar(text("SELECT pg_backend_pid()"))
        await waiting.execute(text("SET LOCAL lock_timeout='20s'"))
        # Warm the two independent connections before establishing the short deadline.
        await confirmed(holder, battle, hero, boss, age=168*3600-5)
        await holder.commit()
        opened = await life.apply_fatal_result(holder, battle, hero, 1)
        await holder.commit()
        cid = opened["case_id"]
        ddl = await holder.scalar(text("SELECT deadline FROM fatal_cases WHERE id=:id FOR UPDATE"), {"id":cid})
        # NullPool may assign a different PostgreSQL backend after every commit.
        holding_pid = await holder.scalar(text("SELECT pg_backend_pid()"))
        assert holding_pid != other_pid
        assert await waiting.scalar(text("SELECT clock_timestamp()")) < ddl
        waiter = asyncio.create_task(life.revive(waiting, owner, "waiting", cid, 1, item, 1))
        async with asyncio.timeout(18):
            # Prove the second backend is actually blocked by the first before crossing.
            while not await holder.scalar(text("SELECT :p = ANY(pg_blocking_pids(:w))"),
                                          {"p":holding_pid,"w":other_pid}):
                assert not waiter.done()
            assert await holder.scalar(text("SELECT clock_timestamp()")) < ddl
            while await holder.scalar(text("SELECT clock_timestamp()")) < ddl:
                pass
            await holder.commit()
            with pytest.raises(HTTPException) as exc:
                await waiter
            assert exc.value.detail["code"] == "REVIVAL_WINDOW_CLOSED"
        await waiting.rollback()
    assert (await call(life.finalize_expired,cid))["state"] == "ABSORBED"
    async with AsyncSessionLocal() as reader:
        assert await reader.scalar(select(ItemOwnership.version).where(ItemOwnership.item_instance_id==item))==1


async def test_durable_delivery_after_lost_reply_and_abandonment(async_session):
    from app.services.service_delivery import (reserve_paid, start_delivery, retry_delivery,
        finalize_delivery, consume_once, unsettled_deliveries)
    owner, _, hero, _ = await seed(async_session)
    receipt = await call(reserve_paid, owner, "paid", hero, 1, 2000, "q")
    op = receipt["operation_id"]
    await call(start_delivery, op, 1)
    await call(retry_delivery, op, 1)
    async with AsyncSessionLocal() as db:
        cutoff = await db.scalar(text("select clock_timestamp()"))
        assert any(row.id == op and row.attempt==2 for row in await unsettled_deliveries(db,cutoff))
    outcomes = await race(
        lambda db: finalize_delivery(db, op, 1, "delivered", result_id="late"),
        lambda db: finalize_delivery(db, op, 2, "technical", reason="confirmed_non_delivery"))
    assert isinstance(outcomes[0],HTTPException)
    assert outcomes[1]["state"]=="FAILED"
    assert await call(finalize_delivery, op, 2, "technical",reason="confirmed_non_delivery")==outcomes[1]
    async def handle(db,payload):
        assert payload["operation_id"]==op
        await db.execute(text("select 1"))
    delivered = await race(*(lambda db: consume_once(db,"reader",op,"FAILED",handle) for _ in range(2)))
    assert sorted(delivered)==[False,True]
    async with AsyncSessionLocal() as reader:
        user=await reader.get(User,owner)
        assert (user.balance,user.reserved)==(100,0)
        assert not await reader.scalar(text("select count(*) from service_delivery_reconciliation"))
        assert not await reader.scalar(text("select count(*) from wallet_reconciliation"))
        assert await reader.scalar(text("select count(*) from service_event_receipts where operation_id=:op"),dict(op=op))==1


async def test_unattributed_death_and_disabled_mode(async_session,monkeypatch):
    from app.services import fatal_cases as life
    owner, _, hero, _ = await seed(async_session)
    battle, boss, item = await lethal_fixture(async_session, owner, hero)
    await call(confirmed,battle,hero,None,age=168*3600+1)
    case = await call(life.apply_fatal_result,battle,hero,1)
    assert case["state"]=="REVIEW"
    with pytest.raises(HTTPException) as rejected:
        await call(life.finalize_expired,case["case_id"])
    assert rejected.value.detail["code"]=="FATAL_ATTRIBUTION_REVIEW"
    monkeypatch.setattr(life.settings, "APP_ENV", "production")
    with pytest.raises(HTTPException) as disabled:
        await call(life.apply_fatal_result,battle,hero,1)
    assert disabled.value.detail["code"]=="LETHAL_MODE_DISABLED"
    async with AsyncSessionLocal() as db:
        assert not await db.scalar(text("select count(*) from fatal_absorptions where boss_id=:b"),dict(b=boss))


async def test_two_intents_one_quote_and_distinct_business_effect(async_session):
    from app.services.service_delivery import reserve_paid, start_delivery, finalize_delivery
    owner, _, hero, other = await seed(async_session)
    quote = str(uuid4())
    a, b = await race(*(lambda db, k=k: reserve_paid(db, owner, k, hero, 1, 2000, quote)
                        for k in ("one","two")))
    assert a == b
    with pytest.raises(HTTPException):
        await call(reserve_paid, owner, "two", other, 1, 2000, "another")
    op = a["operation_id"]
    await call(start_delivery, op, 1)
    result_id = uuid4().hex
    await call(finalize_delivery, op, 1, "delivered", result_id=result_id)
    assert await call(reserve_paid, owner, "lost-reply", hero, 1, 2000, quote)==a
    second = (await call(reserve_paid, owner, "new", other, 1, 2000, "another"))["operation_id"]
    await call(start_delivery, second, 1)
    with pytest.raises(HTTPException) as conflict:
        await call(finalize_delivery, second, 1, "delivered", result_id=result_id)
    assert conflict.value.detail["code"]=="DELIVERY_RESULT_CONFLICT"
    await call(finalize_delivery, second, 1, "technical", reason="duplicate_result")
    async with AsyncSessionLocal() as reader:
        account = await reader.get(User,owner)
        assert (account.balance,account.reserved)==(80,0)
        assert await reader.scalar(text("select count(*) from wallet_holds where user_id=:u and state='CAPTURED'"),{"u":owner}) == 1
        assert not await reader.scalar(text("select count(*) from service_delivery_reconciliation"))


async def test_nonfatal_and_abandoned_release_exact_attempt(async_session):
    from app.services.fatal_cases import pending_participants, release_participant
    owner, _, hero, _ = await seed(async_session)
    battle, boss, _ = await lethal_fixture(async_session, owner, hero)
    async with AsyncSessionLocal() as db:
        assert any(p.operation_id==battle for p in await pending_participants(db))
    with pytest.raises(HTTPException):
        await call(release_participant,battle,hero,2,"technical_failure")
    result = await call(release_participant,battle,hero,1,"nonfatal")
    assert result==await call(release_participant,battle,hero,1,"nonfatal")
    with pytest.raises(HTTPException):
        await call(confirmed,battle,hero,boss)
    async with AsyncSessionLocal() as reader:
        assert not await reader.scalar(text("select count(*) from hero_activity_claims where hero_id=:h"),{"h":hero})
        assert not (await reader.get(Hero,hero)).is_dead


async def test_real_gear_frozen_without_bonus_and_failed_absorption_rolls_back(async_session):
    from app.services import fatal_cases as life
    from app.services.equipment import EquipmentService
    owner, _, hero, _ = await seed(async_session)
    template = Item(name="helmet",type="armor",slot_type="helmet",bonus_health=900)
    async_session.add(template)
    await async_session.flush()
    gear = (await ItemOwnershipService(async_session).create_reward_item(owner,template.id)).item_instance_id
    await async_session.commit()
    await EquipmentService(async_session).equip_item_instance(hero,owner,gear,"helmet",1)
    await async_session.commit()
    battle, boss, _ = await lethal_fixture(async_session,owner,hero)
    await call(confirmed,battle,hero,boss,age=168*3600+1)
    with pytest.raises(HTTPException):
        await call(life.release_participant,battle,hero,1,"cancelled")
    opened = await call(life.apply_fatal_result,battle,hero,1)
    assert opened==await call(life.apply_fatal_result,battle,hero,1)
    with pytest.raises(RuntimeError):
        async with AsyncSessionLocal.begin() as writer:
            await life.finalize_expired(writer,opened["case_id"])
            raise RuntimeError("abort after absorption")
    async with AsyncSessionLocal() as reader:
        assert not (await reader.get(Hero,hero)).is_permadead
        assert not await reader.scalar(text("select count(*) from fatal_absorptions where boss_id=:b"),{"b":boss})
        gear_row = await reader.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id==gear))
        assert (gear_row.location_type,gear_row.version,gear_row.owner_user_id)==("WAREHOUSE",3,owner)
    await call(life.finalize_expired, opened["case_id"])
    async with AsyncSessionLocal() as reader:
        assert await reader.scalar(text("SELECT (vector->>'health')::int FROM boss_permanent_totals WHERE boss_id=:b"), {"b":boss}) == 100
        assert not await reader.scalar(text("select count(*) from fatal_case_reconciliation"))
