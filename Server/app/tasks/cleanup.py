import asyncio
import logging
from datetime import datetime, timedelta
from sqlalchemy.future import select
from sqlalchemy import delete
from app.database.models.hero import Hero
from app.database.models.models import AuctionLot, Bid, AutoBid
from app.database.session import AsyncSessionLocal

async def delete_old_heroes_task():
    while True:
        await asyncio.sleep(3600)  # once per hour
        async with AsyncSessionLocal() as session:
            async with session.begin():
                cutoff = datetime.utcnow() - timedelta(days=7)
                result = await session.execute(
                    select(Hero).where(Hero.is_deleted == True, Hero.deleted_at < cutoff)
                )
                old_heroes = result.scalars().all()
                if old_heroes:
                    logging.info(
                        "[CLEANUP] Permanently removing %s heroes soft-deleted before restore window.",
                        len(old_heroes),
                    )
                for hero in old_heroes:
                    hid = hero.id
                    lot_rows = (
                        await session.execute(select(AuctionLot.id).where(AuctionLot.hero_id == hid))
                    ).scalars().all()
                    for lid in lot_rows:
                        await session.execute(delete(Bid).where(Bid.lot_id == lid))
                        await session.execute(delete(AutoBid).where(AutoBid.lot_id == lid))
                        await session.execute(delete(AuctionLot).where(AuctionLot.id == lid))
                    logging.info("[CLEANUP] Deleted hero id=%s name=%s", hid, hero.name)
                    await session.delete(hero)
                if not old_heroes:
                    logging.info("[CLEANUP] No heroes eligible for permanent deletion.")

async def revive_dead_heroes_task():
    logging.warning("[REVIVE] revive_dead_heroes_task is temporarily disabled (legacy auto-revive removed; use resurrection flow).")
    while True:
        await asyncio.sleep(3600)
