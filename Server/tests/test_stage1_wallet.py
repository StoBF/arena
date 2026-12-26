"""PostgreSQL transactions; tests.database_isolation selects the owned *_test target."""
import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.database.models.user import User
from app.database.session import AsyncSessionLocal


async def account(db, amount=100):
    if db.bind.dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL deferred triggers and row locks")
    name = "w_" + uuid4().hex[:12]
    user = User(username=name, email=name + "@example.test", balance=amount)
    db.add(user)
    await db.commit()
    return int(user.id)


@pytest.mark.asyncio
async def test_wallet_holds_cannot_be_spent_and_no_key_injection(async_session):
    from app.services.wallet import Wallet
    payer = await account(async_session, 110)
    other = await account(async_session)
    w = Wallet(async_session)
    for key in ("capture:training:T", "capture:craft:C"):
        one = await w.spend(payer, "store", key, 500)
        await async_session.commit()
        assert await w.spend(payer, "store", key, 500) == one
        assert await w.spend(other, "store", key, 500) != one
        with pytest.raises(HTTPException) as changed:
            await w.spend(payer, "store", key, 501)
        assert changed.value.status_code == 409
    await w.hold(payer, "external", "training:T", "training:T", 7000)
    await w.hold(payer, "training", "capture:training:T", "T", 2000, terms={"hero": 17})
    await async_session.commit()
    with pytest.raises(HTTPException):
        await w.spend(payer, "store", "another", 1500)
    await async_session.rollback()
    result = await w.capture(payer, "training", "T")
    await async_session.commit()  # response lost
    async with AsyncSessionLocal() as fresh:
        assert await Wallet(fresh).capture(payer, "training", "T") == result
        with pytest.raises(HTTPException):
            await Wallet(fresh).release(payer, "training", "T", "cancelled")
        u = await fresh.get(User, payer, populate_existing=True)
        assert (u.balance, u.reserved) == (80, 70)
        assert not await Wallet(fresh).reconcile(payer)
        assert await fresh.scalar(text(
            "SELECT count(*) FROM wallet_postings WHERE id=:pid AND amount_cents=2000"
        ), {"pid": result["posting_id"]}) == 1


@pytest.mark.asyncio
async def test_wallet_fault_and_release_are_atomic(async_session):
    from app.services.wallet import Wallet
    uid = await account(async_session)
    w = Wallet(async_session)
    await w.hold(uid, "external", "training:T", "training:T", 7000)
    await w.hold(uid, "craft", "T", "C", 2000)
    await async_session.commit()
    await w.capture(uid, "craft", "C")
    await async_session.rollback()  # injected pre-commit failure
    async with AsyncSessionLocal() as db:
        w = Wallet(db)
        u = await db.get(User, uid)
        assert (u.balance, u.reserved) == (100, 90)
        first = await w.release(uid, "craft", "C", "technical_failure")
        await db.commit()
        assert await w.release(uid, "craft", "C", "technical_failure") == first
        await db.refresh(u)
        assert (u.balance, u.reserved) == (100, 70)
        with pytest.raises(HTTPException):
            await w.capture(uid, "craft", "C")
        assert not await w.reconcile(uid)


@pytest.mark.asyncio
async def test_database_denies_orphan_hold_and_invalid_money(async_session):
    from app.services.wallet import Wallet, cents
    uid = await account(async_session)
    for value in (Decimal("1.001"), Decimal("NaN"), Decimal("1e12"), Decimal("1e9999999"), 0.1, True):
        with pytest.raises(HTTPException):
            cents(value)
    with pytest.raises(IntegrityError):
        await async_session.execute(text("UPDATE users SET reserved=1 WHERE id=:uid"), {"uid":uid})
        await async_session.commit()
    await async_session.rollback()
    assert not await Wallet(async_session).reconcile(uid)


@pytest.mark.asyncio
async def test_market_rejects_subcent_decimal_before_binary_rounding(test_client, test_user_token):
    # Would first round to 200.00 through a binary float, then pass Decimal validation.
    response = await test_client.post("/bids/",
        headers={"Authorization":"Bearer "+test_user_token, "Content-Type":"application/json"},
        content='{"lot_id":1,"amount":200.00000000000000000001}')
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_MARKET_MONEY"


