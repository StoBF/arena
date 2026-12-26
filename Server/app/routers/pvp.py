# app/routers/pvp.py
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List

from app.schemas.pvp import PvPMatchIn, PvPBattleLogOut, LeaderboardEntryOut
from app.services.combat import reject_unverified_battle
from app.services.reward_distributor import RewardDistributor
from app.database.models.models import LeaderboardEntry
from app.database.session import get_session
from app.auth import get_current_user_info

router = APIRouter(prefix="/pvp", tags=["PvP"])

@router.post("/match", response_model=PvPBattleLogOut)
async def create_match(
    payload: PvPMatchIn,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    reject_unverified_battle()

@router.get("/leaderboard", response_model=List[LeaderboardEntryOut])
async def get_leaderboard(
    db: AsyncSession = Depends(get_session),
):
    """Fetch top 100 players by rating."""
    stmt = LeaderboardEntry.__table__.select().order_by(LeaderboardEntry.rating.desc()).limit(100)
    result = await db.execute(stmt)
    return result.scalars().all()
