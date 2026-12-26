"""Low-cardinality process metrics for the canonical crafting worker.

The registry is intentionally dependency-free. Deployments may bridge the
snapshot to Prometheus/OpenTelemetry without changing crafting semantics.
Database-derived gauges are refreshed by reconciliation/worker sweeps.
"""

from __future__ import annotations

import time
from collections import defaultdict
from threading import Lock
from typing import Any


_LOCK = Lock()
_COUNTERS: defaultdict[str, int] = defaultdict(int)
_GAUGES: dict[str, float] = {}
_HISTOGRAMS: defaultdict[str, dict[str, float]] = defaultdict(lambda: {"count": 0.0, "sum": 0.0, "max": 0.0})

REQUIRED_METRICS = (
    "craft_worker_heartbeat_age_seconds", "craft_jobs_pending", "craft_jobs_overdue",
    "craft_job_oldest_overdue_age_seconds", "craft_jobs_claimed_total",
    "craft_jobs_completed_total", "craft_jobs_cancelled_total", "craft_jobs_retried_total",
    "craft_jobs_failed_total", "craft_jobs_quarantined_total", "craft_retry_exhausted_total",
    "craft_worker_batch_duration_seconds", "craft_transaction_duration_seconds",
    "craft_lock_wait_seconds", "craft_output_materialization_failures_total",
    "craft_outbox_pending", "craft_outbox_oldest_age_seconds",
    "craft_outbox_delivery_failures_total", "craft_outbox_dead_letter_total",
    "craft_reconciliation_conflicts",
)


def inc(name: str, value: int = 1) -> None:
    with _LOCK:
        _COUNTERS[name] += int(value)


def set_gauge(name: str, value: float | int) -> None:
    with _LOCK:
        _GAUGES[name] = float(value)


def observe(name: str, value: float) -> None:
    value = max(0.0, float(value))
    with _LOCK:
        h = _HISTOGRAMS[name]
        h["count"] += 1.0
        h["sum"] += value
        h["max"] = max(h["max"], value)


def heartbeat() -> None:
    set_gauge("craft_worker_heartbeat_age_seconds", 0)
    set_gauge("craft_worker_last_heartbeat_unix", time.time())


def snapshot() -> dict[str, Any]:
    with _LOCK:
        result: dict[str, Any] = {name: 0 for name in REQUIRED_METRICS}
        result.update(_COUNTERS)
        result.update(_GAUGES)
        result["histograms"] = {name: dict(value) for name, value in _HISTOGRAMS.items()}
        return result


def prometheus_text() -> str:
    """Render a dependency-free Prometheus/OpenMetrics scrape payload.

    All metrics are intentionally unlabeled.  This keeps queue/user/business
    identifiers out of the telemetry boundary and works for both the API
    health router and the dedicated worker's tiny scrape server.
    """
    data = snapshot()
    lines = ["# HELP crafting_metrics_export_info Canonical crafting metrics export.",
             "# TYPE crafting_metrics_export_info gauge",
             "crafting_metrics_export_info 1"]
    histograms = data.pop("histograms", {})
    for name, value in sorted(data.items()):
        if not isinstance(value, (int, float)):
            continue
        # Once a histogram has observations, emit the Prometheus summary
        # family below rather than declaring the same metric name twice (as a
        # gauge and a summary).  Unobserved histograms remain zero-valued
        # gauges above, which keeps idle scrapes complete.
        if name in histograms:
            continue
        kind = "counter" if name.endswith("_total") else "gauge"
        lines.append(f"# TYPE {name} {kind}")
        lines.append(f"{name} {float(value):.6f}")
    for name, values in sorted(histograms.items()):
        lines.append(f"# TYPE {name} summary")
        lines.append(f"{name}_count {float(values.get('count', 0)):.6f}")
        lines.append(f"{name}_sum {float(values.get('sum', 0)):.6f}")
        lines.append(f"{name}_max {float(values.get('max', 0)):.6f}")
    return "\n".join(lines) + "\n"
