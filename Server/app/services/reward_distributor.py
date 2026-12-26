"""
Reward Distributor - persists battle currency, resources, and special item rewards.

Reward tuning lives in app.core.reward_config. This service keeps the existing
database/API behavior while reading PvP, PvE, raid, ticket, drop, and contribution
values from central config.

Supported modes:
- distribute_pvp: tactical/room PvP rewards.
- distribute_raid: legacy PvE raid rewards.
- distribute_pve: legacy dungeon/arena rewards.
- distribute_live_battle: legacy live-battle PvP rewards.
"""
from __future__ import annotations

import random
from decimal import Decimal
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.database.models.battle_room import PlayerResourceInventory
from app.database.models.resource import GameResource, ResourceCategory
from app.database.models.clan import RaidTicket, TicketOwnerType
from app.core.reward_config import PVE_REWARDS, RAID_REWARDS, TACTICAL_PVP_REWARDS
from app.services.raid_gate import require_legacy_write_enabled

# ── Constants ─────────────────────────────────────────────────────────────────

# Ticket drop chances by boss tier
def _ticket_chance(boss_tier: int) -> float:
    ticket_cfg = TACTICAL_PVP_REWARDS["ticket"]
    return min(
        float(ticket_cfg["base_chance"]) + float(ticket_cfg["tier_bonus"]) * (boss_tier - 1),
        float(ticket_cfg["max_chance"]),
    )


# ── Main class ────────────────────────────────────────────────────────────────

