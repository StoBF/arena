"""Independent-connection probes for Stage 1. Only the explicit disposable PG fixture."""
import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.database.models.battle import BattleQueueEntry
from app.database.models.battle_room import BattleRoom, BattleRoomStatus
from app.database.models.hero import Hero
from app.database.session import AsyncSessionLocal
from app.services.auction_lot import AuctionLotService
from app.services.hero import HeroService
from tests.database_isolation import disposable_database_url
from tests.test_combat_v2_hardening import _hero, _user
from tests.test_equipment_physical_integrity import headers

pytestmark = pytest.mark.asyncio


async def _raid_member(db, user_id, *, state):
    from app.database.models.raid_canonical import RaidRoomParticipant
    from tests.test_mvp07_raid_integrity import reserved_case

    hero, room, reservation = await reserved_case(db, user_id)
    room.state = state
    reservation.expected_hero_ownership_version = hero.owner_epoch
    participant = RaidRoomParticipant(id=str(uuid4()), room_id=room.id,
        user_id=user_id, hero_id=hero.id, reservation_id=reservation.id,
        expected_hero_ownership_version=hero.owner_epoch, operation_key=str(uuid4()))
    db.add(participant)
    await db.commit()
    return hero, room, reservation, participant


async def test_raid_old_room_does_not_follow_sold_hero(actors, test_client):
    from app.database.models.raid_canonical import RaidRoomLockSnapshot
    from app.routers.raid_lifecycle import _serialize
    from app.services.raid_lifecycle import RaidRoomService

    a, b, *_ = actors
    async with AsyncSessionLocal() as db:
        hero, room, _, member = await _raid_member(db, a, state="PREPARING")
        endpoint = f"/raid-v2/rooms/{room.id}"
        active = (await test_client.get(endpoint)).json()["participants"][0]
        assert active["hero"]["id"] == hero.id
        assert not {"expected_hero_ownership_version", "reservation_id", "operation_key"} & active.keys()
        await RaidRoomService(db).leave({"user_id": a}, room_id=room.id,
                                         hero_id=hero.id, operation_key=str(uuid4()))
        hero.owner_id = b
        hero.name = "Private newer owner"
        await db.commit()
        old = (await test_client.get(endpoint)).json()["participants"][0]
        assert old["participant_state"] == "LEFT" and old["user_id"] == a
        assert "hero" not in old and "hero_name" not in old
        assert member.operation_key not in str(old)
    public = _serialize(RaidRoomLockSnapshot(snapshot_json={"participants": [{"owner_epoch": 3}]},
                                            physical_sources=[{"item_instance_id": 88}]))
    assert not {"physical_sources", "snapshot_json", "rng_seed"} & public.keys()


async def test_raid_ready_replay_does_not_reconsent_or_create_unowned_linkage(actors):
    from app.database.models.raid_canonical import RaidCombatLinkage, RaidRoomParticipant, RaidCanonicalRoom
    from app.services.raid_lifecycle import RaidLifecycleError, RaidRoomService

    actor = {"user_id": actors[0]}
    key = str(uuid4())
    async with AsyncSessionLocal() as db:
        hero, room, _, member = await _raid_member(db, actors[0], state="PREPARING")
        room.is_active_challenge = True
        await db.commit()
        service = RaidRoomService(db)
        snapshot = await service.lock(actor, room_id=room.id, operation_key=str(uuid4()))
        ids = dict(room_id=room.id, hero_id=hero.id)
        member_id = member.id
        first = dict(expected_lock_id=snapshot.id, expected_readiness_version=member.readiness_state_version)
        await service.ready(actor, **ids, ready=True, operation_key=key, **first)
        await service.ready(actor, **ids, ready=False, operation_key=str(uuid4()))
        await service.ready(actor, **ids, ready=True, operation_key=key, **first)
        await db.refresh(member)
        assert not member.is_ready and room.state == "LOCKED"
        with pytest.raises(RaidLifecycleError) as conflict:
            await service.ready(actor, **ids, ready=False, operation_key=key)
        assert conflict.value.code == "RAID_OPERATION_KEY_CONFLICT"
        await service.ready(actor, **ids, ready=True, operation_key=str(uuid4()),
                            expected_lock_id=snapshot.id, expected_readiness_version=member.readiness_state_version)
        assert room.state == "READY_COUNTDOWN"
        with pytest.raises(RaidLifecycleError) as collision:
            await service.start(actor, room_id=room.id, early=True, operation_key=f"transition:{key}")
        assert collision.value.code == "RAID_OPERATION_KEY_CONFLICT"
        await db.rollback()
    async with AsyncSessionLocal() as db:
        assert (await db.get(RaidRoomParticipant, member_id)).is_ready
        assert (await db.get(RaidCanonicalRoom, ids["room_id"])).state == "READY_COUNTDOWN"
        assert not await db.scalar(select(RaidCombatLinkage.id).where(RaidCombatLinkage.room_id == ids["room_id"]))


