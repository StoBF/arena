"""Real PostgreSQL buyout race; SQLite cannot establish this lock contract."""
import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.database.models.models import Auction, AuctionLedgerEntry, AuctionSettlement, InventorySlot, ItemInstance, ItemOwnership
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services.auction_settlement import AuctionCommandError, AuctionSettlementService, marketplace_fee
from tests.test_auction_settlement import _list, _seller_buyer
from tests.database_isolation import disposable_database_url


@pytest.mark.asyncio
async def test_two_buyers_same_item_charge_one_wallet_and_transfer_once(async_session):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("This regression requires PostgreSQL row locks and two independent connections")
    # Protect direct service adapters as well as normal conftest execution.
    explicit = disposable_database_url(os.environ.get("ARENA_TEST_DATABASE_URL"), postgres_only=True)
    target = make_url(explicit)
    assert target == make_url(settings.DATABASE_URL)
    actual = (await async_session.execute(text("SELECT current_database(), inet_server_port()"))).one()
    assert actual == (target.database, target.port or 5432)
    seller, first, second, template, instance = await _seller_buyer(async_session)
    auction = await _list(async_session, seller, template, instance)
    seller_id, bidders = seller.id, (first.id, second.id)
    auction_id, instance_id = auction.id, instance.id
    await async_session.commit()
    keys = {bidder: "concurrent-buyout:" + str(uuid4()) for bidder in bidders}
    gate, connected = asyncio.Event(), []

    async def buy(bidder):
        async with AsyncSessionLocal() as db:
            backend_pid = await db.scalar(text("SELECT pg_backend_pid()"))
            connected.append(backend_pid)
            if len(connected) == 2:
                gate.set()
            # Both real PG transactions exist before either can settle.
            await gate.wait()
            try:
                row = await AuctionSettlementService(db).settle(auction_id, reason="buyout",
                    buyer_id=bidder, idempotency_key=keys[bidder])
                await db.commit()
                return bidder, "sold", row.winner_id
            except AuctionCommandError as error:
                await db.rollback()
                return bidder, error.code, None

    outcomes = await asyncio.wait_for(asyncio.gather(*(buy(bidder) for bidder in bidders)), timeout=20)
    assert len(set(connected)) == 2
    successes = [row for row in outcomes if row[1] == "sold"]
    conflicts = [row for row in outcomes if row[1] == "SETTLEMENT_INTENT_CONFLICT"]
    assert len(successes) == len(conflicts) == 1, outcomes
    winner, _, recorded_winner = successes[0]
    loser = next(bidder for bidder in bidders if bidder != winner)
    assert recorded_winner == winner
    fee, _ = marketplace_fee(Decimal("50.00"))

    async def snapshot():
        async with AsyncSessionLocal() as db:
            users = (await db.scalars(select(User).where(User.id.in_((seller_id, *bidders))))).all()
            balances = {row.id: (row.balance, row.reserved) for row in users}
            item = await db.get(ItemInstance, instance_id)
            owner = await db.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == instance_id))
            settlement = await db.scalar(select(AuctionSettlement).where(AuctionSettlement.auction_id == auction_id))
            row = await db.get(Auction, auction_id)
            return {
                "balances": balances, "instance_owner": item.owner_user_id,
                "ownership": (owner.owner_user_id, owner.location_type, owner.version),
                "settlement": (settlement.id, settlement.buyer_id, settlement.status, settlement.idempotency_key),
                "auction": (row.status, row.winner_id),
                "settlement_count": await db.scalar(select(func.count()).select_from(AuctionSettlement).where(AuctionSettlement.auction_id == auction_id)),
                "buyer_debit_count": await db.scalar(select(func.count()).select_from(AuctionLedgerEntry).where(
                    AuctionLedgerEntry.auction_id == auction_id, AuctionLedgerEntry.effect_type == "WINNER_DEBIT",
                    AuctionLedgerEntry.balance_field == "balance")),
                "visible_locations": (await db.execute(select(InventorySlot.user_id, InventorySlot.slot_index).where(
                    InventorySlot.item_instance_id == instance_id))).all(),
            }

    committed = await snapshot()
    assert committed["balances"] == {
        seller_id: (Decimal("150.00") - fee, Decimal("0")),
        winner: (Decimal("950.00"), Decimal("0")), loser: (Decimal("1000.00"), Decimal("0")),
    }
    assert committed["instance_owner"] == committed["ownership"][0] == winner
    assert committed["ownership"][1] == "WAREHOUSE"
    assert committed["auction"] == ("sold", winner)
    assert committed["settlement_count"] == committed["buyer_debit_count"] == 1
    assert len(committed["visible_locations"]) == 1 and committed["visible_locations"][0][0] == winner
    async with AsyncSessionLocal() as db:
        await AuctionSettlementService(db).settle(auction_id, reason="buyout", buyer_id=winner,
                                                 idempotency_key=keys[winner])
        await db.commit()
    assert await snapshot() == committed