class RewardDistributor:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ── PvP ───────────────────────────────────────────────────────────────────

    async def distribute_pvp(
        self,
        winner_team: str,           # "a" | "b" | "draw"
        team_a_ids:  List[int],
        team_b_ids:  List[int],
        hero_results: Optional[Dict[int, Dict[str, Any]]] = None,
        *,
        commit: bool = True,
        result_key: str | None = None,
    ) -> Dict[int, Dict[str, Any]]:
        """
        Standard PvP reward. Optional hero_results enables contribution scaling.
        hero_results: {user_id: {damage_dealt, kills, control_seconds}}
        """
        from app.services.wallet import Wallet, reject
        if not result_key:
            reject("AUTHORITATIVE_REWARD_SOURCE_REQUIRED")
        recipients = sorted(set(team_a_ids) | set(team_b_ids))
        if not recipients:
            return {}
        wallet = Wallet(self.db)
        await wallet.lock(*recipients)
        prior, receipt = await wallet.receipt(recipients[0], "payout", "battle", result_key,
                                              winner_team, team_a_ids, team_b_ids, hero_results)
        if prior is not None:
            return {int(uid): reward for uid, reward in prior.items()}
        resources = await self._load_lootable_resources()
        results: Dict[int, Dict[str, Any]] = {}
        outcome_mult = TACTICAL_PVP_REWARDS["outcome_multiplier"]
        winner_bonus = int(TACTICAL_PVP_REWARDS["winner_extra_rolls"])
        roll_table = dict(TACTICAL_PVP_REWARDS["resource_rolls"])

        for user_id in team_a_ids:
            mult = outcome_mult["win"] if winner_team == "a" else (
                outcome_mult["draw"] if winner_team == "draw" else outcome_mult["loss"]
            )
            bonus = winner_bonus if winner_team == "a" else 0
            factor = _contribution_factor(user_id, team_a_ids, hero_results)
            results[user_id] = await self._build_reward(
                user_id, Decimal(str(mult)) * Decimal(str(factor)), bonus, resources, roll_table)

        for user_id in team_b_ids:
            mult = outcome_mult["win"] if winner_team == "b" else (
                outcome_mult["draw"] if winner_team == "draw" else outcome_mult["loss"]
            )
            bonus = winner_bonus if winner_team == "b" else 0
            factor = _contribution_factor(user_id, team_b_ids, hero_results)
            results[user_id] = await self._build_reward(
                user_id, Decimal(str(mult)) * Decimal(str(factor)), bonus, resources, roll_table)

        await self._persist_rewards(results, commit=False, result_key=result_key)
        await wallet.save(receipt, results)
        if commit:
            await self.db.commit()
        return results

    # ── Raid ──────────────────────────────────────────────────────────────────

    async def distribute_raid(
        self,
        user_ids:     List[int],
        boss_tier:    int = 1,
        success:      bool = True,
        hero_results: Optional[Dict[int, Dict[str, Any]]] = None,
    ) -> Dict[int, Dict[str, Any]]:
        """
        Raid boss reward. Scales with boss_tier.
        Drops RaidTicket with probability based on tier.
        """
        require_legacy_write_enabled()
        resources     = await self._load_lootable_resources()
        base_mult = (
            float(RAID_REWARDS["success_base_multiplier"])
            + boss_tier * float(RAID_REWARDS["success_tier_multiplier"])
        ) if success else float(RAID_REWARDS["failure_multiplier"])
        extra_rolls = boss_tier * int(RAID_REWARDS["extra_rolls_per_tier"]) if success else 0
        ticket_prob   = _ticket_chance(boss_tier) if success else 0.0
        roll_table = dict(RAID_REWARDS["resource_rolls"])

        results: Dict[int, Dict[str, Any]] = {}
        for user_id in user_ids:
            factor = _contribution_factor(user_id, user_ids, hero_results)
            reward = await self._build_reward(
                user_id, base_mult * factor, extra_rolls, resources, roll_table)
            if random.random() < ticket_prob:
                reward["raid_ticket"] = {"boss_tier": boss_tier, "ticket_type": "standard"}
            results[user_id] = reward

        await self._persist_rewards(results)
        return results

    # ── PvE ───────────────────────────────────────────────────────────────────

    async def distribute_pve(
        self,
        user_ids:   List[int],
        difficulty: int  = 1,        # 1–5
        success:    bool = True,
        hero_results: Optional[Dict[int, Dict[str, Any]]] = None,
    ) -> Dict[int, Dict[str, Any]]:
        """
        PvE dungeon / arena run. Lighter than raid but scales with difficulty.
        """
        resources   = await self._load_lootable_resources()
        base_mult = (
            float(PVE_REWARDS["success_base_multiplier"])
            + difficulty * float(PVE_REWARDS["success_difficulty_multiplier"])
        ) if success else float(PVE_REWARDS["failure_multiplier"])
        extra_rolls = (
            (difficulty // 2) * int(PVE_REWARDS["extra_rolls_per_two_difficulty"])
        ) if success else 0
        roll_table = dict(PVE_REWARDS["resource_rolls"])

        results: Dict[int, Dict[str, Any]] = {}
        for user_id in user_ids:
            factor = _contribution_factor(user_id, user_ids, hero_results)
            results[user_id] = await self._build_reward(
                user_id, base_mult * factor, extra_rolls, resources, roll_table)

        await self._persist_rewards(results)
        return results

    # ── Live Battle (real-time 5v5 MOBA) ─────────────────────────────────────

    async def distribute_live_battle(
        self,
        winner_team:  str,                # "A" | "B" | "draw"
        team_a_user_ids: List[int],
        team_b_user_ids: List[int],
        hero_results: Dict[int, Dict[str, Any]],
        # hero_results: {user_id: {damage_dealt, kills, control_seconds, survived}}
        boss_tier:    int = 0,            # 0 = regular battle, >0 = ranked/tournament
    ) -> Dict[int, Dict[str, Any]]:
        """
        Real-time 5v5 MOBA battle reward.
        Contribution scaling is mandatory here (hero_results required).
        Survivors on winning team get a ticket if boss_tier >= 1.
        """
        resources = await self._load_lootable_resources()
        results: Dict[int, Dict[str, Any]] = {}
        outcome_mult = TACTICAL_PVP_REWARDS["outcome_multiplier"]
        winner_bonus = int(TACTICAL_PVP_REWARDS["winner_extra_rolls"])
        roll_table = dict(TACTICAL_PVP_REWARDS["resource_rolls"])

        for user_id in team_a_user_ids:
            mult = outcome_mult["win"] if winner_team == "A" else (
                outcome_mult["draw"] if winner_team == "draw" else outcome_mult["loss"]
            )
            bonus = winner_bonus if winner_team == "A" else 0
            factor = _contribution_factor(user_id, team_a_user_ids, hero_results)
            reward = await self._build_reward(
                user_id, Decimal(str(mult)) * Decimal(str(factor)), bonus, resources, roll_table)
            # Ticket drop for ranked battles
            if boss_tier >= 1 and winner_team == "A":
                hr = (hero_results or {}).get(user_id, {})
                if hr.get("survived", False) and random.random() < _ticket_chance(boss_tier):
                    reward["raid_ticket"] = {"boss_tier": boss_tier, "ticket_type": "ranked"}
            results[user_id] = reward

        for user_id in team_b_user_ids:
            mult = outcome_mult["win"] if winner_team == "B" else (
                outcome_mult["draw"] if winner_team == "draw" else outcome_mult["loss"]
            )
            bonus = winner_bonus if winner_team == "B" else 0
            factor = _contribution_factor(user_id, team_b_user_ids, hero_results)
            reward = await self._build_reward(
                user_id, Decimal(str(mult)) * Decimal(str(factor)), bonus, resources, roll_table)
            if boss_tier >= 1 and winner_team == "B":
                hr = (hero_results or {}).get(user_id, {})
                if hr.get("survived", False) and random.random() < _ticket_chance(boss_tier):
                    reward["raid_ticket"] = {"boss_tier": boss_tier, "ticket_type": "ranked"}
            results[user_id] = reward

        await self._persist_rewards(results)
        return results

    # ── Internal ──────────────────────────────────────────────────────────────

    async def _build_reward(
        self,
        user_id:       int,
        currency_mult: float,
        extra_rolls:   int,
        resources:     List[GameResource],
        roll_table:    Dict[str, int],
    ) -> Dict[str, Any]:
        currency = max(1, int(int(TACTICAL_PVP_REWARDS["base_currency_per_player"]) * Decimal(str(currency_mult))))
        dropped: List[Dict[str, Any]] = []

        by_cat: Dict[str, List[GameResource]] = {}
        for r in resources:
            cat = r.category.value if hasattr(r.category, "value") else str(r.category)
            by_cat.setdefault(cat, []).append(r)

        for cat, rolls in roll_table.items():
            pool   = by_cat.get(cat, [])
            chance = dict(TACTICAL_PVP_REWARDS["drop_chance"]).get(cat, 0.0)
            if not pool or chance <= 0.0:
                continue
            for _ in range(rolls + extra_rolls):
                if random.random() < chance:
                    pick = random.choice(pool)
                    qty  = random.randint(1, 3 + extra_rolls)
                    dropped.append({
                        "resource_id": pick.id,
                        "code":        pick.code,
                        "quantity":    qty,
                    })

        return {"user_id": user_id, "currency": currency, "resources": dropped}

    async def _load_lootable_resources(self) -> List[GameResource]:
        result = await self.db.execute(
            select(GameResource).where(
                GameResource.category.in_([
                    ResourceCategory.basic.value,
                    ResourceCategory.structural.value,
                    ResourceCategory.energetic.value,
                    ResourceCategory.bio.value,
                ])
            )
        )
        return list(result.scalars().all())

    async def _persist_rewards(self, results: Dict[int, Dict[str, Any]], *, commit: bool = True, result_key=None) -> None:
        from app.database.models.user import User

        for user_id in sorted(results):
            reward=results[user_id]
            # ── Currency ──────────────────────────────────────────────
            from app.services.wallet import Wallet, cents, reject
            if not result_key:
                reject("AUTHORITATIVE_REWARD_SOURCE_REQUIRED")
            if reward["currency"]:
                await Wallet(self.db).credit(user_id, "battle_reward", result_key, cents(reward["currency"]))

            # ── Resources (upsert) ────────────────────────────────────
            for item in reward.get("resources", []):
                stmt = (
                    pg_insert(PlayerResourceInventory)
                    .values(user_id=user_id,
                            resource_id=item["resource_id"],
                            quantity=item["quantity"])
                    .on_conflict_do_update(
                        index_elements=["user_id", "resource_id"],
                        set_={"quantity": PlayerResourceInventory.quantity + item["quantity"]},
                    )
                )
                await self.db.execute(stmt)

            # ── Raid / ranked ticket ──────────────────────────────────
            ticket_info = reward.get("raid_ticket")
            if ticket_info:
                self.db.add(RaidTicket(
                    owner_type    = TicketOwnerType.user,
                    owner_user_id = user_id,
                    ticket_type   = ticket_info.get("ticket_type", "standard"),
                    boss_tier     = ticket_info.get("boss_tier", 1),
                    tradable      = True,
                    created_at    = datetime.utcnow(),
                ))

        if commit:
            await self.db.commit()


# ── Contribution scaling helper ───────────────────────────────────────────────

def _contribution_factor(
    user_id:      int,
    team_ids:     List[int],
    hero_results: Optional[Dict[int, Dict[str, Any]]],
) -> float:
    """
    Returns a multiplier [0.70, 1.40] based on this player's contribution
    relative to their team's average.  Returns 1.0 if no data available.
    """
    if not hero_results or user_id not in hero_results:
        return 1.0
    contribution = TACTICAL_PVP_REWARDS["contribution"]

    def _score(hr: Dict[str, Any]) -> float:
        return (
            float(hr.get("damage_dealt",    0)) * float(contribution["damage_weight"]) +
            float(hr.get("kills",           0)) * float(contribution["kill_weight"]) +
            float(hr.get("control_seconds", 0)) * float(contribution["control_second_weight"])
        )

    team_scores = [_score(hero_results[uid]) for uid in team_ids if uid in hero_results]
    if not team_scores:
        return 1.0

    avg   = sum(team_scores) / len(team_scores)
    own   = _score(hero_results[user_id])
    if avg < 1.0:
        return 1.0

    factor = float(contribution["base"]) + float(contribution["scale"]) * (own / avg)
    return max(float(contribution["min"]), min(factor, float(contribution["max"])))
