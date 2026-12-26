from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, and_, or_
from sqlalchemy.exc import IntegrityError
from datetime import datetime, timedelta
from fastapi import HTTPException
import logging
from app.database.models.models import AuctionLot, Bid, AutoBid
from sqlalchemy.orm import selectinload, joinedload, noload
from decimal import Decimal
from app.core.enums import AuctionStatus
from app.database.models.hero import Hero
from app.database.models.user import User
from app.services.base_service import BaseService
from app.services.hero_operational_state import validate_hero_for_auction_listing
from app.services.accounting import AccountingService
from app.core.events import emit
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
        self,
        hero_id: int,
        seller_id: int,
        starting_price: Decimal,
        duration: int,
        buyout_price: Decimal | None = None,
    ):
        async with self._txn():
            existing = await self.session.execute(
                select(AuctionLot)
                .where(AuctionLot.hero_id == hero_id, AuctionLot.status == AuctionStatus.ACTIVE.value)
                .with_for_update()
            )
            if existing.scalars().first():
                raise HTTPException(
                    status_code=400,
                    detail="This hero already has an active auction listing. Close or wait for it to end before listing again.",
                )
            # noload(Hero.stats) prevents the implicit LEFT OUTER JOIN from lazy="joined"
            # on the stats relationship, which PostgreSQL forbids with FOR UPDATE.
            # equipment_items are loaded via a separate SELECT (selectinload), not a join.
            hero_result = await self.session.execute(
                select(Hero)
                .where(Hero.id == hero_id)
                .options(noload(Hero.stats), selectinload(Hero.equipment_items))
                .with_for_update()
            )
            hero = hero_result.scalars().first()
            if not hero or hero.owner_id != seller_id:
                raise HTTPException(403, "You do not own this hero")
            await validate_hero_for_auction_listing(self.session, hero)
            if hero.equipment_items:
                raise HTTPException(400, "Remove all equipment from hero before auction")
            hero.is_on_auction = True
            MAX_AUCTION_DURATION_HOURS = 24
            end_time = datetime.utcnow() + timedelta(hours=min(duration, MAX_AUCTION_DURATION_HOURS))
            sp = Decimal(starting_price) if not isinstance(starting_price, Decimal) else starting_price
            bo = None
            if buyout_price is not None:
                bo = Decimal(buyout_price) if not isinstance(buyout_price, Decimal) else buyout_price
                if bo < sp:
                    raise HTTPException(400, "buyout_price must be greater than or equal to starting_price")
            lot = AuctionLot(
                hero_id=hero_id,
                seller_id=seller_id,
                starting_price=sp,
                current_price=sp,
                buyout_price=bo,
                end_time=end_time,
                status=AuctionStatus.ACTIVE.value,
                created_at=datetime.utcnow()
            )
            self.session.add(lot)
            try:
                await self.session.flush()
            except IntegrityError as exc:
                logger.warning(
                    "auction lot insert integrity error hero_id=%s: %s",
                    hero_id,
                    exc.orig if getattr(exc, "orig", None) else exc,
                )
                raise HTTPException(
                    status_code=409,
                    detail="Could not create this auction listing (another active listing may exist for this hero, or a data conflict occurred).",
                ) from exc
        await self.session.refresh(lot)
        await emit("cache_invalidate", "auctions:active*")
        await emit("cache_invalidate", "auctions:active_lots*")
        await _broadcast_lot_event("new_auction", lot.id, lot.current_price, None)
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
        )
        result = await self.session.execute(query)
        items = result.unique().scalars().all()
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    async def delete_auction_lot(self, lot_id: int, seller_id: int):
        async with self._txn():
            lot_result = await self.session.execute(
                select(AuctionLot)
                .where(AuctionLot.id == lot_id)
                .with_for_update()
            )
            lot = lot_result.scalars().first()
            if not lot or lot.seller_id != seller_id:
                raise HTTPException(403, "Not allowed to delete this lot")
            if lot.current_price != lot.starting_price:
                raise HTTPException(400, "Cannot delete lot with bids")
            hero_result = await self.session.execute(
                select(Hero)
                .where(Hero.id == lot.hero_id)
                .options(noload(Hero.stats))
                .with_for_update()
            )
            hero = hero_result.scalars().first()
            hero.is_on_auction = False
            closed_lot_id = lot.id
            closed_price = lot.current_price
            closed_winner_id = lot.winner_id
            await self.session.delete(lot)
        await emit("cache_invalidate", "auctions:active*")
        await emit("cache_invalidate", "auctions:active_lots*")
        await _broadcast_lot_event("auction_closed", closed_lot_id, closed_price, closed_winner_id)
        return lot

    async def _release_lot_autobids(self, lot_id: int) -> None:
        """Return autobid reserves and remove rows for this lot (within current txn)."""
        ab_res = await self.session.execute(
            select(AutoBid).where(AutoBid.lot_id == lot_id).with_for_update()
        )
        for ab in ab_res.scalars().all():
            amt = Decimal(ab.max_amount or 0)
            if amt > 0:
                await AccountingService(self.session).adjust_balance(
                    ab.user_id, -amt, "autobid_release", reference_id=lot_id, field="reserved"
                )
            await self.session.delete(ab)

    async def close_auction_lot(self, lot_id: int, buyer_id: int | None = None):
        """Close a hero auction lot atomically.

        * ``buyer_id is None`` — normal close (highest bid wins, or unsold). Idempotent
          if the lot is already non-active: returns the row as-is.
        * ``buyer_id`` set — immediate buyout by that user; requires active lot,
          buyout price, sufficient liquid balance, and buyer ≠ seller. Not idempotent:
          a closed lot yields 400.
        """
        async with self._txn():
            logger.info(f"[LOT_CLOSE_START] lot_id={lot_id} buyer_id={buyer_id}")
            lot_result = await self.session.execute(
                select(AuctionLot)
                .where(AuctionLot.id == lot_id)
                .with_for_update()
            )
            lot = lot_result.scalars().first()
            if not lot:
                logger.warning(f"[LOT_CLOSE_NOT_FOUND] lot_id={lot_id}")
                raise HTTPException(404, "Auction lot not found")

            if lot.status != AuctionStatus.ACTIVE.value:
                if buyer_id is not None:
                    raise HTTPException(400, "Auction lot is not active")
                logger.info(f"[LOT_CLOSE_ALREADY_CLOSED] lot_id={lot_id} hero_id={lot.hero_id}")
                return lot

            hero_result = await self.session.execute(
                select(Hero)
                .where(Hero.id == lot.hero_id)
                .options(noload(Hero.stats))
                .with_for_update()
            )
            hero = hero_result.scalars().first()
            if not hero:
                logger.error(f"[LOT_HERO_NOT_FOUND] lot_id={lot_id} hero_id={lot.hero_id}")
                raise HTTPException(404, "Hero not found")
            if hero.is_deleted:
                raise HTTPException(400, "Cannot finalize auction for a deleted hero")
            if hero.owner_id != lot.seller_id:
                raise HTTPException(409, "Hero owner does not match seller; data inconsistency")

            await self._release_lot_autobids(lot_id)

            bid_result = await self.session.execute(
                select(Bid)
                .where(Bid.lot_id == lot_id)
                .order_by(Bid.amount.desc())
                .limit(1)
            )
            highest_bid = bid_result.scalars().first()

            if buyer_id is not None:
                if lot.buyout_price is None:
                    raise HTTPException(400, "This lot has no buyout price set")
                if buyer_id == lot.seller_id:
                    raise HTTPException(400, "Cannot buy out your own listing")
                buyout_amt = Decimal(lot.buyout_price or 0)
                if buyout_amt <= 0:
                    raise HTTPException(400, "Invalid buyout price")
                cur = Decimal(lot.current_price or 0)
                if cur > buyout_amt:
                    raise HTTPException(400, "Current bid exceeds buyout price")

                uid_a, uid_b = sorted({lot.seller_id, buyer_id})
                u1 = (
                    await self.session.execute(
                        select(User).where(User.id == uid_a).with_for_update()
                    )
                ).scalars().first()
                u2 = (
                    await self.session.execute(
                        select(User).where(User.id == uid_b).with_for_update()
                    )
                ).scalars().first()
                if not u1 or not u2:
                    raise HTTPException(404, "Buyer or seller not found")
                seller = u1 if u1.id == lot.seller_id else u2
                buyer = u1 if u1.id == buyer_id else u2

                if highest_bid:
                    wb = (
                        await self.session.execute(
                            select(User).where(User.id == highest_bid.bidder_id).with_for_update()
                        )
                    ).scalars().first()
                    if wb:
                        amt_b = Decimal(highest_bid.amount or 0)
                        await AccountingService(self.session).adjust_balance(
                            wb.id, -amt_b, "auction_release_reserved", reference_id=lot_id, field="reserved"
                        )

                avail = (buyer.balance or Decimal(0)) - (buyer.reserved or Decimal(0))
                if avail < buyout_amt:
                    raise HTTPException(400, "Insufficient funds for buyout")

                await AccountingService(self.session).adjust_balance(
                    buyer.id, -buyout_amt, "auction_buyout", reference_id=lot_id, field="balance"
                )
                await AccountingService(self.session).adjust_balance(
                    seller.id, buyout_amt, "auction_payout", reference_id=lot_id, field="balance"
                )

                lot.winner_id = buyer_id
                lot.current_price = buyout_amt
                hero.owner_id = buyer_id
                hero.is_on_auction = False
                lot.status = AuctionStatus.FINISHED.value
                logger.info(
                    f"[LOT_BUYOUT_COMPLETE] lot_id={lot_id} hero_id={lot.hero_id} buyer_id={buyer_id} amount={buyout_amt}"
                )
            else:
                if highest_bid:
                    lot.winner_id = highest_bid.bidder_id
                    logger.info(
                        f"[LOT_WINNER_FOUND] lot_id={lot_id} hero_id={lot.hero_id} winner_id={highest_bid.bidder_id} bid_amount={highest_bid.amount}"
                    )
                    uid_a, uid_b = sorted({highest_bid.bidder_id, lot.seller_id})
                    u1 = (
                        await self.session.execute(
                            select(User).where(User.id == uid_a).with_for_update()
                        )
                    ).scalars().first()
                    u2 = (
                        await self.session.execute(
                            select(User).where(User.id == uid_b).with_for_update()
                        )
                    ).scalars().first()
                    if not u1 or not u2:
                        raise HTTPException(500, "Failed to lock winner or seller user")
                    winner = u1 if u1.id == highest_bid.bidder_id else u2
                    seller = u1 if u1.id == lot.seller_id else u2
                    amt = Decimal(highest_bid.amount or 0)
                    await AccountingService(self.session).adjust_balance(
                        winner.id, -amt, "auction_release_reserved", reference_id=lot_id, field="reserved"
                    )
                    await AccountingService(self.session).adjust_balance(
                        seller.id, amt, "auction_payout", reference_id=lot_id, field="balance"
                    )
                    logger.info(
                        f"[LOT_BALANCE_TRANSFER] lot_id={lot_id} winner_id={highest_bid.bidder_id} seller_id={lot.seller_id} amount={highest_bid.amount}"
                    )
                    hero.owner_id = highest_bid.bidder_id
                    logger.info(
                        f"[LOT_HERO_OWNERSHIP_TRANSFERRED] lot_id={lot_id} hero_id={lot.hero_id} new_owner_id={highest_bid.bidder_id}"
                    )
                else:
                    logger.info(
                        f"[LOT_NO_BIDS] lot_id={lot_id} hero_id={lot.hero_id} seller_id={lot.seller_id} returning_hero"
                    )
                hero.is_on_auction = False
                lot.status = AuctionStatus.FINISHED.value
                logger.info(f"[LOT_CLOSE_COMPLETE] lot_id={lot_id} hero_id={lot.hero_id} status=closed")

        await emit("cache_invalidate", "auctions:active*")
        await emit("cache_invalidate", "auctions:active_lots*")
        await self.session.refresh(lot)
        await _broadcast_lot_event(
            "auction_closed",
            lot.id,
            lot.current_price,
            lot.winner_id,
        )
        return lot
