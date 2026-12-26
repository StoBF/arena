from sqlalchemy.future import select
from sqlalchemy import and_, func, true
from datetime import datetime, timedelta
from fastapi import HTTPException
import logging
from app.database.models.models import Auction, Bid, Stash, AuctionLot, Item, ItemInstance, ItemType
from app.core.enums import AuctionStatus
from app.database.models.user import User
from app.services.base_service import BaseService
from app.services.item_operational_state import (
    item_template_uses_stash_stack_auctions,
    validate_item_for_stash_auction,
    validate_item_instance_for_auction_listing,
)
from app.services.inventory_grid import InventoryGridService
from app.core.events import emit
from sqlalchemy.orm import joinedload
from decimal import Decimal
from app.core.redis_pubsub import publish_auction_update
from typing import Literal, Optional

logger = logging.getLogger(__name__)

# Stash-backed stack auction rows use these Item.type values (see list_auctions filters).
_STACK_ITEM_TYPES: frozenset[str] = frozenset({"resource", "material", "consumable"})


def _parse_item_type_param(value: Optional[str]) -> Optional[str]:
    """Normalize optional query params (stash_item_type, item_template_type) for auction filters."""
    if value is None:
        return None
    s = str(value).strip().lower()
    return s if s else None


async def _broadcast_auction_event(event_type: str, auction_id: int, current_price: Decimal | int | float | None, bidder_id: int | None) -> None:
    await publish_auction_update({
        "type": event_type,
        "auction_id": int(auction_id),
        "current_price": float(current_price or 0),
        "bidder_id": bidder_id,
        "timestamp": datetime.utcnow().isoformat() + "Z",
    })


