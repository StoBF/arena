from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, and_, or_
from sqlalchemy.exc import IntegrityError
from datetime import datetime, timedelta
from fastapi import HTTPException
import logging
import hashlib
import json
from app.database.models.models import AuctionLot, Bid, AutoBid
from sqlalchemy.orm import selectinload, joinedload, noload
from decimal import Decimal
from app.core.enums import AuctionStatus
from app.core.reward_config import AUCTION_ECONOMY
from app.database.models.hero import Hero, HeroRole
from app.database.models.user import User
from app.services.base_service import BaseService
from app.services.hero_operational_state import validate_hero_for_auction_listing
from app.services.accounting import AccountingService
from app.core.events import emit
from app.core.market_money import strict_money
from app.core.hero_config import MAX_HEROES
from app.domain.hero_lifecycle import expr_hero_counts_toward_account_slot, retention_cutoff_utc
from app.core.redis_pubsub import publish_auction_update

logger = logging.getLogger(__name__)


async def _broadcast_lot_event(event_type: str, lot_id: int, current_price: Decimal | int | float | None, bidder_id: int | None) -> None:
    await publish_auction_update({
        "type": event_type,
        "auction_id": int(lot_id),
        "current_price": float(current_price or 0),
        "bidder_id": bidder_id,
        "timestamp": datetime.utcnow().isoformat() + "Z",
    })

