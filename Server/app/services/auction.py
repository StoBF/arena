from sqlalchemy.future import select
from sqlalchemy import and_, or_, func, true
from datetime import datetime, timedelta
from fastapi import HTTPException
import logging
from app.database.models.models import Auction, AuctionOutbox, Bid, Stash, AuctionLot, Item, ItemInstance, ItemType
from app.core.enums import AuctionStatus
from app.core.reward_config import AUCTION_ECONOMY
from app.database.models.user import User
from app.services.base_service import BaseService
from app.services.wallet import Wallet, adjust_reserved, cents
from app.database.models.models import AutoBid
from app.services.item_operational_state import (
    item_template_uses_stash_stack_auctions,
    validate_item_for_stash_auction,
    validate_item_instance_for_auction_listing,
)
from app.services.inventory_grid import InventoryGridService
from app.services.item_ownership import ItemOwnershipService
from app.services.auction_settlement import AuctionCommandError, AuctionSettlementService
from app.core.market_money import strict_money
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
        start_price: Decimal,
        duration: int,
        quantity: int = 1,
        item_id: Optional[int] = None,
        item_instance_id: Optional[int] = None,
        expected_version: Optional[int] = None,
        buyout_price: Optional[Decimal] = None,
        idempotency_key: Optional[str] = None,
    ):
        """
        Create item auction: either stash-backed (stackables) or instance-bound (unique gear).
        """
        start_price = strict_money(start_price)
        max_duration_hours = int(AUCTION_ECONOMY["max_auction_duration_hours"])
        end_time = datetime.utcnow() + timedelta(hours=min(duration, max_duration_hours))
        bo: Decimal | None = None
        if buyout_price is not None:
            bo = strict_money(buyout_price)
            if bo < start_price:
                raise HTTPException(400, "buyout_price must be greater than or equal to start_price")

        async with self._txn():
            receipt = None
            if idempotency_key:
                if len(str(idempotency_key)) > 128:
                    raise HTTPException(422, detail={"code":"INVALID_LISTING_INTENT"})
                wallet = Wallet(self.session)
                await wallet.serialize_command(seller_id, "item_listing", idempotency_key)
                accepted, receipt = await wallet.receipt(seller_id, "list", "item", idempotency_key,
                    item_instance_id, item_id, expected_version, quantity, duration, cents(start_price),
                    cents(bo) if bo is not None else None)
                prior = (await self.session.execute(
                    select(Auction).where(Auction.seller_id == seller_id, Auction.listing_request_id == str(idempotency_key)).with_for_update()
                )).scalars().first()
                if prior is not None:
                    if int(prior.seller_id) != int(seller_id):
                        raise AuctionCommandError("IDEMPOTENCY_KEY_REUSED", "The listing idempotency key belongs to another seller", 409)
                    # A key is a command identity, not a lookup shortcut: a
                    # retried request must carry the same economic/item
                    # parameters or it is a typed conflict.
                    prior_buyout = Decimal(str(prior.buyout_price)) if prior.buyout_price is not None else None
                    requested_buyout = Decimal(str(bo)) if bo is not None else None
                    same_instance = (prior.item_instance_id is None and item_instance_id is None) or (
                        prior.item_instance_id is not None and item_instance_id is not None
                        and int(prior.item_instance_id) == int(item_instance_id)
                    )
                    same_item = item_id is None or int(prior.item_id) == int(item_id)
                    if not same_instance or not same_item or int(prior.quantity) != int(quantity) \
                            or Decimal(str(prior.start_price)) != Decimal(str(start_price)) \
                            or prior_buyout != requested_buyout:
                        raise AuctionCommandError("IDEMPOTENCY_KEY_REUSED", "The listing idempotency key has different parameters", 409)
                    if accepted is None:
                        # Old listings did not store their expected ownership revision or duration.
                        raise AuctionCommandError("LEGACY_LISTING_RECONCILE",
                            "Read the historical listing by its command key; its original terms are incomplete")
                    return prior
            if item_instance_id is not None and int(item_instance_id) > 0:
                if int(quantity) != 1:
                    raise HTTPException(400, "Unique item auctions must use quantity 1.")
                instance_res = await self.session.execute(
                    select(ItemInstance).where(ItemInstance.id == int(item_instance_id)).with_for_update()
                    .execution_options(populate_existing=True)
                )
                instance = instance_res.scalars().first()
                if instance is None:
                    raise HTTPException(404, "Item instance not found")
                item_id = int(instance.template_item_id)
                tpl = await self.session.get(Item, item_id)
                if not tpl:
                    raise HTTPException(404, "Item template not found")
                if int(quantity) != int(instance.stack_qty or 0):
                    raise HTTPException(
                        status_code=422,
                        detail={"code": "CANONICAL_STACK_QUANTITY_REQUIRED", "message": "A physical stack auction must reserve the complete ItemInstance stack."},
                    )
                await validate_item_instance_for_auction_listing(
                    self.session, seller_id, item_id, int(item_instance_id), expected_version=expected_version
                )
                # Materialise the canonical row before the active auction FK
                # exists; otherwise legacy inference would observe the newly
                # inserted auction and classify the item as already escrowed.
                await ItemOwnershipService(self.session)._ensure_ownership(int(item_instance_id))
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
                    listing_request_id=str(idempotency_key) if idempotency_key else None,
                )
                self.session.add(auction)
                await self.session.flush()
                await ItemOwnershipService(self.session).reserve_for_auction(
                    seller_id, int(item_instance_id), auction_id=int(auction.id), expected_version=expected_version
                )
                self.session.add(AuctionOutbox(
                    auction_id=int(auction.id), event_type="AUCTION_LISTED",
                    business_key=f"auction:{int(auction.id)}:event:listed",
                    payload={"auction_id": int(auction.id), "seller_id": int(seller_id), "item_instance_id": int(item_instance_id)},
                ))
            else:
                if item_id is None:
                    raise HTTPException(status_code=410, detail={"code": "LEGACY_AUCTION_ITEM_ID_RETIRED", "message": "Auction listing requires item_instance_id and expected_version.", "replacement": "POST /auctions/ with item_instance_id and expected_version"})
                tpl = await self.session.get(Item, item_id)
                if not tpl:
                    raise HTTPException(404, "Item template not found")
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
                    listing_request_id=str(idempotency_key) if idempotency_key else None,
                )
                self.session.add(auction)
                await self.session.flush()

            if receipt is not None:
                await Wallet(self.session).save(receipt, {"auction_id": auction.id})
        if not self.session.in_transaction():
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

    async def cancel_auction(self, auction_id: int, seller_id: int, idempotency_key: Optional[str] = None):
        had_transaction = self.session.in_transaction()
        canonical = (await self.session.execute(
            select(Auction.item_instance_id).where(Auction.id == int(auction_id))
        )).scalar()
        if canonical is not None:
            # Authorize before entering the shared settlement command.  The
            # settlement service intentionally has no HTTP actor context and
            # must remain usable by admin/sweep workers.
            locked = (await self.session.execute(
                select(Auction).where(Auction.id == int(auction_id)).with_for_update()
            )).scalars().first()
            if locked is None:
                raise HTTPException(404, "Auction not found")
            if int(locked.seller_id) != int(seller_id):
                raise HTTPException(403, "Not allowed to cancel this auction")
            result = await AuctionSettlementService(self.session).settle(
                int(auction_id), reason="cancelled", idempotency_key=idempotency_key
            )
            if not had_transaction:
                await self.session.commit()
            # The API serializes the same canonical lot after committing; load
            # its item relationships explicitly instead of async lazy IO.
            return await self.get_auction(int(result.id))
        return await self._settle_legacy(auction_id, seller_id=seller_id, outer=had_transaction)

    async def buyout_auction(self, auction_id: int, buyer_id: int, idempotency_key: Optional[str] = None):
        """
        Instant purchase at ``buyout_price`` for item auctions (unique instance or stash stack).
        Charges liquid balance (not reserved), releases highest bidder's reserve if any, then transfers
        item — same economic pattern as hero lot buyout.
        """
        had_transaction = self.session.in_transaction()
        canonical = (await self.session.execute(
            select(Auction.item_instance_id).where(Auction.id == int(auction_id))
        )).scalar()
        if canonical is not None:
            result = await AuctionSettlementService(self.session).settle(
                int(auction_id), reason="buyout", buyer_id=int(buyer_id), idempotency_key=idempotency_key
            )
            if not had_transaction:
                await self.session.commit()
            return result

        raise AuctionCommandError("LEGACY_AUCTION_BUYOUT_RETIRED",
                                  "Existing aggregate auctions may only close or cancel", 410)

    async def close_auction(self, auction_id: int):
        """
        Close an item auction in one transaction. For instance-bound lots, free-slot checks run
        before balance/item movement so failures roll back entirely (no partial payout + stuck item).
        """
        had_transaction = self.session.in_transaction()
        canonical = (await self.session.execute(
            select(Auction.item_instance_id).where(Auction.id == int(auction_id))
        )).scalar()
        if canonical is not None:
            auction = await self.get_auction(int(auction_id))
            if auction is None:
                raise AuctionCommandError("AUCTION_NOT_FOUND", "Auction was not found", 404)
            result = await AuctionSettlementService(self.session).settle(
                int(auction_id), reason="expired" if auction.end_time <= datetime.utcnow() else "close",
                buyer_id=int(auction.winner_id) if auction.winner_id else None,
            )
            if not had_transaction:
                await self.session.commit()
            return result

        return await self._settle_legacy(auction_id, outer=had_transaction)

    async def _settle_legacy(self, auction_id, *, outer, seller_id=None):
        """Close a retained aggregate auction without minting money or new holds."""
        async with self._txn():
            auction = await self.session.get(Auction, auction_id, with_for_update=True, populate_existing=True)
            if not auction:
                raise HTTPException(404, "Auction not found")
            if auction.item_instance_id is not None:
                raise AuctionCommandError("AUCTION_IDENTITY_CHANGED", "Retry via the physical settlement service")
            if seller_id is not None and seller_id != auction.seller_id:
                raise HTTPException(403, "Not allowed to cancel this auction")
            if auction.status != AuctionStatus.ACTIVE.value:
                return auction
            bid = await self.session.scalar(select(Bid).where(Bid.auction_id == auction_id)
                .order_by(Bid.amount.desc(), Bid.id.desc()).limit(1).with_for_update()
                .execution_options(populate_existing=True))
            if seller_id is not None and bid is not None:
                raise HTTPException(409, "Cannot cancel an auction with bids")
            if bid and (bid.bidder_id != auction.winner_id or not bid.is_winning
                        or bid.amount != auction.current_price or bid.amount != bid.reserved_amount):
                raise AuctionCommandError("LEGACY_BID_REVIEW_REQUIRED", "Cannot establish retained principal")
            winner = bid.bidder_id if bid else None
            target = winner or auction.seller_id
            if not auction.quantity or auction.quantity < 1:
                raise AuctionCommandError("LEGACY_QUANTITY_REVIEW_REQUIRED", "Unknown quantity")
            proxies = list(await self.session.scalars(select(AutoBid).where(AutoBid.auction_id == auction_id)
                .order_by(AutoBid.user_id).execution_options(populate_existing=True)))
            wallet = Wallet(self.session)
            users = await wallet.lock(target, auction.seller_id, *(p.user_id for p in proxies))
            for proxy in proxies:
                adjust_reserved(users[proxy.user_id], -cents(proxy.reserved_amount))
                await self.session.delete(proxy)
            if bid:
                adjust_reserved(users[winner], -cents(bid.reserved_amount))
                bid.reserved_amount = Decimal(0)
                clearing = f"escrow:legacy:{auction_id}"
                await wallet.post_locked(users[winner], -cents(bid.amount), "legacy_purchase", auction_id,
                                         counterparty=clearing)
                await wallet.post_locked(users[auction.seller_id], cents(bid.amount), "legacy_sale", auction_id,
                                         counterparty=clearing)
            stash = await self.session.scalar(select(Stash).where(Stash.user_id == target,
                Stash.item_id == auction.item_id).with_for_update().execution_options(populate_existing=True))
            if stash:
                stash.quantity += auction.quantity
            else:
                self.session.add(Stash(user_id=target, item_id=auction.item_id, quantity=auction.quantity))
            auction.status = AuctionStatus.CANCELLED.value if seller_id is not None else AuctionStatus.FINISHED.value
            auction.terminal_at = datetime.utcnow()
            self.session.add(AuctionOutbox(auction_id=auction_id, event_type="LEGACY_CLOSED",
                business_key=f"legacy:{auction_id}:closed", payload={"auction_id":auction_id,"winner_id":winner}))
            await self.session.flush()
        if not outer:
            await self.session.commit()
        return auction

    async def close_expired_auctions(self):
        now = datetime.utcnow()
        result = await self.session.execute(
            select(Auction)
            .where(or_(Auction.status == AuctionStatus.ACTIVE.value,
                and_(Auction.item_instance_id.is_not(None), Auction.status == "settlement_failed",
                    Auction.settlement_reason == "expired")), Auction.end_time <= now)
            .with_for_update(skip_locked=True)
        )
        # Capture the scalar identities before any settlement.  A failed one
        # rolls back and can expire ORM attributes; reading them afterwards
        # would trigger an async lazy load and a misleading MissingGreenlet.
        expired = [(int(auction.id), auction.item_instance_id is not None, auction.winner_id)
                   for auction in result.scalars().all()]
        for auction_id, physical, winner_id in expired:
            if physical:
                try:
                    await AuctionSettlementService(self.session).settle(
                        auction_id, reason="expired", buyer_id=int(winner_id) if winner_id else None,
                    )
                except Exception as exc:
                    # The settlement service records a retryable
                    # `settlement_failed` marker.  Keep sweeping other lots
                    # and commit that marker with the worker transaction.
                    logger.warning(
                        "[AUCTION_EXPIRE] settlement failed auction_id=%s error=%s",
                        auction_id, str(exc),
                    )
            else:
                await self._close_in_sweep("auction", auction_id, self.close_auction)
        from app.services.auction_lot import AuctionLotService
        result = await self.session.execute(
            select(AuctionLot)
            .where(AuctionLot.status == AuctionStatus.ACTIVE.value, AuctionLot.end_time <= now)
            .with_for_update(skip_locked=True)
        )
        lot_ids = [lot.id for lot in result.scalars().all()]
        for lid in lot_ids:
            await self._close_in_sweep("lot", lid, AuctionLotService(self.session).close_auction_lot)

    async def _close_in_sweep(self, kind, row_id, close):
        """Close one expired row; a failure must not hold back the others.

        ``close`` works in its own savepoint inside the sweep transaction, so a
        failure undoes only that row. It stays active for the next sweep.
        """
        try:
            await close(row_id)
        except Exception as exc:
            logger.warning(
                "[AUCTION_EXPIRE] closing failed %s_id=%s error=%s", kind, row_id, exc,
                exc_info=not isinstance(exc, HTTPException),
            )