async def test_raid_nonparticipant_cannot_release_running_claim(actors):
    from app.services.raid_lifecycle import RaidLifecycleError, RaidRoomService
    async with AsyncSessionLocal() as db:
        hero, room, _, _ = await _raid_member(db, actors[0], state="RUNNING")
        with pytest.raises(RaidLifecycleError):
            await RaidRoomService(db).cancel({"user_id": actors[1]}, room_id=room.id,
                                             operation_key=str(uuid4()), reason="not my room")
        assert await db.scalar(text("SELECT operation_id FROM hero_activity_claims WHERE hero_id=:h"),
                               {"h": hero.id}) == room.id


@pytest.mark.parametrize("bridge", ["IN_PROGRESS", "LOCKED_BY_WORKER", "UNRESOLVED_RESULT", "PENDING"])
async def test_raid_admin_cancel_fences_stopped_work_only(actors, bridge):
    from app.database.models.raid_canonical import RaidCombatLinkage, RaidLifecycleTransition, RaidCanonicalRoom
    from app.services.raid_lifecycle import RaidAdminService, RaidLifecycleError

    async with AsyncSessionLocal() as setup:
        hero, room, _, _ = await _raid_member(setup, actors[0], state="STARTING")
        hero_id, room_id, link_id, key = hero.id, room.id, str(uuid4()), str(uuid4())
        setup.add(RaidCombatLinkage(id=link_id, room_id=room_id, logical_operation_key=f"raid-start:{room_id}",
            status="IN_PROGRESS" if bridge == "IN_PROGRESS" else "PENDING",
            combat_battle_uuid=str(uuid4()) if bridge == "UNRESOLVED_RESULT" else None))
        await setup.commit()
    async with AsyncSessionLocal() as worker, AsyncSessionLocal() as db:
        if bridge == "LOCKED_BY_WORKER":
            await worker.get(RaidCombatLinkage, link_id, with_for_update=True)
        command = RaidAdminService(db).cancel_room({"user_id": actors[1], "role": "admin"},
            room_id=room_id, operation_key=key, reason="operator recovery")
        if bridge == "PENDING":
            await command
        else:
            with pytest.raises(RaidLifecycleError) as conflict:
                await asyncio.wait_for(command, timeout=5)
            assert conflict.value.code == "RAID_EXECUTION_IN_FLIGHT"
            await db.rollback()
    async with AsyncSessionLocal() as db:
        claim = await db.scalar(text("SELECT operation_id FROM hero_activity_claims WHERE hero_id=:h"),
                                {"h": hero_id})
        link = await db.get(RaidCombatLinkage, link_id)
        room = await db.get(RaidCanonicalRoom, room_id)
        audit = await db.scalar(select(RaidLifecycleTransition.id).where(
            RaidLifecycleTransition.operation_key == f"operator:{key}"))
        if bridge == "PENDING":
            assert room.state == "CANCELLED" and link.status == "FAILED_TERMINAL"
            assert link.outcome == "CANCELLED" and claim is None and audit
        else:
            assert room.state == "STARTING" and claim == room_id and audit is None
            assert link.status == ("IN_PROGRESS" if bridge == "IN_PROGRESS" else "PENDING")


