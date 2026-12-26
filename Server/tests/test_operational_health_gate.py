"""Focused liveness/readiness and deployment safety contracts."""

from __future__ import annotations

from pathlib import Path
from datetime import datetime

import pytest

from app.core.config import settings
from app.main import app
from app.schemas.health import HealthCheckOut
from app.routers import health as health_router
from app.services import schema_version


class _PendingTask:
    def done(self):
        return False


class _DoneTask:
    def done(self):
        return True


class _ScalarResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _RevisionDb:
    def __init__(self, revision=None, *, missing=False, timeout=False):
        self.revision = revision
        self.missing = missing
        self.timeout = timeout
        self.calls = 0

    async def execute(self, *_args, **_kwargs):
        self.calls += 1
        if self.timeout:
            import asyncio
            await asyncio.sleep(1)
        if self.calls == 1:
            return _ScalarResult(1)
        if self.missing:
            raise RuntimeError("missing alembic_version")
        return _ScalarResult(self.revision)


def _mark_startup_ready():
    app.state.startup_complete = True
    app.state.shutdown_in_progress = False
    app.state.startup_checks = {
        "database_initialization": True,
        "background_tasks": True,
        "startup_failure": False,
    }
    app.state.cleanup_task = _PendingTask()
    app.state.auctions_task = _PendingTask()
    app.state.crafting_task = _PendingTask()
    app.state.crafting_worker_state = {
        "heartbeat_at": datetime.utcnow(),
        "last_batch_started_at": None,
        "active_batch": False,
    }


@pytest.mark.asyncio
async def test_liveness_is_independent_of_database_and_authority(test_client, monkeypatch):
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "not-valid")
    response = await test_client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {
        "status": "alive",
        "alive": True,
        "code": "PROCESS_ALIVE",
    }


@pytest.mark.asyncio
async def test_readiness_reports_startup_incomplete(test_client):
    app.state.startup_complete = False
    app.state.shutdown_in_progress = False
    app.state.startup_checks = {}
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "not_ready"
    assert payload["ready"] is False
    assert payload["checks"]["startup"]["code"] == "STARTUP_INCOMPLETE"


@pytest.mark.asyncio
async def test_valid_production_disabled_is_ready(test_client, monkeypatch):
    _mark_startup_ready()
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "disabled")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    response = await test_client.get("/health/ready")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ready"] is True
    assert payload["checks"]["combat_v2_authority"]["ok"] is True
    assert payload["checks"]["combat_v2_authority"]["code"] == (
        "AUTHORITY_CONFIGURATION_VALID"
    )
    assert payload["checks"]["redis"]["code"] == "REDIS_DISABLED"


@pytest.mark.asyncio
async def test_valid_testing_full_authority_is_ready(test_client, monkeypatch):
    _mark_startup_ready()
    monkeypatch.setattr(settings, "APP_ENV", "testing")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    response = await test_client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["checks"]["combat_v2_authority"]["code"] == (
        "AUTHORITY_CONFIGURATION_VALID"
    )


@pytest.mark.asyncio
async def test_invalid_authority_is_not_ready(test_client, monkeypatch):
    _mark_startup_ready()
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "invalid-mode")
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["combat_v2_authority"]["code"] == (
        "AUTHORITY_INVALID_CONFIGURATION"
    )


@pytest.mark.asyncio
async def test_malformed_required_allowlist_is_not_ready(test_client, monkeypatch):
    _mark_startup_ready()
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "12,not-a-room")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["combat_v2_authority"]["code"] == (
        "AUTHORITY_INVALID_CONFIGURATION"
    )


@pytest.mark.asyncio
async def test_required_empty_allowlist_is_not_ready(test_client, monkeypatch):
    _mark_startup_ready()
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["combat_v2_authority"]["code"] == (
        "AUTHORITY_INVALID_CONFIGURATION"
    )


@pytest.mark.asyncio
async def test_database_unavailable_is_not_ready(test_client, monkeypatch):
    _mark_startup_ready()
    monkeypatch.setattr(
        health_router,
        "_check_database",
        lambda _db: _unavailable_database(),
    )
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["database"]["code"] == "DATABASE_UNAVAILABLE"


async def _unavailable_database():
    return (
        HealthCheckOut(ok=False, code="DATABASE_UNAVAILABLE"),
        HealthCheckOut(ok=False, code="DATABASE_UNAVAILABLE"),
    )


@pytest.mark.asyncio
async def test_schema_behind_is_not_ready(test_client, monkeypatch):
    _mark_startup_ready()
    monkeypatch.setattr(
        health_router,
        "_check_database",
        lambda _db: _schema_behind_database(),
    )
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["schema"]["code"] == "DATABASE_SCHEMA_BEHIND"


@pytest.mark.asyncio
async def test_application_head_fixture_changes_schema_expectation_without_router_change(
    monkeypatch,
):
    monkeypatch.setattr(schema_version, "application_alembic_head", lambda: "future_head")
    database, schema = await health_router._check_database(
        _RevisionDb("0026_replay_version_contract")
    )
    assert database.code == "DATABASE_OK"
    assert schema.code == "DATABASE_SCHEMA_BEHIND"
    assert schema.expected_revision == "future_head"
    assert schema.actual_revision == "0026_replay_version_contract"


