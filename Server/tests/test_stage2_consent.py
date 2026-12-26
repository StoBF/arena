"""Consent ordering against live PostgreSQL; all HTTP requests use ordinary sessions."""
import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, text, func

from app.core.config import settings
from app.database.models.battle_room import BattleRoom, BattleRoomMode
from app.database.models.raid_canonical import RaidCombatLinkage, RaidRoomParticipant
from app.database.session import AsyncSessionLocal
from app.services.raid_lifecycle import RaidRoomService
from tests.test_combat_v2_hardening import _user, _hero, _room
from tests.test_equipment_physical_integrity import headers
from tests.test_stage1_hero_activity import _raid_member

pytestmark = pytest.mark.asyncio


async def arena_case(db):
    users = [await _user(db, "consent_" + uuid4().hex[:8]) for _ in range(2)]
    heroes = [[(await _hero(db, owner_id=u.id, name=uuid4().hex[:8])).id for _ in range(5)] for u in users]
    room = await _room(db, creator_id=users[0].id, mode=BattleRoomMode.five_v_five,
        team_a_ids=[users[0].id], team_b_ids=[users[1].id],
        team_a_hero_ids=heroes[0], team_b_hero_ids=heroes[1])
    room.planning_ends_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5)
    await db.commit()
    return f"/battle/room/{room.id}", users[0].id, users[1].id, heroes


async def raid_case(db, monkeypatch):
    for key in ("RAID_V2_ENABLED", "RAID_WRITES_ENABLED"):
        monkeypatch.setattr(settings, key, True)
    user = await _user(db, "consent_" + uuid4().hex[:8])
    hero, room, _, member = await _raid_member(db, user.id, state="PREPARING")
    room.is_active_challenge = True
    await db.commit()
    await RaidRoomService(db).lock({"user_id":user.id}, room_id=room.id, operation_key=str(uuid4()))
    return f"/raid-v2/rooms/{room.id}", user.id, hero.id, member.id


async def vote(client, url, uid, ready, token, *, hero=None, intent=None):
    payload = {"consent_token":token}
    if hero is not None:
        payload = dict(token or {}, hero_id=hero, ready=ready)
    path = "/ready" if hero is not None or ready else "/unready"
    return await client.post(url + path, headers={**headers(uid), "Idempotency-Key":intent or str(uuid4())}, json=payload)


async def view(client, url, uid, hero=None):
    response = await client.get(url, headers=headers(uid))
    assert response.status_code == 200, response.text
    data = response.json()
    if hero is not None:
        member = next(p for p in data["participants"] if p["hero_id"] == hero)
        return {"expected_readiness_version": member["readiness_state_version"],
                "expected_lock_id": data["lock_id"]}, member["is_ready"]
    return data.get("consent_token"), uid in data["ready_a"] + data["ready_b"]


@pytest.mark.parametrize("kind", ["raid", "arena"])
async def test_unseen_ready_after_noop_withdrawal(async_session, test_client, monkeypatch, kind):
    if kind == "raid":
        url, uid, hero, _ = await raid_case(async_session, monkeypatch)
    else:
        url, uid, _, _ = await arena_case(async_session)
        hero = None
    token, initial = await view(test_client, url, uid, hero)
    assert not initial
    previous = str(uuid4())
    withdrawal = str(uuid4())
    cancel = await vote(test_client, url, uid, False, token, hero=hero, intent=withdrawal)
    delayed = await vote(test_client, url, uid, True, token, hero=hero, intent=previous)
    fresh, ready = await view(test_client, url, uid, hero)
    print("first-delivery", kind, "withdraw", cancel.status_code, "delayed", delayed.status_code, "ready", ready)
    assert (cancel.status_code, delayed.status_code, ready) == (200, 409, False)
    assert fresh and fresh != token
    assert (await vote(test_client, url, uid, True, None, hero=hero)).status_code == 409
    assert (await vote(test_client, url, uid, False, token, hero=hero, intent=withdrawal)).status_code == 200
    assert await view(test_client, url, uid, hero) == (fresh, False)
    assert (await vote(test_client, url, uid, True, fresh, hero=hero)).status_code == 200
    final, ready = await view(test_client, url, uid, hero)
    assert ready and final != fresh
    assert (await vote(test_client, url, uid, False, token, hero=hero, intent=withdrawal)).status_code == 200
    assert await view(test_client, url, uid, hero) == (final, True)


