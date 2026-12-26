"""
Combat service — v2

Uses hero.stats (HeroStats) for all stat references.
No perks/perk-trees — skill catalog drives combat in future iterations.
Equipment bonuses read via item_stat_map (v1-column → v2-stat mapping).

RNG is deterministic (seeded) for reproducibility, matching actions.py.
"""
from fastapi import HTTPException
from typing import List, Dict, Any, Optional

import hashlib
import random

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.database.models.hero import Hero, HeroStats
from app.core.item_stat_map import equipment_stat_totals
from app.services.raid_gate import require_legacy_write_enabled


def reject_unverified_battle() -> None:
    """IDs or caller-supplied payloads cannot authorize life or financial effects."""
    raise HTTPException(410, detail={
        "code": "UNVERIFIED_BATTLE_MUTATION_RETIRED",
        "message": "Старий бій без підтвердженого складу недоступний. Створіть кімнату Арени.",
    })


RECOVERY_TIME_MINUTES = 60


class BattleResult:
    def __init__(
        self,
        winner: str,
        log: List[str],
        rewards: Dict[str, Any],
        team_a_remaining: List[int],
        team_b_remaining: List[int],
    ):
        self.winner = winner
        self.log = log
        self.rewards = rewards
        self.team_a_remaining = team_a_remaining
        self.team_b_remaining = team_b_remaining


# ── Deterministic RNG seed (same algorithm as actions.py) ─────────

def _make_seed(*parts: Any) -> int:
    raw = "|".join(str(p) for p in parts)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return int(digest[:16], 16)


def _hero_stats(hero: Hero) -> Dict[str, int]:
    """Extract combat-relevant stats from v2 HeroStats relationship."""
    s: Optional[HeroStats] = getattr(hero, "stats", None)
    if s is None:
        return {
            "health": 100,
            "stamina": 100,
            "defense": 10,
            "speed": 10,
            "agility": 10,
            "luck": 5,
            "willpower": 5,
            "vision": 10,
        }
    return {
        "health": s.health,
        "stamina": s.stamina,
        "defense": s.defense,
        "speed": s.speed,
        "agility": s.agility,
        "luck": s.luck,
        "willpower": s.willpower,
        "vision": s.vision,
    }


def _equipment_bonus(hero: Hero) -> Dict[str, int]:
    """Return v2-keyed equipment bonus totals for a hero."""
    return equipment_stat_totals(getattr(hero, "equipment_items", []))


class CombatService:
    def __init__(self, db_session):
        self.db = db_session

    async def simulate_duel(self, hero1: Hero, hero2: Hero) -> BattleResult:
        return await self.simulate_battle([hero1], [hero2])

    async def simulate_team_battle(self, team_a: List[Hero], team_b: List[Hero]) -> BattleResult:
        return await self.simulate_battle(team_a, team_b)

    async def simulate_raid(self, team: List[Hero], boss: Hero) -> BattleResult:
        require_legacy_write_enabled()
        return await self.simulate_battle(team, [boss])

    async def simulate_battle(self, team_a: List[Hero], team_b: List[Hero]) -> BattleResult:
        # Eager-load heroes with stats + equipment
        reject_unverified_battle()

    @staticmethod
    def _calculate_damage(
        attacker: Dict, defender: Dict, rng: random.Random
    ) -> tuple:
        """Deterministic damage using seeded RNG and v2 stats."""
        atk_stats = attacker["stats"]
        def_stats = defender["stats"]

        attack_power = atk_stats["stamina"] * 1.2 + atk_stats["willpower"] * 0.3
        defense_val = def_stats["defense"]

        luck_atk = atk_stats["luck"]
        luck_def = def_stats["luck"]

        is_crit = rng.random() < (luck_atk / 100)
        is_miss = rng.random() < (luck_def / 150)

        base_dmg = max(1, int(attack_power - defense_val * 0.7))
        if is_crit:
            base_dmg *= 2
        if is_miss:
            base_dmg = 0
        return base_dmg, is_crit, is_miss
