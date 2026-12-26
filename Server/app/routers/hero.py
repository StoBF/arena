import logging
from fastapi import APIRouter, Depends, HTTPException, Query, Header, Response, Request
from uuid import UUID, uuid4
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Literal
from app.schemas.hero import (
    HeroRead, HeroGenerateRequest, HeroGenerationOperationRead,
    HeroBodyResponse, BodyPartOut,
    ResurrectRequest, ResurrectionEventOut, HeroStatusResponse, DeletedHeroOut,
)
from app.schemas.pagination import HeroesPaginatedResponse, DeletedHeroesPaginatedResponse
from app.services.hero import HeroService
from app.services.item_commands import ItemCommand
from app.services.transactional_command import run_command
from app.core.events import emit
from app.services.resurrection import ResurrectionService
from app.database.session import get_session
from app.database.models.hero import BodyPartStatus
from app.auth import get_current_user, get_current_user_info
from app.core.redis_cache import redis_cache
from datetime import datetime, timedelta

router = APIRouter(prefix="/heroes", tags=["Heroes"])
logger = logging.getLogger(__name__)


async def _invalidate_heroes_list_cache(user_id: int) -> None:
    """Drop all paginated GET /heroes/ keys for this user (pattern must match redis_cache.delete glob rules)."""
    await redis_cache.delete(f"heroes:{int(user_id)}:*")


async def _serialize_hero(
    service: HeroService,
    hero_or_model,
    *,
    owner_id: int,
) -> HeroRead:
    if isinstance(hero_or_model, HeroRead):
        return hero_or_model
    return await service.get_hero_full(
        int(hero_or_model.id),
        owner_id=owner_id,
    )


