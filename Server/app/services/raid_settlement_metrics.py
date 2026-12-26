"""Low-cardinality in-process metrics for the Phase 2E authority boundary."""
from __future__ import annotations

from collections import Counter


_ALLOWED = {
    "state": {"PENDING", "IN_PROGRESS", "COMPLETED", "FAILED_RETRYABLE", "FAILED_TERMINAL", "QUARANTINED"},
    "effect_type": {"CURRENCY", "RESOURCE", "TICKET", "PHYSICAL_ITEM", "CLAN", "COALITION"},
    "outcome": {"RAIDERS_VICTORY", "BOSS_VICTORY", "TECHNICAL_FAILURE", "CANCELLED", "EXPIRED"},
    "failure_class": {"retryable", "terminal", "quarantine", "configuration", "ownership", "ledger", "outbox"},
}


class RaidSettlementMetrics:
    def __init__(self) -> None:
        self.counters: Counter[str] = Counter()
        self.values: dict[str, float] = {}

    def inc(self, name: str, **labels: str) -> None:
        parts = []
        for label, value in sorted(labels.items()):
            if label not in _ALLOWED or value not in _ALLOWED[label]:
                continue
            parts.append(f"{label}_{value.lower()}")
        key = "raid_settlement_" + name + ("_" + "_".join(parts) if parts else "")
        self.counters[key] += 1

    def observe(self, name: str, value: float) -> None:
        self.values["raid_settlement_" + name] = float(value)

    def prometheus_text(self) -> str:
        lines = [
            "# HELP raid_settlement_events_total Canonical raid settlement counters",
            "# TYPE raid_settlement_events_total counter",
        ]
        lines.extend(f"{key} {self.counters[key]}" for key in sorted(self.counters))
        for key, value in sorted(self.values.items()):
            lines.append(f"{key} {value}")
        return "\n".join(lines) + "\n"


raid_settlement_metrics = RaidSettlementMetrics()

__all__ = ["RaidSettlementMetrics", "raid_settlement_metrics"]
