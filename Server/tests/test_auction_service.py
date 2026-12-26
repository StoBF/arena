import pytest
import asyncio
from decimal import Decimal
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from app.database.session import Base
from app.database.models.models import Item, Stash, Auction, AuctionLot, Bid, AutoBid
from app.database.models.user import User
from app.database.models.hero import Hero
from app.services.auction import AuctionService
from app.services.auction_lot import AuctionLotService
from app.services.bid import BidService
from datetime import datetime, timedelta
from fastapi import HTTPException

DATABASE_URL = "sqlite+aiosqlite:///:memory:"

@pytest.fixture(scope="module")
def event_loop():
    loop = asyncio.get_event_loop()
    yield loop

@pytest.fixture(scope="module")
async def db():
    engine = create_async_engine(DATABASE_URL, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        yield session
    await engine.dispose()

@pytest.mark.asyncio
async def test_create_auction_and_bid(db):
    # verify bidding emits cache invalidation
    from app.core.events import subscribe, clear_subscribers
    events = []
    async def h(k):
        events.append(k)
    clear_subscribers()
    subscribe("cache_invalidate", h)

    user1 = User(username="seller", email="seller@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    user2 = User(username="buyer", email="buyer@example.com", balance=Decimal("2000"), reserved=Decimal("0"))
    db.add_all([user1, user2])
    await db.commit()
    await db.refresh(user1)
    await db.refresh(user2)
    item = Item(name="Quantum Core", description="", type="resource", slot_type="gadget")
    db.add(item)
    await db.commit()
    await db.refresh(item)
    stash = Stash(user_id=user1.id, item_id=item.id, quantity=5)
    db.add(stash)
    await db.commit()
    service = AuctionService(db)
    auction = await service.create_auction(seller_id=user1.id, item_id=item.id, start_price=Decimal("100"), duration=1, quantity=3)
    assert auction.quantity == 3
    # duration clamp check: passing >24 should not raise; end_time should be capped 24h from now
    long_auction = await service.create_auction(seller_id=user1.id, item_id=item.id, start_price=Decimal("100"), duration=48, quantity=1)
    max_span = long_auction.end_time - long_auction.created_at
    assert max_span <= timedelta(hours=24)
    # Ставка
    bid_service = BidService(db)
    events.clear()  # clear events accumulated from auction creations above
    bid = await bid_service.place_bid(bidder_id=user2.id, auction_id=auction.id, amount=Decimal("150"))
    assert bid.amount == Decimal("150")
    assert events == ["auctions:active*"]
    events.clear()
    # Закриття аукціону
    closed = await service.close_auction(auction.id)
    # status changed to the enum value FINISHED
    assert closed.status == "finished"
    # Перевірка передачі предмета
    stash_buyer = await db.get(Stash, 1)
    assert stash_buyer is not None
    # Перевірка балансу
    await db.refresh(user2)
    await db.refresh(user1)
    assert user2.reserved == Decimal("0")
    assert user1.balance > Decimal("1000")

@pytest.mark.asyncio
async def test_auctionlot_and_bid(db):
    from app.core.events import subscribe, clear_subscribers
    events = []
    async def h(k):
        events.append(k)
    clear_subscribers()
    subscribe("cache_invalidate", h)

    user1 = User(username="hero_seller", email="hero_seller@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    user2 = User(username="hero_buyer", email="hero_buyer@example.com", balance=Decimal("2000"), reserved=Decimal("0"))
    db.add_all([user1, user2])
    await db.commit()
    await db.refresh(user1)
    await db.refresh(user2)
    hero = Hero(name="TestHero", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)
    service = AuctionLotService(db)
    lot = await service.create_auction_lot(hero_id=hero.id, seller_id=user1.id, starting_price=Decimal("500"), duration=1)
    assert lot.hero_id == hero.id
    # Ставка
    bid_service = BidService(db)
    events.clear()  # clear event from create_auction_lot above
    bid = await bid_service.place_lot_bid(bidder_id=user2.id, lot_id=lot.id, amount=Decimal("600"))
    assert bid.amount == Decimal("600")
    assert events == ["auctions:active*", "auctions:active_lots*"]
    events.clear()
    # clamp on lot duration: create a second hero to avoid active-lot conflict
    hero2 = Hero(name="AnotherHero", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    db.add(hero2)
    await db.commit()
    await db.refresh(hero2)
    long_lot = await AuctionLotService(db).create_auction_lot(hero_id=hero2.id, seller_id=user1.id, starting_price=Decimal("500"), duration=72)
    assert long_lot.end_time - long_lot.created_at <= timedelta(hours=24)
    # Закриття лота
    closed = await service.close_auction_lot(lot.id)
    # auction lots also transition to finished when closed
    assert closed.status == "finished"
    # Перевірка передачі героя
    await db.refresh(hero)
    assert hero.owner_id == user2.id
    # Перевірка балансу
    await db.refresh(user2)
    await db.refresh(user1)
    assert user2.reserved == Decimal("0")
    assert user1.balance > Decimal("1000")

@pytest.mark.asyncio
async def test_autobid(db):
    user1 = User(username="auto1", email="auto1@example.com", balance=Decimal("5000"), reserved=Decimal("0"))
    user2 = User(username="auto2", email="auto2@example.com", balance=Decimal("5000"), reserved=Decimal("0"))
    db.add_all([user1, user2])
    await db.commit()
    await db.refresh(user1)
    await db.refresh(user2)
    item = Item(name="NanoCell", description="", type="resource", slot_type="gadget")
    db.add(item)
    await db.commit()
    await db.refresh(item)
    stash = Stash(user_id=user1.id, item_id=item.id, quantity=2)
    db.add(stash)
    await db.commit()
    service = AuctionService(db)
    auction = await service.create_auction(seller_id=user1.id, item_id=item.id, start_price=Decimal("100"), duration=1, quantity=1)
    bid_service = BidService(db)
    autobid1 = await bid_service.set_auto_bid(user_id=user2.id, auction_id=auction.id, max_amount=Decimal("1000"))
    assert autobid1.max_amount == Decimal("1000")
    # (Тут можна додати логіку proxy-bid, якщо реалізовано)

@pytest.mark.asyncio
async def test_bid_edge_cases(db):
    user1 = User(username="fail1", email="fail1@example.com", balance=Decimal("100"), reserved=Decimal("0"))
    user2 = User(username="fail2", email="fail2@example.com", balance=Decimal("100"), reserved=Decimal("0"))
    db.add_all([user1, user2])
    await db.commit()
    await db.refresh(user1)
    await db.refresh(user2)
    item = Item(name="FailItem", description="", type="resource", slot_type="gadget")
    db.add(item)
    await db.commit()
    await db.refresh(item)
    stash = Stash(user_id=user1.id, item_id=item.id, quantity=1)
    db.add(stash)
    await db.commit()
    service = AuctionService(db)
    auction = await service.create_auction(seller_id=user1.id, item_id=item.id, start_price=Decimal("100"), duration=1, quantity=1)
    bid_service = BidService(db)
    # Недостатньо коштів
    with pytest.raises(HTTPException):
        await bid_service.place_bid(bidder_id=user2.id, auction_id=auction.id, amount=Decimal("200"))
    # Не можна ставити на свій лот
    with pytest.raises(HTTPException):
        await bid_service.place_bid(bidder_id=user1.id, auction_id=auction.id, amount=Decimal("110")) 

@pytest.mark.asyncio
async def test_cache_event_emitted(db):
    # verify that creating/cancelling auctions fires the cache invalidation event
    from app.core.events import subscribe, clear_subscribers
    # patch redis_cache with simple in-memory store so we can verify caching
    from app.core import redis_cache
    cache_store: dict = {}
    async def fake_get(key):
        return cache_store.get(key)
    async def fake_set(key, value, expire=60):
        cache_store[key] = value
    async def fake_delete(key):
        if key.endswith("*"):
            prefix = key[:-1]
            for k in list(cache_store.keys()):
                if k.startswith(prefix):
                    cache_store.pop(k, None)
        else:
            cache_store.pop(key, None)
    redis_cache.get = fake_get
    redis_cache.set = fake_set
    redis_cache.delete = fake_delete

    keys = []
    async def handler(key):
        keys.append(key)

    clear_subscribers()
    subscribe("cache_invalidate", handler)

    user = User(username="cacheuser", email="cache@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    db.add(user)
    await db.commit()
    await db.refresh(user)
    item = Item(name="CacheItem", description="", type="resource", slot_type="gadget")
    db.add(item)
    await db.commit()
    await db.refresh(item)
    stash = Stash(user_id=user.id, item_id=item.id, quantity=1)
    db.add(stash)
    await db.commit()

    service = AuctionService(db)
    auction = await service.create_auction(seller_id=user.id, item_id=item.id, start_price=Decimal("10"), duration=1, quantity=1)
    assert keys == ["auctions:active*"]
    keys.clear()

    # cancelling should also emit
    await service.cancel_auction(auction.id, seller_id=user.id)
    assert keys == ["auctions:active*"]
    assert cache_store == {}  # cache should be invalidated
    keys.clear()

    # closing finished auction should emit (we need a fresh one)
    auction2 = await service.create_auction(seller_id=user.id, item_id=item.id, start_price=Decimal("5"), duration=1, quantity=1)
    # ignore cache event from creation of auction2
    keys.clear()
    await service.close_auction(auction2.id)
    assert keys == ["auctions:active*"]
    assert cache_store == {}
    keys.clear()

    # hero lot operations via AuctionLotService
    lot_service = AuctionLotService(db)
    hero = Hero(name="CacheHero", owner_id=user.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)

    lot = await lot_service.create_auction_lot(hero_id=hero.id, seller_id=user.id, starting_price=Decimal("20"), duration=1)
    assert keys == ["auctions:active*", "auctions:active_lots*"]
    keys.clear()

    # delete lot should emit
    await lot_service.delete_auction_lot(lot.id, seller_id=user.id)
    assert keys == ["auctions:active*", "auctions:active_lots*"]
    assert cache_store == {}
    keys.clear()

    # create again and close
    lot2 = await lot_service.create_auction_lot(hero_id=hero.id, seller_id=user.id, starting_price=Decimal("20"), duration=1)
    # ignore event from the new lot creation
    keys.clear()
    await lot_service.close_auction_lot(lot2.id)
    assert keys == ["auctions:active*", "auctions:active_lots*"]
    assert cache_store == {}
    keys.clear()


@pytest.mark.asyncio
async def test_expired_auction_sweep(db):
    # create basic auction then backdate its end_time
    user = User(username="sweep", email="sweep@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    db.add(user)
    await db.commit()
    await db.refresh(user)
    item = Item(name="SweepItem", description="", type="resource", slot_type="gadget")
    db.add(item)
    await db.commit()
    await db.refresh(item)
    stash = Stash(user_id=user.id, item_id=item.id, quantity=1)
    db.add(stash)
    await db.commit()

    service = AuctionService(db)
    auction = await service.create_auction(seller_id=user.id, item_id=item.id, start_price=Decimal("10"), duration=1, quantity=1)
    # artificially expire
    auction.end_time = datetime.utcnow() - timedelta(seconds=1)
    await db.commit()

    # run sweep
    await service.close_expired_auctions()
    await db.refresh(auction)
    assert auction.status == "finished"

    # lots: reuse same service to ensure both branches are covered
    hero = Hero(name="SweepHero", owner_id=user.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)
    lot = await AuctionLotService(db).create_auction_lot(hero_id=hero.id, seller_id=user.id, starting_price=Decimal("100"), duration=1)
    lot.end_time = datetime.utcnow() - timedelta(seconds=1)
    await db.commit()
    await service.close_expired_auctions()
    await db.refresh(lot)
    assert lot.status == "finished"


@pytest.mark.asyncio
async def test_cannot_create_two_active_lots_same_hero(db):
    user = User(username="twoact", email="twoact@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    db.add(user)
    await db.commit()
    await db.refresh(user)
    hero = Hero(name="TwoActHero", owner_id=user.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)
    svc = AuctionLotService(db)
    await svc.create_auction_lot(hero_id=hero.id, seller_id=user.id, starting_price=Decimal("10"), duration=1)
    with pytest.raises(HTTPException) as ei:
        await svc.create_auction_lot(hero_id=hero.id, seller_id=user.id, starting_price=Decimal("20"), duration=1)
    assert ei.value.status_code == 400
    assert "active" in str(ei.value.detail).lower()


@pytest.mark.asyncio
async def test_relist_hero_after_lot_finished_two_rows(db):
    """Historical finished lot row must not block a new active lot (no global unique on hero_id)."""
    from sqlalchemy import func, select

    user = User(username="relist1", email="relist1@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    db.add(user)
    await db.commit()
    await db.refresh(user)
    hero = Hero(name="RelistHero", owner_id=user.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)
    svc = AuctionLotService(db)
    lot1 = await svc.create_auction_lot(hero_id=hero.id, seller_id=user.id, starting_price=Decimal("10"), duration=1)
    await svc.close_auction_lot(lot1.id)
    await db.refresh(hero)
    assert hero.is_on_auction is False

    lot2 = await svc.create_auction_lot(hero_id=hero.id, seller_id=user.id, starting_price=Decimal("15"), duration=1)
    assert lot2.id != lot1.id
    assert lot2.status == "active"

    cnt = await db.execute(
        select(func.count()).select_from(AuctionLot).where(AuctionLot.hero_id == hero.id)
    )
    assert cnt.scalar_one() == 2


@pytest.mark.asyncio
async def test_relist_after_buyout_three_rows(db):
    user1 = User(username="rsell", email="rsell@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    user2 = User(username="rbuy", email="rbuy@example.com", balance=Decimal("5000"), reserved=Decimal("0"))
    db.add_all([user1, user2])
    await db.commit()
    await db.refresh(user1)
    await db.refresh(user2)
    hero = Hero(name="RelistBuyHero", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)
    svc = AuctionLotService(db)
    lot1 = await svc.create_auction_lot(
        hero_id=hero.id,
        seller_id=user1.id,
        starting_price=Decimal("10"),
        duration=1,
        buyout_price=Decimal("100"),
    )
    await svc.close_auction_lot(lot1.id, buyer_id=user2.id)
    await db.refresh(hero)
    assert hero.owner_id == user2.id
    assert hero.is_on_auction is False

    lot2 = await svc.create_auction_lot(
        hero_id=hero.id,
        seller_id=user2.id,
        starting_price=Decimal("20"),
        duration=1,
    )
    assert lot2.hero_id == hero.id
    assert lot2.seller_id == user2.id


@pytest.mark.asyncio
async def test_bid_idempotency(db):
    user1 = User(username="seller2", email="seller2@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    user2 = User(username="buyer2", email="buyer2@example.com", balance=Decimal("2000"), reserved=Decimal("0"))
    db.add_all([user1, user2])
    await db.commit()
    await db.refresh(user1)
    await db.refresh(user2)
    item = Item(name="Item2", description="", type="resource", slot_type="gadget")
    db.add(item)
    await db.commit()
    await db.refresh(item)
    stash = Stash(user_id=user1.id, item_id=item.id, quantity=1)
    db.add(stash)
    await db.commit()

    auction_svc = AuctionService(db)
    auction = await auction_svc.create_auction(seller_id=user1.id, item_id=item.id, start_price=Decimal("50"), duration=1, quantity=1)
    bid_svc = BidService(db)
    req_id = "abc-123"
    bid1 = await bid_svc.place_bid(bidder_id=user2.id, auction_id=auction.id, amount=Decimal("60"), request_id=req_id)
    # repeat with same request_id should return same object
    bid2 = await bid_svc.place_bid(bidder_id=user2.id, auction_id=auction.id, amount=Decimal("60"), request_id=req_id)
    assert bid1.id == bid2.id
    # and user2 reserved should only reflect single bid
    await db.refresh(user2)
    assert user2.reserved == Decimal("60")


@pytest.mark.asyncio
async def test_buyout_transfers_hero_and_balances(db):
    user1 = User(username="bo_seller", email="bo_seller@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    user2 = User(username="bo_buyer", email="bo_buyer@example.com", balance=Decimal("5000"), reserved=Decimal("0"))
    db.add_all([user1, user2])
    await db.commit()
    await db.refresh(user1)
    await db.refresh(user2)
    hero = Hero(name="BuyoutHero", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)

    lot_svc = AuctionLotService(db)
    lot = await lot_svc.create_auction_lot(
        hero_id=hero.id,
        seller_id=user1.id,
        starting_price=Decimal("100"),
        duration=1,
        buyout_price=Decimal("500"),
    )
    assert hero.is_on_auction is True

    closed = await lot_svc.close_auction_lot(lot.id, buyer_id=user2.id)
    assert closed.status == "finished"
    assert closed.winner_id == user2.id

    await db.refresh(hero)
    await db.refresh(user1)
    await db.refresh(user2)
    assert hero.owner_id == user2.id
    assert hero.is_on_auction is False
    assert user2.balance == Decimal("4500")
    assert user1.balance == Decimal("1500")


@pytest.mark.asyncio
async def test_buyout_duplicate_returns_400(db):
    user1 = User(username="bd1", email="bd1@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    user2 = User(username="bd2", email="bd2@example.com", balance=Decimal("3000"), reserved=Decimal("0"))
    db.add_all([user1, user2])
    await db.commit()
    await db.refresh(user1)
    await db.refresh(user2)
    hero = Hero(name="DupHero", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)

    lot_svc = AuctionLotService(db)
    lot = await lot_svc.create_auction_lot(
        hero_id=hero.id,
        seller_id=user1.id,
        starting_price=Decimal("10"),
        duration=1,
        buyout_price=Decimal("100"),
    )
    await lot_svc.close_auction_lot(lot.id, buyer_id=user2.id)
    with pytest.raises(HTTPException) as ei:
        await lot_svc.close_auction_lot(lot.id, buyer_id=user2.id)
    assert ei.value.status_code == 400


@pytest.mark.asyncio
async def test_listed_hero_remains_in_active_roster(db):
    from app.services.hero import HeroService

    user1 = User(username="roster1", email="roster1@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    db.add(user1)
    await db.commit()
    await db.refresh(user1)
    h1 = Hero(name="Free", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    h2 = Hero(name="Listed", owner_id=user1.id, primary_role="STRIKER", locale="en")
    db.add_all([h1, h2])
    await db.commit()
    await db.refresh(h2)

    await AuctionLotService(db).create_auction_lot(
        hero_id=h2.id,
        seller_id=user1.id,
        starting_price=Decimal("50"),
        duration=1,
        buyout_price=Decimal("200"),
    )

    res = await HeroService(db).list_heroes(user1.id, limit=20, offset=0)
    assert res["total"] == 2
    assert {hero.id for hero in res["items"]} == {h1.id, h2.id}


@pytest.mark.asyncio
async def test_delete_hero_fails_while_listed_on_auction(db):
    from app.services.hero import HeroService

    user1 = User(username="dh1", email="dh1@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    db.add(user1)
    await db.commit()
    await db.refresh(user1)
    hero = Hero(name="DelHero", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)

    lot = await AuctionLotService(db).create_auction_lot(
        hero_id=hero.id,
        seller_id=user1.id,
        starting_price=Decimal("10"),
        duration=1,
        buyout_price=None,
    )
    assert lot.id is not None

    with pytest.raises(HTTPException) as ei:
        await HeroService(db).delete_hero(hero.id, user1.id)
    assert ei.value.status_code == 400
    await db.refresh(hero)
    assert hero.is_deleted is False
    assert hero.is_on_auction is True

    res = await HeroService(db).list_heroes(user1.id, limit=20, offset=0)
    assert res["total"] == 1


@pytest.mark.asyncio
async def test_delete_hero_fails_when_lot_has_bids(db):
    from app.services.hero import HeroService

    user1 = User(username="dfb1", email="dfb1@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    user2 = User(username="dfb2", email="dfb2@example.com", balance=Decimal("2000"), reserved=Decimal("0"))
    db.add_all([user1, user2])
    await db.commit()
    await db.refresh(user1)
    await db.refresh(user2)
    hero = Hero(name="BidDelHero", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)

    lot = await AuctionLotService(db).create_auction_lot(
        hero_id=hero.id,
        seller_id=user1.id,
        starting_price=Decimal("10"),
        duration=1,
        buyout_price=None,
    )
    await BidService(db).place_lot_bid(bidder_id=user2.id, lot_id=lot.id, amount=Decimal("20"))

    with pytest.raises(HTTPException) as ei:
        await HeroService(db).delete_hero(hero.id, user1.id)
    assert ei.value.status_code == 400


@pytest.mark.asyncio
async def test_restore_hero_after_soft_delete(db):
    from app.services.hero import HeroService

    user1 = User(username="rs1", email="rs1@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    db.add(user1)
    await db.commit()
    await db.refresh(user1)
    hero = Hero(name="RestoreMe", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)

    await HeroService(db).delete_hero(hero.id, user1.id)
    await HeroService(db).restore_hero(hero.id, user1.id)
    await db.refresh(hero)
    assert hero.is_deleted is False
    assert hero.is_on_auction is False

    res = await HeroService(db).list_heroes(user1.id, limit=20, offset=0)
    assert res["total"] == 1


def test_hero_lot_summary_includes_available_for_gameplay():
    """Regression: list/detail must never omit available_for_gameplay (Pydantic 'field required')."""
    from types import SimpleNamespace

    from app.schemas.auction import HeroLotSummaryOut

    listed = SimpleNamespace(
        id=1,
        name="OnAuction",
        hero_generation_level=1,
        primary_role=None,
        condition=None,
        is_on_auction=True,
        is_deleted=False,
        is_dead=False,
        is_permadead=False,
    )
    s = HeroLotSummaryOut.from_hero(listed)
    assert s.available_for_gameplay is False
    assert s.model_dump()["available_for_gameplay"] is False

    playable = SimpleNamespace(
        id=2,
        name="Free",
        hero_generation_level=1,
        primary_role=None,
        condition=None,
        is_on_auction=False,
        is_deleted=False,
        is_dead=False,
        is_permadead=False,
    )
    s2 = HeroLotSummaryOut.from_hero(playable)
    assert s2.available_for_gameplay is True


@pytest.mark.asyncio
async def test_restore_hero_fails_after_grace_period(db):
    from app.services.hero import HeroService

    user1 = User(username="exp1", email="exp1@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    db.add(user1)
    await db.commit()
    await db.refresh(user1)
    hero = Hero(name="ExpiredDel", owner_id=user1.id, primary_role="VANGUARD", locale="en")
    db.add(hero)
    await db.commit()
    await db.refresh(hero)

    await HeroService(db).delete_hero(hero.id, user1.id)
    await db.refresh(hero)
    hero.deleted_at = datetime.utcnow() - timedelta(days=10)
    await db.commit()

    with pytest.raises(HTTPException) as ei:
        await HeroService(db).restore_hero(hero.id, user1.id)
    assert ei.value.status_code == 400