@pytest_asyncio.fixture
async def actors(async_session):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Only explicitly provisioned PostgreSQL can prove the claim/fencing protocol")
    expected = make_url(disposable_database_url(os.environ.get("ARENA_TEST_DATABASE_URL"), postgres_only=True))
    assert expected == make_url(settings.DATABASE_URL)
    identity = (await async_session.execute(text("SELECT current_database(),inet_server_port()"))).one()
    assert identity == (expected.database, expected.port or 5432)
    a = await _user(async_session, "activityA")
    b = await _user(async_session, "activityB")
    hero = await _hero(async_session, owner_id=a.id, name="Activity fixture")
    other = await _hero(async_session, owner_id=a.id, name="Unrelated fixture")
    enemy = await _hero(async_session, owner_id=b.id, name="No consent")
    await async_session.commit()
    return a.id, b.id, hero.id, other.id, enemy.id


@pytest.mark.parametrize("route", ["duel", "team", "pvp", "live"])
async def test_untrusted_battle_writes_are_retired(actors, test_client, async_session, route):
    a, b, hid, _, enemy = actors
    path, body = {
        "duel": (f"/battle/duel?hero_id={hid}&enemy_id={enemy}", None),
        "team": ("/battle/team", {"hero_ids": [hid], "enemy_ids": [enemy]}),
        "pvp": ("/pvp/match", {"player1_id": a, "player2_id": b}),
        "live": ("/live-battles/create", {"heroes_a": [{"id": hid, "user_id": a}],
                                            "heroes_b": [{"id": enemy, "user_id": b}]})
    }[route]
    auth = headers(a)
    if route == "live":
        from app.database.models.user import User
        from app.utils.jwt import create_access_token
        (await async_session.get(User, a)).role = "admin"
        await async_session.commit()
        auth = {"Authorization": "Bearer " + create_access_token({"sub":str(a), "role":"admin"})}
    result = await test_client.post(path, headers=auth, json=body)
    assert result.status_code == 410, result.text
    assert result.json()["detail"]["code"] == "UNVERIFIED_BATTLE_MUTATION_RETIRED"
    async with AsyncSessionLocal() as db:
        assert all(not h.is_dead for h in (await db.scalars(select(Hero).where(Hero.id.in_([hid, enemy])))).all())


async def test_real_sale_and_return_preserve_identity_but_not_epoch(actors):
    a, b, hid, _, _ = actors
    for epoch, (buyer, seller) in enumerate([(b, a), (a, b)], 1):
        async with AsyncSessionLocal() as db:
            listing = await AuctionLotService(db).create_auction_lot(
                hid, seller, Decimal("10.00"), 24, Decimal("20.00"), str(uuid4()), expected_owner_epoch=epoch)
            await db.commit()
            lid = listing.id
        async with AsyncSessionLocal() as db:
            await AuctionLotService(db).close_auction_lot(lid, buyer_id=buyer)
            await db.commit()
    async with AsyncSessionLocal() as db:
        h = await db.get(Hero, hid)
        assert (h.owner_id, h.owner_epoch, h.life_version) == (a, 3, 1)
        history = (await db.execute(text("SELECT owner_id,owner_epoch,ended_at IS NULL FROM hero_owner_history "
                                           "WHERE hero_id=:h ORDER BY owner_epoch"), {"h":hid})).all()
        assert history == [(a,1,False), (b,2,False), (a,3,True)]
        assert await db.scalar(text("SELECT count(*) FROM hero_activity_claims WHERE hero_id=:h"), {"h":hid}) == 0
        assert await db.scalar(text("SELECT count(*) FROM chat_messages WHERE event_key LIKE :k"),
                               {"k":f"hero-transfer:{hid}:%"}) == 4
    for stale in (None, 1, 2):
        async with AsyncSessionLocal() as db:
            with pytest.raises(HTTPException) as error:
                await HeroService(db).delete_hero(hid, a, expected_owner_epoch=stale)
            assert error.value.detail["code"] == "HERO_OWNER_EPOCH_CONFLICT"
    async with AsyncSessionLocal() as db:
        await HeroService(db).heal_hero(hid, a, expected_owner_epoch=3)


