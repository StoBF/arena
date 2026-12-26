"""Leased, retryable delivery for the transactional crafting outbox."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis_pubsub import publish_craft_update
from app.database.models.craft import CraftOutbox
from app.services import crafting_metrics


def _backoff(attempt: int, row_id: int) -> float:
    base = min(settings.CRAFT_OUTBOX_RETRY_MAX_SECONDS, settings.CRAFT_OUTBOX_RETRY_BASE_SECONDS * (2 ** max(0, int(attempt) - 1)))
    digest = int(hashlib.sha256(f"outbox:{row_id}:{attempt}".encode()).hexdigest()[:8], 16)
    return min(settings.CRAFT_OUTBOX_RETRY_MAX_SECONDS, float(base) + (digest % 1000) / 1000.0)


async def deliver_craft_outbox_once(
    session: AsyncSession,
    *,
    batch_size: int | None = None,
    worker_id: str | None = None,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.utcnow()
    batch_size = int(batch_size or settings.CRAFT_OUTBOX_BATCH_SIZE)
    worker_id = str(worker_id or settings.CRAFT_WORKER_ID)
    lease_seconds = float(settings.CRAFT_OUTBOX_LEASE_SECONDS)
    claim_tx = session.begin_nested() if session.in_transaction() else session.begin()
    payloads: list[tuple[int, str, str, dict, int, int]] = []
    dead_lettered = 0
    async with claim_tx:
        rows = list((await session.execute(
            select(CraftOutbox)
            .where(
                CraftOutbox.delivered_at.is_(None),
                CraftOutbox.state.in_(["PENDING", "IN_FLIGHT"]),
                or_(CraftOutbox.next_attempt_at.is_(None), CraftOutbox.next_attempt_at <= now),
                or_(CraftOutbox.lease_expires_at.is_(None), CraftOutbox.lease_expires_at <= now),
            )
            .order_by(CraftOutbox.id.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True)
        )).scalars().all())
        for row in rows:
            if int(row.attempts or 0) >= int(row.max_attempts or settings.CRAFT_OUTBOX_MAX_ATTEMPTS):
                row.state = "DEAD_LETTER"
                row.dead_letter_reason = row.dead_letter_reason or "DELIVERY_ATTEMPTS_EXHAUSTED"
                row.lease_owner = row.lease_acquired_at = row.lease_expires_at = None
                dead_lettered += 1
                crafting_metrics.inc("craft_outbox_dead_letter_total")
                continue
            row.state = "IN_FLIGHT"
            row.lease_owner = worker_id
            row.lease_acquired_at = now
            row.lease_expires_at = now + timedelta(seconds=lease_seconds)
            row.attempts = int(row.attempts or 0) + 1
            payloads.append((int(row.id), str(row.event_type), str(row.business_key), dict(row.payload or {}), int(row.attempts), int(row.max_attempts or settings.CRAFT_OUTBOX_MAX_ATTEMPTS)))
    delivered = 0
    failed = 0
    for row_id, event_type, business_key, payload, attempt, max_attempts in payloads:
        try:
            await asyncio.wait_for(
                publish_craft_update({**payload, "type": event_type, "business_key": business_key}),
                timeout=float(settings.CRAFT_PUBLISH_TIMEOUT_SECONDS),
            )
        except Exception as exc:  # noqa: BLE001
            failed += 1
            mark_tx = session.begin_nested() if session.in_transaction() else session.begin()
            async with mark_tx:
                row = await session.get(CraftOutbox, row_id, with_for_update=True, populate_existing=True)
                if (row is not None and row.delivered_at is None and row.lease_owner == worker_id
                        and row.attempts == attempt and row.lease_acquired_at == now
                        and row.lease_expires_at is not None and row.lease_expires_at > datetime.utcnow()):
                    row.last_error = type(exc).__name__
                    row.lease_owner = row.lease_acquired_at = row.lease_expires_at = None
                    if attempt >= max_attempts:
                        row.state = "DEAD_LETTER"
                        row.dead_letter_reason = "DELIVERY_ATTEMPTS_EXHAUSTED"
                        row.next_attempt_at = None
                        crafting_metrics.inc("craft_outbox_dead_letter_total")
                    else:
                        row.state = "PENDING"
                        row.next_attempt_at = now + timedelta(seconds=_backoff(attempt, row_id))
            crafting_metrics.inc("craft_outbox_delivery_failures_total")
            continue
        mark_tx = session.begin_nested() if session.in_transaction() else session.begin()
        async with mark_tx:
            row = await session.get(CraftOutbox, row_id, with_for_update=True, populate_existing=True)
            if (row is not None and row.delivered_at is None and row.lease_owner == worker_id
                    and row.attempts == attempt and row.lease_acquired_at == now
                    and row.lease_expires_at is not None and row.lease_expires_at > datetime.utcnow()):
                row.delivered_at = datetime.utcnow()
                row.state = "DELIVERED"
                row.last_error = None
                row.next_attempt_at = None
                row.lease_owner = row.lease_acquired_at = row.lease_expires_at = None
                delivered += 1
    return {"claimed": len(payloads), "delivered": delivered, "failed": failed, "dead_lettered": dead_lettered, "worker_id": worker_id}