@router.get(
    "/",
    response_model=HeroesPaginatedResponse,
    summary="Get all heroes for the current user",
    description="Returns a paginated list of all heroes belonging to the authenticated user.",
)
async def read_heroes(
    limit: int = Query(10, ge=1, le=100, description="Items per page (max 100)"),
    offset: int = Query(0, ge=0, description="Items to skip"),
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    uid = int(user["user_id"])
    cache_key = f"heroes:{uid}:{limit}:{offset}"
    # Health deadlines and current ownership must be evaluated on every read.
    # The old list cache could otherwise retain expired treatment or a transferred hero.
    hero_service = HeroService(db)
    result = await hero_service.list_heroes_read_models(uid, limit=limit, offset=offset)
    row_ids = [getattr(h, "id", None) for h in result["items"]]
    logger.info(
        "read_heroes cache_hit=false user_id=%s key=%s returned_hero_count=%s returned_hero_ids=%s total=%s",
        uid,
        cache_key,
        len(result["items"]),
        row_ids,
        result["total"],
    )

    response = {
        "items": result["items"],
        "total": result["total"],
        "limit": result["limit"],
        "offset": result["offset"],
    }
    return response


@router.get(
    "/deleted",
    response_model=DeletedHeroesPaginatedResponse,
    summary="Get deleted heroes for the current user",
    description="Returns a paginated list of soft-deleted heroes for the authenticated user.",
)
async def read_deleted_heroes(
    limit: int = Query(10, ge=1, le=100, description="Items per page (max 100)"),
    offset: int = Query(0, ge=0, description="Items to skip"),
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    hero_service = HeroService(db)
    result = await hero_service.list_deleted_heroes(int(user["user_id"]), limit=limit, offset=offset)
    now = datetime.utcnow()
    ttl = timedelta(days=7)
    items = []
    for hero in result["items"]:
        deleted_at = hero.deleted_at
        expires_at = deleted_at + ttl if deleted_at else None
        remaining = int(max(0, (expires_at - now).total_seconds())) if expires_at else 0
        role = getattr(hero, "primary_role", None)
        role_s = role.value if role is not None and hasattr(role, "value") else None
        cond = getattr(hero, "condition", None)
        cond_s = cond.value if cond is not None and hasattr(cond, "value") else None
        details = await hero_service.get_hero_full(int(hero.id), only_active=False, owner_id=user["user_id"])
        payload = details.model_dump()
        payload.update(deleted_at=deleted_at, expires_at=expires_at, remaining_seconds=remaining)
        items.append(DeletedHeroOut(**payload))
    return {
        "items": items,
        "total": result["total"],
        "limit": result["limit"],
        "offset": result["offset"],
    }


@router.get("/{hero_id}/combat-profile", summary="Owner's versioned combat card or frozen personal replay inputs")
async def combat_profile(hero_id: int, response: Response,
                         mode: Literal["one_v_one", "five_v_five", "raid"] | None = None,
                         battle_uuid: UUID | None = None,
                         db: AsyncSession = Depends(get_session), user=Depends(get_current_user_info)):
    from app.services.combat_v2.profile_binding import preview, historical
    response.headers["Cache-Control"] = "private, no-store"
    if (mode is None) == (battle_uuid is None):
        raise HTTPException(422, detail={"code":"CHOOSE_MODE_OR_HISTORICAL_BATTLE"})
    actor = int(user["user_id"])
    if battle_uuid is not None:
        return await historical(db, actor, hero_id, str(battle_uuid))
    return await preview(db, actor, hero_id, mode)


@router.get(
    "/{hero_id}",
    response_model=HeroRead,
    summary="Get a specific hero by ID",
    description="Returns detailed information about a specific hero owned by the authenticated user.",
)
async def read_hero(
    hero_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    hero_service = HeroService(db)
    return await hero_service.get_hero_full(hero_id, owner_id=user["user_id"])


async def _generation_json_numbers(request: Request) -> None:
    # Python's JSON decoder accepts NaN/Infinity, but validation error responses
    # cannot encode them. Reject those non-JSON constants on this write path.
    import json
    import math
    def invalid_number(_value):
        raise HTTPException(422, "Invalid generation JSON number")
    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            invalid_number(value)
        return number
    try:
        json.loads(await request.body(), parse_constant=invalid_number, parse_float=finite_float)
    except (json.JSONDecodeError, UnicodeError):
        pass  # Ordinary malformed JSON is handled by FastAPI's body parser.


@router.post(
    "/generate",
    response_model=HeroRead,
    dependencies=[Depends(_generation_json_numbers)],
    summary="Generate a new hero",
    description="Generates a new hero for the authenticated user using the v2 generation engine.",
)
async def generate_hero(
    req: HeroGenerateRequest,
    response: Response,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
    idempotency_key: UUID | None = Header(None, alias="Idempotency-Key"),
):
    uid = int(user["user_id"])
    operation_id = idempotency_key or uuid4()

    async def create(session):
        return await HeroService(session).generate_and_store(uid, req, operation_id=operation_id)

    async def lookup(session):
        try:
            receipt = await HeroService(session).generation_operation(uid, operation_id)
        except HTTPException as error:
            if error.status_code == 404:
                return None
            raise
        if receipt.request != req:
            raise HTTPException(409, "Generation operation was used with a different payload")
        return receipt.hero

    hero = await run_command(db, create, lookup, intent=str(operation_id))
    response.headers["Idempotency-Key"] = str(operation_id)
    await _invalidate_heroes_list_cache(uid)
    return hero


@router.get("/generation/operations/{operation_id}", response_model=HeroGenerationOperationRead)
async def generation_operation(
    operation_id: UUID,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    return await HeroService(db).generation_operation(int(user["user_id"]), operation_id)


async def _change_retention(db, uid, hero_id, epoch, intent, *, delete):
    """Keep the original owner's response, not a pointer into a later roster."""
    action = "hero_delete" if delete else "hero_restore"
    def command(session):
        return ItemCommand(session, uid, action, intent, [hero_id, epoch])

    async def change(session):
        receipt = command(session)
        prior = await receipt.prior()
        if prior is not None:
            return prior
        service = HeroService(session)
        apply = service.delete_hero if delete else service.restore_hero
        await apply(hero_id, uid, expected_owner_epoch=epoch)
        result = await service.get_hero_full(hero_id, only_active=not delete, owner_id=uid)
        return await receipt.save(result.model_dump(mode="json"), [hero_id, result.state_version])

    result = await run_command(db, change, lambda session: command(session).prior(), intent=intent)
    await _invalidate_heroes_list_cache(uid)
    if delete:
        await emit("cache_invalidate", "auctions:active_lots*")
        await emit("cache_invalidate", "auctions:active*")
    return result


@router.delete(
    "/{hero_id}",
    response_model=HeroRead,
    summary="Delete a hero",
    description="Marks a hero as deleted for the authenticated user.",
)
async def delete_hero(
    hero_id: int,
    expected_owner_epoch: int | None = None,
    intent: str | None = Header(None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    uid = int(user["user_id"])
    logger.info("hero.delete request path_hero_id=%s auth_user_id=%s", hero_id, uid)
    return await _change_retention(db, uid, hero_id, expected_owner_epoch, intent, delete=True)


@router.post(
    "/{hero_id}/restore",
    response_model=HeroRead,
    summary="Restore a deleted hero",
    description="Restores a previously deleted hero for the authenticated user.",
)
async def restore_hero(
    hero_id: int,
    expected_owner_epoch: int | None = None,
    intent: str | None = Header(None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    uid = int(user["user_id"])
    logger.info("hero.restore request path_hero_id=%s auth_user_id=%s", hero_id, uid)
    return await _change_retention(db, uid, hero_id, expected_owner_epoch, intent, delete=False)


@router.get(
    "/{hero_id}/body",
    response_model=HeroBodyResponse,
    summary="Get hero body parts",
    description="Returns the current state of all body parts for the specified hero.",
)
async def get_hero_body(
    hero_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    hero_service = HeroService(db)
    hero = await hero_service.get_hero(hero_id, load_body_parts=True, owner_id=user["user_id"])
    if not hero or hero.owner_id != user["user_id"]:
        raise HTTPException(404, "Hero not found")
    parts = [
        BodyPartOut.model_validate(bp, from_attributes=True)
        for bp in (hero.body_parts or [])
    ]
    from app.services.hero_healing_service import HeroHealingService
    health = await HeroHealingService(db).project(hero)
    effective = {part["part"]: part["status"] for part in health["body_parts"]}
    for part in parts:
        part.status = BodyPartStatus(effective.get(part.part_name, part.status))
    return HeroBodyResponse(hero_id=hero.id, parts=parts)


@router.post(
    "/{hero_id}/resurrect",
    response_model=ResurrectionEventOut,
    summary="Retired: an artifact code is not proof of physical ownership",
    deprecated=True,
    responses={410: {"description": "LEGACY_LIFE_WRITE_RETIRED"}},
)
async def resurrect_hero(
    hero_id: int,
    body: ResurrectRequest,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    return await ResurrectionService(db).resurrect(
        hero_id, user["user_id"], body.artifact_code,
    )


@router.post(
    "/{hero_id}/heal",
    response_model=HeroRead,
    summary="Heal an injured hero",
    description="Restores hero HP while preserving body injuries and treatment orders.",
)
async def heal_hero(
    hero_id: int,
    expected_owner_epoch: int | None = None,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    hero_service = HeroService(db)
    hero = await hero_service.heal_hero(hero_id, user["user_id"], expected_owner_epoch=expected_owner_epoch)
    return await _serialize_hero(hero_service, hero, owner_id=user["user_id"])



@router.get(
    "/{hero_id}/status",
    response_model=HeroStatusResponse,
    summary="Get hero status",
    description="Returns the hero's current condition, health state, and resurrection history.",
)
async def hero_status(
    hero_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    result = await ResurrectionService(db).get_status(hero_id, user["user_id"])
    from app.services.hero_healing_service import HeroHealingService
    health = await HeroHealingService(db).get_hero_heal_status(hero_id, user["user_id"])
    result.condition = health["condition"]
    return result
