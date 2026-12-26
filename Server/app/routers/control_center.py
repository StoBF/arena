"""Token-authenticated loopback diagnostics. No mutation or execution authority."""
from __future__ import annotations

import asyncio
import ipaddress
import os
from pathlib import Path
import re
import secrets
import sys
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.database.session import engine
from app.services.schema_version import application_alembic_head
from app.services.session_registry import active_session_registry
from app.services.control_center_startup import managed_startup


router = APIRouter(prefix="/control-center", include_in_schema=False)
_DATABASE_KEYS = ("registered_accounts", "matchmaking_players", "planning_rooms", "running_battles",
                  "queued_jobs", "running_jobs", "completed_jobs", "technical_cancellations")


def require_local_control(request: Request) -> None:
    expected = os.getenv("ARENA_CONTROL_TOKEN", "")
    # A normal deployment without an explicit per-launch capability exposes no
    # additional diagnostics. Do not use JWT secrets as control credentials.
    if len(expected) < 32:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        peer = ipaddress.ip_address(request.client.host) if request.client else None
        local = peer is not None and (peer.is_loopback or (
            isinstance(peer, ipaddress.IPv6Address) and peer.ipv4_mapped and peer.ipv4_mapped.is_loopback))
    except ValueError:
        local = False
    if not local:
        raise HTTPException(status_code=403, detail="Local control only")
    supplied = request.headers.get("authorization", "")
    if not secrets.compare_digest(supplied.encode("utf-8"), ("Bearer " + expected).encode("utf-8")):
        raise HTTPException(status_code=403, detail="Control authentication required")


def _error_code(value) -> str | None:
    if value is None:
        return None
    value = str(value)
    return value if re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", value) else "EXECUTION_FAILURE"


async def _database_snapshot() -> dict:
    metrics = dict.fromkeys(_DATABASE_KEYS)
    url = make_url(settings.DATABASE_URL)
    try:
        expected_revision = application_alembic_head()
    except Exception:
        expected_revision = None
    database = {"ok": False, "name": url.database, "host": url.host, "port": url.port,
                "revision": None, "expected_revision": expected_revision, "error_code": None}
    result = {"metrics": metrics, "database": database, "recent_failures": [], "metric_errors": {}}

    async def collect():
        async with engine.connect() as connection:
            if connection.dialect.name == "postgresql":
                await connection.execute(text("SET TRANSACTION READ ONLY"))
                await connection.execute(text("SET LOCAL statement_timeout = '500ms'"))
                await connection.execute(text("SET LOCAL lock_timeout = '200ms'"))
            await connection.execute(text("SELECT 1"))
            database["ok"] = True

            async def rows(key, sql):
                try:
                    # A missing optional execution table must not abort later
                    # monitoring queries, or turn an unknown count into zero.
                    async with connection.begin_nested():
                        return list((await connection.execute(text(sql))).all())
                except Exception as exc:
                    result["metric_errors"][key] = type(exc).__name__
                    return None

            revisions = await rows("revision", "SELECT version_num FROM alembic_version LIMIT 2")
            if revisions is not None and len(revisions) == 1:
                database["revision"] = revisions[0][0]
            if database["revision"] is None or database["expected_revision"] is None or database["revision"] != database["expected_revision"]:
                database["error_code"] = "SCHEMA_MISMATCH"
            for key, sql in (
                ("registered_accounts", "SELECT count(*) FROM users"),
                ("matchmaking_players", "SELECT count(DISTINCT player_id) FROM battle_queue"),
            ):
                data = await rows(key, sql)
                if data is not None:
                    metrics[key] = int(data[0][0])
            rooms = await rows("rooms", "SELECT status, count(*) FROM battle_rooms WHERE status IN ('planning', 'simulating') GROUP BY status")
            if rooms is not None:
                counts = {str(key): int(value) for key, value in rooms}
                metrics.update(planning_rooms=counts.get("planning", 0), running_battles=counts.get("simulating", 0))
            jobs = await rows("jobs", "SELECT state, count(*) FROM combat_execution_jobs GROUP BY state")
            if jobs is not None:
                counts = {str(key): int(value) for key, value in jobs}
                metrics.update(queued_jobs=sum(counts.get(key, 0) for key in ("QUEUED", "RETRY_PENDING")),
                               running_jobs=sum(counts.get(key, 0) for key in ("LEASED", "RUNNING", "RESULT_READY")),
                               completed_jobs=counts.get("COMPLETED", 0),
                               technical_cancellations=counts.get("TECHNICAL_CANCELLED", 0))
                failures = await rows("recent_failures", "SELECT state, last_error, finished_at FROM combat_execution_jobs WHERE last_error IS NOT NULL ORDER BY finished_at DESC NULLS LAST LIMIT 5")
                if failures is not None:
                    result["recent_failures"] = [{"state": _error_code(state), "error_code": _error_code(error),
                                                   "finished_at": str(finished) if finished is not None else None}
                                                  for state, error, finished in failures]
    try:
        await asyncio.wait_for(collect(), timeout=3.0)
    except Exception as exc:
        database["error_code"] = "DATABASE_UNAVAILABLE" if not database["ok"] else "METRICS_TIMEOUT"
        result["metric_errors"]["snapshot"] = type(exc).__name__
    return result


