"""Phase 2G operational contracts: metrics, roles and fail-closed defaults."""
from __future__ import annotations

from pathlib import Path

from app.core.config import raid_configuration_issues, settings
from app.services.raid_lifecycle import ActorContext
from app.services import raid_operational_metrics


def test_raid_operational_metric_inventory_is_low_cardinality():
    payload = raid_operational_metrics.prometheus_text()
    assert set(raid_operational_metrics.REQUIRED_METRICS) <= {
        line.split()[0] for line in payload.splitlines() if line and not line.startswith("#")
    }
    for forbidden in ("user_id", "room_id", "battle_uuid", "item_id", "settlement_id"):
        assert forbidden not in payload


async def test_metrics_scrape_refreshes_persisted_raid_gauges(test_client):
    response = await test_client.get("/health/metrics")
    assert response.status_code == 200
    payload = response.text
    for name in (
        "raid_rooms_waiting_for_combat",
        "raid_settlement_pending",
        "raid_outbox_pending",
        "raid_outbox_dead_letter",
        "raid_stale_leases",
        "raid_reward_effect_failures_total",
        "raid_physical_ownership_failures_total",
    ):
        assert f"{name} " in payload


def test_worker_actor_context_preserves_worker_authority():
    worker = ActorContext(None, "worker", "WORKER")
    assert ActorContext.from_value(worker).actor_type == "WORKER"
    assert ActorContext.from_value(None).actor_type == "WORKER"


def test_default_raid_flags_are_closed_and_configuration_is_valid():
    names = (
        "RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_ADMIN_ENABLED", "RAID_WORKER_ENABLED",
        "RAID_COMBAT_BRIDGE_ENABLED", "RAID_COMBAT_BRIDGE_WORKER_ENABLED",
        "RAID_SETTLEMENT_ENABLED", "RAID_SETTLEMENT_WORKER_ENABLED", "RAID_OUTBOX_WORKER_ENABLED",
        "RAID_V2_DRAIN_ONLY_MODE",
    )
    assert all(getattr(settings, name) is False for name in names)
    assert raid_configuration_issues() == []


def test_deployment_files_define_explicit_raid_roles():
    root = Path(__file__).resolve().parents[1]
    scripts = [
        root / "scripts" / "raid_lifecycle_worker.py",
        root / "scripts" / "raid_combat_bridge_worker.py",
        root / "scripts" / "raid_settlement_worker.py",
        root / "scripts" / "raid_reward_outbox_worker.py",
    ]
    assert all(path.exists() and "--worker-id" in path.read_text(encoding="utf-8") for path in scripts)