@pytest.mark.asyncio
async def test_missing_alembic_version_table_is_schema_behind(monkeypatch):
    monkeypatch.setattr(schema_version, "application_alembic_head", lambda: "0026_replay_version_contract")
    database, schema = await health_router._check_database(_RevisionDb(missing=True))
    assert database.ok is True
    assert schema.code == "DATABASE_SCHEMA_BEHIND"
    assert schema.actual_revision is None


@pytest.mark.asyncio
async def test_database_query_timeout_is_unavailable(monkeypatch):
    monkeypatch.setattr(health_router, "READINESS_DB_TIMEOUT_SECONDS", 0.01)
    database, schema = await health_router._check_database(_RevisionDb(timeout=True))
    assert database.code == "DATABASE_UNAVAILABLE"
    assert schema.code == "DATABASE_UNAVAILABLE"


async def _schema_behind_database():
    return (
        HealthCheckOut(ok=True, code="DATABASE_OK"),
        HealthCheckOut(ok=False, code="DATABASE_SCHEMA_BEHIND"),
    )


@pytest.mark.asyncio
async def test_configured_redis_unavailable_is_not_ready(test_client, monkeypatch):
    _mark_startup_ready()
    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:63999/0")
    monkeypatch.setattr(
        health_router,
        "_check_redis",
        lambda: _redis_unavailable(),
    )
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["redis"]["code"] == "REDIS_UNAVAILABLE"


@pytest.mark.asyncio
async def test_configured_redis_available_is_ready(test_client, monkeypatch):
    _mark_startup_ready()
    monkeypatch.setattr(settings, "REDIS_URL", "redis://configured.example/0")
    monkeypatch.setattr(health_router, "_check_redis", lambda: _redis_available())
    response = await test_client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["checks"]["redis"]["code"] == "REDIS_OK"


async def _redis_unavailable():
    return HealthCheckOut(ok=False, code="REDIS_UNAVAILABLE")


async def _redis_available():
    return HealthCheckOut(ok=True, code="REDIS_OK")


@pytest.mark.asyncio
async def test_shutdown_in_progress_is_not_ready(test_client):
    _mark_startup_ready()
    app.state.shutdown_in_progress = True
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["startup"]["code"] == "STARTUP_INCOMPLETE"


@pytest.mark.asyncio
async def test_background_startup_failure_is_not_ready(test_client):
    _mark_startup_ready()
    app.state.startup_checks["startup_failure"] = True
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["startup"]["code"] == "BACKGROUND_TASKS_NOT_READY"


@pytest.mark.asyncio
async def test_crafting_worker_failure_is_not_ready(test_client):
    """Readiness must fail closed if the crafting authority task exits."""
    _mark_startup_ready()
    app.state.crafting_task = _DoneTask()
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["startup"]["code"] == "BACKGROUND_TASKS_NOT_READY"


@pytest.mark.asyncio
async def test_stale_crafting_worker_heartbeat_is_not_ready(test_client, monkeypatch):
    _mark_startup_ready()
    app.state.crafting_worker_state["heartbeat_at"] = datetime.utcnow().replace(year=2020)
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["startup"]["code"] == "BACKGROUND_TASKS_NOT_READY"


@pytest.mark.asyncio
async def test_fresh_crafting_worker_heartbeat_preserves_readiness(test_client):
    _mark_startup_ready()
    response = await test_client.get("/health/ready")
    assert response.status_code in (200, 503)
    assert response.json()["checks"]["startup"]["code"] == "STARTUP_COMPLETE"


@pytest.mark.asyncio
async def test_invalid_crafting_configuration_is_not_ready(test_client):
    _mark_startup_ready()
    app.state.startup_checks["crafting_configuration"] = False
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["startup"]["code"] == "BACKGROUND_TASKS_NOT_READY"


@pytest.mark.asyncio
async def test_overdue_crafting_batch_is_not_ready(test_client, monkeypatch):
    _mark_startup_ready()
    app.state.crafting_worker_state["active_batch"] = True
    app.state.crafting_worker_state["last_batch_started_at"] = datetime.utcnow().replace(year=2020)
    response = await test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["startup"]["code"] == "BACKGROUND_TASKS_NOT_READY"


@pytest.mark.asyncio
async def test_readiness_has_typed_openapi_and_no_secret_leakage(test_client):
    _mark_startup_ready()
    response = await test_client.get("/health/ready")
    assert response.status_code in (200, 503)
    body = response.text
    assert "arena-test-only-jwt-secret" not in body
    assert "postgresql+asyncpg" not in body
    schema = (await test_client.get("/openapi.json")).json()
    assert "ReadinessOut" in schema["components"]["schemas"]
    assert "/health/live" in schema["paths"]
    assert "/health/ready" in schema["paths"]


def test_deployment_health_check_uses_readiness_endpoint():
    script = (Path(__file__).resolve().parents[1] / "scripts" / "check_readiness.ps1").read_text(
        encoding="utf-8"
    )
    compose = (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(
        encoding="utf-8"
    )
    assert "/health/ready" in script
    assert "ready" in script
    assert "/health/ready" in compose
    assert '"CMD", "curl"' not in compose
