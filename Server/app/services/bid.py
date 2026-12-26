from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database.models.models import Bid, Auction, AuctionLot, AutoBid, AuctionBidReservation, AuctionLedgerEntry, AuctionOutbox, ItemOwnership, ItemLocationState
from app.database.models.currency_transaction import CurrencyTransaction
from app.core.enums import AuctionStatus
from app.database.models.user import User
from app.database.models.hero import Hero
from sqlalchemy import and_, func
from fastapi import HTTPException
from app.services.base_service import BaseService
from datetime import datetime
from decimal import Decimal
from app.core.redis_pubsub import publish_auction_update
from app.services.auction_settlement import AuctionCommandError
from app.services.item_ownership import ItemOwnershipError
from app.core.market_money import strict_money
from app.services.wallet import Wallet, adjust_reserved, cents, money, digest


def _proxy_delta(proxy, principal, *, maximum=None):
    """Reserve only the amount not already covered by this bidder's principal."""
    if proxy is None:
        return 0
    before = cents(proxy.reserved_amount or 0)
    if maximum is not None:
        proxy.max_amount = maximum
    after = max(0, cents(proxy.max_amount) - cents(principal))
    proxy.reserved_amount = money(after)
    return after - before


async def _proxies(db, *, auction_id=None, lot_id=None):
    condition = AutoBid.auction_id == auction_id if auction_id is not None else AutoBid.lot_id == lot_id
    rows = (await db.scalars(select(AutoBid).where(condition).order_by(AutoBid.user_id)
        .execution_options(populate_existing=True))).all()
    return {row.user_id: row for row in rows}



def _available(user: User) -> Decimal:
    return (Decimal(str(user.balance or 0)) - Decimal(str(user.reserved or 0))).quantize(Decimal("0.01"))


async def _broadcast_bid_event(auction_id: int, current_price: Decimal | int | float, bidder_id: int) -> None:
    await publish_auction_update({
        "type": "new_bid",
        "auction_id": int(auction_id),
        "current_price": float(current_price or 0),
        "bidder_id": int(bidder_id),
        "timestamp": datetime.utcnow().isoformat() + "Z",
    })

