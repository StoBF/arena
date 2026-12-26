"""Standalone canonical Raid lifecycle worker; never embedded in FastAPI."""
from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
from pathlib import Path

from fastapi import HTTPException

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.core.config import raid_configuration_issues, settings
from app.database.session import AsyncSessionLocal
from app.services.raid_gate import require_worker_enabled
from app.services.raid_lifecycle import RaidLifecycleError, RaidLifecycleWorkerService


def _mark_ready() -> None:
    path = os.getenv("RAID_WORKER_READY_FILE", "").strip()
    if path:
        marker = Path(path)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(str(os.getpid()), encoding="utf-8")


async def run_once(worker_id: str | None = None) -> dict[str, int]:
    require_worker_enabled()
    async with AsyncSessionLocal() as session:
        return await RaidLifecycleWorkerService(session, worker_id=worker_id).run_once(batch_size=settings.RAID_WORKER_BATCH_SIZE)


async def run_forever(worker_id: str | None = None) -> None:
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
        try:
            await run_once(worker_id)
        except RaidLifecycleError:
            raise
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.RAID_WORKER_POLL_INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            continue


def main() -> int:
    parser = argparse.ArgumentParser(description="Canonical Raid lifecycle worker")
    parser.add_argument("--once", action="store_true", help="run one lease-safe batch")
    parser.add_argument("--worker-id", default=None)
    args = parser.parse_args()
    issues = raid_configuration_issues()
    if issues:
        parser.error("; ".join(issues))
    try:
        if args.once:
            print(asyncio.run(run_once(args.worker_id)))
        else:
            asyncio.run(run_forever(args.worker_id))
    except RaidLifecycleError as exc:
        print(f"{exc.code}: {exc.message}")
        return exc.status_code
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        print(f"{detail.get('code', 'RAID_WORKER_DISABLED')}: {detail.get('message', 'worker disabled')}")
        return exc.status_code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
