"""Canonical item-auction settlement, ledger and concurrency contracts."""

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.database.models.models import (
    AuctionBidReservation,
    AuctionLedgerEntry,
    AuctionOutbox,
    AuctionSettlement,
    InventorySlot,
    Item,
    ItemInstance,
    ItemLocationState,
    ItemOwnership,
    ItemType,
)
from app.database.models.user import User
from app.services.auction import AuctionService
from app.services.auction_settlement import AuctionCommandError, AuctionSettlementService
from app.services.bid import BidService
from app.services.item_ownership import ItemOwnershipService


async def _seller_buyer(session):
    seller = User(username=f"seller_{uuid4().hex[:8]}", email=f"seller_{uuid4().hex[:8]}@example.com", balance=Decimal("100"), reserved=Decimal("0"))
    buyer = User(username=f"buyer_{uuid4().hex[:8]}", email=f"buyer_{uuid4().hex[:8]}@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    other = User(username=f"other_{uuid4().hex[:8]}", email=f"other_{uuid4().hex[:8]}@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    item = Item(name=f"AuctionBlade_{uuid4().hex[:6]}", description="", type=ItemType.weapon, slot_type="weapon")
    session.add_all([seller, buyer, other, item])
    await session.flush()
    instance = ItemInstance(owner_user_id=seller.id, template_item_id=item.id, stack_qty=1, created_at=datetime.utcnow())
    session.add(instance)
    await session.flush()
    session.add_all([InventorySlot(user_id=seller.id, slot_index=i, item_instance_id=instance.id if i == 0 else None) for i in range(100)])
    await session.commit()
    return seller, buyer, other, item, instance


async def _list(session, seller, item, instance, key=None):
    ownership = await ItemOwnershipService(session).place_in_warehouse(seller.id, instance.id, x=0, y=0)
    return await AuctionService(session).create_auction(
        seller_id=seller.id, item_id=item.id, item_instance_id=instance.id,
        expected_version=ownership.version, start_price=Decimal("10.00"),
        duration=2, quantity=1, buyout_price=Decimal("50.00"),
        idempotency_key=key,
    )


@pytest.mark.asyncio
async def test_listing_idempotency_and_canonical_escrow(async_session):
    seller, _buyer, _other, item, instance = await _seller_buyer(async_session)
    first = await _list(async_session, seller, item, instance, "listing-key-1")
    # Placement increments the revision of the inferred legacy grid row,
    # then admission increments it once more. Replay the ORIGINAL input.
    escrow_version = await async_session.scalar(select(ItemOwnership.version).where(
        ItemOwnership.item_instance_id == instance.id))
    second = await AuctionService(async_session).create_auction(
        seller_id=seller.id, item_id=item.id, item_instance_id=instance.id,
        expected_version=escrow_version - 1, start_price=Decimal("10.00"), duration=2,
        quantity=1, buyout_price=Decimal("50.00"), idempotency_key="listing-key-1",
    )
    assert first.id == second.id
    row = (await async_session.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == instance.id))).scalars().one()
    assert row.location_type == ItemLocationState.AUCTION_ESCROW.value
    assert row.auction_id == first.id


@pytest.mark.asyncio
async def test_bid_outbid_release_and_duplicate_request(async_session):
    seller, buyer, other, item, instance = await _seller_buyer(async_session)
    other_id = int(other.id)
    auction = await _list(async_session, seller, item, instance)
    bids = BidService(async_session)
    first = await bids.place_bid(buyer.id, auction.id, Decimal("20.00"), request_id="bid-key-1")
    again = await bids.place_bid(buyer.id, auction.id, Decimal("20.00"), request_id="bid-key-1")
    assert first.id == again.id
    await async_session.refresh(buyer)
    assert buyer.reserved == Decimal("20.00")
    second = await bids.place_bid(other_id, auction.id, Decimal("25.00"), request_id="bid-key-2")
    assert second.bidder_id == other_id
    await async_session.refresh(buyer)
    await async_session.refresh(other)
    assert buyer.reserved == Decimal("0.00")
    assert other.reserved == Decimal("25.00")


@pytest.mark.asyncio
async def test_client_intent_cannot_preoccupy_another_buyout(async_session):
    seller, buyer, _, item, instance = await _seller_buyer(async_session)
    first = await _list(async_session, seller, item, instance)
    seller2, _, _, item2, instance2 = await _seller_buyer(async_session)
    second = await _list(async_session, seller2, item2, instance2)
    service = AuctionSettlementService(async_session)
    key = f"auction:{second.id}:settlement:buyout"
    first_id, second_id, uid = first.id, second.id, buyer.id
    await service.settle(first_id, reason="buyout", buyer_id=uid, idempotency_key=key)
    await async_session.commit()
    for _ in range(2):
        sold = await service.settle(second_id, reason="buyout", buyer_id=uid)
        assert sold.status == "sold"
        await async_session.commit()
    await async_session.refresh(buyer)
    assert buyer.balance == Decimal("900.00")
    with pytest.raises(AuctionCommandError):
        await service.settle(second_id, reason="buyout", buyer_id=uid, idempotency_key=key)


