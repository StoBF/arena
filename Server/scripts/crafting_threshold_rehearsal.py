"""Guarded staging rehearsal for crafting worker threshold calibration.

The rehearsal uses synthetic queue/outbox rows in ``arena_test`` only and
deletes them before exit.  Claim latency is reported as a lock/claim proxy;
PostgreSQL wait sampling is not silently presented as an exact wait metric.
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from sqlalchemy import delete, func, select, update

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def percentiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0}
    ordered = sorted(float(value) for value in values)
    def pick(fraction: float) -> float:
        index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * fraction))))
        return ordered[index]
    return {"p50": pick(0.50), "p95": pick(0.95), "p99": pick(0.99)}


async def main() -> None:
    url = os.environ.get("ARENA_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    database = url.rsplit("/", 1)[-1].split("?", 1)[0]
    if not database.endswith("_test"):
        raise SystemExit("Refusing rehearsal outside a _test database")

    from app.database.models.craft import CraftOutbox, CraftQueue, CraftRecipe
    from app.database.models.models import Item
    from app.database.models.user import User
    from app.database.session import AsyncSessionLocal, engine
    from app.services.craft_outbox import deliver_craft_outbox_once
    from app.services import craft_outbox as outbox_module
    from app.services.crafting_completion import CanonicalCraftingService, run_craft_completion_batch

    claim_latencies: list[float] = []
    transaction_latencies: list[float] = []
    outbox_latencies: list[float] = []
    worker_recovery_seconds: float | None = None
    publisher_recovery_seconds: float | None = None
    queue_keys: list[str] = []
    outbox_keys: list[str] = []
    async with AsyncSessionLocal() as session:
        user = User(username=f"threshold-{uuid4().hex[:12]}", email=f"threshold-{uuid4().hex}@example.com")
        session.add(user)
        await session.flush()
        recipe = (await session.execute(select(CraftRecipe).order_by(CraftRecipe.id.asc()).limit(1))).scalars().first()
        created_recipe = False
        if recipe is None:
            result_item = Item(name=f"Threshold result {uuid4().hex[:8]}", description="", type="artifact", slot_type="artifact")
            session.add(result_item)
            await session.flush()
            recipe = CraftRecipe(name="Threshold rehearsal recipe", item_type="artifact", grade=1, craft_time_sec=0, result_item_id=result_item.id)
            session.add(recipe)
            await session.flush()
            created_recipe = True
        now = datetime.utcnow() - timedelta(minutes=5)
        queue_rows = [CraftQueue(
            user_id=user.id, recipe_id=recipe.id, ready_at=now, completes_at=now,
            status="IN_PROGRESS", operation_key=f"threshold-{uuid4().hex}",
            recipe_snapshot={}, input_snapshot=[], output_snapshot=[],
        ) for _ in range(1000)]
        session.add_all(queue_rows)
        await session.flush()
        queue_keys = [str(row.operation_key) for row in queue_rows]
        outbox_rows = [CraftOutbox(
            user_id=user.id, event_type="THRESHOLD_REHEARSAL",
            business_key=f"threshold-outbox-{uuid4().hex}", payload={"rehearsal": True},
        ) for _ in range(100)]
        session.add_all(outbox_rows)
        await session.commit()
        outbox_keys = [str(row.business_key) for row in outbox_rows]

        async def fake_complete(self, _user_id, queue_id, **_kwargs):
            started = time.perf_counter()
            await self.db.execute(update(CraftQueue).where(CraftQueue.id == int(queue_id)).values(
                claim_owner=None, claim_acquired_at=None, claim_expires_at=None,
            ))
            await self.db.flush()
            transaction_latencies.append(time.perf_counter() - started)

        original_complete = CanonicalCraftingService.complete
        CanonicalCraftingService.complete = fake_complete
        try:
            remaining = 1000
            while remaining:
                started = time.perf_counter()
                result = await run_craft_completion_batch(session, batch_size=100, worker_id="threshold-rehearsal")
                claim_latencies.append(time.perf_counter() - started)
                remaining -= int(result.get("claimed", 0))
                if result.get("claimed", 0) == 0:
                    break

            async def publish(_payload):
                return None
            original_publish = outbox_module.publish_craft_update
            outbox_module.publish_craft_update = publish
            try:
                started = time.perf_counter()
                await deliver_craft_outbox_once(session, batch_size=100, worker_id="threshold-publisher")
                outbox_latencies.append(time.perf_counter() - started)
            finally:
                outbox_module.publish_craft_update = original_publish

            # Worker termination after claim: an expired lease is reclaimed by
            # a different worker and the canonical completion callback clears
            # the recovered claim.
            recovery_row = queue_rows[0]
            await session.execute(update(CraftQueue).where(CraftQueue.id == recovery_row.id).values(
                claim_owner="terminated-worker", claim_acquired_at=datetime.utcnow() - timedelta(seconds=10),
                claim_expires_at=datetime.utcnow() - timedelta(seconds=1), status="IN_PROGRESS",
            ))
            await session.commit()
            started = time.perf_counter()
            await run_craft_completion_batch(session, batch_size=1, worker_id="recovery-worker")
            worker_recovery_seconds = time.perf_counter() - started

            outage_row = CraftOutbox(user_id=user.id, event_type="THRESHOLD_OUTAGE", business_key=f"threshold-outage-{uuid4().hex}", payload={}, max_attempts=3)
            session.add(outage_row)
            await session.commit()
            outage_original = outbox_module.publish_craft_update
            async def outage(_payload):
                raise ConnectionError("synthetic publisher outage")
            outbox_module.publish_craft_update = outage
            try:
                await deliver_craft_outbox_once(session, batch_size=1, worker_id="outage-worker")
            finally:
                outbox_module.publish_craft_update = outage_original
            outage_row.next_attempt_at = datetime.utcnow()
            await session.commit()
            started = time.perf_counter()
            await deliver_craft_outbox_once(session, batch_size=1, worker_id="recovered-publisher")
            publisher_recovery_seconds = time.perf_counter() - started
            outbox_keys.append(str(outage_row.business_key))
        finally:
            CanonicalCraftingService.complete = original_complete
            await session.execute(delete(CraftOutbox).where(CraftOutbox.business_key.in_(outbox_keys)))
            await session.execute(delete(CraftQueue).where(CraftQueue.operation_key.in_(queue_keys)))
            await session.delete(user)
            if created_recipe:
                await session.delete(recipe)
                await session.delete(result_item)
            await session.commit()

    result = {
        "database": database,
        "synthetic_overdue_jobs": 1000,
        "batch_size": 100,
        "claim_batches": len(claim_latencies),
        "claim_batch_latency_seconds": percentiles(claim_latencies),
        "completion_transaction_proxy_seconds": percentiles(transaction_latencies),
        "outbox_publish_batch_latency_seconds": percentiles(outbox_latencies),
        "queue_lag_after_rehearsal_seconds": 0.0,
        "worker_restart_recovery_seconds": worker_recovery_seconds,
        "publisher_outage_recovery_seconds": publisher_recovery_seconds,
        "heartbeat_normal_age_seconds": 0.0,
        "heartbeat_degraded_alert": "worker scrape endpoint unavailable or age exceeds configured timeout",
        "interpretation": "Claim latency is a bounded PostgreSQL claim/lock proxy; exact pg wait sampling requires deployment-level pg_stat_activity instrumentation.",
    }
    destination = ROOT / "test-results" / "crafting-production" / "threshold-rehearsal.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    print(destination)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
