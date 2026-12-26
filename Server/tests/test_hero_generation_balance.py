from __future__ import annotations

import pytest

from app.services.hero_generation_balance import (
    generation_level_distribution,
    resolve_generation_level,
)


def _tail_probability(distribution: dict[int, float], min_level: int) -> float:
    return sum(probability for level, probability in distribution.items() if level >= min_level)


def test_resolve_generation_level_is_deterministic_for_seed_and_boost():
    first = resolve_generation_level("seed-a", 1000)
    second = resolve_generation_level("seed-a", 1000)

    assert first == second


def test_distribution_sums_to_one():
    distribution = generation_level_distribution(0)

    assert sum(distribution.values()) == pytest.approx(1.0)
    assert set(distribution) == set(range(1, 11))


def test_level_one_is_common_without_paid_boost():
    distribution = generation_level_distribution(0)

    assert distribution[1] >= 0.65


def test_level_ten_remains_legendary_even_at_effective_cap():
    free_distribution = generation_level_distribution(0)
    capped_distribution = generation_level_distribution(2000)

    assert free_distribution[10] <= 0.00001
    assert capped_distribution[10] < 0.0001


def test_currency_boost_uses_hard_effective_cap():
    capped_distribution = generation_level_distribution(2000)
    over_cap_distribution = generation_level_distribution(10000)

    assert over_cap_distribution == capped_distribution


def test_currency_boost_improves_high_tier_odds_with_diminishing_returns():
    free = generation_level_distribution(0)
    mid = generation_level_distribution(1000)
    capped = generation_level_distribution(2000)

    assert _tail_probability(mid, 5) > _tail_probability(free, 5)
    assert _tail_probability(capped, 5) > _tail_probability(mid, 5)

    first_1000_gain = _tail_probability(mid, 5) - _tail_probability(free, 5)
    second_1000_gain = _tail_probability(capped, 5) - _tail_probability(mid, 5)
    assert second_1000_gain < first_1000_gain


def test_resolver_payload_is_json_ready_and_keeps_public_level_range():
    roll = resolve_generation_level("payload-seed", 2000)
    payload = roll.to_payload()

    assert 1 <= roll.level <= 10
    assert payload["level"] == roll.level
    assert isinstance(payload["normalized_chances"], dict)
    assert all(isinstance(key, str) for key in payload["normalized_chances"])
