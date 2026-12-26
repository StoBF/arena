"""Deployment-boundary contracts for the dedicated canonical crafting worker."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import settings, validate_crafting_operational_settings
from app.services import crafting_metrics


def test_idle_prometheus_export_contains_all_required_metrics_without_identifiers():
    payload = crafting_metrics.prometheus_text()
    for name in crafting_metrics.REQUIRED_METRICS:
        assert f"{name} " in payload
    assert "user_id" not in payload
    assert "item_id" not in payload
    assert "queue_id" not in payload
    assert "business_key" not in payload
    assert "JWT" not in payload


def test_invalid_metrics_port_fails_configuration(monkeypatch):
    monkeypatch.setattr(settings, "CRAFT_METRICS_PORT", 70000)
    with pytest.raises(RuntimeError, match="CRAFT_METRICS_PORT"):
        validate_crafting_operational_settings()


def test_compose_has_separate_worker_and_web_does_not_enable_embedded_worker():
    compose = (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(encoding="utf-8")
    assert "crafting-worker:" in compose
    assert "command: python scripts/run_crafting_worker.py" in compose
    assert "CRAFT_WORKER_ENABLED: \"false\"" in compose
    assert "CRAFT_WORKER_ENABLED: \"true\"" in compose
    assert "CRAFT_WORKER_ID:" in compose
    assert "restart: always" in compose
    assert "9108/health" in compose


def test_dedicated_worker_entrypoint_exposes_metrics_and_signal_drain():
    source = (Path(__file__).resolve().parents[1] / "scripts" / "run_crafting_worker.py").read_text(encoding="utf-8")
    assert "ThreadingHTTPServer" in source
    assert "prometheus_text" in source
    assert "signal.SIGTERM" in source
    assert "worker_task.cancel()" in source
    assert "metrics_server.shutdown()" in source


@pytest.mark.asyncio
async def test_health_metrics_scrape_is_externally_observable(test_client):
    response = await test_client.get("/health/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "craft_worker_heartbeat_age_seconds" in response.text