class AuctionLotService(BaseService):
    """Separated service containing only hero-auction methods."""

    async def create_auction_lot(
        self, hero_id: int, seller_id: int, starting_price: Decimal,
        duration: int, buyout_price: Decimal | None = None,
        idempotency_key: str | None = None,
        expected_owner_epoch: int | None = None,
    ):
        sp = strict_money(starting_price)
        bo = strict_money(buyout_price) if buyout_price is not None else None
        if bo is not None and bo < sp:
            raise HTTPException(400, "buyout_price must be greater than or equal to starting_price")
        if type(duration) is not int or duration < 1:
            raise HTTPException(422, "duration must be a positive number of hours")
        hours = min(duration, int(AUCTION_ECONOMY["max_auction_duration_hours"]))
        key = str(idempotency_key) if idempotency_key is not None else None
        if key is not None and (not key.strip() or len(key) > 128):
            raise HTTPException(422, "Invalid listing request identifier")
        payload = dict(hero_id=int(hero_id), starting_price=str(sp), buyout_price=str(bo) if bo is not None else None, duration=hours)
        if expected_owner_epoch is not None:
            payload["expected_owner_epoch"] = expected_owner_epoch
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        from app.services.hero_training import listing_boundary
        # Evidence is applied synchronously in its own settlement transaction.
        # Read the boundary without a hero lock, never simulate in a sale.
        if self.session.in_transaction():
            boundary = await listing_boundary(self.session,int(hero_id))
        else:
            async with self.session.begin():
                boundary = await listing_boundary(self.session,int(hero_id))
        async with self._txn():
            hero = await self.session.scalar(select(Hero).where(Hero.id == int(hero_id))
                .options(noload(Hero.stats), selectinload(Hero.equipment_items))
                .with_for_update(of=Hero).execution_options(populate_existing=True))
            # Hero -> account lock order agrees with settlement/healing. The
            # account serializes same-key requests even for different heroes.
            seller = await self.session.scalar(select(User).where(User.id == int(seller_id))
                .with_for_update().execution_options(populate_existing=True))
            if seller is None:
                raise HTTPException(404, "Seller not found")
            if key:
                prior = await self.session.scalar(select(AuctionLot).where(
                    AuctionLot.seller_id == int(seller_id), AuctionLot.listing_request_id == key))
                if prior is not None:
                    if prior.seller_id != seller_id or prior.listing_payload_checksum != fingerprint:
                        raise HTTPException(409, "Listing request identifier has different actor or payload")
                    return prior  # Original listing remains replayable after sale/cancellation.
            if hero is None or hero.owner_id != seller_id:
                raise HTTPException(403, "You do not own this hero")
            from app.services.hero_activity import require_owner_epoch
            require_owner_epoch(hero, expected_owner_epoch)
            existing = await self.session.scalar(select(AuctionLot).where(
                AuctionLot.hero_id == hero_id, AuctionLot.status == AuctionStatus.ACTIVE.value))
            if existing is not None:
                raise HTTPException(400, "This hero already has an active auction listing")
            await validate_hero_for_auction_listing(self.session, hero)
            if boundary is not None and await listing_boundary(self.session,hero.id)!=boundary:
                raise HTTPException(409,detail={"code":"HERO_PROGRESS_RETRY"})
            if hero.equipment_items:
                raise HTTPException(400, "Remove all equipment from hero before auction")
            hero.is_on_auction = True
            now = datetime.utcnow()
            lot = AuctionLot(hero_id=hero_id, seller_id=seller_id, starting_price=sp,
                current_price=sp, buyout_price=bo, end_time=now + timedelta(hours=hours),
                status=AuctionStatus.ACTIVE.value, created_at=now,
                listing_request_id=key, listing_payload_checksum=fingerprint if key else None)
            self.session.add(lot)
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise HTTPException(409, "Listing conflicts with an existing active hero or request") from exc
        if not self.session.in_transaction():
            await self.publish_lot_hint(lot, "new_auction")
        return lot

    async def get_auction_lot(self, lot_id: int):
        result = await self.session.execute(select(AuctionLot).where(AuctionLot.id == lot_id))
        return result.scalars().first()

    async def get_auction_lot_with_hero(self, lot_id: int):
        """Load a single lot with ``hero`` relationship for ``AuctionLotPublicOut`` / popups."""
        if lot_id <= 0:
            return None
        result = await self.session.execute(
            select(AuctionLot)
            .options(joinedload(AuctionLot.hero))
            .where(AuctionLot.id == lot_id)
            .with_for_update(of=AuctionLot, read=True).execution_options(populate_existing=True)
        )
        return result.scalars().first()

    async def list_auction_lots(
        self,
        limit: int = 10,
        offset: int = 0,
        price_min: Decimal | None = None,
        price_max: Decimal | None = None,
        search: str | None = None,
        role: str | None = None,
        generation_min: int | None = None,
        has_buyout: bool | None = None,
    ):
        if limit > 100:
            limit = 100
        if limit < 1:
            limit = 1
        if offset < 0:
            offset = 0

        conditions = [AuctionLot.status == AuctionStatus.ACTIVE.value]
        if price_min is not None:
            conditions.append(AuctionLot.current_price >= price_min)
        if price_max is not None:
            conditions.append(AuctionLot.current_price <= price_max)
        if search and str(search).strip():
            term = f"%{str(search).strip()}%"
            conditions.append(Hero.name.ilike(term))
        if role and str(role).strip():
            try:
                r = HeroRole(str(role).strip().upper())
                conditions.append(Hero.primary_role == r)
            except ValueError:
                pass
        if generation_min is not None and int(generation_min) > 0:
            conditions.append(Hero.hero_generation_level >= int(generation_min))
        if has_buyout is True:
            conditions.append(and_(AuctionLot.buyout_price.isnot(None), AuctionLot.buyout_price > 0))
        elif has_buyout is False:
            conditions.append(or_(AuctionLot.buyout_price.is_(None), AuctionLot.buyout_price <= 0))

        count_stmt = (
            select(func.count())
            .select_from(AuctionLot)
            .join(Hero, AuctionLot.hero_id == Hero.id)
            .where(and_(*conditions))
        )
        total_result = await self.session.execute(count_stmt)
        total = int(total_result.scalar() or 0)

        query = (
            select(AuctionLot)
            .options(
                joinedload(AuctionLot.bids),
                joinedload(AuctionLot.hero).selectinload(Hero.tags),
            )
            .join(Hero, AuctionLot.hero_id == Hero.id)
            .where(and_(*conditions))
            .order_by(AuctionLot.end_time.asc())
            .limit(limit)
            .offset(offset)
            .with_for_update(of=AuctionLot, read=True)
            .execution_options(populate_existing=True)
        )
        result = await self.session.execute(query)
        items = result.unique().scalars().all()
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    async def _lock_lot(self, lot_id):
        lot = await self.session.scalar(select(AuctionLot).where(AuctionLot.id == lot_id)
            .with_for_update().execution_options(populate_existing=True))
        if lot is None:
            raise HTTPException(404, "Auction lot not found")
        return lot

    async def terminal_command(self, lot_id, actor_id, action, intent_id=None):
        """Bind HTTP retries to actor, command, lot and agreed buyout terms.

        The lot is the business-effect identity, even for differently keyed
        retries. A historical receipt never returns the buyer's private Hero.
        This entry point owns no commit; its authenticated router does.
        """
        from app.services.wallet import Wallet, cents
        wallet = Wallet(self.session)
        if intent_id is not None:
            await wallet.serialize_command(actor_id, "hero_market:" + action, intent_id)
        lot = await self._lock_lot(lot_id)
        if action == "close" and lot.seller_id != actor_id:
            role = await self.session.scalar(select(User.role).where(
                User.id == actor_id, User.is_active.is_(True)).with_for_update(read=True))
            if role != "admin":
                raise HTTPException(403, "Only the seller or an admin can close this lot")
        if action == "cancel" and lot.seller_id != actor_id:
            raise HTTPException(403, "Not allowed to cancel this lot")
        if action == "buyout" and lot.buyout_price is None:
            raise HTTPException(400, "This lot has no buyout price set")
        receipt = None
        if intent_id is not None:
            prior, receipt = await wallet.receipt(
                actor_id, "hero_market", action, intent_id, lot_id, lot.hero_id, lot.seller_id,
                cents(lot.buyout_price) if lot.buyout_price is not None else None)
            if prior is not None:
                return lot, False
        if action == "cancel":
            await self.delete_auction_lot(lot_id, actor_id)
        elif action in {"buyout", "close"}:
            await self.close_auction_lot(lot_id, buyer_id=actor_id if action == "buyout" else None)
        else:
            raise HTTPException(422, "Unknown hero market action")
        if receipt is not None:
            await wallet.save(receipt, {"lot_id": lot.id, "hero_id": lot.hero_id,
                                        "status": lot.status, "winner_id": lot.winner_id})
        return lot, True

    async def _lock_hero(self, hero_id):
        hero = await self.session.scalar(select(Hero).where(Hero.id == hero_id)
            .options(noload(Hero.stats), selectinload(Hero.equipment_items))
            .with_for_update(of=Hero).execution_options(populate_existing=True))
        if hero is None:
            raise HTTPException(404, "Hero not found")
        return hero

    async def _accounts(self, ids):
        users = (await self.session.scalars(select(User).where(User.id.in_(sorted(set(ids))))
            .order_by(User.id).with_for_update().execution_options(populate_existing=True))).all()
        if len(users) != len(set(ids)):
            raise HTTPException(404, "Auction account not found")
        return {row.id: row for row in users}

    async def _has_capacity(self, user_id):
        count = await self.session.scalar(select(func.count()).select_from(Hero).where(
            Hero.owner_id == user_id, expr_hero_counts_toward_account_slot(retention_cutoff_utc())))
        return int(count) < MAX_HEROES

    async def _release_lot_autobids(self, lot_id):
        rows = (await self.session.scalars(select(AutoBid).where(AutoBid.lot_id == lot_id).order_by(AutoBid.user_id).with_for_update().execution_options(populate_existing=True))).all()
        for row in rows:
            if row.reserved_amount:
                await AccountingService(self.session).adjust_balance(row.user_id, -Decimal(row.reserved_amount),
                    "autobid_release", reference_id=lot_id, field="reserved")
            await self.session.delete(row)

    async def publish_lot_hint(self, lot, event_type="auction_closed"):
        # Advisory only. Never send a Redis/WS message from an uncommitted
        # savepoint; recipient notifications are durable in the same transfer.
        await emit("cache_invalidate", "auctions:active*")
        await emit("cache_invalidate", "auctions:active_lots*")
        await _broadcast_lot_event(event_type, lot.id, lot.current_price, lot.winner_id)

    async def _record_transfer(self, lot, hero):
        from app.database.models.models import ChatMessage, OfflineMessage
        for recipient in sorted((lot.seller_id, lot.winner_id)):
            event_key = f"hero-transfer:{hero.id}:{lot.id}:{recipient}"
            metadata = dict(kind="hero_transfer", event_id=event_key, hero_id=hero.id, lot_id=lot.id,
                            direction="sold" if recipient == lot.seller_id else "bought")
            body = f"Героя продано. Лот №{lot.id}." if recipient == lot.seller_id else f"Героя придбано. Лот №{lot.id}."
            message = ChatMessage(sender_id=recipient, recipient_id=recipient, channel="system",
                                  text=body, event_key=event_key, system_metadata=metadata)
            self.session.add(message)
            await self.session.flush()
            self.session.add(OfflineMessage(sender_id=recipient, recipient_id=recipient, text=body,
                                            chat_message_id=message.id, created_at=message.created_at,
                                            system_metadata=metadata))
        await self.session.flush()

    async def delete_auction_lot(self, lot_id: int, seller_id: int):
        # Cancellation preserves the row/intent/history; it never deletes a
        # terminal receipt, and a price comparison cannot stand in for bids.
        async with self._txn():
            lot = await self._lock_lot(lot_id)
            if lot.seller_id != seller_id:
                raise HTTPException(403, "Not allowed to cancel this lot")
            if lot.status != AuctionStatus.ACTIVE.value:
                raise HTTPException(409, "Auction lot is already terminal")
            if await self.session.scalar(select(Bid.id).where(Bid.lot_id == lot_id).limit(1)):
                raise HTTPException(400, "Cannot cancel lot with bids")
            hero = await self._lock_hero(lot.hero_id)
            if hero.owner_id != seller_id:
                raise HTTPException(409, "Hero owner does not match seller")
            auto_users = list((await self.session.scalars(select(AutoBid.user_id).where(AutoBid.lot_id == lot_id))).all())
            await self._accounts([seller_id, *auto_users])
            await self._release_lot_autobids(lot_id)
            hero.is_on_auction = False
            lot.status = AuctionStatus.CANCELLED.value
            lot.settlement_reason = "CANCELLED"
            lot.winner_id = None
            await self.session.flush()
        if not self.session.in_transaction():
            await self.publish_lot_hint(lot)
        return lot

    async def close_auction_lot(self, lot_id: int, buyer_id: int | None = None):
        """Existing early seller close/expiry/buyout, one caller-owned transaction.

        Repeated normal close returns the original terminal row. Existing
        duplicate buyout remains a 400; clients reconcile that same lot by GET.
        Capacity/funds failure at bid settlement retains the seller's hero,
        releases this trade's principal, and pays no proceeds or fee.
        """
        async with self._txn():
            lot = await self._lock_lot(lot_id)
            if lot.status != AuctionStatus.ACTIVE.value:
                if buyer_id is not None:
                    raise HTTPException(400, "Auction lot is not active")
                return lot
            if buyer_id is not None and lot.end_time <= datetime.utcnow():
                raise HTTPException(409, "Auction lot has expired")
            hero = await self._lock_hero(lot.hero_id)
            if hero.owner_id != lot.seller_id:
                raise HTTPException(409, "Hero owner does not match seller")
            if hero.is_deleted or hero.is_dead or hero.is_permadead or not hero.is_on_auction:
                raise HTTPException(409, "Hero is not available for auction settlement")
            if hero.equipment_items:
                raise HTTPException(409, "Remove all equipment from hero before auction")
            from app.services.hero_operational_state import fetch_hero_operational_snapshot
            from app.services.hero_operational_state import hero_has_active_paid_recovery
            if await hero_has_active_paid_recovery(self.session, hero.id):
                raise HTTPException(409, "Hero has an active paid recovery reservation")
            operational = await fetch_hero_operational_snapshot(self.session, hero.id)
            if operational.in_queue or operational.active_room_id is not None or operational.active_raid_room_id:
                raise HTTPException(409, "Hero has a conflicting combat reservation")
            highest = await self.session.scalar(select(Bid).where(Bid.lot_id == lot_id)
                .order_by(Bid.amount.desc(), Bid.id.desc()).limit(1).with_for_update().execution_options(populate_existing=True))
            auto_users = list((await self.session.scalars(select(AutoBid.user_id).where(AutoBid.lot_id == lot_id))).all())
            recipient = buyer_id if buyer_id is not None else highest.bidder_id if highest else None
            if recipient == lot.seller_id:
                raise HTTPException(400, "Cannot buy out your own listing")
            if buyer_id is not None:
                if lot.buyout_price is None:
                    raise HTTPException(400, "This lot has no buyout price set")
                gross = strict_money(lot.buyout_price)
                if Decimal(lot.current_price) > gross:
                    raise HTTPException(400, "Current bid exceeds buyout price")
            else:
                gross = strict_money(highest.amount) if highest else Decimal("0.00")
            ids = [lot.seller_id, *auto_users]
            if recipient is not None:
                ids.append(recipient)
            if highest is not None:
                ids.append(highest.bidder_id)
            accounts = await self._accounts(ids)
            capacity = recipient is None or await self._has_capacity(recipient)
            if buyer_id is not None and not capacity:
                raise HTTPException(409, "Buyer has reached the maximum heroes limit")
            # Every release is inside the same transaction as the final debit,
            # asset transfer and terminal row. Unrelated obligations stay reserved.
            await self._release_lot_autobids(lot_id)
            if highest is not None:
                await AccountingService(self.session).adjust_balance(highest.bidder_id, -Decimal(highest.amount),
                    "auction_release_reserved", reference_id=lot_id, field="reserved")
                highest.reserved_amount = Decimal("0.00")
                highest.is_winning = False
            failure = None
            if not capacity:
                failure = "BUYER_CAPACITY_EXCEEDED"
            elif recipient is not None:
                buyer = accounts[recipient]
                if Decimal(buyer.balance) - Decimal(buyer.reserved) < gross:
                    if buyer_id is not None:
                        raise HTTPException(400, "Insufficient funds for buyout")
                    failure = "INSUFFICIENT_AVAILABLE_BALANCE"
            if failure:
                lot.status = AuctionStatus.SETTLEMENT_FAILED.value
                lot.settlement_reason = failure
                lot.winner_id = None
            else:
                if recipient is not None:
                    await AccountingService(self.session).adjust_balance(recipient, -gross,
                        "auction_buyout" if buyer_id is not None else "auction_winner_debit", reference_id=lot_id,
                        business_id=["hero_lot", lot_id], counterparty=f"escrow:hero:{lot_id}")
                    await AccountingService(self.session).adjust_balance(lot.seller_id, gross,
                        "auction_payout", reference_id=lot_id,
                        business_id=["hero_lot", lot_id], counterparty=f"escrow:hero:{lot_id}")
                    lot.winner_id = recipient
                    lot.current_price = gross
                    if highest is not None and highest.bidder_id == recipient:
                        highest.is_winning = True
                    lot.settlement_reason = "BUYOUT" if buyer_id is not None else "WINNING_BID"
                else:
                    lot.winner_id = None
                    lot.settlement_reason = "NO_BIDS"
                lot.status = AuctionStatus.FINISHED.value
            # The locked lot releases precisely its own activity before the
            # transfer. Both writes are in the same transaction, never visible
            # separately. Do not rely on ORM table flush ordering.
            await self.session.flush([lot])
            if not failure and recipient is not None:
                hero.owner_id = recipient
            hero.is_on_auction = False
            await self.session.flush()
            if not failure and recipient is not None:
                await self._record_transfer(lot, hero)
        if not self.session.in_transaction():
            await self.publish_lot_hint(lot)
        return lot
