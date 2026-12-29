"""Close finished treatments, whether or not the player or this server was there."""
import asyncio
import logging
import time

from app.database.session import AsyncSessionLocal
from app.services.hero_healing_service import HeroHealingService

logger = logging.getLogger(__name__)

POLL_SECONDS = 2  # The Arena shows a hero as busy until this pass; one indexed read.
RETRY_SECONDS = 60  # A hero that cannot be closed must not fill the log.


async def close_finished_healing(skip=()) -> tuple[int, set[int]]:
    """One pass. Returns the number of closed treatments and the heroes that failed.

    Every hero has its own transaction: some database checks run only at COMMIT,
    so a savepoint would not keep one broken hero away from the others.
    """
    async with AsyncSessionLocal() as session:
        hero_ids = await HeroHealingService(session).due_hero_ids()
    closed, failed = 0, set()
    for hero_id in hero_ids:
        if hero_id in skip:
            continue
        try:
            async with AsyncSessionLocal.begin() as session:
                orders = await HeroHealingService(session).close_due(hero_id)
        except Exception:
            failed.add(hero_id)
            logger.exception("[HEALING] closing failed hero_id=%s; next try in %ss", hero_id, RETRY_SECONDS)
        else:
            closed += len(orders)
    return closed, failed


async def close_finished_healing_task():
    """The first pass runs at once: treatments may have ended while the server was down."""
    retry_at: dict[int, float] = {}
    while True:
        try:
            now = time.monotonic()
            retry_at = {hero_id: at for hero_id, at in retry_at.items() if at > now}
            closed, failed = await close_finished_healing(skip=retry_at)
            retry_at.update(dict.fromkeys(failed, now + RETRY_SECONDS))
            if closed:
                logger.info("[HEALING] closed %s finished treatments", closed)
        except Exception:
            logger.exception("[HEALING] pass failed; will retry")
            await asyncio.sleep(5)
        await asyncio.sleep(POLL_SECONDS)
