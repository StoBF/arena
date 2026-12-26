"""Low-cardinality operational Raid metric inventory.

The existing lifecycle/bridge/settlement registries keep their domain
counters.  This registry provides a stable scrape contract for queue age,
worker heartbeats, outbox state and reconciliation alerts without accepting
entity identifiers as labels.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from threading import Lock
from typing import Any

from sqlalchemy import func, select

REQUIRED_METRICS = (
    "raid_lifecycle_claims_total", "raid_lifecycle_retries_total",
    "raid_combat_claims_total", "raid_combat_execution_duration_seconds",
    "raid_combat_retries_total", "raid_settlement_claims_total",
    "raid_settlement_duration_seconds", "raid_settlement_retries_total",
    "raid_settlement_failures_total", "raid_settlement_quarantine_total",
    "raid_contribution_failures_total", "raid_reward_effects_total", "raid_reward_effect_failures_total",
    "raid_physical_ownership_failures_total", "raid_outbox_pending",
    "raid_outbox_retries_total", "raid_outbox_dead_letter", "raid_worker_heartbeat_age_seconds",
    "raid_stale_leases", "raid_reconciliation_conflicts", "raid_rooms_waiting_for_combat",
    "raid_settlement_pending", "raid_settlement_processing_age_seconds",
)

_lock = Lock()
_values: defaultdict[str, float] = defaultdict(float)


def inc(name: str, value: float = 1.0) -> None:
    if name not in REQUIRED_METRICS:
        raise ValueError(f"unsupported raid operational metric: {name}")
    with _lock:
        _values[name] += float(value)


def set_gauge(name: str, value: float | int) -> None:
    if name not in REQUIRED_METRICS:
        raise ValueError(f"unsupported raid operational metric: {name}")
    with _lock:
        _values[name] = float(value)


def snapshot() -> dict[str, float]:
    with _lock:
        return {name: float(_values[name]) for name in REQUIRED_METRICS}


def prometheus_text() -> str:
    lines = [
        "# HELP raid_operational_metrics_export_info Canonical Raid operational metric inventory.",
        "# TYPE raid_operational_metrics_export_info gauge",
        "raid_operational_metrics_export_info 1",
    ]
    for name, value in sorted(snapshot().items()):
        kind = "counter" if name.endswith("_total") else "gauge"
        lines.extend((f"# TYPE {name} {kind}", f"{name} {value:.6f}"))
    return "\n".join(lines) + "\n"


async def refresh_from_database(session: Any) -> dict[str, float]:
    """Refresh database-backed gauges at the scrape boundary.

    The values deliberately have no entity labels.  Counters remain process
    owned, while queue, lease, dead-letter and reconciliation gauges are read
    from the canonical authority tables so an HTTP process restart does not
    make a healthy backlog appear as zero.
    """
    from app.database.models.raid_canonical import (
        CanonicalRaidRoom,
        RaidCombatLinkage,
        RaidLifecycleLease,
        RaidLifecycleLeaseStatus,
        RaidOutbox,
        RaidOutboxState,
        RaidRewardSettlement,
        RaidSettlementEffect,
        RaidSettlementState,
    )

    now = datetime.now(timezone.utc)
    pending_combat = await session.scalar(select(func.count()).select_from(RaidCombatLinkage).where(
        RaidCombatLinkage.status.in_(("PENDING", "FAILED_RETRYABLE"))
    ))
    pending_settlement = await session.scalar(
        select(func.count())
        .select_from(RaidCombatLinkage)
        .join(CanonicalRaidRoom, CanonicalRaidRoom.id == RaidCombatLinkage.room_id)
        .outerjoin(RaidRewardSettlement, RaidRewardSettlement.combat_linkage_id == RaidCombatLinkage.id)
        .where(
            RaidCombatLinkage.status == "COMPLETED",
            RaidCombatLinkage.outcome == "RAIDERS_VICTORY",
            CanonicalRaidRoom.state == "COMPLETED",
            RaidRewardSettlement.id.is_(None),
        )
    )
    pending_outbox = await session.scalar(select(func.count()).select_from(RaidOutbox).where(
        RaidOutbox.state.in_((RaidOutboxState.PENDING.value, RaidOutboxState.IN_FLIGHT.value))
    ))
    dead_letter = await session.scalar(select(func.count()).select_from(RaidOutbox).where(
        RaidOutbox.state.in_((RaidOutboxState.DEAD_LETTER.value, RaidOutboxState.QUARANTINED.value))
    ))
    stale_leases = await session.scalar(select(func.count()).select_from(RaidLifecycleLease).where(
        RaidLifecycleLease.status == RaidLifecycleLeaseStatus.CLAIMED.value,
        RaidLifecycleLease.lease_expires_at < now,
    ))
    failed_effects = await session.scalar(select(func.count()).select_from(RaidSettlementEffect).where(
        RaidSettlementEffect.state.in_(("FAILED", "QUARANTINED"))
    ))
    applied_effects = await session.scalar(select(func.count()).select_from(RaidSettlementEffect).where(
        RaidSettlementEffect.state == "APPLIED"
    ))
    missing_physical = await session.scalar(select(func.count()).select_from(RaidSettlementEffect).where(
        RaidSettlementEffect.effect_type == "PHYSICAL_ITEM",
        RaidSettlementEffect.state == "APPLIED",
        RaidSettlementEffect.physical_item_ownership_id.is_(None),
    ))
    processing_age = await session.scalar(select(func.coalesce(
        func.max(func.extract("epoch", func.now() - RaidRewardSettlement.created_at)), 0
    )).where(RaidRewardSettlement.state == RaidSettlementState.IN_PROGRESS.value))
    # Reconciliation remains read-only.  Sampling its aggregate here gives
    # the alert a durable signal rather than a process-local test counter.
    from app.services.raid_reward_reconciliation import RaidRewardReconciliationService
    reconciliation = await RaidRewardReconciliationService(session).collect()
    set_gauge("raid_rooms_waiting_for_combat", int(pending_combat or 0))
    set_gauge("raid_settlement_pending", int(pending_settlement or 0))
    set_gauge("raid_outbox_pending", int(pending_outbox or 0))
    set_gauge("raid_outbox_dead_letter", int(dead_letter or 0))
    set_gauge("raid_stale_leases", int(stale_leases or 0))
    set_gauge("raid_reconciliation_conflicts", sum(int(value) for value in reconciliation.values()))
    set_gauge("raid_reward_effects_total", int(applied_effects or 0))
    set_gauge("raid_reward_effect_failures_total", int(failed_effects or 0))
    set_gauge("raid_physical_ownership_failures_total", int(missing_physical or 0))
    set_gauge("raid_settlement_processing_age_seconds", float(processing_age or 0))
    return snapshot()


__all__ = ["REQUIRED_METRICS", "inc", "set_gauge", "snapshot", "prometheus_text", "refresh_from_database"]
