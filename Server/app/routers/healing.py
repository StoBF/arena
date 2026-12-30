"""Authorized legacy healing; the HTTP command owns the commit boundary."""
from typing import Any, Dict
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user_info
from app.database.session import get_session
from app.services import hero_hp
from app.services.hero_healing_service import HeroHealingService
from app.services.item_commands import ItemCommand
from app.services.transactional_command import run_command
from app.core.redis_cache import redis_cache

router = APIRouter(prefix="/healing", tags=["Hero Healing"])

class StartHealIn(BaseModel):
    expected_owner_epoch: int | None = Field(None, strict=True, ge=1)
    part_name: str
    operation_id: str | None = Field(None, min_length=1, max_length=128)

class SpeedupIn(BaseModel):
    expected_owner_epoch: int | None = Field(None, strict=True, ge=1)
    hours: int = Field(..., ge=1, le=1_000_000)
    operation_id: str | None = Field(None, min_length=1, max_length=128)

@router.get("/{hero_id}/status")
async def heal_status(hero_id: int, user_info: dict = Depends(get_current_user_info),
                      db: AsyncSession = Depends(get_session)) -> Dict[str, Any]:
    return await HeroHealingService(db).get_hero_heal_status(hero_id, user_info["user_id"])

async def _commit(command, db, user_id):
    try:
        order = await command
        result = dict(order._command_result)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await redis_cache.delete(f"heroes:{user_id}:*")
    return result

@router.post("/{hero_id}/start")
async def start_heal(hero_id: int, body: StartHealIn,
                     user_info: dict = Depends(get_current_user_info),
                     db: AsyncSession = Depends(get_session)) -> Dict[str, Any]:
    return await _commit(HeroHealingService(db).start_heal(
        hero_id, user_info["user_id"], body.part_name, operation_id=body.operation_id,
        expected_owner_epoch=body.expected_owner_epoch),
        db, user_info["user_id"])

@router.post("/orders/{order_id}/speedup")
async def speedup_heal(order_id: int, body: SpeedupIn,
                       user_info: dict = Depends(get_current_user_info),
                       db: AsyncSession = Depends(get_session)) -> Dict[str, Any]:
    return await _commit(HeroHealingService(db).speedup_with_gold(
        user_info["user_id"], order_id, body.hours, operation_id=body.operation_id,
        expected_owner_epoch=body.expected_owner_epoch),
        db, user_info["user_id"])

class RestoreHpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(..., min_length=8, max_length=128)
    expected_owner_epoch: int | None = Field(None, strict=True, ge=1)
    # The highest price the player has confirmed. The server sets the price.
    max_gold: int = Field(..., strict=True, ge=1, le=1_000_000)


@router.post("/{hero_id}/restore-hp")
async def restore_hp(hero_id: int, body: RestoreHpIn,
                     user_info: dict = Depends(get_current_user_info),
                     db: AsyncSession = Depends(get_session)) -> Dict[str, Any]:
    """Paid full HP restoration, available only while lost HP is kept."""
    uid = int(user_info["user_id"])
    parameters = body.model_dump()

    def lookup(session):
        return ItemCommand(session, uid, hero_hp.RESTORE_ACTION, body.operation_id,
                           hero_hp.restore_identity(hero_id, body.expected_owner_epoch, body.max_gold)).prior()

    result = await run_command(db, lambda session: hero_hp.restore(session, hero_id, uid, **parameters),
                               lookup, intent=body.operation_id)
    await redis_cache.delete(f"heroes:{uid}:*")
    return result

@router.get("/{hero_id}/penalties")
async def stat_penalties(hero_id: int, user_info: dict = Depends(get_current_user_info),
                         db: AsyncSession = Depends(get_session)) -> Dict[str, Any]:
    penalties = await HeroHealingService(db).get_effective_stat_penalties(hero_id, user_info["user_id"])
    return {"hero_id": hero_id, "penalties": penalties,
            "note": "Legacy body-part penalties; independent of Combat V2 trauma"}