async def test_arena_withdrawal_beats_queued_start_then_single_start(async_session, test_client, monkeypatch):
    from app.main import app
    from app.database.models.combat_execution import CombatExecutionJob
    from app.routers import battle_room
    from app.services.battle_execution.contract import ExecutionPolicy

    url, uid, other, _ = await arena_case(async_session)
    room_id = int(url.rsplit("/", 1)[1])
    a, _ = await view(test_client, url, uid)
    b, _ = await view(test_client, url, other)
    # Hold the queued legacy task at entry; withdraw after BOTH votes commit.
    waiting, released, done = asyncio.Event(), asyncio.Event(), asyncio.Event()
    tasks = []
    real_start = battle_room._simulate_and_persist_inner
    async def delayed(rid):
        tasks.append(asyncio.current_task())
        waiting.set()
        try:
            await released.wait()
            await real_start(rid)
        finally:
            done.set()

    with monkeypatch.context() as legacy:
        legacy.setattr(app.state, "battle_execution_policy", ExecutionPolicy(), raising=False)
        legacy.setattr(battle_room, "_simulate_and_persist", delayed)
        assert (await vote(test_client, url, uid, True, a)).status_code == 200
        assert (await vote(test_client, url, other, True, b)).status_code == 200
        await asyncio.wait_for(waiting.wait(), 10)
        try:
            current, ready = await view(test_client, url, uid)
            assert ready
            assert (await vote(test_client, url, uid, False, current)).status_code == 200
        finally:
            released.set()
            await asyncio.wait_for(done.wait(), 15)
            await asyncio.gather(*tasks)
    async with AsyncSessionLocal() as db:
        saved = await db.get(BattleRoom, room_id)
        assert saved.status.value == "planning" and not saved.ready_a and saved.ready_b == [other]
        assert not await db.scalar(select(CombatExecutionJob.job_id).where(CombatExecutionJob.room_id == room_id))
    monkeypatch.setattr(app.state, "battle_execution_policy", ExecutionPolicy(enabled=True), raising=False)
    monkeypatch.setattr(app.state, "battle_execution_automatic_duels_only", False, raising=False)
    current, _ = await view(test_client, url, uid)
    key = str(uuid4())
    first, second = await asyncio.gather(*(vote(test_client, url, uid, True, current, intent=key) for _ in range(2)))
    assert first.status_code == second.status_code == 200, [first.text, second.text]
    assert first.json()["execution"]["job_id"] == second.json()["execution"]["job_id"]
    async with AsyncSessionLocal() as db:
        actual = (await db.scalars(select(CombatExecutionJob).where(CombatExecutionJob.room_id == room_id))).all()
        assert len(actual) == 1 and actual[0].state == "QUEUED"
    cancelled = await test_client.post(url + "/cancel-execution", headers=headers(uid), json={})
    assert cancelled.status_code == 200, cancelled.text
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text(
            "SELECT count(*) FROM hero_activity_claims WHERE kind='room' AND operation_id=:r"
        ), {"r":str(room_id)}) == 0


async def test_arena_roster_aba_intent_replay_and_foreign_consent(async_session, test_client):
    url, uid, enemy, heroes = await arena_case(async_session)
    original, _ = await view(test_client, url, uid)
    other, _ = await view(test_client, url, enemy)
    key = str(uuid4())
    assert (await vote(test_client, url, enemy, True, original)).status_code == 409
    assert (await vote(test_client, url, uid, True, original, intent=key)).status_code == 200
    assert (await vote(test_client, url, uid, False, original, intent=key)).status_code == 409
    for roster in (heroes[0][::-1], heroes[0]):
        reply = await test_client.post(url + "/heroes", headers=headers(uid), json={"hero_ids":roster})
        assert reply.status_code == 200, reply.text
    for actor, previous in ((uid, original), (enemy, other)):
        fresh, ready = await view(test_client, url, actor)
        assert fresh != previous and not ready
        expired = await vote(test_client, url, actor, True, previous)
        assert expired.status_code == 409 and expired.json()["detail"]["consent_token"] == fresh
    assert (await vote(test_client, url, uid, True, original, intent=key)).status_code == 200
    assert not (await view(test_client, url, uid))[1]


async def test_raid_stale_lock_and_unproven_start(async_session, test_client, monkeypatch):
    url, uid, hero, mid = await raid_case(async_session, monkeypatch)
    current, _ = await view(test_client, url, uid, hero)
    for wrong in ({**current, "expected_lock_id":str(uuid4())}, {**current, "expected_readiness_version":True}):
        stale = await vote(test_client, url, uid, True, wrong, hero=hero)
        assert stale.status_code == 409 and stale.json()["detail"]["code"] == "READINESS_STALE"
    assert (await vote(test_client, url, uid, True, current, hero=hero)).status_code == 200
    async with AsyncSessionLocal.begin() as writer:
        member = await writer.get(RaidRoomParticipant, mid, with_for_update=True)
        member.readiness_state_version += 1
    response = await test_client.post(url + "/start", headers={**headers(uid), "Idempotency-Key":str(uuid4())}, json={"early":True})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "RAID_START_NOT_READY"
    async with AsyncSessionLocal() as reader:
        assert not await reader.scalar(select(RaidCombatLinkage.id).where(RaidCombatLinkage.room_id == url.rsplit("/",1)[1]))


