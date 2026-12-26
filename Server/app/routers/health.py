from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from contextlib import suppress
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis_cache import redis_cache
from app.database.session import get_session
from app.schemas.health import HealthCheckOut, LivenessOut, ReadinessOut
from app.services.combat_v2.authority_mode import (
    CombatV2AuthorityDecision,
    CombatV2AuthorityMode,
    resolve_combat_v2_authority_decision,
)
from app.services import schema_version, crafting_metrics
from app.services import raid_operational_metrics, raid_lifecycle_metrics, raid_combat_bridge_metrics, raid_settlement_metrics


router = APIRouter(prefix="/health", tags=["Health"])

READINESS_DB_TIMEOUT_SECONDS = 2.0


def _authority_status(decision: CombatV2AuthorityDecision) -> dict[str, Any]:
    diagnostics = decision.as_dict()
    return {
        "requested_mode": diagnostics["requested_mode"],
        "effective_default_mode": diagnostics["effective_mode"],
        "environment": diagnostics["environment"],
        "allowlist_required": diagnostics["allowlist_required"],
        "allowlist_entry_count": diagnostics["allowlist_entry_count"],
        "legacy_fallback_allowed": diagnostics["fallback_allowed"],
        "replay_required": diagnostics["replay_required"],
        "configuration_valid": diagnostics["configuration_valid"],
        "configuration_reason": diagnostics["configuration_reason"],
        "configuration_source": diagnostics["configuration_source"],
    }


def _authority_readiness(decision: CombatV2AuthorityDecision) -> HealthCheckOut:
    """Turn the canonical global decision into a readiness check.

    A room-less decision can legitimately be ``allowlist rejected`` because
    room admission is evaluated later.  At process scope, a non-disabled mode
    is valid when the required allowlist is syntactically valid and non-empty;
    an empty required allowlist is an operator configuration error.
    """

    if not decision.configuration_valid:
        return HealthCheckOut(ok=False, code="AUTHORITY_INVALID_CONFIGURATION")
    if (
        decision.requested_mode != CombatV2AuthorityMode.DISABLED.value
        and decision.allowlist_required
        and decision.allowlist_entry_count == 0
    ):
        return HealthCheckOut(ok=False, code="AUTHORITY_INVALID_CONFIGURATION")
    return HealthCheckOut(ok=True, code="AUTHORITY_CONFIGURATION_VALID")


async def _check_database(db: AsyncSession) -> tuple[HealthCheckOut, HealthCheckOut]:
    """Probe connectivity and the Alembic marker without changing the DB."""

    try:
        expected_revision = schema_version.application_alembic_head()
    except Exception:
        expected_revision = None

    try:
        await asyncio.wait_for(
            db.execute(text("SELECT 1")),
            timeout=READINESS_DB_TIMEOUT_SECONDS,
        )
    except Exception:
        return (
            HealthCheckOut(ok=False, code="DATABASE_UNAVAILABLE", expected_revision=expected_revision),
            HealthCheckOut(ok=False, code="DATABASE_UNAVAILABLE", expected_revision=expected_revision),
        )

    actual_revision: str | None = None
    try:
        result = await asyncio.wait_for(
            db.execute(text("SELECT version_num FROM alembic_version LIMIT 1")),
            timeout=READINESS_DB_TIMEOUT_SECONDS,
        )
        actual_revision = result.scalar_one_or_none()
    except Exception:
        return (
            HealthCheckOut(ok=True, code="DATABASE_OK", expected_revision=expected_revision),
            HealthCheckOut(
                ok=False,
                code="DATABASE_SCHEMA_BEHIND",
                expected_revision=expected_revision,
                actual_revision=None,
            ),
        )

    if expected_revision is None or actual_revision != expected_revision:
        return (
            HealthCheckOut(ok=True, code="DATABASE_OK", expected_revision=expected_revision),
            HealthCheckOut(
                ok=False,
                code="DATABASE_SCHEMA_BEHIND",
                expected_revision=expected_revision,
                actual_revision=actual_revision,
            ),
        )
    return (
        HealthCheckOut(ok=True, code="DATABASE_OK", expected_revision=expected_revision),
        HealthCheckOut(
            ok=True,
            code="SCHEMA_CURRENT",
            expected_revision=expected_revision,
            actual_revision=actual_revision,
        ),
    )


async def _check_redis() -> HealthCheckOut:
    """Check configured Redis honestly; an empty URL is an explicit disable."""

    redis_url = str(settings.REDIS_URL or "").strip()
    if not redis_url:
        return HealthCheckOut(ok=True, code="REDIS_DISABLED")

    client = None
    try:
        # Do not use the cache stub's no-op methods for an operational probe:
        # a configured but unreachable Redis must not be reported as healthy.
        from redis.asyncio import Redis

        client = Redis.from_url(
            redis_url,
            socket_connect_timeout=READINESS_DB_TIMEOUT_SECONDS,
            socket_timeout=READINESS_DB_TIMEOUT_SECONDS,
            decode_responses=False,
        )
        await asyncio.wait_for(client.ping(), timeout=READINESS_DB_TIMEOUT_SECONDS)
        return HealthCheckOut(ok=True, code="REDIS_OK")
    except Exception:
        return HealthCheckOut(ok=False, code="REDIS_UNAVAILABLE")
    finally:
        if client is not None:
            with suppress(Exception):
                close = getattr(client, "aclose", None) or getattr(client, "close", None)
                if close is not None:
                    result = close()
                    if hasattr(result, "__await__"):
                        await result