class BidService(BaseService):
    async def _create_bid(self, lot_id: int, bidder_id: int, bid_amount: int):
        """
        DEPRECATED: Use place_lot_bid() instead.
        This helper method kept for backward compatibility.
        """
        return await self.place_lot_bid(bidder_id, lot_id, bid_amount)

    async def get_bid(self, bid_id: int):
        """Отримати ставку за id."""
        result = await self.session.execute(select(Bid).where(Bid.id == bid_id))
        return result.scalars().first()

    async def list_bids(self, user_id: int | None = None, limit: int = 10, offset: int = 0):
        """
        List bids with pagination support.
        
        Args:
            user_id: If given, return only bids placed by this user
            limit: Number of items to return (max 100)
            offset: Number of items to skip
            
        Returns:
            dict with items, total, limit, offset
        """
        # Enforce max limit
        if limit > 100:
            limit = 100
        if limit < 1:
            limit = 1
        if offset < 0:
            offset = 0
        
        # Get total count
        count_query = select(func.count()).select_from(Bid)
        if user_id is not None:
            count_query = count_query.where(Bid.bidder_id == user_id)
        total_result = await self.session.execute(count_query)
        total = total_result.scalars().first() or 0
        
        # Get paginated items
        query = select(Bid)
        if user_id is not None:
            query = query.where(Bid.bidder_id == user_id)
        query = query.limit(limit).offset(offset)
        result = await self.session.execute(query)
        items = result.scalars().all()
        
        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset
        }

    async def delete_bid(self, bid_id: int, *, actor_id=None, is_admin=False):
        bid = await self.get_bid(bid_id)
        if bid is None:
            return None
        if actor_id is None or (bid.bidder_id != actor_id and not is_admin):
            raise HTTPException(403, "Not allowed to delete another account's bid")
        raise HTTPException(409, "Financial bids cannot be withdrawn or deleted; auction history is retained")

    async def place_bid(self, bidder_id: int, auction_id: int, amount: Decimal, request_id: str = None):
        """
        Place bid on item auction with atomic transaction and row-level locking.
        Supports idempotent requests via request_id UUID.

        Prevents race conditions on user balance/reserved and auction updates.
        If same request_id is provided again, returns previous result without duplicate charge.
        """
        # Canonical physical-item auctions use the single reservation path below;
        # legacy stash rows remain service-only compatibility fixtures.
        had_transaction = self.session.in_transaction()
        canonical_instance = (await self.session.execute(
            select(Auction.item_instance_id).where(Auction.id == int(auction_id))
        )).scalar()
        if canonical_instance is not None:
            result = await self.place_canonical_bid(bidder_id, auction_id, amount, request_id=request_id)
            if not had_transaction:
                await self.session.commit()
            return result

        # Existing stash lots can finish or unwind but cannot acquire new
        # obligations: they have neither a physical version nor a custody proof.
        raise AuctionCommandError("LEGACY_AUCTION_BID_RETIRED", "Physical item identity required", 410)

    async def place_canonical_bid(self, bidder_id: int, auction_id: int, amount: Decimal, request_id: str | None = None, _auto_depth: int = 0):
        """Place one idempotent bid against an item in canonical escrow."""
        amount = strict_money(amount)
        if request_id is not None and (not isinstance(request_id, str) or not request_id.strip() or len(request_id)>128):
            raise HTTPException(422, "Invalid bid request identifier")
        async with self._txn():
            auction = (await self.session.execute(
                select(Auction).where(Auction.id == int(auction_id)).with_for_update().execution_options(populate_existing=True)
            )).scalars().first()
            if auction is None:
                raise AuctionCommandError("AUCTION_NOT_FOUND", "Auction was not found", 404)
            if request_id:
                prior = (await self.session.execute(
                    select(Bid).where(Bid.request_id == str(request_id), Bid.bidder_id == bidder_id, Bid.auction_id.is_not(None)).with_for_update()
                )).scalars().first()
                if prior is not None:
                    if int(prior.auction_id or 0) != int(auction_id) or int(prior.bidder_id) != int(bidder_id) or Decimal(str(prior.amount)) != amount:
                        raise AuctionCommandError("IDEMPOTENCY_KEY_REUSED", "The bid idempotency key has different parameters")
                    return prior
            if auction.item_instance_id is None:
                raise AuctionCommandError("LEGACY_AUCTION_BID_RETIRED", "Only canonical physical item auctions accept this command")
            if auction.status != AuctionStatus.ACTIVE.value:
                raise AuctionCommandError("AUCTION_NOT_ACTIVE", "Auction is not active")
            if auction.end_time <= datetime.utcnow():
                raise AuctionCommandError("AUCTION_EXPIRED", "Auction has expired")
            if int(auction.seller_id) == int(bidder_id):
                raise AuctionCommandError("AUCTION_SELLER_CANNOT_BID", "Seller cannot bid on their own auction", 400)
            ownership = (await self.session.execute(
                select(ItemOwnership).where(ItemOwnership.item_instance_id == int(auction.item_instance_id)).with_for_update()
            )).scalars().first()
            if ownership is None or ownership.location_type != ItemLocationState.AUCTION_ESCROW.value:
                raise AuctionCommandError("ITEM_NOT_IN_AUCTION_ESCROW", "Item is not in canonical auction escrow")
            if int(ownership.auction_id or 0) != int(auction.id):
                raise AuctionCommandError("ITEM_AUCTION_MISMATCH", "Item escrow belongs to another auction")
            minimum = (Decimal(str(auction.current_price)) + Decimal("0.01")).quantize(Decimal("0.01"))
            if amount < minimum:
                raise AuctionCommandError("BID_TOO_LOW", "Bid must exceed the current price", 400)

            prior_res = (await self.session.execute(
                select(AuctionBidReservation).where(
                    AuctionBidReservation.auction_id == int(auction.id),
                    AuctionBidReservation.bidder_id == int(bidder_id),
                ).with_for_update()
            )).scalars().first()
            prior_amount = Decimal("0.00")
            if prior_res is not None and prior_res.status == "active":
                prior_amount = Decimal(str(prior_res.amount or 0))
            delta = amount - prior_amount
            if delta <= 0:
                raise AuctionCommandError("BID_NOT_HIGHER_THAN_OWN", "The new bid must increase your active bid", 400)

            prev_bid = (await self.session.execute(
                select(Bid).where(Bid.auction_id == int(auction.id), Bid.is_winning.is_(True)).with_for_update()
            )).scalars().first()
            proxies = await _proxies(self.session, auction_id=auction_id)
            account_ids = {int(bidder_id), int(auction.seller_id), *proxies}
            if prev_bid is not None:
                account_ids.add(int(prev_bid.bidder_id))
            accounts = (await self.session.execute(
                select(User).where(User.id.in_(sorted(account_ids))).order_by(User.id).with_for_update().execution_options(populate_existing=True)
            )).scalars().all()
            users = {int(user.id): user for user in accounts}
            bidder = users.get(int(bidder_id))
            if bidder is None:
                raise AuctionCommandError("ACCOUNT_NOT_FOUND", "Bidder was not found", 404)
            if request_id:
                prior = await self.session.scalar(select(Bid).where(Bid.request_id == request_id,
                    Bid.bidder_id == bidder_id, Bid.auction_id.is_not(None)))
                if prior:
                    if prior.auction_id != auction_id or prior.amount != amount:
                        raise AuctionCommandError("IDEMPOTENCY_KEY_REUSED", "Bid has different parameters")
                    return prior
            reserve_change = cents(delta) + _proxy_delta(proxies.get(bidder_id), amount)
            if _available(bidder) < money(reserve_change):
                raise AuctionCommandError("INSUFFICIENT_AVAILABLE_BALANCE", "Insufficient available balance", 400)
            if prev_bid is not None:
                previous_res = (await self.session.execute(
                    select(AuctionBidReservation).where(
                        AuctionBidReservation.auction_id == int(auction.id),
                        AuctionBidReservation.bidder_id == int(prev_bid.bidder_id),
                    ).with_for_update()
                )).scalars().first()
                if int(prev_bid.bidder_id) != int(bidder_id) and previous_res is not None and previous_res.status == "active":
                    old_user = users[int(prev_bid.bidder_id)]
                    old_amount = Decimal(str(previous_res.amount or 0)).quantize(Decimal("0.01"))
                    adjust_reserved(old_user, -cents(old_amount) + _proxy_delta(proxies.get(old_user.id), 0))
                    previous_res.status = "released"
                    previous_res.version = int(previous_res.version or 1) + 1
                    self.session.add(CurrencyTransaction(user_id=int(old_user.id), amount=-old_amount, type="bid_outbid_release", reference_id=int(auction.id)))
                    self.session.add(AuctionLedgerEntry(
                        auction_id=int(auction.id),
                        effect_key=f"auction:{auction.id}:outbid-release:{int(prev_bid.id)}",
                        effect_type="OUTBID_RELEASE", user_id=int(old_user.id),
                        amount=old_amount, balance_field="reserved",
                    ))
                    self.session.add(AuctionOutbox(
                        auction_id=int(auction.id), event_type="OUTBID",
                        business_key=f"auction:{int(auction.id)}:event:outbid:{int(prev_bid.id)}:{int(auction.version or 1)}",
                        payload={"auction_id": int(auction.id), "previous_bid_id": int(prev_bid.id), "new_bidder_id": int(bidder_id)},
                    ))
                prev_bid.is_winning = False

            adjust_reserved(bidder, reserve_change)
            if prior_res is None:
                prior_res = AuctionBidReservation(
                    auction_id=int(auction.id), bidder_id=int(bidder_id), amount=amount,
                    status="active", idempotency_key=digest("item-reservation",auction_id,bidder_id), version=1,
                )
                self.session.add(prior_res)
            else:
                prior_res.amount = amount
                prior_res.status = "active"
                prior_res.version = int(prior_res.version or 1) + 1
            bid = Bid(
                request_id=request_id, auction_id=int(auction.id), bidder_id=int(bidder_id),
                amount=amount, reserved_amount=amount, is_winning=True, created_at=datetime.utcnow(),
            )
            self.session.add(bid)
            auction.current_price = amount
            auction.winner_id = int(bidder_id)
            auction.version = int(auction.version or 1) + 1
            self.session.add(CurrencyTransaction(user_id=int(bidder_id), amount=delta, type="bid_reserve", reference_id=int(auction.id)))
            self.session.add(AuctionLedgerEntry(
                auction_id=int(auction.id),
                effect_key=f"auction:{auction.id}:bid-reserve:{int(auction.version)}:{int(bidder_id)}",
                effect_type="BID_RESERVE" if prior_amount == Decimal("0.00") else "BID_RESERVE_INCREASE",
                user_id=int(bidder_id), amount=delta, balance_field="reserved",
            ))
            await self.session.flush()
            self.session.add(AuctionOutbox(
                auction_id=int(auction.id), event_type="BID_PLACED",
                business_key=f"auction:{int(auction.id)}:event:bid:{int(bid.id)}",
                payload={"auction_id": int(auction.id), "bid_id": int(bid.id), "bidder_id": int(bidder_id), "amount": str(amount)},
            ))
            await self.session.flush()
        from app.core.events import emit
        if not self.session.in_transaction():
            await emit("cache_invalidate", "auctions:active*")
            await _broadcast_bid_event(auction.id, auction.current_price, bidder_id)
        if _auto_depth < 20:
            await self._trigger_auto_bid(int(auction.id), excluding_bidder=int(bidder_id), depth=_auto_depth + 1)
        return bid

    async def _trigger_auto_bid(self, auction_id: int, *, excluding_bidder: int, depth: int) -> None:
        """Advance the strongest retained autobid by one minimum increment."""
        had_transaction = self.session.in_transaction()
        auction = (await self.session.execute(
            select(Auction).where(Auction.id == int(auction_id))
        )).scalars().first()
        if auction is None or auction.status != AuctionStatus.ACTIVE.value:
            if not had_transaction:
                await self.session.commit()
            return
        row = (await self.session.execute(
            select(AutoBid).where(
                AutoBid.auction_id == int(auction_id),
                AutoBid.user_id != int(excluding_bidder),
                AutoBid.max_amount > auction.current_price,
            ).order_by(AutoBid.max_amount.desc(), AutoBid.id.asc()).limit(1)
        )).scalars().first()
        if row is None:
            if not had_transaction:
                await self.session.commit()
            return
        next_amount = min(Decimal(str(row.max_amount)), (Decimal(str(auction.current_price)) + Decimal("0.01")).quantize(Decimal("0.01")))
        bidder_id = int(row.user_id)
        if not had_transaction:
            await self.session.commit()
        try:
            await self.place_canonical_bid(
                bidder_id, int(auction_id), next_amount,
                request_id=None,
                _auto_depth=depth,
            )
        except AuctionCommandError:
            # A depleted account or terminal race simply removes this turn;
            # the durable autobid intent remains visible for reconciliation.
            # _txn already rolled back the failed nested auto-step only.
            return

    async def place_lot_bid(self, bidder_id: int, lot_id: int, amount: Decimal, request_id: str = None):
        amount = strict_money(amount)
        if request_id is not None and (not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128):
            raise HTTPException(422, "Invalid bid request identifier")
        async with self._txn():
            lot = await self.session.scalar(select(AuctionLot).where(AuctionLot.id == lot_id)
                .with_for_update().execution_options(populate_existing=True))
            if lot is None:
                raise HTTPException(404, "Auction lot not found")
            if request_id:
                prior = await self.session.scalar(select(Bid).where(Bid.request_id == request_id, Bid.bidder_id == bidder_id, Bid.lot_id.is_not(None)).with_for_update())
                if prior is not None:
                    if prior.bidder_id != bidder_id or prior.lot_id != lot_id or prior.auction_id is not None or Decimal(prior.amount) != amount:
                        raise HTTPException(409, "Bid request identifier has different actor, target or amount")
                    return prior
            if lot.status != AuctionStatus.ACTIVE.value or lot.end_time <= datetime.utcnow():
                raise HTTPException(400, "Auction lot is not active")
            if lot.seller_id == bidder_id:
                raise HTTPException(400, "Seller cannot bid on own lot")
            if amount <= Decimal(lot.current_price):
                raise HTTPException(409, "Bid must be higher than current price")
            previous = await self.session.scalar(select(Bid).where(Bid.lot_id == lot_id)
                .order_by(Bid.amount.desc(), Bid.id.desc()).limit(1).with_for_update())
            proxies = await _proxies(self.session, lot_id=lot_id)
            ids = {bidder_id, lot.seller_id, *proxies}
            if previous is not None:
                ids.add(previous.bidder_id)
            accounts = (await self.session.scalars(select(User).where(User.id.in_(sorted(ids))).order_by(User.id)
                .with_for_update().execution_options(populate_existing=True))).all()
            users = {row.id: row for row in accounts}
            if bidder_id not in users:
                raise HTTPException(404, "Bidder not found")
            # Recheck under the actor lock for concurrent same-key requests
            # against different lots. Never reinterpret a successful intent.
            if request_id:
                prior = await self.session.scalar(select(Bid).where(Bid.request_id == request_id, Bid.bidder_id == bidder_id, Bid.lot_id.is_not(None)))
                if prior is not None:
                    if prior.bidder_id != bidder_id or prior.lot_id != lot_id or prior.auction_id is not None or Decimal(prior.amount) != amount:
                        raise HTTPException(409, "Bid request identifier has different actor, target or amount")
                    return prior
            own = Decimal(previous.amount) if previous is not None and previous.bidder_id == bidder_id else Decimal("0.00")
            delta = amount - own
            user = users[bidder_id]
            reserve_change = cents(delta) + _proxy_delta(proxies.get(bidder_id), amount)
            if Decimal(user.balance) - Decimal(user.reserved) < money(reserve_change):
                raise HTTPException(400, "Insufficient funds")
            from app.services.accounting import AccountingService
            if previous is not None:
                if previous.bidder_id != bidder_id:
                    old_change = -cents(previous.amount) + _proxy_delta(proxies.get(previous.bidder_id), 0)
                    if old_change:
                        await AccountingService(self.session).adjust_balance(previous.bidder_id, money(old_change),
                            "bid_release_reserved", reference_id=lot_id, field="reserved")
                previous.reserved_amount = Decimal("0.00")
                previous.is_winning = False
            if reserve_change:
                await AccountingService(self.session).adjust_balance(bidder_id, money(reserve_change),
                    "bid_reserve", reference_id=lot_id, field="reserved")
            bid = Bid(request_id=request_id, lot_id=lot_id, bidder_id=bidder_id,
                amount=amount, reserved_amount=amount, is_winning=True, created_at=datetime.utcnow())
            self.session.add(bid)
            lot.current_price, lot.winner_id = amount, bidder_id
            await self.session.flush()
            await self.session.refresh(bid)
        from app.core.events import emit
        if not self.session.in_transaction():
            await emit("cache_invalidate", "auctions:active*")
            await emit("cache_invalidate", "auctions:active_lots*")
            await _broadcast_bid_event(lot_id, amount, bidder_id)
        return bid

    async def set_auto_bid(self, user_id: int, auction_id: int = None, lot_id: int = None, max_amount: Decimal = Decimal('0.00')):
        max_amount = strict_money(max_amount)
        if (auction_id is None) == (lot_id is None):
            raise HTTPException(422, "Specify exactly one auction or hero lot")
        async with self._txn():
            model, target = (AuctionLot, lot_id) if lot_id is not None else (Auction, auction_id)
            listing = await self.session.get(model, target, with_for_update=True, populate_existing=True)
            if listing is None or listing.status != AuctionStatus.ACTIVE.value or listing.end_time <= datetime.utcnow():
                raise HTTPException(409, "Auction is not active")
            if user_id == listing.seller_id:
                raise HTTPException(400, "Seller cannot bid on own lot")
            if auction_id is not None and listing.item_instance_id is None:
                raise AuctionCommandError("LEGACY_AUCTION_BID_RETIRED", "Physical item identity required", 410)
            proxies = await _proxies(self.session, auction_id=auction_id, lot_id=lot_id)
            proxy = proxies.get(user_id)
            if proxy is not None and proxy.max_amount == max_amount:
                return proxy
            if auction_id is not None:
                # Match physical settlement: auction -> item -> accounts.
                from app.services.item_ownership import ItemOwnershipService
                await ItemOwnershipService(self.session)._locked_instance(listing.item_instance_id)
            # All participants are fixed by the listing row lock before changing any wallet.
            users = await Wallet(self.session).lock(*{user_id, listing.seller_id, *proxies,
                *([listing.winner_id] if listing.winner_id else [])})
            if proxy is None:
                proxy = AutoBid(auction_id=auction_id, lot_id=lot_id, user_id=user_id, max_amount=max_amount)
                self.session.add(proxy)
            if auction_id is not None and max_amount <= listing.current_price:
                raise AuctionCommandError("BID_TOO_LOW", "Autobid maximum must exceed current price", 400)
            principal = listing.current_price if listing.winner_id == user_id else 0
            adjust_reserved(users[user_id], _proxy_delta(proxy, principal, maximum=max_amount))
            await self.session.flush()
            if auction_id is not None and listing.winner_id != user_id:
                next_amount = min(max_amount, listing.current_price + Decimal("0.01"))
                await self.place_canonical_bid(user_id, auction_id, next_amount)
            return proxy
