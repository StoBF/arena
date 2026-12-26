import logging
from decimal import Decimal


from typing import Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from app.schemas.auction import (
    AuctionCreate,
    AuctionOut,
    AuctionLotCreate,
    AuctionLotOut,
    AuctionLotPublicOut,
    HeroLotSummaryOut,
    AutoBidCreate,
    AutoBidOut,
)
from app.schemas.pagination import AuctionsPaginatedResponse, AuctionLotsPaginatedResponse
from app.schemas.tactical_market_profile import TacticalMarketProfileCompactOut, TacticalMarketProfileOut
from app.services.auction import AuctionService
from app.services.auction_lot import AuctionLotService
from app.services.bid import BidService
from app.services.hero import HeroService
from app.services.tactical_market_profile_service import build_profiles_for_heroes
from app.database.session import get_session
from app.auth import get_current_user_info
from app.core.redis_cache import redis_cache

router = APIRouter(prefix="/auctions", tags=["Auction"])
logger = logging.getLogger(__name__)

VALID_MARKET_PROFILE_TAGS = frozenset(
    {"reliable", "bonded", "experienced", "volatile", "support", "protector", "aggressive"}
)


def auction_lot_public_from_orm(
    lot,
    profile_by_hero: Dict[int, TacticalMarketProfileOut] | None = None,
) -> AuctionLotPublicOut:
    """Build public lot + hero summary without ORM-validating nested hero (avoids missing computed fields)."""
    base = AuctionLotOut.model_validate(lot, from_attributes=True)
    h = getattr(lot, "hero", None)
    hero_sum = HeroLotSummaryOut.from_hero(h) if h is not None else None
    if hero_sum is not None and profile_by_hero:
        p = profile_by_hero.get(int(hero_sum.id))
        if p is not None:
            hero_sum = hero_sum.model_copy(
                update={
                    "tactical_market_profile": TacticalMarketProfileCompactOut.from_full(p),
                }
            )
    return AuctionLotPublicOut(**base.model_dump(), hero=hero_sum, hero_detail=None)


async def auction_lot_public_with_hero_read(db: AsyncSession, lot) -> AuctionLotPublicOut:
    """Attach full HeroRead for rich client popups (no ownership check; hero must exist)."""
    profs = None
    h = getattr(lot, "hero", None)
    if h is not None:
        profs = await build_profiles_for_heroes(db, [h])
    pub = auction_lot_public_from_orm(lot, profs)
    if pub.hero_id <= 0:
        return pub
    hs = HeroService(db)
    try:
        pub.hero_detail = await hs.get_hero_full(pub.hero_id)
    except HTTPException as exc:
        logger.warning(
            "auction hero_detail omitted lot_id=%s hero_id=%s: %s",
            pub.id,
            pub.hero_id,
            getattr(exc, "detail", exc),
        )
    except Exception:
        logger.exception("auction hero_detail failed lot_id=%s hero_id=%s", pub.id, pub.hero_id)
    return pub