def _startup_checks(request: Request) -> dict[str, Any]:
    state = getattr(request.app, "state", None)
    checks = getattr(state, "startup_checks", {}) if state is not None else {}
    return {
        "startup_complete": bool(getattr(state, "startup_complete", False)),
        "shutdown_in_progress": bool(getattr(state, "shutdown_in_progress", False)),
        "database_initialization": bool(checks.get("database_initialization", False)),
        "background_tasks": bool(checks.get("background_tasks", False)),
        "crafting_configuration": bool(checks.get("crafting_configuration", True)),
        "startup_failure": bool(checks.get("startup_failure", False)),
    }


def _startup_readiness(request: Request) -> HealthCheckOut:
    state = _startup_checks(request)
    if state["shutdown_in_progress"] or not state["startup_complete"]:
        return HealthCheckOut(ok=False, code="STARTUP_INCOMPLETE")
    app_state = request.app.state
    task_failed = any(
        getattr(task, "done", lambda: False)()
        for task in (
            getattr(app_state, "cleanup_task", None),
            getattr(app_state, "auctions_task", None),
            # Craft completion is a production-critical background authority;
            # a crashed worker must make readiness fail closed just like the
            # existing cleanup and auction workers.
            getattr(app_state, "crafting_task", None),
        )
        if task is not None
    )
    worker_state = getattr(app_state, "crafting_worker_state", None)
    worker_stale = False
    batch_overdue = False
    if getattr(app_state, "crafting_task", None) is not None and worker_state is not None:
        heartbeat_at = worker_state.get("heartbeat_at")
        if heartbeat_at is None:
            worker_stale = True
        else:
            worker_stale = (datetime.utcnow() - heartbeat_at).total_seconds() > float(settings.CRAFT_WORKER_HEARTBEAT_TIMEOUT_SECONDS)
        batch_started = worker_state.get("last_batch_started_at")
        if worker_state.get("active_batch") and batch_started is not None:
            batch_overdue = (datetime.utcnow() - batch_started).total_seconds() > float(settings.CRAFT_WORKER_BATCH_DEADLINE_SECONDS)
    if state["startup_failure"] or not state.get("crafting_configuration", True) or not state["background_tasks"] or task_failed or worker_stale or batch_overdue:
        return HealthCheckOut(ok=False, code="BACKGROUND_TASKS_NOT_READY")
    return HealthCheckOut(ok=True, code="STARTUP_COMPLETE")


@router.get("/live", response_model=LivenessOut, summary="Process liveness")
async def liveness() -> LivenessOut:
    """Minimal probe suitable for restart decisions."""

    return LivenessOut(status="alive", alive=True, code="PROCESS_ALIVE")


@router.get("/metrics", include_in_schema=False, response_class=PlainTextResponse)
async def metrics(db: AsyncSession = Depends(get_session)) -> PlainTextResponse:
    """Internal Prometheus scrape boundary; ingress must restrict access."""
    # Persisted Raid queues and leases must be sampled at scrape time.  The
    # process-local registry alone would reset on a web restart and conceal a
    # real operational condition.
    await raid_operational_metrics.refresh_from_database(db)
    payload = "\n".join((
        crafting_metrics.prometheus_text().rstrip(),
        raid_operational_metrics.prometheus_text().rstrip(),
        raid_lifecycle_metrics.raid_lifecycle_metrics.prometheus_text().rstrip(),
        raid_combat_bridge_metrics.raid_combat_bridge_metrics.prometheus_text().rstrip(),
        raid_settlement_metrics.raid_settlement_metrics.prometheus_text().rstrip(),
    )) + "\n"
    return PlainTextResponse(payload, media_type="text/plain; version=0.0.4")


@router.get(
    "/ready",
    response_model=ReadinessOut,
    responses={503: {"model": ReadinessOut}},
    summary="Traffic readiness",
)
async def readiness(
    request: Request,
    db: AsyncSession = Depends(get_session),
):
    authority = _authority_readiness(resolve_combat_v2_authority_decision())
    database, schema = await _check_database(db)
    redis = await _check_redis()
    startup = _startup_readiness(request)
    checks = {
        "database": database,
        "schema": schema,
        "combat_v2_authority": authority,
        "redis": redis,
        "startup": startup,
    }
    ready = all(check.ok for check in checks.values())
    body = ReadinessOut(
        status="ready" if ready else "not_ready",
        ready=ready,
        code="READY" if ready else "NOT_READY",
        checks=checks,
    )
    if ready:
        return body
    return JSONResponse(status_code=503, content=body.model_dump())


@router.get("", summary="Legacy health diagnostics")
@router.get("/", summary="Legacy health diagnostics")
async def healthz(db: AsyncSession = Depends(get_session)):
    """Backward-compatible diagnostics; use ``/health/ready`` for gating."""

    authority_decision = resolve_combat_v2_authority_decision()
    db_ok = False
    try:
        await db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        pass
    redis_required = bool(str(settings.REDIS_URL or "").strip())
    redis_status = "disabled"
    redis_ok = not redis_required
    if redis_required:
        redis_check = await _check_redis()
        redis_ok = redis_check.ok
        redis_status = "ok" if redis_check.ok else "error"
    if not db_ok or not redis_ok:
        status = "error"
    elif not authority_decision.configuration_valid:
        status = "degraded"
    else:
        status = "ok"
    return {
        "status": status,
        "db": db_ok,
        "redis": redis_status,
        "redis_required": redis_required,
        "combat_v2": _authority_status(authority_decision),
    }