async def test_queue_excludes_heal_and_delete_until_authorized_release(actors):
    a, _, hid, other, _ = actors
    async with AsyncSessionLocal.begin() as db:
        db.add(BattleQueueEntry(hero_id=hid, player_id=a))
    async with AsyncSessionLocal() as db:
        with pytest.raises(HTTPException) as error:
            await HeroService(db).heal_hero(hid, a)
        assert error.value.status_code == 409
        await db.rollback()
        with pytest.raises(HTTPException):
            await HeroService(db).delete_hero(hid, a)
        await db.rollback()
        await HeroService(db).heal_hero(other, a)
    async with AsyncSessionLocal.begin() as db:
        from app.services.battle_queue_matchmaking import cancel_owned_queue
        qid = await db.scalar(select(BattleQueueEntry.id).where(BattleQueueEntry.player_id == a))
        assert await cancel_owned_queue(db, a, qid) == 1
    async with AsyncSessionLocal() as db:
        await HeroService(db).heal_hero(hid, a)


async def test_pending_claim_aba_and_stale_worker_fence(actors):
    from app.services.hero_activity import acquire_claim, release_claim, takeover_claim
    a, _, hid, _, _ = actors
    request = dict(hero_id=hid, owner_epoch=1, kind="practice", operation_id=str(uuid4()), attempt=1)
    async with AsyncSessionLocal.begin() as db:
        await acquire_claim(db, owner_id=a, **request)
    async with AsyncSessionLocal.begin() as db:
        assert await takeover_claim(db, **request, next_attempt=2)
    async with AsyncSessionLocal.begin() as db:
        assert not await release_claim(db, **request)
        assert not await takeover_claim(db, **request, next_attempt=3)
    async with AsyncSessionLocal() as db:
        with pytest.raises(HTTPException):
            await AuctionLotService(db).create_auction_lot(hid,a,Decimal("10.00"),24)
    async with AsyncSessionLocal.begin() as db:
        assert await release_claim(db, **dict(request, attempt=2))
    async with AsyncSessionLocal.begin() as db:
        assert not await release_claim(db, **dict(request, attempt=2))


@pytest.mark.parametrize("first", ["queue", "room"])
async def test_conflicting_postgres_claims_in_both_commit_orders(actors, first):
    a, _, hid, _, _ = actors
    staged, contending = asyncio.Event(), asyncio.Event()
    pids = set()

    async def attempt(kind):
        try:
            async with AsyncSessionLocal.begin() as db:
                await db.execute(text("SET LOCAL lock_timeout='10s'"))
                pids.add(await db.scalar(text("SELECT pg_backend_pid()")))
                if first != kind:
                    await staged.wait()
                    contending.set()
                if kind == "queue":
                    db.add(BattleQueueEntry(hero_id=hid, player_id=a))
                else:
                    db.add(BattleRoom(creator_id=a, team_a_ids=[a], team_a_hero_ids=[hid],
                                      status=BattleRoomStatus.waiting))
                await db.flush()
                if first == kind:
                    staged.set()
                    await contending.wait()
            return kind
        except IntegrityError as exc:
            assert "HERO_ACTIVITY_CONFLICT" in str(exc)
            return "conflict"
    outcomes = await asyncio.wait_for(asyncio.gather(attempt("queue"), attempt("room")), timeout=20)
    assert len(pids) == 2 and sorted(outcomes) == sorted([first, "conflict"])
    async with AsyncSessionLocal() as db:
        row = (await db.execute(text("SELECT kind,owner_id,owner_epoch FROM hero_activity_claims WHERE hero_id=:h"),
                                {"h":hid})).one()
        assert row == (first,a,1)


