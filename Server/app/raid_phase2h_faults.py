"""Strictly local fault boundaries for the Phase 2H clone rehearsal.

This module is deliberately not a product feature flag.  It can terminate a
process only when all of the following are true: the explicit test fault point
is selected, ``APP_ENV`` is ``testing``, and the database is an isolated
Phase 2H clone on the local PostgreSQL rehearsal port.  It gives the rehearsal
real transaction/process boundaries without making a source ``arena_test`` or
any deployment database injectable.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from urllib.parse import urlparse


def active(point: str) -> bool:
    """Return whether a guarded local rehearsal selected ``point``."""
    if os.getenv("RAID_PHASE2H_FAULT_POINT", "") != point:
        return False
    if os.getenv("APP_ENV", "") != "testing":
        return False
    value = os.getenv("DATABASE_URL", "")
    parsed = urlparse(value.replace("postgresql+asyncpg://", "postgresql://", 1))
    database = parsed.path.lstrip("/").split("?", 1)[0]
    return (
        parsed.hostname == "127.0.0.1"
        and parsed.port == 55433
        and database.startswith("arena_raid_")
        and database.endswith("_test")
    )


def inject(point: str) -> None:
    """Execute the explicitly selected local failure boundary.

    ``exit`` is a real worker-process loss.  ``wait`` writes its readiness
    marker and waits for a local controller file, allowing that controller to
    stop PostgreSQL before the immediately following real commit attempt.
    """
    if not active(point):
        return
    marker_value = os.getenv("RAID_PHASE2H_FAULT_MARKER", "").strip()
    marker = Path(marker_value) if marker_value else None
    if marker is not None:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(point, encoding="utf-8")
    action = os.getenv("RAID_PHASE2H_FAULT_ACTION", "exit").strip().lower()
    if action == "exit":
        os._exit(70)
    if action == "wait":
        continue_value = os.getenv("RAID_PHASE2H_FAULT_CONTINUE_FILE", "").strip()
        continuation = Path(continue_value) if continue_value else None
        deadline = time.monotonic() + 30.0
        while continuation is not None and not continuation.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return
    if action == "wait_exit":
        continue_value = os.getenv("RAID_PHASE2H_FAULT_CONTINUE_FILE", "").strip()
        continuation = Path(continue_value) if continue_value else None
        deadline = time.monotonic() + 30.0
        while continuation is not None and not continuation.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        os._exit(70)
    raise RuntimeError(f"unsupported Phase 2H fault action: {action}")


__all__ = ["active", "inject"]