class AuctionService(BaseService):

    async def create_auction(
        self,
        seller_id: int,
        item_id: int,
        start_price: Decimal,
        duration: int,
        quantity: int = 1,
        item_instance_id: Optional[int] = None,
        buyout_price: Optional[Decimal] = None,
    ):
        """
        Create item auction: either stash-backed (stackables) or instance-bound (unique gear).
        """
        MAX_AUCTION_DURATION_HOURS = 24
        end_time = datetime.utcnow() + timedelta(hours=min(duration, MAX_AUCTION_DURATION_HOURS))
        bo: Decimal | None = None
        if buyout_price is not None:
            bo = Decimal(str(buyout_price)) if not isinstance(buyout_price, Decimal) else buyout_price
            if bo < start_price:
                raise HTTPException(400, "buyout_price must be greater than or equal to start_price")

        async with self._txn():
            tpl = await self.session.get(Item, item_id)
            if not tpl:
                raise HTTPException(404, "Item template not found")

            if item_instance_id is not None and int(item_instance_id) > 0:
                if int(quantity) != 1:
                    raise HTTPException(400, "Unique item auctions must use quantity 1.")
                await validate_item_instance_for_auction_listing(
                    self.session, seller_id, item_id, int(item_instance_id)
                )
                grid = InventoryGridService(self.session)
                await grid.clear_slot_holding_instance(seller_id, int(item_instance_id))
                auction = Auction(
                    item_id=item_id,
                    item_instance_id=int(item_instance_id),
                    seller_id=seller_id,
                    start_price=start_price,
                    current_price=start_price,
                    buyout_price=bo,
                    end_time=end_time,
                    status=AuctionStatus.ACTIVE.value,
                    created_at=datetime.utcnow(),
                    quantity=1,
                )
                self.session.add(auction)
                await self.session.flush()
            else:
                if not item_template_uses_stash_stack_auctions(tpl):
                    raise HTTPException(
                        status_code=400,
                        detail="This item type must be listed as a unique instance. Provide item_instance_id from your inventory grid.",
                    )
                await validate_item_for_stash_auction(self.session, seller_id, item_id, quantity)
                stash_result = await self.session.execute(
                    select(Stash)
                    .where(Stash.user_id == seller_id, Stash.item_id == item_id)
                    .with_for_update()
                )
                stash_entry = stash_result.scalars().first()
                if not stash_entry or stash_entry.quantity < quantity:
                    raise HTTPException(403, "Seller does not own enough of this item")
                if stash_entry.quantity > quantity:
                    stash_entry.quantity -= quantity
                else:
                    await self.session.delete(stash_entry)

                auction = Auction(
                    item_id=item_id,
                    item_instance_id=None,
                    seller_id=seller_id,
                    start_price=start_price,
                    current_price=start_price,
                    buyout_price=bo,
                    end_time=end_time,
                    status=AuctionStatus.ACTIVE.value,
                    created_at=datetime.utcnow(),
                    quantity=quantity,
                )
                self.session.add(auction)
                await self.session.flush()

        await self.session.refresh(auction)
        await emit("cache_invalidate", "auctions:active*")
        await _broadcast_auction_event("new_auction", auction.id, auction.current_price, None)
        return auction

    async def get_auction(self, auction_id: int):
        result = await self.session.execute(
            select(Auction)
            .where(Auction.id == auction_id)
            .options(
                joinedload(Auction.item),
                joinedload(Auction.item_instance).joinedload(ItemInstance.template),
            )
        )
        return result.unique().scalars().first()

    async def list_auctions(
        self,
        active_only: bool = False,
        limit: int = 10,
        offset: int = 0,
        item_auction_kind: Optional[Literal["unique_instance", "stash_stack"]] = None,
        stash_item_type: Optional[str] = None,
        item_template_type: Optional[str] = None,
    ):
        """
        List item auctions (GET /auctions/).

        item_auction_kind:
          - unique_instance: instance-bound gear/artifacts (item_instance_id set).
          - stash_stack: stash-backed stackable lots (no instance; template type in resource/material/consumable).
        Optional filters:
          stash_item_type — resource | material | consumable (stash_stack only).
          item_template_type — narrow unique_instance rows by Item.type (e.g. artifact, weapon).
        """
        if limit > 100:
            limit = 100
        if limit < 1:
            limit = 1
        if offset < 0:
            offset = 0

        active_clause = and_(Auction.status == AuctionStatus.ACTIVE.value, Auction.end_time > datetime.utcnow())
        base_where = active_clause if active_only else true

        kind = (item_auction_kind or "").strip().lower() or None
        stash_t = _parse_item_type_param(stash_item_type)
        tpl_t = _parse_item_type_param(item_template_type)

        extra_kind: list = []
        join_item = False
        if kind == "unique_instance":
            join_item = True
            extra_kind.append(Auction.item_instance_id.isnot(None))
            if tpl_t is not None:
                extra_kind.append(Item.type == tpl_t)
        elif kind == "stash_stack":
            join_item = True
            extra_kind.append(Auction.item_instance_id.is_(None))
            extra_kind.append(Item.type.in_(_STACK_ITEM_TYPES))
            if stash_t is not None:
                if stash_t not in _STACK_ITEM_TYPES:
                    raise HTTPException(400, "stash_item_type must be resource, material, or consumable")
                extra_kind.append(Item.type == stash_t)

        count_from = Auction
        count_joins = []
        if join_item:
            count_joins.append((Item, Item.id == Auction.item_id))

        count_query = select(func.count(Auction.id)).select_from(count_from)
        for join_target, onclause in count_joins:
            count_query = count_query.join(join_target, onclause)
        count_query = count_query.where(base_where)
        for clause in extra_kind:
            count_query = count_query.where(clause)

        total_result = await self.session.execute(count_query)
        total = int(total_result.scalars().first() or 0)

        query = select(Auction).options(
            joinedload(Auction.item),
            joinedload(Auction.item_instance).joinedload(ItemInstance.template),
            joinedload(Auction.bids),
        )
        if join_item:
            query = query.join(Item, Item.id == Auction.item_id)
        query = query.where(base_where)
        for clause in extra_kind:
            query = query.where(clause)
        query = query.limit(limit).offset(offset)
        result = await self.session.execute(query)
        items = result.unique().scalars().all()

        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset
        }

    async def cancel_auction(self, auction_id: int, seller_id: int):
        async with self._txn():
            auction_result = await self.session.execute(
                select(Auction)
                .where(Auction.id == auction_id)
                .with_for_update()
            )
            auction = auction_result.scalars().first()
            if not auction or auction.seller_id != seller_id:
                raise HTTPException(403, "Not allowed to cancel this auction")
            if auction.status != AuctionStatus.ACTIVE.value or auction.end_time < datetime.utcnow():
                raise HTTPException(400, "Auction is not active or already ended")
            if auction.current_price != auction.start_price:
                raise HTTPException(400, "Cannot cancel - bids already placed")

            if auction.item_instance_id:
                inst = await self.session.execute(
                    select(ItemInstance)
                    .where(ItemInstance.id == int(auction.item_instance_id))
                    .with_for_update()
                )
                row = inst.scalars().first()
                if not row or int(row.owner_user_id) != int(seller_id):
                    raise HTTPException(
                        status_code=409,
                        detail="This listing no longer matches your inventory (invalid item state).",
                    )
                grid = InventoryGridService(self.session)
                await grid.require_free_slot_or_raise(seller_id, context="seller_cancel_return")
                auction.status = AuctionStatus.CANCELLED.value
                await grid.place_instance_in_first_free_slot(seller_id, int(auction.item_instance_id))
            else:
                auction.status = AuctionStatus.CANCELLED.value
                stash_result = await self.session.execute(
                    select(Stash)
                    .where(Stash.user_id == seller_id, Stash.item_id == auction.item_id)
                    .with_for_update()
                )
                stash_entry = stash_result.scalars().first()
                if stash_entry:
                    stash_entry.quantity += auction.quantity
                else:
                    self.session.add(Stash(user_id=seller_id, item_id=auction.item_id, quantity=auction.quantity))

        await emit("cache_invalidate", "auctions:active*")
        await _broadcast_auction_event("auction_closed", auction.id, auction.current_price, auction.winner_id)
        return auction

    async def buyout_auction(self, auction_id: int, buyer_id: int):
        """
        Instant purchase at ``buyout_price`` for item auctions (unique instance or stash stack).
        Charges liquid balance (not reserved), releases highest bidder's reserve if any, then transfers
        item — same economic pattern as hero lot buyout.
        """
        from app.services.accounting import AccountingService

        async with self._txn():
            auction_result = await self.session.execute(
                select(Auction)
                .where(Auction.id == auction_id)
                .with_for_update()
            )
            auction = auction_result.scalars().first()
            if not auction:
                raise HTTPException(404, "Auction not found")
            if auction.status != AuctionStatus.ACTIVE.value:
                raise HTTPException(400, "Auction is not active")
            if auction.end_time < datetime.utcnow():
                raise HTTPException(400, "Auction has ended")
            if int(auction.seller_id) == int(buyer_id):
                raise HTTPException(400, "Cannot buy out your own listing")
            if auction.buyout_price is None:
                raise HTTPException(400, "This auction has no buyout price set")
            buyout_amt = Decimal(str(auction.buyout_price or 0))
            if buyout_amt <= 0:
                raise HTTPException(400, "Invalid buyout price")
            cur = Decimal(auction.current_price or 0)
            if cur > buyout_amt:
                raise HTTPException(400, "Current bid exceeds buyout price")

            bid_result = await self.session.execute(
                select(Bid).where(Bid.auction_id == auction_id).order_by(Bid.amount.desc()).limit(1)
            )
            highest_bid = bid_result.scalars().first()
            if highest_bid:
                wb = (
                    await self.session.execute(
                        select(User).where(User.id == highest_bid.bidder_id).with_for_update()
                    )
                ).scalars().first()
                if wb:
                    amt_b = Decimal(highest_bid.amount or 0)
                    await AccountingService(self.session).adjust_balance(
                        wb.id, -amt_b, "auction_release_reserved", reference_id=auction_id, field="reserved"
                    )

            uid_a, uid_b = sorted({int(auction.seller_id), int(buyer_id)})
            u1 = (await self.session.execute(select(User).where(User.id == uid_a).with_for_update())).scalars().first()
            u2 = (await self.session.execute(select(User).where(User.id == uid_b).with_for_update())).scalars().first()
            if not u1 or not u2:
                raise HTTPException(404, "Buyer or seller not found")
            seller = u1 if u1.id == auction.seller_id else u2
            buyer = u1 if u1.id == buyer_id else u2

            avail = (buyer.balance or Decimal(0)) - (buyer.reserved or Decimal(0))
            if avail < buyout_amt:
                raise HTTPException(400, "Insufficient funds for buyout")

            if auction.item_instance_id:
                grid = InventoryGridService(self.session)
                await grid.require_free_slot_or_raise(buyer_id, context="buyer_receive")
                inst_res = await self.session.execute(
                    select(ItemInstance).where(ItemInstance.id == int(auction.item_instance_id)).with_for_update()
                )
                inst = inst_res.scalars().first()
                if not inst or int(inst.owner_user_id) != int(auction.seller_id):
                    raise HTTPException(
                        status_code=409,
                        detail="Item instance is no longer available for this auction (inventory state mismatch).",
                    )
                await AccountingService(self.session).adjust_balance(
                    buyer.id, -buyout_amt, "auction_buyout", reference_id=auction_id, field="balance"
                )
                await AccountingService(self.session).adjust_balance(
                    seller.id, buyout_amt, "auction_payout", reference_id=auction_id, field="balance"
                )
                inst.owner_user_id = buyer_id
                await grid.place_instance_in_first_free_slot(buyer_id, int(inst.id))
            else:
                await AccountingService(self.session).adjust_balance(
                    buyer.id, -buyout_amt, "auction_buyout", reference_id=auction_id, field="balance"
                )
                await AccountingService(self.session).adjust_balance(
                    seller.id, buyout_amt, "auction_payout", reference_id=auction_id, field="balance"
                )
                stash_result = await self.session.execute(
                    select(Stash)
                    .where(Stash.user_id == buyer_id, Stash.item_id == auction.item_id)
                    .with_for_update()
                )
                stash_entry = stash_result.scalars().first()
                if stash_entry:
                    stash_entry.quantity += auction.quantity
                else:
                    self.session.add(Stash(user_id=buyer_id, item_id=auction.item_id, quantity=auction.quantity))

            auction.winner_id = buyer_id
            auction.current_price = buyout_amt
            auction.status = AuctionStatus.FINISHED.value

        await emit("cache_invalidate", "auctions:active*")
        await _broadcast_auction_event("auction_closed", auction.id, auction.current_price, buyer_id)
        return auction

    async def close_auction(self, auction_id: int):
        """
        Close an item auction in one transaction. For instance-bound lots, free-slot checks run
        before balance/item movement so failures roll back entirely (no partial payout + stuck item).
        """
        async with self._txn():
            logger.info(f"[AUCTION_CLOSE_START] auction_id={auction_id}")

            auction_result = await self.session.execute(
                select(Auction)
                .where(Auction.id == auction_id)
                .with_for_update()
            )
            auction = auction_result.scalars().first()

            if not auction:
                logger.warning(f"[AUCTION_CLOSE_NOT_FOUND] auction_id={auction_id}")
                raise HTTPException(404, "Auction not found")

            if auction.status != AuctionStatus.ACTIVE.value:
                logger.info(f"[AUCTION_CLOSE_ALREADY_CLOSED] auction_id={auction_id} current_status={auction.status}")
                return auction

            bid_result = await self.session.execute(
                select(Bid).where(Bid.auction_id == auction_id).order_by(Bid.amount.desc()).limit(1)
            )
            highest_bid = bid_result.scalars().first()

            winner_id: Optional[int] = None
            if highest_bid:
                winner_id = int(highest_bid.bidder_id)
                logger.info(f"[AUCTION_WINNER_FOUND] auction_id={auction_id} winner_id={winner_id} bid_amount={highest_bid.amount}")

                winner_result = await self.session.execute(
                    select(User)
                    .where(User.id == winner_id)
                    .with_for_update()
                )
                winner = winner_result.scalars().first()

                seller_result = await self.session.execute(
                    select(User)
                    .where(User.id == auction.seller_id)
                    .with_for_update()
                )
                seller = seller_result.scalars().first()

                if not winner or not seller:
                    logger.error(f"[AUCTION_USER_NOT_FOUND] auction_id={auction_id} winner_id={winner_id} seller_id={auction.seller_id}")
                    raise HTTPException(500, "Failed to lock winner or seller user")

                amt = Decimal(highest_bid.amount or 0)
                from app.services.accounting import AccountingService

                if auction.item_instance_id:
                    grid = InventoryGridService(self.session)
                    await grid.require_free_slot_or_raise(winner_id, context="buyer_receive")
                    inst_res = await self.session.execute(
                        select(ItemInstance)
                        .where(ItemInstance.id == int(auction.item_instance_id))
                        .with_for_update()
                    )
                    inst = inst_res.scalars().first()
                    if not inst:
                        raise HTTPException(500, "Item instance missing for completed auction")
                    await AccountingService(self.session).adjust_balance(
                        winner.id, -amt, "auction_release_reserved", reference_id=auction_id, field="reserved"
                    )
                    await AccountingService(self.session).adjust_balance(
                        seller.id, amt, "auction_payout", reference_id=auction_id, field="balance"
                    )
                    inst.owner_user_id = winner_id
                    await grid.place_instance_in_first_free_slot(winner_id, int(inst.id))
                    logger.info(
                        f"[AUCTION_INSTANCE_TRANSFERRED] auction_id={auction_id} instance_id={inst.id} winner_id={winner_id}"
                    )
                else:
                    await AccountingService(self.session).adjust_balance(
                        winner.id, -amt, "auction_release_reserved", reference_id=auction_id, field="reserved"
                    )
                    await AccountingService(self.session).adjust_balance(
                        seller.id, amt, "auction_payout", reference_id=auction_id, field="balance"
                    )
                    stash_result = await self.session.execute(
                        select(Stash)
                        .where(Stash.user_id == winner_id, Stash.item_id == auction.item_id)
                        .with_for_update()
                    )
                    stash_entry = stash_result.scalars().first()
                    if stash_entry:
                        stash_entry.quantity += auction.quantity
                    else:
                        self.session.add(Stash(user_id=winner_id, item_id=auction.item_id, quantity=auction.quantity))
                    logger.info(f"[AUCTION_ITEM_TRANSFERRED] auction_id={auction_id} winner_id={winner_id} item_id={auction.item_id} quantity={auction.quantity}")
            else:
                logger.info(f"[AUCTION_NO_BIDS] auction_id={auction_id} seller_id={auction.seller_id} returning_item")

                if auction.item_instance_id:
                    grid = InventoryGridService(self.session)
                    await grid.require_free_slot_or_raise(int(auction.seller_id), context="seller_close_return")
                    inst_res = await self.session.execute(
                        select(ItemInstance)
                        .where(ItemInstance.id == int(auction.item_instance_id))
                        .with_for_update()
                    )
                    inst = inst_res.scalars().first()
                    if not inst or int(inst.owner_user_id) != int(auction.seller_id):
                        raise HTTPException(
                            status_code=409,
                            detail="Unsold item could not be returned (inventory state mismatch).",
                        )
                    await grid.place_instance_in_first_free_slot(int(auction.seller_id), int(inst.id))
                    logger.info(f"[AUCTION_INSTANCE_RETURNED] auction_id={auction_id} seller_id={auction.seller_id} instance_id={inst.id}")
                else:
                    stash_result = await self.session.execute(
                        select(Stash)
                        .where(Stash.user_id == auction.seller_id, Stash.item_id == auction.item_id)
                        .with_for_update()
                    )
                    stash_entry = stash_result.scalars().first()
                    if stash_entry:
                        stash_entry.quantity += auction.quantity
                    else:
                        self.session.add(Stash(user_id=auction.seller_id, item_id=auction.item_id, quantity=auction.quantity))
                    logger.info(f"[AUCTION_ITEM_RETURNED] auction_id={auction_id} seller_id={auction.seller_id} item_id={auction.item_id} quantity={auction.quantity}")

            auction.status = AuctionStatus.FINISHED.value
            if winner_id is not None:
                auction.winner_id = winner_id
            logger.info(f"[AUCTION_CLOSE_COMPLETE] auction_id={auction_id} status=finished")

        await emit("cache_invalidate", "auctions:active*")
        return auction

    async def close_expired_auctions(self):
        now = datetime.utcnow()
        result = await self.session.execute(
            select(Auction)
            .where(Auction.status == AuctionStatus.ACTIVE.value, Auction.end_time <= now)
            .with_for_update(skip_locked=True)
        )
        for auction in result.scalars().all():
            await self.close_auction(auction.id)
        from app.services.auction_lot import AuctionLotService
        result = await self.session.execute(
            select(AuctionLot)
            .where(AuctionLot.status == AuctionStatus.ACTIVE.value, AuctionLot.end_time <= now)
            .with_for_update(skip_locked=True)
        )
        lot_ids = [lot.id for lot in result.scalars().all()]
        for lid in lot_ids:
            await AuctionLotService(self.session).close_auction_lot(lid)
        return
