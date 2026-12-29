"""A finished treatment frees the hero by itself: on time, once, and one hero at a time.

Nothing in the game wounds a hero yet, so the wounds here are test data. The real
application lifespan runs in every test; no closing function is called by hand.
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.database.models.game_systems import HealStatus, HeroHealOrder
from app.database.models.hero import BodyPartStatus, HeroBodyPart
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.main import app
from app.services.hero_healing_service import HeroHealingService
from tests.test_combat_v2_hardening import _hero, _user
from tests.test_equipment_physical_integrity import headers

pytestmark = pytest.mark.asyncio
SOON = 10  # Seconds a player may wait after the deadline; far below any real treatment.


@pytest.fixture(autouse=True)
def postgres_only(async_session):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("The busy state of a hero exists only in PostgreSQL")


@asynccontextmanager
async def running_server():
    async with app.router.lifespan_context(app):
        assert app.state.startup_checks["background_tasks"]
        yield


async def player(db):
    user = await _user(db, "healing")
    await db.commit()
    return user.id


async def wounded(db, uid, *parts):
    hero = await _hero(db, owner_id=uid, name="Wounded " + "+".join(parts))
    for part in parts:
        db.add(HeroBodyPart(hero_id=hero.id, part_name=part, max_hp=100, current_hp=50,
                            status=BodyPartStatus.INJURED))
    await db.commit()
    return hero.id


async def treat(client, uid, hid, part="head"):
    response = await client.post(f"/healing/{hid}/start", headers=headers(uid), json={"part_name": part})
    assert response.status_code == 200, response.text
    return response.json()["order_id"]


async def ends(order_id, seconds):
    """Move the deadline of one treatment instead of waiting for an hour."""
    async with AsyncSessionLocal.begin() as db:
        await db.execute(text("UPDATE hero_heal_orders SET completes_at=:at WHERE id=:id"),
                         {"at": datetime.utcnow() + timedelta(seconds=seconds), "id": order_id})


async def arena(client, uid):
    response = await client.get("/battle/arena-options", headers=headers(uid))
    assert response.status_code == 200, response.text
    return {hero["id"]: hero for hero in response.json()["roster"]}


async def busy(client, uid, hid):
    hero = (await arena(client, uid))[hid]
    assert hero["available_for_gameplay"] == (hero["activity"] is None)
    return hero["activity"]


async def freed(client, uid, *heroes):
    deadline = asyncio.get_running_loop().time() + SOON
    while True:
        roster = await arena(client, uid)
        waiting = [hid for hid in heroes if not roster[hid]["available_for_gameplay"]]
        if not waiting:
            return
        assert asyncio.get_running_loop().time() < deadline, f"still busy after the treatment ended: {waiting}"
        await asyncio.sleep(.2)


async def body(hid):
    async with AsyncSessionLocal() as db:
        return dict((await db.execute(select(HeroBodyPart.part_name, HeroBodyPart.status)
                                      .where(HeroBodyPart.hero_id == hid))).all())


async def money(uid):
    """Balance and the number of payments; the two must agree."""
    async with AsyncSessionLocal() as db:
        user = await db.get(User, uid)
        paid = await db.scalar(text("SELECT count(*) FROM currency_transactions WHERE user_id=:u"), {"u": uid})
        assert user.reserved == 0
        assert await db.scalar(text("SELECT count(*) FROM hero_activity_reconciliation")) == 0
        return user.balance, paid


async def test_ordinary_end_frees_only_the_finished_hero(async_session, test_client):
    uid = await player(async_session)
    done, longer = await wounded(async_session, uid, "head"), await wounded(async_session, uid, "head")
    async with running_server():
        order = await treat(test_client, uid, done)
        await treat(test_client, uid, longer)
        assert await busy(test_client, uid, done) == await busy(test_client, uid, longer) == "healing"
        await ends(order, 1)
        await freed(test_client, uid, done)

        assert await body(done) == {"head": BodyPartStatus.HEALTHY}
        assert await busy(test_client, uid, longer) == "healing"
        assert await body(longer) == {"head": BodyPartStatus.INJURED}
        refused = await test_client.post("/battle/queue/submit", headers=headers(uid), json={"hero_id": longer})
        assert refused.status_code == 409 and refused.json()["detail"]["activity"] == "healing", refused.text
        accepted = await test_client.post("/battle/queue/submit", headers=headers(uid), json={"hero_id": done})
        assert accepted.status_code == 200, accepted.text
        await test_client.post("/battle/queue/cancel", headers=headers(uid), json={})
    assert await money(uid) == (Decimal("900"), 2)


async def test_treatment_that_ended_while_the_server_was_down(async_session, test_client):
    uid = await player(async_session)
    ended, running = await wounded(async_session, uid, "torso"), await wounded(async_session, uid, "torso")
    async with running_server():
        first, second = await treat(test_client, uid, ended, "torso"), await treat(test_client, uid, running, "torso")
        await ends(second, 4)
    await ends(first, -3600)
    assert await busy(test_client, uid, ended) == "healing"
    async with running_server():
        # One deadline passed during the stop, the other passes after the start.
        await freed(test_client, uid, ended, running)
    assert await body(ended) == await body(running) == {"torso": BodyPartStatus.HEALTHY}
    assert await money(uid) == (Decimal("900"), 2)


async def test_two_body_parts_with_different_deadlines(async_session, test_client):
    uid = await player(async_session)
    hid = await wounded(async_session, uid, "head", "left_leg")
    async with running_server():
        head, leg = await treat(test_client, uid, hid, "head"), await treat(test_client, uid, hid, "left_leg")
        # The Arena is told when the whole hero is free (1 h), not when the first part is (30 min).
        assert 3500 < (await arena(test_client, uid))[hid]["healing_remaining_sec"] <= 3600
        await ends(leg, -1)
        deadline = asyncio.get_running_loop().time() + SOON
        while (await body(hid))["left_leg"] != BodyPartStatus.HEALTHY:
            assert asyncio.get_running_loop().time() < deadline, "the first finished part was not closed"
            await asyncio.sleep(.2)
        assert (await body(hid))["head"] == BodyPartStatus.INJURED
        assert await busy(test_client, uid, hid) == "healing", "the second part is still being treated"
        await ends(head, 1)
        await freed(test_client, uid, hid)
        assert (await arena(test_client, uid))[hid]["healing_remaining_sec"] is None
    assert await body(hid) == {"head": BodyPartStatus.HEALTHY, "left_leg": BodyPartStatus.HEALTHY}
    assert await money(uid) == (Decimal("920"), 2)


async def test_speedup_beside_the_closing_task_charges_once(async_session, test_client):
    uid = await player(async_session)
    hurried, late = await wounded(async_session, uid, "head"), await wounded(async_session, uid, "head")

    async def speedup(order, key):
        response = await test_client.post(f"/healing/orders/{order}/speedup", headers=headers(uid),
                                          json={"hours": 1, "operation_id": key})
        assert response.status_code == 200, response.text
        return response.json()["charged_gold"]

    async with running_server():
        order = await treat(test_client, uid, hurried)
        assert await asyncio.gather(*(speedup(order, "same") for _ in range(3))) == [100, 100, 100]
        assert await busy(test_client, uid, hurried) is None
        assert await money(uid) == (Decimal("850"), 2)

        # Gold offered at the very moment the time runs out buys nothing.
        order = await treat(test_client, uid, late)
        await ends(order, -1)
        assert await asyncio.gather(*(speedup(order, f"late-{n}") for n in range(5))) == [0] * 5
        await freed(test_client, uid, late)
    assert await money(uid) == (Decimal("800"), 3)


async def test_simultaneous_and_repeated_closing_changes_nothing_more(async_session, test_client):
    from app.tasks.healing import close_finished_healing
    await close_finished_healing()  # Whatever an earlier failed test left behind.
    uid = await player(async_session)
    hid = await wounded(async_session, uid, "head", "torso")
    orders = [await treat(test_client, uid, hid, part) for part in ("head", "torso")]
    for order in orders:
        await ends(order, -1)

    results = await asyncio.gather(*(close_finished_healing() for _ in range(6)))
    assert [failed for _, failed in results] == [set()] * 6
    assert sum(closed for closed, _ in results) == 2, "each treatment is closed by exactly one of them"
    assert await busy(test_client, uid, hid) is None

    # New wounds after the treatment. Only the one paid for again is healed: the old,
    # already closed order of the head must not be used a second time.
    async with AsyncSessionLocal.begin() as db:
        await db.execute(text("UPDATE hero_body_parts SET status='INJURED' WHERE hero_id=:h"), {"h": hid})
    assert await close_finished_healing() == (0, set())
    await ends(await treat(test_client, uid, hid, "torso"), -1)
    assert await close_finished_healing() == (1, set())
    assert await body(hid) == {"head": BodyPartStatus.INJURED, "torso": BodyPartStatus.HEALTHY}
    async with AsyncSessionLocal() as db:
        rows = (await db.scalars(select(HeroHealOrder).where(HeroHealOrder.hero_id == hid))).all()
        assert all(row.status == HealStatus.completed and row.completed_at == row.completes_at for row in rows)
    assert await money(uid) == (Decimal("850"), 3)


@pytest.mark.parametrize("moment", ["while closing", "at commit"])
async def test_one_broken_hero_does_not_stop_the_others(async_session, test_client, monkeypatch, moment):
    uid = await player(async_session)
    heroes = [await wounded(async_session, uid, "head") for _ in range(3)]
    for hid in heroes:
        await ends(await treat(test_client, uid, hid), -1)
    before, broken, after = heroes
    original, failures = HeroHealingService._resolve_locked, []

    async def failing(self, hero, now):
        hid = hero.id
        result = await original(self, hero, now)
        if hid == broken:
            failures.append(hid)
            if moment == "at commit":
                # The database checks this only at COMMIT: a claim without a source.
                await self.db.execute(text(
                    "INSERT INTO hero_activity_claims(hero_id,owner_id,owner_epoch,kind,operation_id) "
                    "VALUES(:h,:u,1,'queue','0')"), {"h": hid, "u": uid})
            else:
                await self.db.execute(text("SELECT 1/0"))
        return result

    monkeypatch.setattr(HeroHealingService, "_resolve_locked", failing)
    async with running_server():
        await freed(test_client, uid, before, after)
        assert failures, "the breakage must really have happened"
        assert await busy(test_client, uid, broken) == "healing"
        assert await body(broken) == {"head": BodyPartStatus.INJURED}
        await asyncio.sleep(5)
        assert len(failures) == 1, "a broken hero is retried later, not at every pass"
    monkeypatch.setattr(HeroHealingService, "_resolve_locked", original)
    async with running_server():
        await freed(test_client, uid, broken)
    assert await money(uid) == (Decimal("850"), 3)


async def test_a_hero_locked_by_another_command_is_closed_later(async_session, test_client):
    uid = await player(async_session)
    held, other = await wounded(async_session, uid, "head"), await wounded(async_session, uid, "head")
    for hid in (held, other):
        await ends(await treat(test_client, uid, hid), -1)
    async with running_server():
        async with AsyncSessionLocal.begin() as db:
            await db.execute(text("SELECT id FROM heroes WHERE id=:h FOR UPDATE"), {"h": held})
            await freed(test_client, uid, other)
            assert await busy(test_client, uid, held) == "healing"
        await freed(test_client, uid, held)
    assert await money(uid) == (Decimal("900"), 2)
