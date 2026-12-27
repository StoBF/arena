import logging
from decimal import Decimal


from typing import Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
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
from app.services.item_ownership import retired_item_api_error
from app.services.auction_settlement import AuctionSettlementService
from app.database.session import get_session
from app.auth import get_current_user_info, require_current_operator
from app.core.redis_cache import redis_cache
from app.core.market_money import finite_market_json
from app.core.action_limits import limit_bids, limit_lots

router = APIRouter(prefix="/auctions", tags=["Auction"], dependencies=[Depends(finite_market_json)])
logger = logging.getLogger(__name__)

VALID_MARKET_PROFILE_TAGS = frozenset(
    {"reliable", "bonded", "experienced", "volatile", "support", "protector", "aggressive"}
)


async def item_auction_outputs(db: AsyncSession, auctions, *, recipient_id: int | None = None):
    """Public listings expose only their own escrow, never a later holder's state."""
    from app.database.models.models import ItemOwnership
    items = [AuctionOut.model_validate(row, from_attributes=True) for row in auctions]
    ids = [row.item_instance_id for row in items if row.item_instance_id is not None]
    owners = {}
    if ids:
        owners = {row.item_instance_id: row for row in (await db.scalars(select(ItemOwnership)
            .where(ItemOwnership.item_instance_id.in_(ids)).execution_options(populate_existing=True))).all()}
    for item in items:
        if item.item_instance is not None:
            owner = owners.get(item.item_instance_id)
            # The sale may have committed between loading the listing and the
            # canonical row. A cached status alone is not proof of escrow.
            if owner is None or owner.owner_user_id != item.item_instance.owner_user_id:
                item.item_instance = None
                continue
            own_escrow = (item.status == "active" and owner.auction_id == item.id
                          and owner.location_type == "AUCTION_ESCROW"
                          and owner.owner_user_id == item.seller_id)
            if not own_escrow and owner.owner_user_id != recipient_id:
                item.item_instance = None
                continue
            item.item_instance = item.item_instance.model_copy(update={"location_type": owner.location_type,
                "version": owner.version, "owner_user_id": owner.owner_user_id})
    return items


def auction_lot_public_from_orm(
    lot,
    profile_by_hero: Dict[int, TacticalMarketProfileOut] | None = None,
) -> AuctionLotPublicOut:
    """Build public lot + hero summary without ORM-validating nested hero (avoids missing computed fields)."""
    base = AuctionLotOut.model_validate(lot, from_attributes=True)
    h = getattr(lot, "hero", None) if base.status == "active" else None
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
    """Only an active lot locked by the caller may show the seller's hero."""
    # A historical receipt identifies the trade. A former seller must not
    # learn the buyer's current loadout, health, profile or history through it.
    if lot.status != "active":
        return AuctionLotPublicOut(**AuctionLotOut.model_validate(lot).model_dump(),
                                   hero=None, hero_detail=None)
    profs = None
    h = getattr(lot, "hero", None)
    if h is not None:
        profs = await build_profiles_for_heroes(db, [h])
    pub = auction_lot_public_from_orm(lot, profs)
    from app.services.hero_training import public_summaries
    from app.schemas.auction import TrainingSummary
    safe=(await public_summaries(db,[pub.hero_id])).get(pub.hero_id)
    if safe:
        pub.training_summary=TrainingSummary(**safe)
    if pub.hero_id <= 0:
        return pub
    hs = HeroService(db)
    try:
        pub.hero_detail = await hs.get_hero_full(pub.hero_id, owner_id=lot.seller_id)
        # These are owner's command proofs, not public marketplace fields.
        pub.hero_detail.owner_epoch = None
        pub.hero_detail.state_version = None
        pub.hero_detail.life_version = None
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
    dependencies=[limit_lots],
    response_model=AuctionOut,
    summary="Create a new auction",
    description="Canonical item listing requires item_instance_id and expected_version. Template/aggregate item_id listings are retired."
)
async def create_auction(
    data: AuctionCreate,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    if data.idempotency_key and idempotency_key and data.idempotency_key != idempotency_key:
        raise HTTPException(409, "Conflicting listing request identifiers")
    if data.item_instance_id is None or data.expected_version is None:
        raise retired_item_api_error(
            "LEGACY_AUCTION_ITEM_ID_RETIRED",
            "Auction listing requires item_instance_id and expected_version; template or stash aggregates cannot select a physical item.",
            "POST /auctions/ with item_instance_id, expected_version, start_price, duration and quantity=1",
        )
    service = AuctionService(db)
    auction = await service.create_auction(
        seller_id=current_user["user_id"],
        item_id=data.item_id,
        start_price=data.start_price,
        duration=data.duration,
        quantity=data.quantity,
        item_instance_id=data.item_instance_id,
        expected_version=data.expected_version,
        buyout_price=data.buyout_price,
        idempotency_key=data.idempotency_key or idempotency_key,
    )
    await db.commit()
    auction = await service.get_auction(auction.id)
    return (await item_auction_outputs(db, [auction]))[0]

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

    items = await item_auction_outputs(db, result["items"])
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
    dependencies=[limit_lots],
    response_model=AuctionOut,
    summary="Buy out an item auction",
    description="Instant purchase at buyout_price for stash or unique-instance item auctions. Requires buyout_price set on the listing.",
)
async def buyout_item_auction(auction_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info), idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    service = AuctionService(db)
    await service.buyout_auction(auction_id, buyer_id=current_user["user_id"], idempotency_key=idempotency_key)
    await db.commit()
    auction = await service.get_auction(auction_id)
    if not auction:
        raise HTTPException(404, "Auction not found")
    return (await item_auction_outputs(db, [auction], recipient_id=current_user["user_id"]))[0]


