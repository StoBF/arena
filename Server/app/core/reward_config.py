"""Central reward and economy balance constants.

This module is the canonical Python balance source for battle rewards in the
current phase. It intentionally keeps API payloads and database schemas
unchanged; services read these values and continue to own persistence.
"""

from __future__ import annotations


TACTICAL_PVP_REWARDS: dict[str, object] = {
    "base_currency_per_player": 50,
    "outcome_multiplier": {
        "win": 3.0,
        "loss": 0.5,
        "draw": 1.2,
    },
    "winner_extra_rolls": 2,
    "resource_rolls": {
        "basic": 4,
        "structural": 2,
        "energetic": 1,
        "bio": 1,
    },
    "drop_chance": {
        "basic": 0.70,
        "structural": 0.45,
        "energetic": 0.25,
        "bio": 0.20,
        "raid_rare": 0.08,
        "intermediate": 0.0,
    },
    "ticket": {
        "base_chance": 0.25,
        "tier_bonus": 0.05,
        "max_chance": 0.70,
    },
    "contribution": {
        "base": 0.85,
        "scale": 0.30,
        "min": 0.70,
        "max": 1.40,
        "damage_weight": 1.0,
        "kill_weight": 50.0,
        "control_second_weight": 5.0,
    },
}


RAID_REWARDS: dict[str, object] = {
    "success_base_multiplier": 3.0,
    "success_tier_multiplier": 0.5,
    "failure_multiplier": 0.5,
    "extra_rolls_per_tier": 1,
    "resource_rolls": {
        "basic": 5,
        "structural": 3,
        "energetic": 2,
        "bio": 2,
        "raid_rare": 1,
    },
}


PVE_REWARDS: dict[str, object] = {
    "success_base_multiplier": 1.5,
    "success_difficulty_multiplier": 0.3,
    "failure_multiplier": 0.5,
    "extra_rolls_per_two_difficulty": 1,
    "resource_rolls": {
        "basic": 3,
        "structural": 2,
        "energetic": 1,
        "bio": 1,
    },
}


LEGACY_PVP_REWARDS: dict[str, float] = {
    "module_drop_chance": 0.10,
    "recipe_drop_chance": 0.02,
}


RAID_BOSS_REWARDS: dict[str, float] = {
    "max_adjusted_drop_chance": 1.0,
    "personal_contribution_multiplier_scale": 0.5,
    "personal_contribution_multiplier_max": 1.5,
}


RAID_BOSS_PROGRESSION: dict[str, float] = {
    "level_power_scale_per_level": 0.05,
    "raid_power_generation_scale": 0.10,
    "raid_power_min": 0.5,
    "raid_power_max": 3.0,
    "resistance_base": 0.8,
    "resistance_hp_lost_scale": 0.7,
    "resistance_phase_scale": 0.1,
    "resistance_near_death_bonus": 0.5,
    "resistance_min": 0.8,
    "resistance_max": 2.0,
    "anti_abuse_min_duration_sec": 30.0,
    "anti_abuse_low_performance_factor": 0.3,
    "anti_abuse_min": 0.2,
    "anti_abuse_max": 1.0,
    "xp_to_next_multiplier": 1.3,
    "level_up_mutation_chance": 0.30,
    "win_streak_mutation_interval": 3,
    "win_streak_mutation_chance": 0.50,
    "contribution_damage_weight": 1.0,
    "contribution_kill_weight": 50.0,
    "contribution_damage_taken_weight": 0.3,
    "contribution_survival_tick_weight": 0.5,
}


CRAFT_REWARD_RATES: dict[str, float | int] = {
    "mutation_chance": 0.005,
    "disenchant_return_rate": 0.5,
    "epic_craft_grade": 4,
    "legendary_craft_grade": 5,
}


AUCTION_ECONOMY: dict[str, int] = {
    "max_auction_duration_hours": 24,
    # Explicitly zero until product enables a seller-paid fee policy.  The
    # policy code is persisted with every settlement so historical rows never
    # depend on a future configuration value.
    "marketplace_fee_bps": 0,
    "marketplace_fee_min_minor": 0,
}