@pytest.mark.asyncio
@pytest.mark.parametrize("credit_first", [True, False])
async def test_wallet_stale_cache_concurrent_credit_debit(async_session, credit_first):
    from app.services.wallet import Wallet
    uid = await account(async_session)
    barrier = asyncio.Barrier(2)
    first_locked = asyncio.Event()
    tx_pids = set()

    async def command(credit):
        async with AsyncSessionLocal() as db:
            cached = await db.get(User, uid)
            assert cached.balance == 100
            tx_pids.add(await db.scalar(text("SELECT pg_backend_pid()")))
            await barrier.wait()
            if credit == credit_first:
                await db.scalar(select(User).where(User.id == uid).with_for_update())
                first_locked.set()
            else:
                await first_locked.wait()
            if credit:
                await Wallet(db).credit(uid, "reward", "battle-1", 1250)
            else:
                await Wallet(db).spend(uid, "store", "purchase-2", 1500)
            await db.commit()

    await asyncio.wait_for(asyncio.gather(command(True), command(False)), timeout=20)
    assert len(tx_pids)==2
    async with AsyncSessionLocal() as fresh:
        u = await fresh.get(User, uid)
        assert (u.balance, u.reserved) == (Decimal("97.50"), 0)
        assert not await Wallet(fresh).reconcile(uid)

@pytest.mark.asyncio
async def test_wallet_outbox_retries_one_local_effect_after_rollback(async_session):
    from app.services.wallet import Wallet
    from app.database.models.wallet import WalletOutbox
    from app.database.models.currency_transaction import CurrencyTransaction
    uid = await account(async_session)
    await Wallet(async_session).credit(uid, "fixture", "grant", 100)
    await async_session.commit()
    event = await async_session.scalar(select(WalletOutbox.event_id).where(WalletOutbox.user_id == uid))

    async def record(db, actor, payload):
        assert actor == uid and payload["delta_cents"] == 100
        db.add(CurrencyTransaction(user_id=actor, type="fixture_mirror", amount=Decimal("1")))

    async def fail_after_write(db, actor, payload):
        await record(db, actor, payload)
        await db.flush()
        raise RuntimeError("interrupted consumer")

    with pytest.raises(RuntimeError, match="interrupted consumer"):
        await Wallet(async_session).consume_once("mirror", event, fail_after_write)
    await async_session.rollback()
    gate = asyncio.Barrier(2)

    async def attempt():
        async with AsyncSessionLocal() as db:
            await gate.wait()
            changed = await Wallet(db).consume_once("mirror", event, record)
            await db.commit()
            return changed

    results = await asyncio.wait_for(asyncio.gather(attempt(), attempt()), timeout=20)
    assert sorted(results) == [False, True]
    async with AsyncSessionLocal() as db:
        assert (await db.get(WalletOutbox, event)).delivered_at is not None
        assert await db.scalar(text("SELECT count(*) FROM currency_transactions "
                                    "WHERE user_id=:uid AND type='fixture_mirror'"), {"uid":uid}) == 1
        assert not await Wallet(db).consume_once("mirror", event, record)


@pytest.mark.asyncio
async def test_credit_replay_and_refund_link_even_if_action_and_actor_reuse_intent(async_session):
    from app.services.wallet import Wallet
    actor = await account(async_session)
    w = Wallet(async_session)
    for action in ("shop", "other"):
        receipt = await w.spend(actor, action, "capture:training:T", 2000)
        await async_session.commit()
        first = await w.refund(actor, receipt["posting_id"])
        await async_session.commit()
        assert await w.refund(actor, receipt["posting_id"]) == first
    other = await account(async_session)
    with pytest.raises(HTTPException):
        await w.refund(other, receipt["posting_id"])
    await async_session.rollback()
    assert not await w.reconcile()