@pytest.mark.asyncio
async def test_buyout_settlement_is_exactly_once_and_conserves_currency(async_session):
    seller, buyer, other, item, instance = await _seller_buyer(async_session)
    other_id = int(other.id)
    auction = await _list(async_session, seller, item, instance)
    await BidService(async_session).place_bid(buyer.id, auction.id, Decimal("20.00"), request_id="bid-key-buyout")
    settled = await AuctionSettlementService(async_session).settle(auction.id, reason="buyout", buyer_id=other_id)
    repeated = await AuctionSettlementService(async_session).settle(auction.id, reason="buyout", buyer_id=other_id)
    assert settled.id == repeated.id
    await async_session.refresh(settled)
    await async_session.refresh(seller)
    await async_session.refresh(buyer)
    await async_session.refresh(other)
    await async_session.refresh(instance)
    assert settled.status == "sold"
    assert instance.owner_user_id == other_id
    assert seller.balance == Decimal("150.00")
    assert other.balance == Decimal("950.00")
    assert buyer.reserved == Decimal("0.00")
    assert other.reserved == Decimal("0.00")
    assert len((await async_session.execute(select(AuctionSettlement).where(AuctionSettlement.auction_id == auction.id))).scalars().all()) == 1
    assert len((await async_session.execute(select(AuctionLedgerEntry).where(AuctionLedgerEntry.auction_id == auction.id))).scalars().all()) >= 3
    # listing + bid + terminal sold/won events are all durable outbox rows;
    # retrying settlement does not add another event.
    assert len((await async_session.execute(select(AuctionOutbox).where(AuctionOutbox.auction_id == auction.id))).scalars().all()) == 4


@pytest.mark.asyncio
async def test_cancel_and_no_bid_expiration_return_item_once(async_session):
    seller, _buyer, _other, item, instance = await _seller_buyer(async_session)
    auction = await _list(async_session, seller, item, instance)
    cancelled = await AuctionService(async_session).cancel_auction(auction.id, seller.id)
    assert cancelled.status == "cancelled"
    row = (await async_session.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == instance.id))).scalars().one()
    assert row.location_type == ItemLocationState.WAREHOUSE.value
    repeated = await AuctionSettlementService(async_session).settle(auction.id, reason="cancelled")
    assert repeated.id == cancelled.id


@pytest.mark.asyncio
async def test_expiration_sweep_is_idempotent(async_session):
    seller, _buyer, _other, item, instance = await _seller_buyer(async_session)
    auction = await _list(async_session, seller, item, instance)
    auction.end_time = datetime.utcnow() - timedelta(seconds=1)
    await async_session.commit()
    result = await AuctionSettlementService(async_session).settle(auction.id, reason="expired")
    again = await AuctionSettlementService(async_session).settle(auction.id, reason="expired")
    assert result.status == "expired_no_bids"
    assert again.id == result.id


@pytest.mark.asyncio
async def test_failed_settlement_rolls_back_item_and_finance(async_session, monkeypatch):
    seller, buyer, _other, item, instance = await _seller_buyer(async_session)
    instance_id = int(instance.id)
    auction = await _list(async_session, seller, item, instance)
    await BidService(async_session).place_bid(buyer.id, auction.id, Decimal("20.00"), request_id="bid-key-failure")
    service = AuctionSettlementService(async_session)

    async def fail(*args, **kwargs):
        raise RuntimeError("injected settlement failure")

    monkeypatch.setattr(service, "_move_escrow_item", fail)
    with pytest.raises(RuntimeError):
        await service.settle(auction.id, reason="settle", buyer_id=buyer.id)
    await async_session.rollback()
    await async_session.refresh(auction)
    row = (await async_session.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == instance_id))).scalars().one()
    # The financial transaction rolled back, while a durable retry marker
    # exposes the injected failure to operators and the expiration worker.
    assert auction.status == "settlement_failed"
    assert row.location_type == ItemLocationState.AUCTION_ESCROW.value


@pytest.mark.asyncio
async def test_reconciliation_reports_escrow_without_active_auction(async_session):
    seller, _buyer, _other, item, instance = await _seller_buyer(async_session)
    ownership = await ItemOwnershipService(async_session).place_in_warehouse(seller.id, instance.id, x=0, y=0)
    # Create a canonical escrow row intentionally without an active auction to
    # prove reconciliation is diagnostic and does not guess a repair.
    from app.database.models.models import Auction
    orphan = Auction(item_id=item.id, item_instance_id=instance.id, seller_id=seller.id,
                     start_price=Decimal("10"), current_price=Decimal("10"),
                     end_time=datetime.utcnow(), status="cancelled", quantity=1)
    async_session.add(orphan)
    await async_session.flush()
    row = (await async_session.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == instance.id))).scalars().one()
    row.location_type = ItemLocationState.AUCTION_ESCROW.value
    row.auction_id = orphan.id
    row.warehouse_x = row.warehouse_y = None
    await async_session.commit()
    report = await AuctionSettlementService(async_session).reconcile()
    assert report["quarantined"] is True
    assert any(issue["code"] == "ESCROW_WITHOUT_ACTIVE_AUCTION" for issue in report["issues"])
