"""Read-only audit for the canonical auction cutover (PostgreSQL only)."""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select

from app.database.models.models import (
    Auction,
    AuctionBidReservation,
    AuctionLedgerEntry,
    AuctionOutbox,
    AuctionSettlement,
    Bid,
    ItemLocationState,
    ItemOwnership,
)
from app.database.session import AsyncSessionLocal
from app.database.models.user import User


async def run() -> dict:
    async with AsyncSessionLocal() as db:
        active = (await db.execute(select(Auction).where(
            Auction.item_instance_id.is_not(None), Auction.status == "active"
        ))).scalars().all()
        escrow = (await db.execute(select(ItemOwnership).where(
            ItemOwnership.location_type == ItemLocationState.AUCTION_ESCROW.value
        ))).scalars().all()
        duplicate_items = (await db.execute(
            select(Auction.item_instance_id, func.count(Auction.id))
            .where(Auction.item_instance_id.is_not(None), Auction.status.in_(["active", "settlement_pending", "settlement_failed"]))
            .group_by(Auction.item_instance_id).having(func.count(Auction.id) > 1)
        )).all()
        duplicate_reservations = (await db.execute(
            select(AuctionBidReservation.auction_id, AuctionBidReservation.bidder_id, func.count(AuctionBidReservation.id))
            .group_by(AuctionBidReservation.auction_id, AuctionBidReservation.bidder_id)
            .having(func.count(AuctionBidReservation.id) > 1)
        )).all()
        negative_users = (await db.execute(select(User.id).where(
            (User.balance < 0) | (User.reserved < 0)
        ))).scalars().all()
        duplicate_settlements = (await db.execute(
            select(AuctionSettlement.auction_id, func.count(AuctionSettlement.id))
            .group_by(AuctionSettlement.auction_id).having(func.count(AuctionSettlement.id) > 1)
        )).all()

        issues: list[dict] = []
        active_ids = {int(a.id) for a in active}
        for row in escrow:
            if int(row.auction_id or 0) not in active_ids:
                issues.append({"code": "ESCROW_WITHOUT_ACTIVE_AUCTION", "item_instance_id": int(row.item_instance_id), "auction_id": row.auction_id})
        for auction in active:
            owner = (await db.execute(select(ItemOwnership).where(
                ItemOwnership.item_instance_id == int(auction.item_instance_id)
            ))).scalars().first()
            if owner is None or owner.location_type != ItemLocationState.AUCTION_ESCROW.value or int(owner.auction_id or 0) != int(auction.id):
                issues.append({"code": "ACTIVE_AUCTION_WITHOUT_ESCROW", "auction_id": int(auction.id), "item_instance_id": int(auction.item_instance_id)})
            elif int(owner.owner_user_id) != int(auction.seller_id):
                issues.append({"code": "SELLER_OWNERSHIP_MISMATCH", "auction_id": int(auction.id), "item_instance_id": int(auction.item_instance_id)})

        sold_wrong_owner = []
        sold = (await db.execute(select(Auction).where(Auction.status == "sold", Auction.item_instance_id.is_not(None)))).scalars().all()
        for auction in sold:
            owner = (await db.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == int(auction.item_instance_id)))).scalars().first()
            if owner is None or int(owner.owner_user_id) != int(auction.winner_id or 0):
                sold_wrong_owner.append(int(auction.id))

        return {
            "generated_at": datetime.utcnow().isoformat() + "Z",
            "database_scope": "arena_test",
            "audit_interpretation": "Read-only post-suite audit; intentional orphan/negative-path fixtures are quarantined and not repaired.",
            "active_physical_auctions": len(active),
            "escrow_rows": len(escrow),
            "duplicate_active_item_groups": [[int(a), int(c)] for a, c in duplicate_items],
            "duplicate_reservation_groups": [[int(a), int(b), int(c)] for a, b, c in duplicate_reservations],
            "negative_balance_users": [int(uid) for uid in negative_users],
            "duplicate_settlement_groups": [[int(a), int(c)] for a, c in duplicate_settlements],
            "sold_wrong_owner_auctions": sold_wrong_owner,
            "issues": issues,
            # Every cross-table mismatch is operator-visible; the audit never
            # silently repairs or chooses a winner.
            "quarantined_conflicts": issues,
            "ledger_entries": int((await db.execute(select(func.count(AuctionLedgerEntry.id)))).scalar() or 0),
            "outbox_entries": int((await db.execute(select(func.count(AuctionOutbox.id)))).scalar() or 0),
        }


if __name__ == "__main__":
    destination = Path(sys.argv[1] if len(sys.argv) > 1 else "test-results/auction-settlement/legacy-audit.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(asyncio.run(run()), indent=2, sort_keys=True), encoding="utf-8")
    print(destination)
