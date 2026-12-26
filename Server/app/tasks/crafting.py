"""Restart-safe bounded crafting completion/outbox worker."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from app.core.config import settings, validate_crafting_operational_settings
from app.database.session import AsyncSessionLocal
from app.services import crafting_metrics
from app.services.crafting_completion import run_craft_completion_batch
from app.services.craft_outbox import deliver_craft_outbox_once


logger = logging.getLogger(__name__)


def new_worker_state(worker_id: str | None = None) -> dict[str, Any]:
    return {
        "worker_id": str(worker_id or settings.CRAFT_WORKER_ID),
        "heartbeat_at": None,
        "last_batch_started_at": None,
        "last_successful_batch_at": None,
        "last_failure_at": None,
        "last_failure_code": None,
        "active_batch": False,
        "claimed": 0,
        "completed": 0,
        "failed": 0,
        "outbox_claimed": 0,
        "outbox_delivered": 0,
        "outbox_failed": 0,
    }


async def run_craft_sweep_once(*, batch_size: int | None = None, worker_id: str | None = None, worker_state: dict[str, Any] | None = None) -> dict:
    validate_crafting_operational_settings()
    state = worker_state
    now = datetime.utcnow()
    if state is not None:
        state["heartbeat_at"] = now
        state["last_batch_started_at"] = now
        state["active_batch"] = True
    crafting_metrics.heartbeat()
    async with AsyncSessionLocal() as session:
        result = await run_craft_completion_batch(
            session,
            batch_size=batch_size or settings.CRAFT_COMPLETION_BATCH_SIZE,
            worker_id=worker_id or settings.CRAFT_WORKER_ID,
            lease_seconds=settings.CRAFT_CLAIM_LEASE_SECONDS,
        )
        result["outbox"] = await deliver_craft_outbox_once(
            session,
            batch_size=settings.CRAFT_OUTBOX_BATCH_SIZE,
            worker_id=worker_id or settings.CRAFT_WORKER_ID,
        )
    if state is not None:
        state["heartbeat_at"] = datetime.utcnow()
        state["last_successful_batch_at"] = state["heartbeat_at"]
        state["active_batch"] = False
        state["claimed"] += int(result.get("claimed", 0))
        state["completed"] += int(result.get("completed", 0))
        state["failed"] += int(result.get("failed", 0))
        state["outbox_claimed"] += int(result["outbox"].get("claimed", 0))
        state["outbox_delivered"] += int(result["outbox"].get("delivered", 0))
        state["outbox_failed"] += int(result["outbox"].get("failed", 0))
    return result


async def craft_completion_task(*, interval_seconds: float | None = None, worker_state: dict[str, Any] | None = None) -> None:
    """Poll eligible jobs and outbox rows; cancellation safely stops claiming."""
    validate_crafting_operational_settings()
    if not settings.CRAFT_WORKER_ENABLED:
        logger.info("[CRAFT] worker disabled by CRAFT_WORKER_ENABLED")
        return
    interval = float(interval_seconds or settings.CRAFT_COMPLETION_POLL_INTERVAL_SECONDS)
    state = worker_state or new_worker_state()
    while True:
        try:
            await run_craft_sweep_once(worker_id=str(state["worker_id"]), worker_state=state)
        except asyncio.CancelledError:
            state["active_batch"] = False
            raise
        except Exception as exc:  # noqa: BLE001
            state["active_batch"] = False
            state["last_failure_at"] = datetime.utcnow()
            state["last_failure_code"] = type(exc).__name__
            logger.exception("[CRAFT] completion worker sweep failed")
        await asyncio.sleep(max(0.25, interval))
