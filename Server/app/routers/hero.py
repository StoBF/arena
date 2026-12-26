import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from app.schemas.hero import (
    HeroRead, HeroGenerateRequest,
    HeroBodyResponse, BodyPartOut,
    ResurrectRequest, ResurrectionEventOut, HeroStatusResponse, DeletedHeroOut,
)
from app.schemas.pagination import HeroesPaginatedResponse, DeletedHeroesPaginatedResponse
from app.services.hero import HeroService
from app.services.resurrection import ResurrectionService
from app.database.session import get_session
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
    include_soft_deleted: bool = False,
) -> HeroRead:
    if isinstance(hero_or_model, HeroRead):
        return hero_or_model
    return await service.get_hero_full(
        int(hero_or_model.id),
        only_active=not include_soft_deleted,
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
    cached = await redis_cache.get(cache_key)
    if cached is not None:
        raw_items = (cached or {}).get("items") or []
        cached_ids = []
        for it in raw_items:
            if isinstance(it, dict):
                cached_ids.append(it.get("id"))
            else:
                cached_ids.append(getattr(it, "id", None))
        logger.info(
            "read_heroes cache_hit=true user_id=%s key=%s returned_hero_count=%s returned_hero_ids=%s",
            uid,
            cache_key,
            len(raw_items),
            cached_ids,
        )
        return cached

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
    await redis_cache.set(cache_key, response, expire=60)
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
        items.append(DeletedHeroOut(
            id=hero.id,
            name=hero.name,
            hero_generation_level=hero.hero_generation_level,
            primary_role=role_s,
            condition=cond_s,
            deleted_at=deleted_at,
            expires_at=expires_at,
            remaining_seconds=remaining,
        ))
    return {
        "items": items,
        "total": result["total"],
        "limit": result["limit"],
        "offset": result["offset"],
    }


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
    # Check existence & ownership first
    hero_obj = await hero_service.get_hero(hero_id)
    if not hero_obj or hero_obj.owner_id != user["user_id"]:
        raise HTTPException(404, "Hero not found")
    return await hero_service.get_hero_full(hero_id)


@router.post(
    "/generate",
    response_model=HeroRead,
    summary="Generate a new hero",
    description="Generates a new hero for the authenticated user using the v2 generation engine.",
)
async def generate_hero(
    req: HeroGenerateRequest,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    hero_service = HeroService(db)
    uid = int(user["user_id"])
    hero = await hero_service.generate_and_store(uid, req)
    await _invalidate_heroes_list_cache(uid)
    return await _serialize_hero(hero_service, hero)


@router.delete(
    "/{hero_id}",
    response_model=HeroRead,
    summary="Delete a hero",
    description="Marks a hero as deleted for the authenticated user.",
)
async def delete_hero(
    hero_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    hero_service = HeroService(db)
    uid = int(user["user_id"])
    logger.info("hero.delete request path_hero_id=%s auth_user_id=%s", hero_id, uid)
    hero = await hero_service.delete_hero(hero_id, uid)
    await _invalidate_heroes_list_cache(uid)
    return await _serialize_hero(hero_service, hero, include_soft_deleted=True)


@router.post(
    "/{hero_id}/restore",
    response_model=HeroRead,
    summary="Restore a deleted hero",
    description="Restores a previously deleted hero for the authenticated user.",
)
async def restore_hero(
    hero_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    hero_service = HeroService(db)
    uid = int(user["user_id"])
    logger.info("hero.restore request path_hero_id=%s auth_user_id=%s", hero_id, uid)
    hero = await hero_service.restore_hero(hero_id, uid)
    await _invalidate_heroes_list_cache(uid)
    return await _serialize_hero(hero_service, hero)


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
    hero = await hero_service.get_hero(hero_id, load_body_parts=True)
    if not hero or hero.owner_id != user["user_id"]:
        raise HTTPException(404, "Hero not found")
    parts = [
        BodyPartOut.model_validate(bp, from_attributes=True)
        for bp in (hero.body_parts or [])
    ]
    return HeroBodyResponse(hero_id=hero.id, parts=parts)


@router.post(
    "/{hero_id}/resurrect",
    response_model=ResurrectionEventOut,
    summary="Resurrect a dead hero",
    description="Use a rare artifact to revive a dead hero.",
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
    description="Restores hero to full HP and healthy condition.",
)
async def heal_hero(
    hero_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    hero_service = HeroService(db)
    hero = await hero_service.heal_hero(hero_id, user["user_id"])
    return await _serialize_hero(hero_service, hero)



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
    return await ResurrectionService(db).get_status(hero_id, user["user_id"])
