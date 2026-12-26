"""Deterministic hero generation level resolver.

The database still stores per-layer audit rows, but the final generation
level is selected by one weighted roll. This prevents high layers from being
attempted directly with a flat paid boost.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import hashlib
import math
import random
from typing import Mapping

from app.core.generation_config import (
    CURRENCY_BOOST,
    GENERATION_LEVEL_BASE_CHANCES,
)


@dataclass(frozen=True)
class GenerationLevelRoll:
    level: int
    roll_value: float
    boost_amount: int
    effective_boost_amount: float
    boost_factor: float
    base_chances: dict[int, float]
    adjusted_weights: dict[int, float]
    normalized_chances: dict[int, float]
    cumulative_chances: dict[int, float]

    def to_payload(self) -> dict:
        return {
            "level": self.level,
            "roll_value": round(self.roll_value, 8),
            "boost_amount": self.boost_amount,
            "effective_boost_amount": round(self.effective_boost_amount, 4),
            "boost_factor": round(self.boost_factor, 8),
            "base_chances": {str(k): v for k, v in self.base_chances.items()},
            "adjusted_weights": {str(k): v for k, v in self.adjusted_weights.items()},
            "normalized_chances": {str(k): v for k, v in self.normalized_chances.items()},
            "cumulative_chances": {str(k): v for k, v in self.cumulative_chances.items()},
        }


def _coerce_boost_amount(boost_amount: int | Decimal | float) -> int:
    if isinstance(boost_amount, Decimal):
        amount = int(boost_amount)
    else:
        amount = int(float(boost_amount or 0))
    return max(0, amount)


def _rng_for_seed(seed: str) -> random.Random:
    digest = hashlib.sha256(f"{seed}:generation-level:v3".encode("utf-8")).digest()
    rng = random.Random()
    rng.seed(int.from_bytes(digest[:16], "big"))
    return rng


def _boost_factor(boost_amount: int) -> tuple[float, float]:
    max_effective = float(CURRENCY_BOOST["max_effective_currency"])
    softness = float(CURRENCY_BOOST["softness"])
    effective = min(float(max(0, boost_amount)), max_effective)
    if max_effective <= 0 or softness <= 0:
        return 0.0, 0.0
    factor = 1.0 - math.exp(-effective / softness)
    return effective, max(0.0, min(1.0, factor))


def _adjusted_weights(
    base_chances: Mapping[int, float],
    boost_factor: float,
) -> dict[int, float]:
    multipliers: Mapping[int, float] = CURRENCY_BOOST["max_bonus_multiplier_by_level"]
    adjusted: dict[int, float] = {}
    for level, base in sorted(base_chances.items()):
        max_multiplier = float(multipliers.get(level, 1.0))
        multiplier = 1.0 + (max_multiplier - 1.0) * boost_factor
        adjusted[level] = max(0.0, float(base) * multiplier)
    return adjusted


def generation_level_distribution(
    boost_amount: int | Decimal | float,
) -> dict[int, float]:
    """Return normalized final-level probabilities for a boost amount."""

    amount = _coerce_boost_amount(boost_amount)
    _, factor = _boost_factor(amount)
    weights = _adjusted_weights(GENERATION_LEVEL_BASE_CHANCES, factor)
    total = sum(weights.values())
    if total <= 0:
        raise ValueError("Hero generation weights sum to zero")
    return {level: weight / total for level, weight in sorted(weights.items())}


def resolve_generation_level(
    seed: str,
    boost_amount: int | Decimal | float,
) -> GenerationLevelRoll:
    """Resolve the final hero generation level with one deterministic roll."""

    amount = _coerce_boost_amount(boost_amount)
    effective, factor = _boost_factor(amount)
    base = dict(sorted(GENERATION_LEVEL_BASE_CHANCES.items()))
    weights = _adjusted_weights(base, factor)
    total = sum(weights.values())
    if total <= 0:
        raise ValueError("Hero generation weights sum to zero")

    normalized = {level: weight / total for level, weight in sorted(weights.items())}
    cumulative: dict[int, float] = {}
    running = 0.0
    selected = 1
    roll = _rng_for_seed(seed).random()
    for level, probability in normalized.items():
        running += probability
        cumulative[level] = running
        if roll <= running:
            selected = level
            break

    return GenerationLevelRoll(
        level=selected,
        roll_value=roll,
        boost_amount=amount,
        effective_boost_amount=effective,
        boost_factor=factor,
        base_chances=base,
        adjusted_weights=weights,
        normalized_chances=normalized,
        cumulative_chances=cumulative,
    )