@pytest.mark.asyncio
async def test_seventh_day_login_cannot_credit_twice(async_session):
    from datetime import date, timedelta
    from app.services.daily_quest_service import DailyQuestService
    from app.database.models.game_systems import PlayerStreak

    uid = await account(async_session)
    async_session.add(PlayerStreak(user_id=uid, login_streak=6,
                                  last_login_date=(date.today()-timedelta(days=1)).isoformat()))
    await async_session.commit()
    gate = asyncio.Barrier(2)

    async def login():
        async with AsyncSessionLocal() as db:
            await gate.wait()
            result = await DailyQuestService(db).track_login(uid)
            await db.commit()
            return result.login_streak

    assert await asyncio.wait_for(asyncio.gather(login(), login()), timeout=20) == [7,7]
    async with AsyncSessionLocal() as fresh:
        assert (await fresh.get(User, uid)).balance == 600
        assert await fresh.scalar(text(
            "SELECT count(*) FROM wallet_postings WHERE credit_account=:a AND kind='credit'"
        ), {"a":f"user:{uid}"}) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_first", [False, True])
async def test_historical_market_terminal_fence(async_session, cancel_first):
    from app.database.models.game_systems import BettingMarket, MatchBet
    from app.services.betting_service import BettingService
    uid = await account(async_session, 90)
    market = BettingMarket(match_type="pvp", match_id=uuid4().hex, total_pool=10, side_a_pool=10)
    async_session.add(market)
    await async_session.flush()
    mid = market.id
    async_session.add(MatchBet(market_id=mid, bettor_id=uid, amount=10, side="A"))
    await async_session.commit()

    async with AsyncSessionLocal() as db:
        svc = BettingService(db)
        if cancel_first:
            await svc.cancel_market(mid)
        await svc.settle_market(mid, "A")
        await svc.cancel_market(mid)
        await svc.cancel_market(mid)
        await db.commit()

    async with AsyncSessionLocal() as fresh:
        assert (await fresh.get(User, uid)).balance == 100
        assert await fresh.scalar(text("SELECT count(*) FROM wallet_postings WHERE credit_account=:a "
                                       "AND kind IN ('pool_settlement','pool_refund')"), {"a":f"user:{uid}"}) == 1


@pytest.mark.asyncio
async def test_proxy_reserves_max_once_and_settles_without_touching_other_hold(async_session):
    from tests.test_auction_settlement import _seller_buyer, _list
    from app.services.auction import AuctionService
    from app.services.bid import BidService
    from app.services.wallet import Wallet
    seller, buyer, other, template, instance = await _seller_buyer(async_session)
    auction = await _list(async_session, seller, template, instance)
    await Wallet(async_session).hold(buyer.id, "external", "T", "T", 7000)
    await async_session.commit()
    bidder = BidService(async_session)
    for amount in (20, 25, 25):
        await bidder.set_auto_bid(buyer.id, auction_id=auction.id, max_amount=Decimal(amount))
        await async_session.commit()
        await async_session.refresh(buyer)
        assert buyer.reserved == 70 + amount
    await bidder.place_canonical_bid(other.id, auction.id, Decimal("11.00"), request_id=uuid4().hex)
    await async_session.commit()
    await AuctionService(async_session).close_auction(auction.id)
    await async_session.commit()
    async with AsyncSessionLocal() as fresh:
        user = await fresh.get(User, buyer.id)
        assert (user.balance, user.reserved) == (Decimal("988.99"), 70)
        assert not await Wallet(fresh).reconcile(buyer.id)