async def test_live_queue_claim_cannot_be_cleared_or_hijacked(actors):
    a, _, hid, other, _ = actors
    async with AsyncSessionLocal.begin() as db:
        db.add(BattleQueueEntry(hero_id=hid, player_id=a))
    with pytest.raises(IntegrityError, match="HERO_ACTIVITY_RECONCILIATION_REQUIRED"):
        async with AsyncSessionLocal.begin() as db:
            await db.execute(text("DELETE FROM hero_activity_claims WHERE hero_id=:h"), {"h":hid})
    async with AsyncSessionLocal.begin() as db:
        from app.services.hero_activity import acquire_claim
        assert await acquire_claim(db, hero_id=other, owner_id=a, owner_epoch=1, kind="practice",
                                   operation_id=str(uuid4()))
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text("SELECT count(*) FROM hero_activity_reconciliation")) == 0
        assert await db.scalar(text("SELECT kind FROM hero_activity_claims WHERE hero_id=:h"), {"h":hid}) == "queue"


async def test_revoke_before_admission_commit_rechecks_prior_ownership(actors):
    from app.services.hero_activity import acquire_claim
    a,b,hid,_,_ = actors
    entered, competing = asyncio.Event(), asyncio.Event()

    async def transfer():
        async with AsyncSessionLocal.begin() as db:
            hero = await db.get(Hero, hid, with_for_update={"of": Hero})
            hero.owner_id = b
            await db.flush()
            entered.set()
            await competing.wait()

    async def admit():
        async with AsyncSessionLocal() as db:
            # Detached/cached proof was valid before the other transaction.
            await entered.wait()
            hero = await db.get(Hero, hid)
            assert (hero.owner_id, hero.owner_epoch) == (a,1)
            competing.set()
            with pytest.raises(HTTPException) as stale:
                await acquire_claim(db, hero_id=hid, owner_id=a, owner_epoch=1,
                                   kind="practice", operation_id=str(uuid4()))
            assert stale.value.detail["code"] == "HERO_OWNER_EPOCH_CONFLICT"
            await db.rollback()

    await asyncio.wait_for(asyncio.gather(transfer(), admit()), timeout=30)
    async with AsyncSessionLocal() as db:
        hero = await db.get(Hero, hid)
        assert (hero.owner_id, hero.owner_epoch) == (b,2)
        assert await db.scalar(text("SELECT count(*) FROM hero_activity_claims WHERE hero_id=:h"), {"h":hid}) == 0


async def test_disjoint_lot_receipts_and_terminal_no_new_owner_data(actors, test_client):
    a,b,hid,_,enemy = actors
    key = str(uuid4())
    lots = {}
    for seller, hero_id in ((a,hid), (b,enemy)):
        auth = {**headers(seller), "Idempotency-Key":key}
        body = {"hero_id":hero_id, "starting_price":"4.00", "buyout_price":"5.00","duration":24}
        response = await test_client.post("/auctions/lots", json=body, headers=auth)
        assert response.status_code == 200, response.text
        lots[seller] = response.json()["id"]
    assert lots[a] != lots[b]
    buyer_auth = {**headers(b),"Idempotency-Key":key}
    sale = await test_client.post(f"/auctions/lots/{lots[a]}/buyout", headers=buyer_auth)
    assert sale.status_code == 200, sale.text
    replay = await test_client.post(f"/auctions/lots/{lots[a]}/buyout", headers=buyer_auth)
    assert replay.status_code == 200 and replay.json() == sale.json()
    conflict = await test_client.post(f"/auctions/lots/{lots[b]}/buyout", headers=buyer_auth)
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "WALLET_INTENT_CONFLICT"
    original = await test_client.get(f"/auctions/lots/commands/{key}", headers=headers(a))
    assert original.status_code == 200 and original.json()["id"] == lots[a]
    assert original.json()["hero_detail"] is None and original.json()["hero"] is None
    assert (await test_client.delete(f"/heroes/{hid}", headers=headers(b))).status_code == 409
    refreshed = (await test_client.get(f"/heroes/{hid}", headers=headers(b))).json()
    assert refreshed["owner_epoch"] == 2
    assert (await test_client.post(f"/heroes/{hid}/heal?expected_owner_epoch=2", headers=headers(b))).status_code == 200


