"""HTTP success must survive request-session close in real PostgreSQL.

Fixtures are isolated test starting state; commands use the actual app routes,
JWT dependency and request-local SQLAlchemy session, with no service doubles.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.database.models.currency_transaction import CurrencyTransaction
from app.database.models.hero import Hero, HeroStats
from app.database.models.models import AuctionLot, Bid
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.utils.jwt import create_access_token


async def _fixture(session, *, existing_bid=False):
    suffix = uuid4().hex
    seller = User(username="ecseller_" + suffix, email="ecseller_" + suffix + "@example.com", balance=Decimal("1000.00"), reserved=Decimal("0.00"))
    buyer = User(username="ecbuyer_" + suffix, email="ecbuyer_" + suffix + "@example.com", balance=Decimal("1000.00"), reserved=Decimal("210.00") if existing_bid else Decimal("0.00"))
    session.add_all([seller, buyer])
    await session.flush()
    hero = Hero(owner_id=seller.id, name="HTTP auction fixture", primary_role="VANGUARD", locale="en", is_on_auction=True, current_hp=100)
    hero.stats = HeroStats(health=100, stamina=100, defense=10, vision=10, speed=10, agility=10, luck=10, willpower=10)
    session.add(hero)
    await session.flush()
    lot = AuctionLot(hero_id=hero.id, seller_id=seller.id, starting_price=Decimal("200.00"), current_price=Decimal("210.00") if existing_bid else Decimal("200.00"),
        buyout_price=Decimal("300.00"), winner_id=buyer.id if existing_bid else None, end_time=datetime.utcnow() + timedelta(hours=1), status="active")
    session.add(lot)
    await session.flush()
    if existing_bid:
        session.add(Bid(lot_id=lot.id, bidder_id=buyer.id, amount=Decimal("210.00"), reserved_amount=Decimal("210.00"), is_winning=True))
    await session.commit()
    return dict(seller_id=seller.id, buyer_id=buyer.id, hero_id=hero.id, lot_id=lot.id,
        headers={"Authorization": "Bearer " + create_access_token({"sub": str(buyer.id), "role": buyer.role})})


@pytest.mark.asyncio
async def test_http_hero_bid_idempotent_receipt_commits_after_request_close(async_session, test_client):
    fixture = await _fixture(async_session)
    key = "ec-http-bid-" + uuid4().hex
    body = dict(lot_id=fixture["lot_id"], amount="210.00", request_id=key)
    headers = dict(fixture["headers"], **{"Idempotency-Key": key})
    response = await test_client.post("/bids/", json=body, headers=headers)
    assert response.status_code == 200, response.text
    bid_id = response.json()["id"]
    # A new independent session observes only committed request effects.
    async with AsyncSessionLocal() as observer:
        bid = await observer.get(Bid, bid_id)
        assert bid is not None, "HTTP 200 returned an uncommitted bid"
        buyer = await observer.get(User, fixture["buyer_id"])
        lot = await observer.get(AuctionLot, fixture["lot_id"])
        assert buyer.reserved == Decimal("210.00") and buyer.balance == Decimal("1000.00")
        assert lot.current_price == Decimal("210.00") and lot.winner_id == buyer.id
    retry = await test_client.post("/bids/", json=body, headers=headers)
    assert retry.status_code == 200 and retry.json() == response.json()
    async with AsyncSessionLocal() as observer:
        bids = list((await observer.scalars(select(Bid).where(Bid.lot_id == fixture["lot_id"])) ).all())
        ledger = list((await observer.scalars(select(CurrencyTransaction).where(CurrencyTransaction.user_id == fixture["buyer_id"], CurrencyTransaction.type == "bid_reserve"))).all())
        buyer = await observer.get(User, fixture["buyer_id"])
        assert len(bids) == len(ledger) == 1 and buyer.reserved == Decimal("210.00")


@pytest.mark.asyncio
@pytest.mark.parametrize("existing_bid", [False, True])
async def test_http_hero_buyout_commits_transfer_and_releases_reserve(async_session, test_client, existing_bid):
    fixture = await _fixture(async_session, existing_bid=existing_bid)
    response = await test_client.post("/auctions/lots/%d/buyout" % fixture["lot_id"], json={}, headers=fixture["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "finished"
    async with AsyncSessionLocal() as observer:
        hero = await observer.get(Hero, fixture["hero_id"])
        lot = await observer.get(AuctionLot, fixture["lot_id"])
        buyer = await observer.get(User, fixture["buyer_id"])
        seller = await observer.get(User, fixture["seller_id"])
        assert hero.owner_id == buyer.id and not hero.is_on_auction, "HTTP 200 returned an uncommitted hero transfer"
        assert lot.status == "finished" and lot.winner_id == buyer.id
        assert buyer.balance == Decimal("700.00") and buyer.reserved == Decimal("0.00")
        assert seller.balance == Decimal("1300.00")
        ledger = list((await observer.scalars(select(CurrencyTransaction).where(CurrencyTransaction.reference_id == fixture["lot_id"], CurrencyTransaction.user_id.in_([buyer.id, seller.id])))).all())
        assert len([entry for entry in ledger if entry.type == "auction_buyout"]) == 1
        assert len([entry for entry in ledger if entry.type == "auction_payout"]) == 1
        assert len([entry for entry in ledger if entry.type == "auction_release_reserved"]) == int(existing_bid)


@pytest.mark.asyncio
async def test_http_insufficient_buyout_rolls_back_temporary_reserve_release(async_session, test_client):
    fixture = await _fixture(async_session, existing_bid=True)
    buyer = await async_session.get(User, fixture["buyer_id"])
    from app.services.wallet import Wallet
    await Wallet(async_session).spend(buyer.id, "fixture", "prior", 75000)
    await async_session.commit()
    async def committed_state():
        async with AsyncSessionLocal() as observer:
            buyer = await observer.get(User, fixture["buyer_id"])
            seller = await observer.get(User, fixture["seller_id"])
            hero = await observer.get(Hero, fixture["hero_id"])
            lot = await observer.get(AuctionLot, fixture["lot_id"])
            ledger = list((await observer.scalars(select(CurrencyTransaction).where(CurrencyTransaction.reference_id == lot.id, CurrencyTransaction.user_id.in_([buyer.id, seller.id])))).all())
            return dict(buyer=(buyer.balance, buyer.reserved), seller=(seller.balance, seller.reserved),
                hero=(hero.owner_id, hero.is_on_auction), lot=(lot.status, lot.current_price, lot.winner_id),
                ledger=[(entry.id, entry.type, entry.amount) for entry in ledger])
    before = await committed_state()
    response = await test_client.post("/auctions/lots/%d/buyout" % fixture["lot_id"], json={}, headers=fixture["headers"])
    assert response.status_code == 400 and response.json()["detail"] == "Insufficient funds for buyout"
    assert await committed_state() == before
    assert before["buyer"] == (Decimal("250.00"), Decimal("210.00")) and not before["ledger"]
