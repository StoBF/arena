"""One expired auction that cannot be closed must not hold back the others."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.database.models.hero import Hero
from app.database.models.models import Auction, AuctionLot, Bid, Item, Stash
from app.database.models.user import User
from app.services.auction import AuctionService
from app.services.auction_lot import AuctionLotService
from app.services.bid import BidService
from app.tasks.auctions import run_auction_sweep_once


async def player(db, name):
    user = User(username=name, email=f"{name}@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    db.add(user)
    await db.commit()
    return user.id


async def expired_hero_lots(db, seller, buyer, count=3):
    """Lots with one bid of 200 each, all past their end."""
    lots = []
    for number in range(count):
        hero = Hero(name=f"Sweep{number}", owner_id=seller, primary_role="VANGUARD", locale="en")
        db.add(hero)
        await db.commit()
        hero_id = hero.id
        lot = await AuctionLotService(db).create_auction_lot(
            hero_id=hero_id, seller_id=seller, starting_price=Decimal("100"), duration=1)
        lot_id = lot.id
        await db.commit()
        await BidService(db).place_lot_bid(bidder_id=buyer, lot_id=lot_id, amount=Decimal("200"))
        await db.commit()
        lots.append((lot_id, hero_id))
    for lot_id, _ in lots:
        (await db.get(AuctionLot, lot_id)).end_time = datetime.utcnow() - timedelta(seconds=1)
    await db.commit()
    return lots


async def sweep(db):
    """The background task closes everything inside one transaction."""
    await db.rollback()
    async with db.begin():
        assert await run_auction_sweep_once(db)


async def state(db, lots):
    db.expire_all()
    result = []
    for lot_id, hero_id in lots:
        lot, hero = await db.get(AuctionLot, lot_id), await db.get(Hero, hero_id)
        result.append((lot.status, hero.owner_id))
    return result


async def money(db, user_id):
    user = await db.get(User, user_id, populate_existing=True)
    return user.balance, user.reserved


@pytest.mark.asyncio
async def test_refused_hero_lot_does_not_stop_the_others(async_session):
    db = async_session
    seller, buyer = await player(db, "sweep_refused_s"), await player(db, "sweep_refused_b")
    lots = await expired_hero_lots(db, seller, buyer)
    broken_hero = lots[1][1]
    (await db.get(Hero, broken_hero)).is_on_auction = False
    await db.commit()

    await sweep(db)

    assert await state(db, lots) == [("finished", buyer), ("active", seller), ("finished", buyer)]
    # Two lots are paid; the bid on the broken one stays reserved, not spent.
    assert await money(db, buyer) == (Decimal("600"), Decimal("200"))

    # Once repaired, the next sweep closes it and pays nothing twice.
    (await db.get(Hero, broken_hero)).is_on_auction = True
    await db.commit()
    await sweep(db)
    await sweep(db)
    assert await state(db, lots) == [("finished", buyer)] * 3
    assert await money(db, buyer) == (Decimal("400"), Decimal("0"))


@pytest.mark.asyncio
async def test_database_error_after_payment_undoes_only_that_lot(async_session, monkeypatch):
    db = async_session
    seller, buyer = await player(db, "sweep_dberr_s"), await player(db, "sweep_dberr_b")
    lots = await expired_hero_lots(db, seller, buyer)
    original = AuctionLotService._record_transfer

    async def failing(self, lot, hero):
        if lot.id == lots[1][0]:
            await self.session.execute(text("SELECT 1/0"))
        return await original(self, lot, hero)

    monkeypatch.setattr(AuctionLotService, "_record_transfer", failing)
    seller_before = (await money(db, seller))[0]
    await sweep(db)

    assert await state(db, lots) == [("finished", buyer), ("active", seller), ("finished", buyer)]
    assert await money(db, buyer) == (Decimal("600"), Decimal("200"))
    assert (await money(db, seller))[0] == seller_before + 400


@pytest.mark.asyncio
async def test_refused_stash_auction_does_not_stop_items_or_heroes(async_session):
    db = async_session
    seller, buyer = await player(db, "sweep_stash_s"), await player(db, "sweep_stash_b")
    item = Item(name="Sweep Core", description="", type="resource", slot_type="gadget")
    db.add(item)
    await db.commit()
    item_id = item.id
    db.add(Stash(user_id=seller, item_id=item_id, quantity=3))
    await db.commit()
    auctions = []
    for _ in range(3):
        auction = await AuctionService(db).create_auction(
            seller_id=seller, item_id=item_id, start_price=Decimal("10"), duration=1, quantity=1)
        auctions.append(auction.id)
        await db.commit()
    # An old bid that does not match its auction needs a manual review.
    db.add(Bid(auction_id=auctions[1], bidder_id=buyer, amount=Decimal("50"),
               reserved_amount=Decimal("0"), is_winning=False))
    for auction_id in auctions:
        (await db.get(Auction, auction_id)).end_time = datetime.utcnow() - timedelta(seconds=1)
    await db.commit()
    lots = await expired_hero_lots(db, seller, buyer, count=1)

    await sweep(db)

    rows = dict((await db.execute(select(Auction.id, Auction.status).where(Auction.id.in_(auctions)))).all())
    assert [rows[key] for key in auctions] == ["finished", "active", "finished"]
    assert await state(db, lots) == [("finished", buyer)]