@pytest.mark.parametrize("start_first", [False, True])
async def test_raid_start_and_withdraw_serialize_on_room(async_session, monkeypatch, start_first):
    from app.services.raid_lifecycle import RaidLifecycleError
    from app.database.models.raid_canonical import RaidCanonicalRoom, RaidRoomLockSnapshot
    url, uid, hero, mid = await raid_case(async_session, monkeypatch)
    room = url.rsplit("/",1)[1]
    actor = {"user_id":uid}
    member = await async_session.get(RaidRoomParticipant, mid, populate_existing=True)
    lock = await async_session.scalar(select(RaidRoomLockSnapshot.id).where(RaidRoomLockSnapshot.room_id == room))
    await RaidRoomService(async_session).ready(actor, room_id=room, hero_id=hero, ready=True, operation_key=str(uuid4()),
        expected_readiness_version=member.readiness_state_version, expected_lock_id=lock)
    desired = member.readiness_state_version
    async with AsyncSessionLocal() as first, AsyncSessionLocal() as second:
        await first.get(RaidCanonicalRoom, room, with_for_update=True)
        pid = await second.scalar(text("select pg_backend_pid()"))

        async def submit(db, start):
            service = RaidRoomService(db)
            if start:
                return await service.start(actor, room_id=room, operation_key=str(uuid4()), early=True)
            return await service.ready(actor, room_id=room, hero_id=hero, operation_key=str(uuid4()), ready=False,
                                       expected_readiness_version=desired, expected_lock_id=lock)

        pending = asyncio.create_task(submit(second, not start_first))
        try:
            async with asyncio.timeout(15):
                while not await first.scalar(text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))"), {"pid":pid}):
                    assert not pending.done()
            await submit(first, start_first)
            with pytest.raises(RaidLifecycleError) as lost:
                await asyncio.wait_for(pending, 15)
            assert lost.value.code == ("RAID_READINESS_STATE_CONFLICT" if start_first else "RAID_START_NOT_READY")
        finally:
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
            await second.rollback()
    async with AsyncSessionLocal() as db:
        assert (await db.get(RaidRoomParticipant, mid)).is_ready is start_first
        assert await db.scalar(select(func.count()).select_from(RaidCombatLinkage).where(
            RaidCombatLinkage.room_id == room)) == int(start_first)
    if not start_first:
        async with AsyncSessionLocal() as db:
            fresh = await db.get(RaidRoomParticipant, mid)
            await RaidRoomService(db).ready(actor, room_id=room, hero_id=hero, operation_key=str(uuid4()), ready=True,
                expected_readiness_version=fresh.readiness_state_version, expected_lock_id=lock)
        async def start():
            async with AsyncSessionLocal() as db:
                return (await RaidRoomService(db).start(actor, room_id=room, operation_key=str(uuid4()), early=True)).id
        a, b = await asyncio.wait_for(asyncio.gather(start(), start()), 20)
        assert a == b

    # This fixture intentionally has no playable boss. Its committed START
    # must not leave the oldest PENDING job for an unrelated bridge test.
    # Drain only our own room via the existing worker lease and failure path.
    from app.services.raid_combat_bridge import RaidCombatBridgeService
    monkeypatch.setattr(settings, "RAID_COMBAT_BRIDGE_ENABLED", True)
    async with AsyncSessionLocal() as db:
        linkage = (await db.scalars(select(RaidCombatLinkage.id).where(
            RaidCombatLinkage.room_id == room))).one()
        bridge = RaidCombatBridgeService(db)
        claimed = await bridge.claim_pending(linkage_id=linkage)
        assert claimed is not None and claimed.id == linkage
        try:
            result = await bridge.execute(linkage)
            assert result.status == "FAILED_TERMINAL"
            assert result.last_error_code == "RAID_BOSS_DEFINITION_MISSING"
        finally:
            await bridge.release_lease(linkage)


@pytest.mark.parametrize("kind", ["raid", "arena"])
async def test_two_clients_withdraw_before_delayed_ready(async_session, test_client, monkeypatch, kind):
    if kind == "raid":
        url, uid, hero, _ = await raid_case(async_session, monkeypatch)
    else:
        url, uid, _, _ = await arena_case(async_session)
        hero = None
    token, _ = await view(test_client, url, uid, hero)
    assert (await vote(test_client, url, uid, True, token, hero=hero)).status_code == 200
    a, _ = await view(test_client, url, uid, hero)
    b, _ = await view(test_client, url, uid, hero)
    earlier = str(uuid4())
    withdrawal = await vote(test_client, url, uid, False, b, hero=hero)
    later = await vote(test_client, url, uid, True, a, hero=hero, intent=earlier)
    fresh, ready = await view(test_client, url, uid, hero)
    print("first-delivery-after-positive", kind, withdrawal.status_code, later.status_code, ready)
    assert (withdrawal.status_code, later.status_code, ready) == (200, 409, False)
    assert fresh and fresh != a
    assert (await vote(test_client, url, uid, True, fresh, hero=hero)).status_code == 200
