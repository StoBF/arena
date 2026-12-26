"""Durable auction outbox delivery outside financial transactions."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis_pubsub import publish_auction_update
from app.database.models.models import AuctionOutbox


async def deliver_auction_outbox_once(session: AsyncSession, *, batch_size: int = 100) -> dict:
    """Claim rows, commit the claim, publish, then mark delivery.

    A failed publish leaves the claimed row undelivered and therefore retryable;
    a successful retry is safe because ``business_key`` is unique and clients
    must consume events idempotently.
    """
    now = datetime.utcnow()
    claim_tx = session.begin_nested() if session.in_transaction() else session.begin()
    async with claim_tx:
        rows = list((await session.execute(
            select(AuctionOutbox)
            .where(AuctionOutbox.delivered_at.is_(None), AuctionOutbox.available_at <= now)
            .order_by(AuctionOutbox.id)
            .limit(int(batch_size))
            .with_for_update(skip_locked=True)
        )).scalars().all())
        payloads = []
        for row in rows:
            row.attempts = int(row.attempts or 0) + 1
            payloads.append((int(row.id), str(row.event_type), dict(row.payload or {})))
    delivered = 0
    failed = 0
    for row_id, event_type, payload in payloads:
        try:
            payload = {**payload, "type": event_type}
            await publish_auction_update(payload)
        except Exception as exc:  # noqa: BLE001 - retry boundary
            failed += 1
            mark_tx = session.begin_nested() if session.in_transaction() else session.begin()
            async with mark_tx:
                row = await session.get(AuctionOutbox, row_id, with_for_update=True)
                if row is not None:
                    row.last_error = str(exc)[:512]
            continue
        mark_tx = session.begin_nested() if session.in_transaction() else session.begin()
        async with mark_tx:
            row = await session.get(AuctionOutbox, row_id, with_for_update=True)
            if row is not None and row.delivered_at is None:
                row.delivered_at = datetime.utcnow()
                row.last_error = None
                delivered += 1
    return {"claimed": len(payloads), "delivered": delivered, "failed": failed}
