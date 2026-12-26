"""Low-cardinality metrics for the canonical Raid lifecycle.

The registry deliberately accepts only a metric name and numeric value.  No
room, user, hero or clan identifiers may become metric labels.
"""
from __future__ import annotations

from collections import defaultdict
from threading import Lock


METRIC_NAMES = (
    "raid_active_incarnations", "raid_preparing_rooms", "raid_queued_rooms",
    "raid_active_challenge_owners", "raid_locked_rooms", "raid_readiness_backlog",
    "raid_countdown_backlog", "raid_expired_rooms_total", "raid_reservation_conflicts_total",
    "raid_capacity_conflicts_total", "raid_lock_conflicts_total", "raid_duplicate_starts_total",
    "raid_retries_total", "raid_terminal_failures_total", "raid_quarantined_total",
    "raid_lease_age_seconds", "raid_lease_heartbeat_age_seconds", "raid_reconciliation_conflicts",
)


class RaidLifecycleMetrics:
    def __init__(self) -> None:
        self._values = defaultdict(float)
        self._lock = Lock()

    def inc(self, name: str, value: float = 1.0) -> None:
        self._set(name, self.get(name) + value)

    def set(self, name: str, value: float) -> None:
        self._set(name, value)

    def get(self, name: str) -> float:
        with self._lock:
            return float(self._values.get(name, 0.0))

    def _set(self, name: str, value: float) -> None:
        if name not in METRIC_NAMES:
            raise ValueError(f"unsupported raid metric: {name}")
        with self._lock:
            self._values[name] = float(value)

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            return {name: float(self._values.get(name, 0.0)) for name in METRIC_NAMES}

    def prometheus_text(self) -> str:
        return "".join(f"{name} {value:g}\n" for name, value in self.snapshot().items())


raid_lifecycle_metrics = RaidLifecycleMetrics()

__all__ = ["METRIC_NAMES", "RaidLifecycleMetrics", "raid_lifecycle_metrics"]
