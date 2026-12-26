"""Standalone leased Phase 2E raid reward outbox worker."""
from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.core.config import raid_configuration_issues, settings
from app.database.session import AsyncSessionLocal
from app.services.raid_reward_settlement import RaidRewardOutboxService, RaidSettlementError


def _mark_ready() -> None:
    path = os.getenv("RAID_WORKER_READY_FILE", "").strip()
    if path:
        marker = Path(path)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(str(os.getpid()), encoding="utf-8")


async def run_once(worker_id: str | None = None) -> int:
    if not settings.RAID_OUTBOX_WORKER_ENABLED:
        return 0
    async with AsyncSessionLocal() as session:
        service = RaidRewardOutboxService(session)
        row = await service.claim_pending(worker_id=worker_id)
        if row is not None:
            try:
                await service.deliver(row.id, worker_id=worker_id, attempt_count=row.attempt_count)
            except RaidSettlementError as exc:
                if exc.code != "RAID_OUTBOX_LEASE_CONFLICT":
                    raise
                # A reclaimed attempt is owned by a successor; keep polling.
                import logging
                logging.getLogger(__name__).warning("raid.outbox: %s", exc.code)
    return 0


async def run_forever(worker_id: str | None = None) -> None:
    """Deliver one leased event per poll and drain cleanly on SIGTERM."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop(*_: object) -> None:
        loop.call_soon_threadsafe(stop.set)

    signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        signals.append(signal.SIGBREAK)
    for sig in signals:
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            signal.signal(sig, request_stop)
    _mark_ready()
    while not stop.is_set():
        await run_once(worker_id)
        try:
            await asyncio.wait_for(stop.wait(), timeout=float(settings.RAID_WORKER_POLL_INTERVAL_SECONDS))
        except asyncio.TimeoutError:
            continue


def main() -> int:
    parser = argparse.ArgumentParser(description="Canonical Raid reward outbox worker")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--worker-id", default=None)
    args = parser.parse_args()
    issues = raid_configuration_issues()
    if issues:
        parser.error("; ".join(issues))
    if args.once:
        return asyncio.run(run_once(args.worker_id))
    asyncio.run(run_forever(args.worker_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
