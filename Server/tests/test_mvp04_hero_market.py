"""Bounded real-PG hero-market integrity; dedicated controlled test fixtures.

The graphical acceptance separately uses normally generated heroes. These
fixtures isolate finance/ownership transitions without changing generation RNG.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4
import asyncio
import copy

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.database.models.hero import Hero
from app.database.models.models import AuctionLot, Bid
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services.auction_lot import AuctionLotService
from app.services.bid import BidService
from tests.test_combat_v2_hardening import _hero, _user
from tests.test_equipment_physical_integrity import headers


@pytest_asyncio.fixture
async def market(async_session):
    seller = await _user(async_session, "market_seller")
    buyer = await _user(async_session, "market_buyer")
    other = await _user(async_session, "market_other")
    hero = await _hero(async_session, owner_id=seller.id, name="Market fixture")
    await async_session.commit()
    return dict(seller=seller.id, buyer=buyer.id, other=other.id, hero=hero.id)


async def listing(data, *, buyout=Decimal("300.00")):
    async with AsyncSessionLocal() as session:
        lot = await AuctionLotService(session).create_auction_lot(data["hero"], data["seller"],
            Decimal("100.00"), 24, buyout_price=buyout)
        await session.commit()
        return lot.id


async def bid(data, lot_id, amount, *, actor="buyer", key=None):
    async with AsyncSessionLocal() as session:
        row = await BidService(session).place_lot_bid(data[actor], lot_id, Decimal(amount), request_id=key)
        await session.commit()
        return row.id


async def state(data, lot_id):
    async with AsyncSessionLocal() as session:
        accounts = (await session.scalars(select(User).where(User.id.in_([data["seller"], data["buyer"], data["other"]])))).all()
        lot = await session.get(AuctionLot, lot_id)
        hero = await session.get(Hero, data["hero"])
        return dict(accounts={row.id: (row.balance, row.reserved) for row in accounts},
            lot=(lot.status, lot.current_price, lot.winner_id) if lot else None,
            hero=(hero.owner_id, hero.is_on_auction))


@pytest.mark.asyncio
async def test_winning_bid_expiry_debits_buyer_and_conserves_money(market):
    lot_id = await listing(market)
    await bid(market, lot_id, "200.00")
    async with AsyncSessionLocal() as session:
        lot = await session.get(AuctionLot, lot_id)
        lot.end_time = datetime.utcnow() - timedelta(seconds=1)  # dedicated fixture clock
        await session.commit()
        await AuctionLotService(session).close_auction_lot(lot_id)
        await session.commit()
    after = await state(market, lot_id)
    assert after["hero"] == (market["buyer"], False)
    assert after["accounts"][market["buyer"]] == (Decimal("800.00"), Decimal("0.00")), "A reserve release is not the buyer debit"
    assert after["accounts"][market["seller"]] == (Decimal("1200.00"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_same_bidder_increase_and_outbid_release_only_principal(market):
    lot_id = await listing(market)
    await bid(market, lot_id, "200.00")
    await bid(market, lot_id, "250.00")
    after = await state(market, lot_id)
    assert after["accounts"][market["buyer"]][1] == Decimal("250.00"), "Only the increase may be newly reserved"
    await bid(market, lot_id, "260.00", actor="other")
    after = await state(market, lot_id)
    assert after["accounts"][market["buyer"]][1] == Decimal("0.00")
    assert after["accounts"][market["other"]][1] == Decimal("260.00")


@pytest.mark.asyncio
async def test_buyout_rejects_full_capacity_including_retained_deleted(market, test_client):
    lot_id = await listing(market)
    async with AsyncSessionLocal() as session:
        for index in range(5):
            hero = await _hero(session, owner_id=market["buyer"], name="Counted slot " + str(index))
            if index == 4:
                hero.is_deleted = True
                hero.deleted_at = datetime.utcnow()
        await session.commit()
    before = await state(market, lot_id)
    response = await test_client.post(f"/auctions/lots/{lot_id}/buyout", json={}, headers=headers(market["buyer"]))
    assert response.status_code in {400, 409}, "No sixth counted hero may be delivered"
    assert await state(market, lot_id) == before


@pytest.mark.asyncio
async def test_bid_key_is_bound_to_actor_target_and_exact_payload(market, test_client):
    lot_id = await listing(market)
    key = str(uuid4())
    original = await bid(market, lot_id, "200.00", key=key)
    response = await test_client.post("/bids/", headers=headers(market["other"]),
        json=dict(lot_id=lot_id, amount="200.00", request_id=key))
    assert response.status_code in {404, 409}, "A foreign key cannot replay another account's bid"
    response = await test_client.post("/bids/", headers=headers(market["buyer"]),
        json=dict(lot_id=lot_id, amount="210.00", request_id=key))
    assert response.status_code == 409
    async with AsyncSessionLocal() as session:
        assert (await session.get(Bid, original)).amount == Decimal("200.00")


@pytest.mark.asyncio
async def test_expired_hero_buyout_does_not_transfer_or_pay(market, test_client):
    lot_id = await listing(market)
    async with AsyncSessionLocal() as session:
        lot = await session.get(AuctionLot, lot_id)
        lot.end_time = datetime.utcnow() - timedelta(seconds=1)
        await session.commit()
    before = await state(market, lot_id)
    response = await test_client.post(f"/auctions/lots/{lot_id}/buyout", json={}, headers=headers(market["buyer"]))
    assert response.status_code in {400, 409}
    assert await state(market, lot_id) == before


@pytest.mark.asyncio
async def test_cancel_cannot_delete_terminal_hero_lot_history(market, test_client):
    lot_id = await listing(market)
    async with AsyncSessionLocal() as session:
        await AuctionLotService(session).close_auction_lot(lot_id)
        await session.commit()
    before = await state(market, lot_id)
    response = await test_client.post(f"/auctions/lots/{lot_id}/delete", json={}, headers=headers(market["seller"]))
    assert response.status_code in {400, 409}
    assert await state(market, lot_id) == before


@pytest.mark.asyncio
async def test_http_seller_close_persists_terminal_before_success(market, test_client):
    lot_id = await listing(market)
    response = await test_client.post(f"/auctions/lots/{lot_id}/close", json={}, headers=headers(market["seller"]))
    assert response.status_code == 200
    after = await state(market, lot_id)
    assert after["lot"][0] == "finished", "HTTP success must represent committed terminal state"
    assert after["hero"] == (market["seller"], False)


@pytest.mark.asyncio
async def test_listing_key_replays_original_after_unknown_response(market, test_client):
    key = str(uuid4())
    payload = dict(hero_id=market["hero"], starting_price="100.00", buyout_price="300.00", duration=24)
    auth = dict(headers(market["seller"]), **{"Idempotency-Key": key})
    first = await test_client.post("/auctions/lots", headers=auth, json=payload)
    assert first.status_code == 200
    again = await test_client.post("/auctions/lots", headers=auth, json=payload)
    assert again.status_code == 200, "A lost create response needs durable same-intent replay"
    assert again.json()["id"] == first.json()["id"]
    lookup = await test_client.get(f"/auctions/lots/commands/{key}", headers=headers(market["seller"]))
    assert lookup.status_code == 200 and lookup.json()["id"] == first.json()["id"]


@pytest.mark.asyncio
async def test_active_paid_recovery_blocks_hero_listing(market, test_client):
    from app.database.models.game_systems import HeroHealOrder, HealStatus
    async with AsyncSessionLocal() as session:
        session.add(HeroHealOrder(hero_id=market["hero"], user_id=market["seller"], part_name="head",
            severity="injured", heal_duration_sec=3600, started_at=datetime.utcnow(),
            completes_at=datetime.utcnow() + timedelta(hours=1), gold_spent=Decimal("1.00"), status=HealStatus.in_progress))
        await session.commit()
    response = await test_client.post("/auctions/lots", headers=headers(market["seller"]),
        json=dict(hero_id=market["hero"], starting_price="100.00", duration=24))
    assert response.status_code in {400, 409}, "An active paid recovery reservation must not be sold"


@pytest.mark.asyncio
async def test_stale_seller_cannot_alter_listed_hero_through_heal(market, test_client):
    lot_id = await listing(market)
    async with AsyncSessionLocal() as session:
        before = (await session.get(Hero, market["hero"])).current_hp
    response = await test_client.post(f"/heroes/{market['hero']}/heal", headers=headers(market["seller"]), json={})
    assert response.status_code in {400, 409}, "Listed hero cannot be altered through a stale heal control"
    async with AsyncSessionLocal() as session:
        assert (await session.get(Hero, market["hero"])).current_hp == before


@pytest.mark.asyncio
async def test_listed_hero_cannot_be_renamed(market):
    from app.services.hero import HeroService
    from fastapi import HTTPException
    await listing(market)
    async with AsyncSessionLocal() as session:
        with pytest.raises(HTTPException) as denied:
            await HeroService(session).update_hero(market["hero"], "Forbidden rename", market["seller"])
        assert denied.value.status_code in {400,409}


@pytest.mark.asyncio
async def test_stale_loaded_seller_cannot_rename_after_transfer(market):
    from app.services.hero import HeroService
    from fastapi import HTTPException
    lot_id = await listing(market)
    async with AsyncSessionLocal() as stale:
        service = HeroService(stale)
        loaded = await service.get_hero(market["hero"])
        assert loaded.owner_id == market["seller"]
        await close(market, lot_id, "buyer")
        with pytest.raises(HTTPException) as denied:
            await service.update_hero(market["hero"], "Stale seller rename", market["seller"])
        assert denied.value.status_code in {403,404}
    async with AsyncSessionLocal() as session:
        hero = await session.get(Hero, market["hero"])
        assert hero.owner_id == market["buyer"] and hero.name == "Market fixture"


@pytest.mark.asyncio
async def test_public_listing_response_contains_actual_innate_profile(market, test_client):
    response = await test_client.post("/auctions/lots", headers=headers(market["seller"]),
        json=dict(hero_id=market["hero"], starting_price="100.00", duration=24))
    assert response.status_code == 200
    profile = response.json()["hero_detail"]
    assert profile is not None and profile["id"] == market["hero"]
    assert profile["stats"]["health"] == 120


@pytest.mark.asyncio
async def test_public_hero_role_filter_reads_original_listing(market, test_client):
    lot_id = await listing(market)
    response = await test_client.get("/auctions/lots?role=STRIKER",headers=headers(market["buyer"]))
    assert response.status_code == 200
    assert lot_id in [row["id"] for row in response.json()["items"]]


async def close(data, lot_id, actor=None):
    async with AsyncSessionLocal() as session:
        result = await AuctionLotService(session).close_auction_lot(lot_id, buyer_id=data[actor] if actor else None)
        await session.commit()
        return result.id


@pytest.mark.asyncio
async def test_winning_bid_full_capacity_fallback_releases_without_payment(market):
    lot_id = await listing(market)
    await bid(market, lot_id, "200.01")
    async with AsyncSessionLocal() as session:
        for n in range(5):
            hero = await _hero(session, owner_id=market["buyer"], name=f"Fallback slot {n}")
            if n == 4:
                hero.is_deleted, hero.deleted_at = True, None  # Legacy retained deletion is counted too.
        lot = await session.get(AuctionLot, lot_id)
        lot.end_time = datetime.utcnow() - timedelta(seconds=1)
        await session.commit()
    await close(market, lot_id)
    after = await state(market, lot_id)
    assert after["hero"] == (market["seller"], False)
    assert after["lot"] == ("settlement_failed", Decimal("200.01"), None)
    assert all(balance == (Decimal("1000.00"), Decimal("0.00")) for balance in after["accounts"].values())
    async with AsyncSessionLocal() as session:
        assert (await session.get(AuctionLot, lot_id)).settlement_reason == "BUYER_CAPACITY_EXCEEDED"
    await close(market, lot_id)
    assert await state(market, lot_id) == after


@pytest.mark.asyncio
async def test_two_buyers_and_close_race_have_one_transfer_and_payment(market):
    from fastapi import HTTPException
    lot_id = await listing(market)
    results = await asyncio.gather(close(market, lot_id, "buyer"), close(market, lot_id, "other"),
        close(market, lot_id), return_exceptions=True)
    assert not any(isinstance(r, BaseException) and not isinstance(r, HTTPException) for r in results)
    after = await state(market, lot_id)
    # Early no-bid seller close is still legal; either it or exactly one buyout wins.
    winner = after["lot"][2]
    assert after["hero"] == (winner or market["seller"], False)
    assert sum(balance for balance, _ in after["accounts"].values()) == Decimal("3000.00")
    assert after["accounts"][market["seller"]][0] == Decimal("1300.00" if winner else "1000.00")
    assert all(reserve == 0 for _, reserve in after["accounts"].values())


@pytest.mark.asyncio
async def test_buyout_and_real_generation_share_last_counted_slot(market):
    from fastapi import HTTPException
    from app.services.hero import HeroService
    from app.schemas.hero import HeroGenerateRequest
    from app.domain.hero_lifecycle import expr_hero_counts_toward_account_slot, retention_cutoff_utc
    lot_id = await listing(market)
    async with AsyncSessionLocal() as session:
        for n in range(4):
            hero = await _hero(session, owner_id=market["buyer"], name=f"Last slot fixture {n}")
            if n == 3:
                hero.is_deleted, hero.deleted_at = True, datetime.utcnow()
        await session.commit()
    async def generate():
        async with AsyncSessionLocal() as session:
            row = await HeroService(session).generate_and_store(market["buyer"], HeroGenerateRequest(locale="en", boost_amount=0))
            await session.commit()
            return row.id
    results = await asyncio.wait_for(asyncio.gather(generate(), close(market, lot_id, "buyer"), return_exceptions=True), 25)
    assert sum(isinstance(r, int) for r in results) == 1
    assert sum(isinstance(r, HTTPException) and r.status_code in {400,409} for r in results) == 1
    async with AsyncSessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(Hero).where(Hero.owner_id == market["buyer"],
            expr_hero_counts_toward_account_slot(retention_cutoff_utc()))) == 5


@pytest.mark.asyncio
async def test_listing_and_normal_queue_admission_share_hero_lock(market, test_client, monkeypatch):
    from app.main import app
    from app.services.battle_execution.contract import ExecutionPolicy
    from app.database.models.battle import BattleQueueEntry
    monkeypatch.setattr(app.state, "battle_execution_policy", ExecutionPolicy(enabled=True), raising=False)
    listing_request = test_client.post("/auctions/lots", headers=headers(market["seller"]),
        json=dict(hero_id=market["hero"], starting_price="100.00", duration=24))
    queue_request = test_client.post("/battle/queue/submit", headers=headers(market["seller"]), json={"hero_id": market["hero"]})
    responses = await asyncio.wait_for(asyncio.gather(listing_request, queue_request), 25)
    assert sorted(r.status_code for r in responses) in [[200,400],[200,409]]
    async with AsyncSessionLocal() as session:
        h = await session.get(Hero, market["hero"])
        queued = await session.scalar(select(BattleQueueEntry.id).where(BattleQueueEntry.hero_id == h.id))
        assert bool(h.is_on_auction) != (queued is not None)


@pytest.mark.asyncio
async def test_transfer_preserves_generated_identity_and_children_and_revokes_old_owner(market, test_client):
    from sqlalchemy import text
    from app.services.hero import HeroService
    from app.schemas.hero import HeroGenerateRequest
    async with AsyncSessionLocal() as session:
        generated = await HeroService(session).generate_and_store(market["seller"], HeroGenerateRequest(locale="en", boost_amount=0))
        await session.commit()
    data = dict(market, hero=generated.id)
    async def immutable():
        async with AsyncSessionLocal() as session:
            rows = {}
            for table in ("heroes","hero_stats","hero_generation_layers","hero_tags","hero_hidden_traits","hero_skills",
                          "hero_skill_effects","hero_body_parts","hero_history"):
                predicate = "id=:id" if table == "heroes" else "hero_skill_id IN (SELECT id FROM hero_skills WHERE hero_id=:id)" if table == "hero_skill_effects" else "hero_id=:id"
                values = list((await session.execute(text(f"SELECT to_jsonb(t) FROM {table} t WHERE {predicate} ORDER BY id"), {"id": generated.id})).scalars())
                if table == "heroes":
                    for v in values:
                        for key in ("owner_id","owner_epoch","state_version","is_on_auction","updated_at"):
                            v.pop(key, None)
                rows[table] = values
            return rows
    before = await immutable()
    assert before["hero_body_parts"] and before["hero_generation_layers"]
    lot_id = await listing(data)
    await close(data, lot_id, "buyer")
    assert await immutable() == before
    async with AsyncSessionLocal() as db:
        transferred = await db.get(Hero, generated.id)
        assert transferred.owner_epoch == 2 and transferred.state_version > 1
        assert transferred.life_version == 1
    for method, path in (("GET",f"/heroes/{generated.id}"),("DELETE",f"/heroes/{generated.id}"),
                         ("POST",f"/heroes/{generated.id}/heal"),("POST","/battle/queue/submit")):
        response = await test_client.request(method, path, headers=headers(data["seller"]),
            **({"json":{"hero_id":generated.id}} if method == "POST" else {}))
        assert response.status_code in {403,404}
    assert (await test_client.get(f"/heroes/{generated.id}", headers=headers(data["buyer"]))).status_code == 200
    assert await immutable() == before


@pytest.mark.asyncio
async def test_after_debit_fault_rolls_back_all_effects_and_retry_commits_once(market, monkeypatch):
    from app.services.accounting import AccountingService
    from app.database.models.currency_transaction import CurrencyTransaction
    lot_id = await listing(market)
    await bid(market, lot_id, "200.00")
    before = await state(market, lot_id)
    original = AccountingService.adjust_balance
    async def fail_payout(self, user_id, amount, transaction_type, **kwargs):
        if transaction_type == "auction_payout":
            raise RuntimeError("controlled after-debit rollback")
        return await original(self, user_id, amount, transaction_type, **kwargs)
    with monkeypatch.context() as scoped:
        scoped.setattr(AccountingService, "adjust_balance", fail_payout)
        with pytest.raises(RuntimeError, match="controlled after-debit"):
            await close(market, lot_id, "buyer")
    assert await state(market, lot_id) == before
    await close(market, lot_id, "buyer")
    committed = await state(market, lot_id)
    await close(market, lot_id)
    assert await state(market, lot_id) == committed
    async with AsyncSessionLocal() as session:
        values = list((await session.scalars(select(CurrencyTransaction).where(CurrencyTransaction.reference_id == lot_id,
            CurrencyTransaction.type.in_(["auction_buyout","auction_payout"]), CurrencyTransaction.user_id.in_([market["buyer"],market["seller"]])))).all())
        assert sorted(v.amount for v in values) == [Decimal("-300.00"),Decimal("300.00")]


@pytest.mark.asyncio
async def test_keyed_listing_terminal_replay_conflict_and_owner_lookup(market, test_client):
    key = str(uuid4())
    body = dict(hero_id=market["hero"], starting_price="100.00", buyout_price="300.00", duration=24)
    auth = dict(headers(market["seller"]), **{"Idempotency-Key":key})
    results = await asyncio.wait_for(asyncio.gather(*(test_client.post("/auctions/lots", headers=auth, json=body) for _ in range(2))),25)
    assert [r.status_code for r in results] == [200,200]
    assert results[0].json()["id"] == results[1].json()["id"]
    lot_id = results[0].json()["id"]
    await close(market, lot_id, "buyer")
    again = await test_client.post("/auctions/lots", headers=auth, json=body)
    assert again.status_code == 200 and again.json()["id"] == lot_id and again.json()["status"] == "finished"
    assert (await test_client.post("/auctions/lots", headers=auth, json=dict(body,starting_price="101.00"))).status_code == 409
    assert (await test_client.get(f"/auctions/lots/commands/{key}",headers=headers(market["other"]))).status_code == 404


@pytest.mark.asyncio
async def test_hero_autobid_reserve_delta_cancel_releases_without_deleting_history(market):
    lot_id = await listing(market)
    async with AsyncSessionLocal() as session:
        service = BidService(session)
        first = await service.set_auto_bid(market["buyer"],lot_id=lot_id,max_amount=Decimal("200.00"))
        await session.commit()
        again = await service.set_auto_bid(market["buyer"],lot_id=lot_id,max_amount=Decimal("250.00"))
        await session.commit()
        assert first.id == again.id
    assert (await state(market,lot_id))["accounts"][market["buyer"]][1] == Decimal("250.00")
    async with AsyncSessionLocal() as session:
        await AuctionLotService(session).delete_auction_lot(lot_id,market["seller"])
        await session.commit()
    after = await state(market,lot_id)
    assert after["lot"][0] == "cancelled" and after["accounts"][market["buyer"]] == (Decimal("1000.00"),Decimal("0.00"))


@pytest.mark.asyncio
async def test_existing_canonical_physical_proxy_responds_to_manual_bid_and_settles(async_session, market):
    from tests.test_mvp_physical_trading import setup
    from app.services.auction import AuctionService
    from app.database.models.models import Auction
    ids = await setup(async_session)
    service = BidService(async_session)
    await service.set_auto_bid(ids["buyer"],auction_id=ids["auction"],max_amount=Decimal("20.00"))
    await async_session.commit()
    await service.place_canonical_bid(market["other"],ids["auction"],Decimal("11.00"),request_id=str(uuid4()))
    await async_session.commit()
    auction = await async_session.get(Auction,ids["auction"])
    assert auction.current_price == Decimal("11.01") and auction.winner_id == ids["buyer"]
    await AuctionService(async_session).close_auction(ids["auction"])
    await async_session.commit()
    async with AsyncSessionLocal() as session:
        assert (await session.get(User,ids["buyer"])).balance == Decimal("988.99")
        assert (await session.get(User,market["other"])).reserved == Decimal("0.00")


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", ["NaN","Infinity","-Infinity","1e309","-1e309","1.001","10000000000.00","0","-0.01"])
async def test_public_market_invalid_money_is_typed_422_and_has_no_effect(market,test_client,raw):
    lot_id = await listing(market)
    before = await state(market,lot_id)
    responses = [await test_client.post("/bids/",headers=dict(headers(market["buyer"]),**{"Content-Type":"application/json"}),
        content='{"lot_id":'+str(lot_id)+',"amount":'+raw+'}'),
        await test_client.post("/auctions/lots",headers=dict(headers(market["seller"]),**{"Content-Type":"application/json"}),
        content='{"hero_id":'+str(market["hero"])+',"starting_price":'+raw+',"duration":24}')]
    assert [r.status_code for r in responses] == [422,422]
    assert await state(market,lot_id) == before


@pytest.mark.asyncio
async def test_bid_delete_and_unrelated_reserved_funds_cannot_be_spent(market,test_client):
    lot_id = await listing(market)
    bid_id = await bid(market,lot_id,"200.00")
    before = await state(market,lot_id)
    assert (await test_client.delete(f"/bids/{bid_id}",headers=headers(market["other"]))).status_code == 403
    assert (await test_client.delete(f"/bids/{bid_id}",headers=headers(market["buyer"]))).status_code == 409
    assert await state(market,lot_id) == before
    async with AsyncSessionLocal() as session:
        from app.services.wallet import Wallet
        await Wallet(session).hold(market["other"], "fixture", "prior", "prior", 80000)
        await session.commit()
    before = await state(market,lot_id)
    response = await test_client.post(f"/auctions/lots/{lot_id}/buyout",headers=headers(market["other"]),json={})
    assert response.status_code in {400,409}
    assert await state(market,lot_id) == before