async def test_five_way_mixed_admission_has_exactly_one_commit(actors):
    """Five independent PostgreSQL sessions; no execution or artificial winner."""
    from app.database.models.game_systems import HeroHealOrder, HealStatus
    from app.database.models.hero import HeroBodyPart, BodyPartStatus
    from app.database.models.models import AuctionLot
    from app.database.models.raid_canonical import RaidHeroReservation
    from app.database.models.user import User
    from app.domain.management_health import health_reference
    from app.services.hero_healing_service import HeroHealingService
    from app.services.raid_lifecycle import RaidLifecycleError, RaidRoomService
    from tests.test_mvp07_raid_integrity import reserved_case

    a, _, hid, other, _ = actors
    async with AsyncSessionLocal() as db:
        _, room, _ = await reserved_case(db, a)
        room_id = room.id
        hero = await db.get(Hero, hid)
        hero.current_hp = health_reference(hero).max_hp
        db.add(HeroBodyPart(hero_id=hid, part_name="head", max_hp=100,
                            current_hp=50, status=BodyPartStatus.INJURED))
        await db.commit()
        original_balance = (await db.get(User,a)).balance

    commands = ["queue","raid","healing","listing","delete"]
    gate, pids = asyncio.Event(), set()

    async def command(kind):
        async with AsyncSessionLocal() as db:
            try:
                await db.execute(text("SET LOCAL lock_timeout='20s'"))
                pids.add(await db.scalar(text("SELECT pg_backend_pid()")))
                if len(pids) == len(commands):
                    gate.set()
                await gate.wait()
                if kind == "queue":
                    db.add(BattleQueueEntry(hero_id=hid, player_id=a))
                elif kind == "raid":
                    await RaidRoomService(db).join({"user_id":a,"role":"user"}, room_id=room_id,
                                                   hero_id=hid,operation_key=str(uuid4()))
                elif kind == "healing":
                    await HeroHealingService(db).start_heal(hid,a,"head",operation_id=str(uuid4()))
                elif kind == "listing":
                    await AuctionLotService(db).create_auction_lot(hid,a,Decimal("10.00"),24)
                else:
                    await HeroService(db).delete_hero(hid,a)
                await db.commit()
                return kind
            except (HTTPException, RaidLifecycleError) as exc:
                assert exc.status_code in {400,403,404,409}
            except IntegrityError as exc:
                assert "HERO_ACTIVITY" in str(exc)
            finally:
                await db.rollback()
        return None

    outcomes = await asyncio.wait_for(asyncio.gather(*(command(k) for k in commands)), 60)
    wins = [outcome for outcome in outcomes if outcome]
    assert len(pids) == 5 and len(wins) == 1, outcomes
    async with AsyncSessionLocal() as db:
        hero = await db.get(Hero, hid)
        surviving = {
            "queue": await db.scalar(select(BattleQueueEntry.id).where(BattleQueueEntry.hero_id == hid)),
            "raid": await db.scalar(select(RaidHeroReservation.id).where(RaidHeroReservation.hero_id == hid)),
            "healing": await db.scalar(select(HeroHealOrder.id).where(HeroHealOrder.hero_id == hid,
                                                                    HeroHealOrder.status == HealStatus.in_progress)),
            "listing": await db.scalar(select(AuctionLot.id).where(AuctionLot.hero_id == hid)),
            "delete": hero.is_deleted,
        }
        assert [k for k,v in surviving.items() if v] == wins
        assert await db.scalar(text("SELECT count(*) FROM hero_activity_reconciliation")) == 0
        assert await db.scalar(text("SELECT kind FROM hero_activity_claims WHERE hero_id=:h"),
                               {"h":hid}) == (None if wins == ["delete"] else wins[0])
        payer = await db.get(User,a)
        assert (payer.balance < original_balance) == (wins == ["healing"])
        assert payer.reserved == 0
        assert not (await db.get(Hero, other)).is_deleted


