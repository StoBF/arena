from types import SimpleNamespace

import pytest

from app.core.reward_config import (
    CRAFT_REWARD_RATES,
    LEGACY_PVP_REWARDS,
    RAID_BOSS_REWARDS,
    TACTICAL_PVP_REWARDS,
)
from app.services import craft as craft_service
from app.services import pvp as pvp_service
from app.services.raid_boss.reward_service import _adjusted_chance
from app.services.reward_distributor import RewardDistributor, _contribution_factor, _ticket_chance


def test_ticket_chance_reads_tactical_reward_config() -> None:
    ticket_cfg = TACTICAL_PVP_REWARDS["ticket"]

    assert _ticket_chance(1) == pytest.approx(float(ticket_cfg["base_chance"]))
    assert _ticket_chance(999) == pytest.approx(float(ticket_cfg["max_chance"]))


def test_contribution_factor_reads_tactical_reward_config() -> None:
    cfg = TACTICAL_PVP_REWARDS["contribution"]
    hero_results = {
        1: {"damage_dealt": 100, "kills": 1, "control_seconds": 2},
        2: {"damage_dealt": 50, "kills": 0, "control_seconds": 0},
    }

    own = (
        100 * float(cfg["damage_weight"])
        + 1 * float(cfg["kill_weight"])
        + 2 * float(cfg["control_second_weight"])
    )
    teammate = 50 * float(cfg["damage_weight"])
    avg = (own + teammate) / 2
    expected = float(cfg["base"]) + float(cfg["scale"]) * (own / avg)
    expected = max(float(cfg["min"]), min(expected, float(cfg["max"])))

    assert _contribution_factor(1, [1, 2], hero_results) == pytest.approx(expected)


@pytest.mark.asyncio
async def test_reward_currency_base_reads_tactical_reward_config() -> None:
    distributor = RewardDistributor(db=None)  # _build_reward does not touch db.

    reward = await distributor._build_reward(
        user_id=123,
        currency_mult=2.0,
        extra_rolls=0,
        resources=[],
        roll_table={},
    )

    assert reward["currency"] == int(TACTICAL_PVP_REWARDS["base_currency_per_player"]) * 2
    assert reward["resources"] == []


def test_legacy_pvp_and_craft_rates_read_reward_config() -> None:
    assert pvp_service.MODULE_DROP_CHANCE == pytest.approx(LEGACY_PVP_REWARDS["module_drop_chance"])
    assert pvp_service.RECIPE_DROP_CHANCE == pytest.approx(LEGACY_PVP_REWARDS["recipe_drop_chance"])
    assert craft_service.MUTATION_CHANCE == pytest.approx(CRAFT_REWARD_RATES["mutation_chance"])
    assert craft_service.DISENCHANT_RETURN_RATE == pytest.approx(CRAFT_REWARD_RATES["disenchant_return_rate"])
    assert craft_service.EPIC_CRAFT_GRADE == int(CRAFT_REWARD_RATES["epic_craft_grade"])
    assert craft_service.LEGENDARY_CRAFT_GRADE == int(CRAFT_REWARD_RATES["legendary_craft_grade"])


def test_raid_boss_adjusted_chance_cap_reads_reward_config() -> None:
    entry = SimpleNamespace(
        base_chance=0.95,
        bonus_conditions=[{"condition": "boss_level_gte", "value": 1, "bonus": 0.50}],
    )

    assert _adjusted_chance(entry, {"boss_level": 1}) == pytest.approx(
        RAID_BOSS_REWARDS["max_adjusted_drop_chance"]
    )