@router.post(
    "/",
    response_model=AuctionOut,
    summary="Create a new auction",
    description="Creates a new auction for the authenticated user with the specified item, start price, duration, and quantity."
)
async def create_auction(data: AuctionCreate, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionService(db)
    auction = await service.create_auction(
        seller_id=current_user["user_id"],
        item_id=data.item_id,
        start_price=data.start_price,
        duration=data.duration,
        quantity=data.quantity,
        item_instance_id=data.item_instance_id,
        buyout_price=data.buyout_price,
    )
    auction = await service.get_auction(auction.id)
    return AuctionOut.model_validate(auction, from_attributes=True)

@router.get(
    "/",
    response_model=AuctionsPaginatedResponse,
    summary="List all active auctions",
    description="Returns a paginated list of all currently active auctions. Uses Redis cache for performance."
)
async def list_auctions(
    limit: int = Query(10, ge=1, le=100, description="Items per page (max 100)"),
    offset: int = Query(0, ge=0, description="Items to skip"),
    item_auction_kind: str | None = Query(
        None,
        description="Filter item auctions: unique_instance (gear/artifacts) or stash_stack (resources/materials/consumables). Omit for all mixed item auctions.",
    ),
    stash_item_type: str | None = Query(
        None,
        description="When item_auction_kind=stash_stack: narrow by template type (resource, material, consumable).",
    ),
    item_template_type: str | None = Query(
        None,
        description="When item_auction_kind=unique_instance: optional Item.type filter (e.g. artifact, weapon, armor).",
    ),
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    has_kind_filters = any(
        [
            bool(item_auction_kind and str(item_auction_kind).strip()),
            bool(stash_item_type and str(stash_item_type).strip()),
            bool(item_template_type and str(item_template_type).strip()),
        ]
    )
    if not has_kind_filters:
        cache_key = f"auctions:active:{limit}:{offset}"
        cached = await redis_cache.get(cache_key)
        if cached is not None:
            return cached

    service = AuctionService(db)
    kind_norm = (item_auction_kind or "").strip().lower() or None
    if kind_norm is not None and kind_norm not in ("unique_instance", "stash_stack"):
        raise HTTPException(400, "item_auction_kind must be unique_instance or stash_stack")

    result = await service.list_auctions(
        active_only=True,
        limit=limit,
        offset=offset,
        item_auction_kind=kind_norm,  # type: ignore[arg-type]
        stash_item_type=stash_item_type,
        item_template_type=item_template_type,
    )

    items = [AuctionOut.model_validate(a, from_attributes=True) for a in result["items"]]
    response = {
        "items": items,
        "total": result["total"],
        "limit": result["limit"],
        "offset": result["offset"],
    }
    if not has_kind_filters:
        await redis_cache.set(
            f"auctions:active:{limit}:{offset}",
            {
                "items": [a.model_dump() for a in items],
                "total": response["total"],
                "limit": response["limit"],
                "offset": response["offset"],
            },
            expire=30,
        )
    return response

@router.post(
    "/{auction_id}/buyout",
    response_model=AuctionOut,
    summary="Buy out an item auction",
    description="Instant purchase at buyout_price for stash or unique-instance item auctions. Requires buyout_price set on the listing.",
)
async def buyout_item_auction(auction_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionService(db)
    await service.buyout_auction(auction_id, buyer_id=current_user["user_id"])
    auction = await service.get_auction(auction_id)
    if not auction:
        raise HTTPException(404, "Auction not found")
    return AuctionOut.model_validate(auction, from_attributes=True)


@router.post(
    "/{auction_id}/cancel",
    response_model=AuctionOut,
    summary="Cancel an auction",
    description="Cancels an auction if the authenticated user is the seller."
)
async def cancel_auction(auction_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionService(db)
    auction = await service.cancel_auction(auction_id, seller_id=current_user["user_id"])
    return AuctionOut.model_validate(auction, from_attributes=True)

@router.post(
    "/{auction_id}/close",
    response_model=AuctionOut,
    summary="Close an auction",
    description="Closes an auction and determines the winner."
)
async def close_auction(auction_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionService(db)
    auction = await service.get_auction(auction_id)
    if not auction:
        raise HTTPException(404, "Auction not found")
    if auction.seller_id != current_user["user_id"] and current_user.get("role") != "admin":
        raise HTTPException(403, "Only the seller or an admin can close this auction")
    auction = await service.close_auction(auction_id)
    return AuctionOut.model_validate(auction, from_attributes=True)

@router.post(
    "/lots",
    response_model=AuctionLotPublicOut,
    summary="Create a new hero auction lot",
    description="Creates a new auction lot for a hero."
)
async def create_auction_lot(data: AuctionLotCreate, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionLotService(db)
    lot = await service.create_auction_lot(hero_id=data.hero_id, seller_id=current_user["user_id"], starting_price=data.starting_price, duration=data.duration, buyout_price=data.buyout_price)
    lot = await service.get_auction_lot_with_hero(lot.id)
    return await auction_lot_public_with_hero_read(db, lot)

@router.get(
    "/lots",
    response_model=AuctionLotsPaginatedResponse,
    summary="List all active hero auction lots",
    description="Returns a paginated list of all currently active hero auction lots."
)
async def list_auction_lots(
    limit: int = Query(10, ge=1, le=100, description="Items per page (max 100)"),
    offset: int = Query(0, ge=0, description="Items to skip"),
    price_min: float | None = Query(None, ge=0, description="Minimum current price"),
    price_max: float | None = Query(None, ge=0, description="Maximum current price"),
    search: str | None = Query(None, max_length=120, description="Filter by hero name (contains)"),
    role: str | None = Query(None, max_length=32, description="Hero primary role (e.g. STRIKER)"),
    generation_min: int | None = Query(None, ge=1, le=10, description="Minimum hero generation level"),
    has_buyout: bool | None = Query(None, description="True = only lots with buyout; False = no buyout"),
    market_profile_tag: str | None = Query(
        None,
        max_length=24,
        description="Filter lots whose hero has this tactical market tag (e.g. reliable, bonded).",
    ),
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    tag_s = (market_profile_tag or "").strip().lower()
    valid_tag = tag_s if tag_s in VALID_MARKET_PROFILE_TAGS else None

    has_filters = any(
        [
            price_min is not None and price_min > 0,
            price_max is not None and price_max > 0,
            bool(search and search.strip()),
            bool(role and role.strip()),
            generation_min is not None,
            has_buyout is not None,
            valid_tag is not None,
        ]
    )
    if not has_filters:
        cache_key = f"auctions:active_lots:{limit}:{offset}"
        cached = await redis_cache.get(cache_key)
        if cached is not None:
            return cached

    service = AuctionLotService(db)
    pm = Decimal(str(price_min)) if price_min is not None and price_min > 0 else None
    px = Decimal(str(price_max)) if price_max is not None and price_max > 0 else None

    if valid_tag is not None:
        wide = await service.list_auction_lots(
            limit=500,
            offset=0,
            price_min=pm,
            price_max=px,
            search=search.strip() if search else None,
            role=role.strip() if role else None,
            generation_min=generation_min,
            has_buyout=has_buyout,
        )
        heroes = [l.hero for l in wide["items"] if getattr(l, "hero", None)]
        profiles = await build_profiles_for_heroes(db, heroes)
        filtered_lots = [
            l
            for l in wide["items"]
            if valid_tag in (profiles.get(int(l.hero_id)).filter_tags if profiles.get(int(l.hero_id)) else [])
        ]
        total = len(filtered_lots)
        page_lots = filtered_lots[offset : offset + limit]
        items = [auction_lot_public_from_orm(l, profiles) for l in page_lots]
    else:
        result = await service.list_auction_lots(
            limit=limit,
            offset=offset,
            price_min=pm,
            price_max=px,
            search=search.strip() if search else None,
            role=role.strip() if role else None,
            generation_min=generation_min,
            has_buyout=has_buyout,
        )
        heroes = [l.hero for l in result["items"] if getattr(l, "hero", None)]
        profiles = await build_profiles_for_heroes(db, heroes)
        items = [auction_lot_public_from_orm(l, profiles) for l in result["items"]]
        total = result["total"]

    response = {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
    if not has_filters:
        await redis_cache.set(
            f"auctions:active_lots:{limit}:{offset}",
            {
                "items": [l.model_dump(mode="json") for l in items],
                "total": response["total"],
                "limit": response["limit"],
                "offset": response["offset"],
            },
            expire=30,
        )
    return response


@router.get(
    "/lots/{lot_id}",
    response_model=AuctionLotPublicOut,
    summary="Get hero auction lot by ID",
    description="Returns lot details including embedded hero summary for popups.",
)
async def get_auction_lot_detail(
    lot_id: int,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    service = AuctionLotService(db)
    lot = await service.get_auction_lot_with_hero(lot_id)
    if not lot:
        raise HTTPException(404, "Auction lot not found")
    return await auction_lot_public_with_hero_read(db, lot)


@router.get(
    "/{auction_id}",
    response_model=AuctionOut,
    summary="Get auction by ID",
    description="Returns detailed information about a specific auction by its ID."
)
async def get_auction(auction_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionService(db)
    auction = await service.get_auction(auction_id)
    if not auction:
        raise HTTPException(404, "Auction not found")
    return AuctionOut.model_validate(auction, from_attributes=True)

@router.post(
    "/lots/{lot_id}/close",
    response_model=AuctionLotPublicOut,
    summary="Close a hero auction lot",
    description="Closes a hero auction lot and determines the winner."
)
async def close_auction_lot(lot_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionLotService(db)
    lot = await service.get_auction_lot(lot_id)
    if not lot:
        raise HTTPException(404, "Auction lot not found")
    if lot.seller_id != current_user["user_id"] and current_user.get("role") != "admin":
        raise HTTPException(403, "Only the seller or an admin can close this lot")
    lot = await service.close_auction_lot(lot_id)
    lot = await service.get_auction_lot_with_hero(lot_id)
    if not lot:
        raise HTTPException(404, "Auction lot not found")
    return await auction_lot_public_with_hero_read(db, lot)

@router.post(
    "/lots/{lot_id}/buyout",
    response_model=AuctionLotPublicOut,
    summary="Buy out a hero auction lot immediately",
    description="Immediately purchases a hero auction lot at the buyout price."
)
async def buyout_auction_lot(lot_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionLotService(db)
    lot = await service.get_auction_lot(lot_id)
    if not lot:
        raise HTTPException(404, "Auction lot not found")
    if lot.buyout_price is None:
        raise HTTPException(400, "This lot has no buyout price set")
    await service.close_auction_lot(lot_id, buyer_id=current_user["user_id"])
    lot = await service.get_auction_lot_with_hero(lot_id)
    if not lot:
        raise HTTPException(404, "Auction lot not found")
    return await auction_lot_public_with_hero_read(db, lot)

@router.post(
    "/lots/{lot_id}/delete",
    response_model=AuctionLotOut,
    summary="Delete a hero auction lot",
    description="Deletes a hero auction lot if no bids have been placed."
)
async def delete_auction_lot(lot_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionLotService(db)
    lot = await service.delete_auction_lot(lot_id, seller_id=current_user["user_id"])
    return AuctionLotOut.model_validate(lot, from_attributes=True)

@router.post(
    "/autobid",
    response_model=AutoBidOut,
    summary="Set an autobid for an auction or lot",
    description="Sets or updates an autobid for the authenticated user."
)
async def set_autobid(data: AutoBidCreate, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = BidService(db)
    autobid = await service.set_auto_bid(user_id=current_user["user_id"], auction_id=data.auction_id, lot_id=data.lot_id, max_amount=data.max_amount)
    return AutoBidOut.model_validate(autobid, from_attributes=True)