async def test_retention_preserves_lot_history(actors):
    from datetime import datetime, timedelta
    from app.database.models.models import AuctionLot
    from app.tasks.cleanup import delete_expired_heroes
    a, _, hid, other, _ = actors
    async with AsyncSessionLocal() as db:
        lot = await AuctionLotService(db).create_auction_lot(hid,a,Decimal("10.00"),24)
        await db.commit()
        lid=lot.id
        await AuctionLotService(db).delete_auction_lot(lid,a)
        await db.commit()
        for hero_id in (hid,other):
            hero = await db.get(Hero, hero_id)
            hero.is_deleted, hero.deleted_at = True, datetime.utcnow() - timedelta(days=9)
        await db.commit()
    async with AsyncSessionLocal.begin() as db:
        await delete_expired_heroes(db, datetime.utcnow() - timedelta(days=7))
    async with AsyncSessionLocal() as db:
        assert (await db.get(AuctionLot,lid)).status == "cancelled"
        assert (await db.get(Hero,hid)).is_deleted
        assert await db.get(Hero,other) is None


async def test_stale_cancel_and_submission_receipt_never_replace_successor(actors, test_client):
    from app.main import app
    from app.services.battle_execution.contract import ExecutionPolicy
    from unittest.mock import patch
    a, _, hid, other, _ = actors
    key = str(uuid4())
    auth = headers(a)
    # Match the managed queue policy while keeping the worker process offline.
    from app.services.battle_execution import planning
    with patch.object(planning, "policy_from_request", return_value=ExecutionPolicy(enabled=True)):
        async with AsyncSessionLocal.begin() as db:
            # Previous unrelated queue fixtures would otherwise match this
            # solo cancellation test. This test runs in the guarded DB only.
            await db.execute(text("DELETE FROM battle_queue"))
        submit = "/battle/queue/submit"
        cancel = "/battle/queue/cancel"
        request = {"hero_id": hid, "operation_key": key}
        first = await test_client.post(submit,headers=auth,json=request)
        assert first.status_code == 200, first.text
        queue_id = first.json()["queue_id"]
        replay = await test_client.post(submit,headers=auth,json=request)
        assert replay.json() == first.json()
        conflict = await test_client.post(submit,headers=auth,json=dict(request,hero_id=other))
        assert conflict.status_code == 409
        assert (await test_client.post(cancel,headers=auth,json={})).status_code == 409
        done = await test_client.post(cancel,headers=auth,json={"queue_id":queue_id})
        assert done.status_code == 200 and done.json()["cancelled_count"] == 1
        second = await test_client.post(submit,headers=auth,json={"hero_id":other,"operation_key":str(uuid4())})
        assert second.status_code == 200 and second.json()["queue_id"] != queue_id
        assert (await test_client.post(cancel,headers=auth,json={"queue_id":queue_id})).json() == done.json()
        assert (await test_client.post(submit,headers=auth,json=request)).json() == first.json()
        async with AsyncSessionLocal() as db:
            assert (await db.scalar(select(BattleQueueEntry.id).where(
                BattleQueueEntry.player_id == a))) == second.json()["queue_id"]
