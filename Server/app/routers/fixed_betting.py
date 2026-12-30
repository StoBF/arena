"""Authenticated fixed-odds offers and tickets; results cannot be user supplied."""
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user_info
from app.core.action_limits import limit_coin_bets
from app.database.session import get_session
from app.database.models.combat_execution import CombatExecutionJob
from app.database.models.fixed_betting import FixedBetTicket
from app.database.models.user import User
from app.services.fixed_betting import FixedBettingService, BetError, ticket_dict

router = APIRouter(prefix="/betting/fixed", tags=["Fixed coin betting"])


class TicketIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offer_id: int = Field(gt=0)
    outcome: str = Field(min_length=1, max_length=16)
    stake: int = Field(strict=True, gt=0)
    expected_odds: Decimal = Field(ge=1, le=100, max_digits=8, decimal_places=4)
    odds_version: str = Field(min_length=1, max_length=96)
    request_key: str = Field(min_length=8, max_length=128)


@router.get("/scheduled")
async def scheduled(user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    jobs = (await db.scalars(select(CombatExecutionJob).where(CombatExecutionJob.state.in_(
        ("QUEUED", "RETRY_PENDING", "LEASED", "RUNNING", "RESULT_READY")))
        .order_by(CombatExecutionJob.created_at, CombatExecutionJob.job_id).limit(64))).all()
    closed = await FixedBettingService(db).closed_by_hp(*(j.job_id for j in jobs))
    return {"matches": [{"job_id": j.job_id, "room_id": j.room_id, "mode": j.payload["initial_state"].get("mode"),
        "arena": j.arena_key, "state": j.state, "deadline": j.eligible_at.isoformat(),
        **({"disabled_reason": "HERO_HP_NOT_FULL"} if j.job_id in closed else {})} for j in jobs]}


@router.get("/jobs/{job_id}")
async def offers(job_id: str, user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    job = await db.get(CombatExecutionJob, job_id)
    if job is None:
        raise HTTPException(404, "MATCH_NOT_FOUND")
    account = await db.get(User, user["user_id"])
    participants = {p.get("user_id") for p in job.payload["initial_state"].get("participants", [])}
    service = FixedBettingService(db)
    reason = ("HERO_HP_NOT_FULL" if await service.closed_by_hp(job_id)
              else "PARTICIPANT_CANNOT_BET" if user["user_id"] in participants else None)
    return {"offers": await service.offers(job_id),
        "available_balance": str(account.balance - account.reserved),
        "can_bet": reason is None and job.state == "QUEUED",
        "disabled_reason": reason}


@router.get("/rooms/{room_id}")
async def room_offers(room_id: int, user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    job = await db.scalar(select(CombatExecutionJob).where(CombatExecutionJob.room_id == room_id))
    if job is None:
        return {"offers": [], "can_bet": False, "disabled_reason": "MATCH_NOT_FROZEN"}
    return await offers(job.job_id, user, db)


@router.post("/tickets", dependencies=[limit_coin_bets])
async def place(body: TicketIn, user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    try:
        ticket = await FixedBettingService(db).place(account_id=user["user_id"], **body.model_dump())
        await db.commit()
        return ticket_dict(ticket)
    except BetError as exc:
        await db.rollback()
        raise HTTPException(exc.status, detail={"code": exc.code})


@router.get("/tickets")
async def history(limit: int = Query(20, ge=1, le=100), user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    tickets = (await db.scalars(select(FixedBetTicket).where(FixedBetTicket.account_id == user["user_id"])
        .order_by(FixedBetTicket.id.desc()).limit(limit))).all()
    return {"tickets": [ticket_dict(ticket) for ticket in tickets]}