@pytest.mark.asyncio
async def test_item_bid_actor_scoping_and_changed_listing_terms(async_session):
    from app.services.auction import AuctionService
    from app.services.bid import BidService
    from tests.test_auction_settlement import _seller_buyer, _list
    seller, buyer, other, template, instance = await _seller_buyer(async_session)
    key = uuid4().hex
    auction = await _list(async_session, seller, template, instance, key)
    await async_session.commit()
    async with AsyncSessionLocal() as replay:
        expected_version = (await replay.scalar(text(
            "SELECT version FROM item_ownership WHERE item_instance_id=:id"), {"id":instance.id})) - 1
        for duration, version in [(3, expected_version), (2, expected_version + 1)]:
            with pytest.raises(HTTPException) as changed:
                await AuctionService(replay).create_auction(
                    seller_id=seller.id, item_id=template.id, item_instance_id=instance.id,
                    expected_version=version, start_price=Decimal("10.00"), duration=duration,
                    buyout_price=Decimal("50.00"), idempotency_key=key)
            assert changed.value.status_code == 409
            await replay.rollback()
    bidder = BidService(async_session)
    a = await bidder.place_canonical_bid(buyer.id, auction.id, Decimal("20.00"), request_id=key)
    await async_session.commit()
    b = await bidder.place_canonical_bid(other.id, auction.id, Decimal("21.00"), request_id=key)
    await async_session.commit()
    assert a.id != b.id
    assert (await bidder.place_canonical_bid(buyer.id, auction.id, Decimal("20.00"), request_id=key)).id == a.id
    async with AsyncSessionLocal() as fresh:
        assert (await fresh.get(User, buyer.id)).reserved == 0
        assert (await fresh.get(User, other.id)).reserved == 21


@pytest.mark.asyncio
async def test_buyout_competes_with_proxy_then_expiry_without_stranded_hold(async_session):
    from app.services.auction import AuctionService
    from app.services.auction_settlement import AuctionSettlementService
    from app.services.bid import BidService
    from app.services.wallet import Wallet
    from tests.test_auction_settlement import _seller_buyer, _list

    seller, buyer, proxy, template, instance = await _seller_buyer(async_session)
    auction = await _list(async_session, seller, template, instance, uuid4().hex)
    await async_session.commit()
    gate = asyncio.Barrier(3)
    pids = set()
    async def command(kind):
        async with AsyncSessionLocal() as db:
            pids.add(await db.scalar(text("SELECT pg_backend_pid()")))
            await gate.wait()
            try:
                if kind == "buyout":
                    await AuctionService(db).buyout_auction(auction.id, buyer.id, idempotency_key=uuid4().hex)
                elif kind == "proxy":
                    await BidService(db).set_auto_bid(proxy.id, auction_id=auction.id, max_amount=Decimal("25"))
                else:
                    await AuctionSettlementService(db).settle(auction.id, reason="expired")
                await db.commit()
                return "accepted"
            except HTTPException as error:
                await db.rollback()
                return error.detail["code"] if isinstance(error.detail, dict) else error.status_code
    results = await asyncio.wait_for(asyncio.gather(*(command(k) for k in ("buyout","proxy","expired"))), 30)
    assert len(pids) == 3 and results[0] == "accepted"
    assert results[2] in {"AUCTION_NOT_EXPIRED", "SETTLEMENT_INTENT_CONFLICT"}
    async with AsyncSessionLocal() as db:
        assert (await db.get(User, seller.id)).balance == 150
        assert (await db.get(User, buyer.id)).balance == 950
        other = await db.get(User, proxy.id)
        assert (other.balance, other.reserved) == (1000, 0)
        assert await db.scalar(text("SELECT count(*) FROM auction_settlements WHERE auction_id=:i "
                                    "AND buyer_id=:b AND status='succeeded'"), {"i":auction.id,"b":buyer.id})==1
        assert await db.scalar(text("SELECT owner_user_id FROM item_ownership WHERE item_instance_id=:i"),
                               {"i":instance.id}) == buyer.id
        assert not await Wallet(db).reconcile()