class DatabaseSnapshotCache:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.observed_at = 0.0
        self.snapshot = None

    async def get(self) -> dict:
        async with self.lock:
            if self.snapshot is None or time.monotonic() - self.observed_at >= 2.0:
                self.snapshot = await _database_snapshot()
                self.observed_at = time.monotonic()
            return self.snapshot


@router.get("/status", dependencies=[Depends(require_local_control)])
async def control_status(request: Request):
    state = request.app.state
    cache = getattr(state, "control_database_cache", None)
    if cache is None:
        cache = state.control_database_cache = DatabaseSnapshotCache()
    snapshot = await cache.get()
    presence = getattr(state, "control_presence", None)
    metrics = dict(snapshot["metrics"])
    metrics.update(presence.snapshot() if presence else {"online_players": None, "websocket_connections": None})
    metrics["authenticated_sessions"] = active_session_registry.online_players_count()
    dispatcher = getattr(state, "battle_execution_dispatcher", None)
    policy = getattr(state, "battle_execution_policy", None)
    enabled = bool(dispatcher is not None and policy is not None and policy.enabled and not dispatcher.closed)
    metrics["active_workers"] = sum(1 for active in dispatcher.active.values()
                                    if active.process.returncode is None) if enabled else None
    started = getattr(state, "control_started_at", None)
    backend = Path(__file__).resolve().parents[2]
    return JSONResponse({
        "schema_version": 1,
        "identity": {"repository_root": str(backend.parent), "backend_root": str(backend),
                     "python": sys.executable, "pid": os.getpid(), "managed": managed_startup()},
        "scope": "single_process",
        "presence_definition": "Unique authenticated users with at least one accepted WebSocket in this API process",
        "uptime_seconds": round(time.monotonic() - started, 1) if started is not None else None,
        "startup_complete": bool(getattr(state, "startup_complete", False)),
        "shutdown_in_progress": bool(getattr(state, "shutdown_in_progress", False)),
        "startup": {
            "checks": {name: bool(getattr(state, "startup_checks", {}).get(name, False))
                       for name in ("database_initialization", "background_tasks", "startup_failure")},
            "tasks": {name: {"present": getattr(state, name, None) is not None,
                             "done": bool(getattr(getattr(state, name, None), "done", lambda: False)())}
                      for name in ("cleanup_task", "auctions_task", "crafting_task")},
        },
        "metrics": metrics, "database": snapshot["database"], "metric_errors": snapshot["metric_errors"],
        "execution": {"enabled": enabled, "last_error": _error_code(getattr(state, "battle_execution_last_error", None)),
                      "recent_failures": snapshot["recent_failures"]},
    }, headers={"Cache-Control": "no-store"})
