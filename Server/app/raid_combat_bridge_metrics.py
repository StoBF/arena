"""Low-cardinality bridge metrics projection."""
from __future__ import annotations

from collections import Counter


class RaidCombatBridgeMetrics:
    def __init__(self) -> None:
        self.counters: Counter[str] = Counter()

    def inc(self, name: str, *, category: str | None = None, outcome: str | None = None, failure_class: str | None = None, bridge_state: str | None = None) -> None:
        labels = tuple(value for value in (category, outcome, failure_class, bridge_state) if value)
        self.counters["raid_combat_bridge_" + name + ("_" + "_".join(labels) if labels else "")] += 1

    def prometheus_text(self) -> str:
        lines = ["# HELP raid_combat_bridge_events_total Canonical raid combat bridge counters", "# TYPE raid_combat_bridge_events_total counter"]
        for key in sorted(self.counters):
            lines.append(f"{key} {self.counters[key]}")
        return "\n".join(lines) + "\n"


raid_combat_bridge_metrics = RaidCombatBridgeMetrics()

__all__ = ["RaidCombatBridgeMetrics", "raid_combat_bridge_metrics"]