@pytest.mark.asyncio
async def test_webhook_replay_locks_the_purchase_and_preserves_a_hold(async_session):
    from app.database.models.game_systems import CurrencyPurchase, PurchaseStatus
    from app.services.currency_shop_service import CurrencyShopService
    from app.services.wallet import Wallet
    uid = await account(async_session)
    await Wallet(async_session).hold(uid,"test","A","A",7000)
    provider_id = "fixture_" + uuid4().hex
    async_session.add(CurrencyPurchase(user_id=uid, package_id="fixture", stripe_payment_intent=provider_id,
        amount_usd=Decimal("1.99"), gold_granted=100, bonus_gold=5, status=PurchaseStatus.pending))
    await async_session.commit()
    intent = dict(id=provider_id, metadata={"user_id":str(uid),"package_id":"fixture"},
                  amount_received=199, currency="usd")
    gate = asyncio.Barrier(2)
    async def deliver():
        async with AsyncSessionLocal() as db:
            await gate.wait()
            await CurrencyShopService()._fulfill_purchase(db, intent)
    await asyncio.wait_for(asyncio.gather(deliver(),deliver()),timeout=20)
    async with AsyncSessionLocal() as db:
        user = await db.get(User, uid)
        assert (user.balance,user.reserved)==(205,70)
        assert not await Wallet(db).reconcile(uid)


async def _claim_raid_event(db):
    from datetime import timedelta
    from app.database.models.raid_canonical import RaidOutbox
    from app.services.raid_lifecycle import now_utc
    from app.services.raid_reward_settlement import RaidRewardOutboxService
    event_id = str(uuid4())
    db.add(RaidOutbox(id=event_id, event_key="test:" + event_id, event_type="SETTLEMENT_COMPLETED",
                      aggregate_type="raid_settlement", aggregate_id=event_id,
                      payload_snapshot={"event": event_id}, created_at=now_utc() - timedelta(days=73000)))
    await db.commit()
    service = RaidRewardOutboxService(db)
    row = await service.claim_pending(worker_id="replica")
    assert row.id == event_id and row.attempt_count == 1
    return service, event_id, row


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_callback", [False, True])
async def test_raid_outbox_attempt_fence(async_session, fail_callback):
    from app.database.models.raid_canonical import RaidOutbox
    from app.services.raid_reward_settlement import RaidRewardOutboxService, RaidSettlementError
    service, uid, held = await _claim_raid_event(async_session)
    seen = []

    async def publication(payload):
        assert not async_session.in_transaction()
        seen.append(payload["event"])
        # The same worker ID restarts and reclaims while the network call is outstanding.
        async with AsyncSessionLocal() as db:
            await db.execute(text("UPDATE raid_outbox SET lease_expires_at = now() - interval '1 minute' WHERE id=:uid"), {"uid": uid})
            await db.commit()
            successor = await RaidRewardOutboxService(db).claim_pending(worker_id="replica")
            assert successor.id == uid and successor.attempt_count == 2
        if fail_callback:
            raise TimeoutError("controlled timeout")

    for _ in range(2):
        with pytest.raises(RaidSettlementError) as rejected:
            await service.deliver(uid, worker_id="replica", attempt_count=1, callback=publication)
        assert rejected.value.code == "RAID_OUTBOX_LEASE_CONFLICT"
        assert not async_session.in_transaction()
    assert seen == [uid]
    async with AsyncSessionLocal() as db:
        row = await db.get(RaidOutbox, uid)
        assert row.state == "IN_FLIGHT" and row.lease_owner == "replica" and row.attempt_count == 2
        assert row.delivered_at is None and row.next_retry_at is None and row.dead_letter_reason is None
        row.lease_expires_at = row.created_at
        await db.commit()
    with pytest.raises(RaidSettlementError) as expired:
        await service.deliver(uid, worker_id="replica", attempt_count=2, callback=publication)
    assert expired.value.code == "RAID_OUTBOX_LEASE_CONFLICT" and seen == [uid]
    reclaimed = await service.claim_pending(worker_id="replica")
    assert reclaimed is held and reclaimed.attempt_count == 3
    await service.deliver(uid, worker_id="replica", attempt_count=3)


