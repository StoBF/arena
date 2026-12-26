"""
Battle Betting Service
=======================
Players bet on any live battle or PvP match.
Odds are parimutuel (pool-based), not fixed.
House takes 5% of the losing pool.

Flow:
  1. POST /betting/market/create → create market for a match
  2. POST /betting/bet → place a bet on side A or B
  3. Battle finishes → router calls settle_market(market_id, winner)
  4. Winners receive payout proportional to their share of the winning pool
     multiplied by the losing pool (minus house edge).
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional

from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.game_systems import (
    BettingMarket, MatchBet, BetStatus,
)


class BettingService:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ── Create market ─────────────────────────────────────────────────────────
    async def create_market(
        self,
        match_type: str,
        match_id:   str,
        locks_at:   Optional[datetime] = None,
        house_edge_pct: Optional[float] = None,
    ) -> BettingMarket:
        """house_edge_pct defaults to game_config.yaml → betting.house_edge_pct"""
        from app.core.game_config import cfg
        if house_edge_pct is None:
            house_edge_pct = cfg.betting.house_edge_pct
        # Idempotent
        result = await self.db.execute(
            select(BettingMarket).where(
                and_(BettingMarket.match_type == match_type,
                     BettingMarket.match_id   == match_id)
            )
        )
        existing = result.scalar_one_or_none()
        if existing:
            return existing

        market = BettingMarket(
            match_type     = match_type,
            match_id       = str(match_id),
            status         = BetStatus.open,
            locks_at       = locks_at,
            house_edge_pct = house_edge_pct,
        )
        self.db.add(market)
        await self.db.commit()
        await self.db.refresh(market)
        return market

    # ── Place bet ─────────────────────────────────────────────────────────────
    async def place_bet(
        self,
        market_id: int,
        bettor_id: int,
        side:      str,     # "A" | "B"
        amount:    Decimal,
    ) -> MatchBet:
        from fastapi import HTTPException
        raise HTTPException(410, detail={"code": "LEGACY_POOL_BET_RETIRED"})

    async def lock_market(self, market_id: int) -> BettingMarket:
        market = await self.db.get(BettingMarket, market_id, with_for_update=True, populate_existing=True)
        if market and market.status == BetStatus.open:
            market.status   = BetStatus.locked
            market.locks_at = datetime.utcnow()
            await self.db.commit()
        return market

    # ── Settle market (fight ended) ───────────────────────────────────────────
    async def settle_market(
        self,
        market_id:  int,
        winner_side: str,    # "A" | "B"
    ) -> Dict:
        market = await self.db.get(BettingMarket, market_id, with_for_update=True, populate_existing=True)
        if not market:
            raise ValueError("Market not found")
        if market.status in (BetStatus.settled, BetStatus.cancelled):
            return {"already_settled": True}
        if winner_side.upper() not in ("A", "B"):
            raise ValueError("Invalid winning side")

        winner_side = winner_side.upper()
        market.winner_ref  = winner_side
        market.status      = BetStatus.settled
        market.settled_at  = datetime.utcnow()

        # Load all bets
        result = await self.db.execute(
            select(MatchBet).where(MatchBet.market_id == market_id)
        )
        bets: List[MatchBet] = list(result.scalars().all())

        from app.services.wallet import Wallet, cents
        from decimal import ROUND_HALF_UP
        losing_pool = market.side_b_pool if winner_side == "A" else market.side_a_pool
        winning_pool = market.side_a_pool if winner_side == "A" else market.side_b_pool
        house_take = losing_pool * Decimal(str(market.house_edge_pct))
        distributable = losing_pool - house_take
        total_payouts = Decimal(0)
        wallet = Wallet(self.db)
        users = await wallet.lock(*(bet.bettor_id for bet in bets))
        for bet in bets:
            if bet.settled_at is not None:
                raise ValueError("LEGACY_POOL_INCONSISTENT")
            bet.is_winner = bet.side == winner_side
            bet.settled_at = datetime.utcnow()
            if not bet.is_winner:
                bet.payout = Decimal(0)
                continue
            if winning_pool <= 0:
                raise ValueError("LEGACY_POOL_INCONSISTENT")
            bet.payout = (bet.amount + distributable * bet.amount / winning_pool).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
            total_payouts += bet.payout
            await wallet.post_locked(users[bet.bettor_id], cents(bet.payout), "pool_settlement", bet.id,
                                     counterparty=f"system:historical_market:{market.id}")
        await self.db.commit()
        return {"market_id":market_id, "winner_side":winner_side, "total_pool":market.total_pool,
                "house_take":house_take, "total_payouts":total_payouts, "bet_count":len(bets)}

    async def cancel_market(self, market_id: int) -> None:
        from app.services.wallet import Wallet, cents
        market = await self.db.get(BettingMarket, market_id, with_for_update=True, populate_existing=True)
        if not market or market.status in (BetStatus.settled, BetStatus.cancelled):
            return
        market.status = BetStatus.cancelled
        bets = list(await self.db.scalars(select(MatchBet).where(MatchBet.market_id == market_id)
            .order_by(MatchBet.bettor_id).with_for_update().execution_options(populate_existing=True)))
        wallet = Wallet(self.db)
        users = await wallet.lock(*(bet.bettor_id for bet in bets))
        for bet in bets:
            if bet.settled_at is not None:
                raise ValueError("LEGACY_POOL_INCONSISTENT")
            await wallet.post_locked(users[bet.bettor_id], cents(bet.amount), "pool_refund", bet.id,
                                     counterparty=f"system:historical_market:{market.id}")
            bet.payout = bet.amount
            bet.is_winner = None
            bet.settled_at = datetime.utcnow()
        await self.db.commit()

    async def get_market(self, market_id: int) -> Optional[BettingMarket]:
        return await self.db.get(BettingMarket, market_id)

    async def get_market_by_match(
        self, match_type: str, match_id: str
    ) -> Optional[BettingMarket]:
        result = await self.db.execute(
            select(BettingMarket).where(
                and_(BettingMarket.match_type == match_type,
                     BettingMarket.match_id   == str(match_id))
            )
        )
        return result.scalar_one_or_none()

    async def get_user_bets(
        self, user_id: int, limit: int = 20
    ) -> List[MatchBet]:
        result = await self.db.execute(
            select(MatchBet)
            .where(MatchBet.bettor_id == user_id)
            .order_by(MatchBet.placed_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_market_bets(self, market_id: int) -> List[MatchBet]:
        result = await self.db.execute(
            select(MatchBet).where(MatchBet.market_id == market_id)
        )
        return list(result.scalars().all())

    def odds_display(self, market: BettingMarket) -> Dict:
        """Return implied odds for UI display."""
        a = float(market.side_a_pool)
        b = float(market.side_b_pool)
        total = a + b
        if total == 0:
            return {"side_a_payout_mult": 2.0, "side_b_payout_mult": 2.0}
        # Payout multiplier = total_pool / own_pool (minus house edge)
        edge = market.house_edge_pct
        a_mult = (total * (1 - edge)) / a if a > 0 else 99.0
        b_mult = (total * (1 - edge)) / b if b > 0 else 99.0
        return {
            "side_a_pool":         round(a, 2),
            "side_b_pool":         round(b, 2),
            "side_a_payout_mult":  round(a_mult, 2),
            "side_b_payout_mult":  round(b_mult, 2),
            "total_pool":          round(total, 2),
        }