@router.post(
    "/{auction_id}/cancel",
    dependencies=[limit_lots],
    response_model=AuctionOut,
    summary="Cancel an auction",
    description="Cancels an auction if the authenticated user is the seller."
)
async def cancel_auction(auction_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info), idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    service = AuctionService(db)
    auction = await service.cancel_auction(auction_id, seller_id=current_user["user_id"], idempotency_key=idempotency_key)
    await db.commit()
    return (await item_auction_outputs(db, [auction], recipient_id=current_user["user_id"]))[0]

@router.post(
    "/{auction_id}/close",
    dependencies=[limit_lots],
    response_model=AuctionOut,
    summary="Close an auction",
    description="Closes an auction and determines the winner."
)
async def close_auction(auction_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = AuctionService(db)
    auction = await AuctionSettlementService(db)._lock_auction(auction_id)
    if auction.seller_id != current_user["user_id"]:
        await require_current_operator(db, current_user["user_id"], admin_only=True)
    auction = await service.close_auction(auction_id)
    # The preflight read owns an outer request transaction; persist the nested
    # settlement before returning a successful terminal representation.
    await db.commit()
    # populate_existing on the locked reload deliberately invalidates stale
    # relationships. Re-load them explicitly before async response projection.
    auction = await service.get_auction(auction_id)
    return (await item_auction_outputs(db, [auction]))[0]

@router.post(
    "/lots",
    dependencies=[limit_lots],
    response_model=AuctionLotPublicOut,
    summary="Create a new hero auction lot",
    description="Creates a new auction lot for a hero."
)
async def create_auction_lot(data: AuctionLotCreate, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info), idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    service = AuctionLotService(db)
    if data.idempotency_key and idempotency_key and data.idempotency_key != idempotency_key:
        raise HTTPException(409, "Conflicting listing request identifiers")
    lot = await service.create_auction_lot(hero_id=data.hero_id, seller_id=current_user["user_id"],
        starting_price=data.starting_price, duration=data.duration, buyout_price=data.buyout_price,
        idempotency_key=data.idempotency_key or idempotency_key, expected_owner_epoch=data.expected_owner_epoch)
    lot = await service.get_auction_lot_with_hero(lot.id)
    result = await auction_lot_public_with_hero_read(db, lot)
    await db.commit()
    return result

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
    from app.core.config import settings
    has_filters = has_filters or settings.ARENA_TRAINING_ENABLED or settings.ARENA_LEARNED_DODGE_ENABLED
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

    from app.services.hero_training import public_summaries
    from app.schemas.auction import TrainingSummary
    summaries=await public_summaries(db,[item.hero_id for item in items if item.status=="active"])
    for item in items:
        if item.hero_id in summaries:
            item.training_summary=TrainingSummary(**summaries[item.hero_id])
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


@router.get("/lots/commands/{request_id}", response_model=AuctionLotPublicOut)
async def read_hero_listing_command(request_id: str, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    from app.database.models.models import AuctionLot
    lot_id = await db.scalar(select(AuctionLot.id).where(AuctionLot.listing_request_id == request_id,
        AuctionLot.seller_id == current_user["user_id"]))
    if lot_id is None:
        raise HTTPException(404, "Listing request not found")
    lot = await AuctionLotService(db).get_auction_lot_with_hero(lot_id)
    return await auction_lot_public_with_hero_read(db, lot)


@router.get("/commands/{request_id}", response_model=AuctionOut)
async def read_item_listing_command(request_id: str, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    from app.database.models.models import Auction
    auction_id = await db.scalar(select(Auction.id).where(Auction.listing_request_id == request_id,
        Auction.seller_id == current_user["user_id"]))
    if auction_id is None:
        raise HTTPException(404, "Listing request not found")
    return (await item_auction_outputs(db, [await AuctionService(db).get_auction(auction_id)]))[0]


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
    "/reconciliation",
    summary="Inspect canonical auction invariants (admin only)",
    description="Read-only reconciliation report; ambiguous rows are never repaired automatically.",
)
async def reconcile_auctions(
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return await AuctionSettlementService(db).reconcile()


@router.get(
    "/{auction_id}/settlement",
    summary="Read canonical auction settlement journal",
    description="Read-only durable settlement state for a physical item auction.",
)
async def get_auction_settlement(
    auction_id: int,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    from app.database.models.models import AuctionSettlement
    row = (await db.execute(
        select(AuctionSettlement).where(AuctionSettlement.auction_id == int(auction_id))
    )).scalars().first()
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "SETTLEMENT_NOT_FOUND", "message": "No settlement exists for this auction"})
    if int(row.seller_id) != int(current_user["user_id"]) and int(row.buyer_id or 0) != int(current_user["user_id"]) and current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Not allowed to inspect this settlement")
    # This is an original-intent hint only; the write command still validates
    # its frozen quote, escrow and current funds, including retries after expiry.
    intent_matches = bool(idempotency_key and row.reason == "buyout"
        and int(row.buyer_id or 0) == int(current_user["user_id"])
        and row.idempotency_key == idempotency_key
        and row.idempotency_key != AuctionSettlementService._settlement_key(
            row.auction_id, row.reason, None, None))
    return {
        "settlement_id": int(row.id), "item_instance_id": int(row.item_instance_id),
        "intent_matches": intent_matches, "retry_allowed": intent_matches and row.status == "failed",
        "auction_id": int(row.auction_id), "status": row.status, "reason": row.reason,
        "seller_id": int(row.seller_id), "buyer_id": row.buyer_id,
        "gross_amount": row.gross_amount, "fee_amount": row.fee_amount,
        "seller_net_amount": row.seller_net_amount, "policy_code": row.policy_code,
        "attempt_count": row.attempt_count, "settled_at": row.settled_at,
    }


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
    return (await item_auction_outputs(db, [auction]))[0]

@router.post(
    "/lots/{lot_id}/close",
    dependencies=[limit_lots],
    response_model=AuctionLotPublicOut,
    summary="Close a hero auction lot",
    description="Closes a hero auction lot and determines the winner."
)
async def close_auction_lot(lot_id: int, db: AsyncSession = Depends(get_session),
                            current_user=Depends(get_current_user_info),
                            idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    service = AuctionLotService(db)
    lot, changed = await service.terminal_command(lot_id, current_user["user_id"], "close", idempotency_key)
    result = await auction_lot_public_with_hero_read(db, lot)
    await db.commit()
    if changed:
        await service.publish_lot_hint(lot)
    return result

@router.post(
    "/lots/{lot_id}/buyout",
    dependencies=[limit_lots],
    response_model=AuctionLotPublicOut,
    summary="Buy out a hero auction lot immediately",
    description="Immediately purchases a hero auction lot at the buyout price."
)
async def buyout_auction_lot(lot_id: int, db: AsyncSession = Depends(get_session),
                             current_user=Depends(get_current_user_info),
                             idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    service = AuctionLotService(db)
    lot, changed = await service.terminal_command(lot_id, current_user["user_id"], "buyout", idempotency_key)
    result = await auction_lot_public_with_hero_read(db, lot)
    await db.commit()
    if changed:
        await service.publish_lot_hint(lot)
    return result

@router.post(
    "/lots/{lot_id}/delete",
    dependencies=[limit_lots],
    response_model=AuctionLotOut,
    summary="Delete a hero auction lot",
    description="Deletes a hero auction lot if no bids have been placed."
)
async def delete_auction_lot(lot_id: int, db: AsyncSession = Depends(get_session),
                             current_user=Depends(get_current_user_info),
                             idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    service = AuctionLotService(db)
    lot, changed = await service.terminal_command(lot_id, current_user["user_id"], "cancel", idempotency_key)
    result = AuctionLotOut.model_validate(lot, from_attributes=True)
    await db.commit()
    if changed:
        await service.publish_lot_hint(lot)
    return result

@router.post(
    "/autobid",
    dependencies=[limit_bids],
    response_model=AutoBidOut,
    summary="Set an autobid for an auction or lot",
    description="Sets or updates an autobid for the authenticated user."
)
async def set_autobid(data: AutoBidCreate, db: AsyncSession = Depends(get_session),
                      current_user=Depends(get_current_user_info),
                      idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    service = BidService(db)
    from app.services.wallet import Wallet, cents
    actor = current_user["user_id"]
    receipt = None
    if idempotency_key is not None:
        wallet = Wallet(db)
        await wallet.serialize_command(actor, "proxy", idempotency_key)
        prior, receipt = await wallet.receipt(actor, "proxy", "set_max", idempotency_key,
                                              data.auction_id, data.lot_id, cents(data.max_amount))
        if prior is not None:
            return AutoBidOut.model_validate(prior)
    autobid = await service.set_auto_bid(user_id=actor, auction_id=data.auction_id, lot_id=data.lot_id, max_amount=data.max_amount)
    result = AutoBidOut.model_validate(autobid, from_attributes=True)
    if receipt is not None:
        await wallet.save(receipt, result.model_dump(mode="json"))
    await db.commit()
    return result
