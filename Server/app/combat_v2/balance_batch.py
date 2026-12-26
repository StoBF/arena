"""Deterministic batch-simulation harness for Combat V2 balance runs."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.balance_telemetry import (
    CombatV2BalanceMetrics,
    aggregate_balance_metrics,
    collect_balance_metrics,
)
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel


InitialStateFactory = Callable[[int], InitialBattleState]


@dataclass(frozen=True, slots=True)
class CombatV2BalanceMatchupCase:
    """One deterministic matchup case executed by the canonical Combat V2 kernel."""

    name: str
    initial_state_factory: InitialStateFactory
    iterations: int = 1
    max_ticks: int = 600
    tags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CombatV2BalanceSample:
    """One battle sample captured by the batch harness."""

    case_name: str
    iteration: int
    tags: tuple[str, ...]
    metrics: CombatV2BalanceMetrics

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable sample."""

        return {
            "case_name": self.case_name,
            "iteration": int(self.iteration),
            "tags": list(self.tags),
            "metrics": self.metrics.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class CombatV2BalanceBatchResult:
    """Serializable aggregate result for a deterministic Combat V2 batch run."""

    samples: tuple[CombatV2BalanceSample, ...]

    def to_dict(self) -> dict[str, Any]:
        """Return per-case and overall aggregate metrics."""

        samples_by_case: dict[str, list[CombatV2BalanceMetrics]] = defaultdict(list)
        samples_by_tag: dict[str, list[CombatV2BalanceMetrics]] = defaultdict(list)
        for sample in self.samples:
            samples_by_case[sample.case_name].append(sample.metrics)
            for tag in sample.tags:
                samples_by_tag[tag].append(sample.metrics)

        return {
            "sample_count": len(self.samples),
            "overall": aggregate_balance_metrics(
                [sample.metrics for sample in self.samples],
                label="overall",
            ),
            "cases": {
                case_name: aggregate_balance_metrics(metrics, label=case_name)
                for case_name, metrics in sorted(samples_by_case.items())
            },
            "tags": {
                tag: aggregate_balance_metrics(metrics, label=tag)
                for tag, metrics in sorted(samples_by_tag.items())
            },
            "samples": [sample.to_dict() for sample in self.samples],
        }

    def to_json(self) -> str:
        """Serialize the batch result to stable JSON."""

        return json.dumps(self.to_dict(), sort_keys=True)


def run_combat_v2_balance_batch(
    cases: Sequence[CombatV2BalanceMatchupCase],
) -> CombatV2BalanceBatchResult:
    """Run matchup cases through the canonical deterministic Combat V2 kernel."""

    samples: list[CombatV2BalanceSample] = []
    for case in cases:
        iterations = max(1, int(case.iterations))
        max_ticks = max(1, int(case.max_ticks))
        for iteration in range(iterations):
            initial_state = case.initial_state_factory(iteration)
            simulation_result = CombatV2SimulationKernel(max_ticks=max_ticks).run_battle(initial_state)
            samples.append(
                CombatV2BalanceSample(
                    case_name=case.name,
                    iteration=iteration,
                    tags=tuple(case.tags),
                    metrics=collect_balance_metrics(
                        initial_state=initial_state,
                        simulation_result=simulation_result,
                    ),
                )
            )
    return CombatV2BalanceBatchResult(samples=tuple(samples))


__all__ = [
    "CombatV2BalanceBatchResult",
    "CombatV2BalanceMatchupCase",
    "CombatV2BalanceSample",
    "run_combat_v2_balance_batch",
]