@pytest.mark.asyncio
async def test_raid_outbox_delivery_retry_and_terminal_replay(async_session, monkeypatch):
    from app.core.config import settings
    from app.database.models.raid_canonical import RaidOutbox
    from app.services.raid_reward_settlement import RaidSettlementError
    monkeypatch.setattr(settings, "RAID_SETTLEMENT_RETRY_BASE_SECONDS", 0)
    service, uid, _ = await _claim_raid_event(async_session)
    calls = []

    async def publish(payload):
        assert not async_session.in_transaction()
        calls.append(payload["event"])
        if len(calls) == 1:
            raise TimeoutError("controlled timeout")

    with pytest.raises(RaidSettlementError) as failed:
        await service.deliver(uid, worker_id="replica", attempt_count=1, callback=publish)
    assert failed.value.code == "RAID_OUTBOX_DELIVERY_FAILED" and failed.value.retryable
    async with AsyncSessionLocal() as db:
        row = await db.get(RaidOutbox, uid)
        assert row.state == "PENDING" and row.lease_owner is None and row.lease_expires_at is None
    claimed = await service.claim_pending(worker_id="replica")
    assert claimed.id == uid and claimed.attempt_count == 2
    for _ in range(2):
        row = await service.deliver(uid, worker_id="replica", attempt_count=2, callback=publish)
        assert row.state == "DELIVERED" and row.lease_owner is None and row.delivered_at
    assert calls == [uid, uid]


@pytest.mark.asyncio
async def test_raid_settlement_same_owner_attempt_fence(async_session, test_user, monkeypatch):
    from app.core.config import settings
    from app.database.models.raid_canonical import RaidLifecycleLease, RaidRewardSettlement
    from app.services.raid_reward_settlement import RaidRewardSettlementService, RaidSettlementError
    from app.services.raid_settlement_worker import RaidSettlementWorkerService
    from tests.test_raid_contribution_reward import _completed_fixture

    for flag in ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED",
                 "RAID_SETTLEMENT_ENABLED", "RAID_SETTLEMENT_WORKER_ENABLED"):
        monkeypatch.setattr(settings, flag, True)
    linkage = await _completed_fixture(async_session, test_user)
    uid, linkage_id, room_id = test_user.id, linkage.id, linkage.room_id
    key = "raid-settlement:" + linkage_id
    worker = RaidSettlementWorkerService(async_session, worker_id="replica")
    original = await worker.claim_pending()
    assert original.id == linkage_id and original.attempt_count == 1
    async with AsyncSessionLocal() as db:
        replica = RaidSettlementWorkerService(db, worker_id="replica")
        assert await replica.claim_pending() is None
        await db.execute(text("UPDATE raid_lifecycle_leases SET lease_expires_at = now() - interval '1 minute' WHERE lease_key=:key"), {"key": key})
        await db.commit()
        assert not await replica.heartbeat(linkage_id, attempt_count=1)
        successor = await replica.claim_pending()
        assert successor.id == linkage_id and successor.attempt_count == 2

    assert not await worker.heartbeat(linkage_id, attempt_count=original.attempt_count)
    assert not await worker.release_lease(linkage_id, attempt_count=original.attempt_count, failed=True)
    service = RaidRewardSettlementService(async_session, worker_id="replica")
    for args in ({}, {"actor": {"role": "worker"}, "lease_attempt": original.attempt_count}):
        with pytest.raises(RaidSettlementError) as rejected:
            await service.settle(linkage_id, **args)
        assert rejected.value.code == "RAID_SETTLEMENT_LEASE_CONFLICT"
        await async_session.rollback()
    async with AsyncSessionLocal() as db:
        lease = await db.scalar(select(RaidLifecycleLease).where(RaidLifecycleLease.lease_key == key))
        assert lease.status == "CLAIMED" and lease.attempt_count == 2
        assert await db.scalar(select(RaidRewardSettlement.id).where(RaidRewardSettlement.room_id == room_id)) is None
        assert (await db.get(User, uid)).balance == Decimal("1000")

    assert await worker.heartbeat(linkage_id, attempt_count=successor.attempt_count)
    result = await service.settle(linkage_id, actor={"role": "worker"}, lease_attempt=successor.attempt_count)
    assert result.room_id == room_id
    assert (await service.settle(linkage_id)).id == result.id
    async with AsyncSessionLocal() as db:
        lease = await db.scalar(select(RaidLifecycleLease).where(RaidLifecycleLease.lease_key == key))
        assert lease.status == "RELEASED" and lease.attempt_count == 2
        assert (await db.get(User, uid)).balance == Decimal("1100")
