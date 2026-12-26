import asyncio
import logging
from datetime import datetime, timedelta
from sqlalchemy.future import select
from sqlalchemy import exists
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import noload
from app.database.models.hero import Hero, HeroActivityClaim
from app.database.models.models import AuctionLot, Equipment
from app.database.session import AsyncSessionLocal


async def cleanup_contact_previews_task():
    """Scrub bounded batches periodically without stopping the service on error."""
    from app.services.chat_contacts import scrub_expired_previews
    while True:
        try:
            async with AsyncSessionLocal() as session:
                async with session.begin():
                    count = await scrub_expired_previews(session)
            if count:
                logging.info("[CONTACT] Scrubbed %s expired request previews.", count)
        except Exception:
            logging.exception("[CONTACT] Preview cleanup failed; will retry.")
        await asyncio.sleep(300)

async def delete_expired_heroes(session, cutoff):
    """Recheck retention eligibility under lock. Never erase market history."""
    heroes = (await session.scalars(
        select(Hero).where(
            Hero.is_deleted.is_(True), Hero.deleted_at < cutoff,
            Hero.is_dead.is_(False), Hero.is_permadead.is_(False), Hero.is_on_auction.is_(False),
            ~exists().where(HeroActivityClaim.hero_id == Hero.id),
            ~exists().where(AuctionLot.hero_id == Hero.id),
            ~exists().where(Equipment.hero_id == Hero.id),
        ).options(noload(Hero.stats)).order_by(Hero.id)
        .with_for_update(of=Hero, skip_locked=True).execution_options(populate_existing=True)
    )).all()
    removed = 0
    for hero in heroes:
        # A retained FK (history, paid treatment, raid receipt, etc.) is
        # stronger than retention. Quarantine this row, not the whole sweep.
        hid = hero.id
        try:
            async with session.begin_nested():
                await session.delete(hero)
                await session.flush()
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) != "23503":
                raise
            logging.info("[CLEANUP] Retained referenced hero id=%s", hid)
        else:
            removed += 1
    return removed


async def delete_old_heroes_task():
    while True:
        await asyncio.sleep(3600)
        async with AsyncSessionLocal.begin() as session:
            removed = await delete_expired_heroes(session, datetime.utcnow() - timedelta(days=7))
        logging.info("[CLEANUP] Removed %s expired unreferenced heroes.", removed)

async def revive_dead_heroes_task():
    logging.warning("[REVIVE] revive_dead_heroes_task is temporarily disabled (legacy auto-revive removed; use resurrection flow).")
    while True:
        await asyncio.sleep(3600)
