# app/routers/bid.py

from fastapi import APIRouter, Depends, HTTPException, Query, Header
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List

from app.schemas.bid import BidCreate, BidOut
from app.schemas.pagination import BidsPaginatedResponse
from app.services.bid import BidService
from app.database.session import get_session
from app.auth import get_current_user_info
from app.core.market_money import finite_market_json
from app.core.action_limits import limit_bids

router = APIRouter(prefix="/bids", tags=["Bids"], dependencies=[Depends(finite_market_json)])


@router.post(
    "/",
    dependencies=[limit_bids],
    response_model=BidOut,
    summary="Place a new bid (item or hero)",
    description="Places a new bid on a specified auction (item) or auction lot (hero). Only authenticated users can place bids. Supports idempotent requests via request_id UUID field."
)
async def place_bid(
    data: BidCreate,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
):
    service = BidService(db)
    user_id = current_user["user_id"]
    if data.request_id and idempotency_key and data.request_id != idempotency_key:
        raise HTTPException(409, "Conflicting bid request identifiers")
    request_id = data.request_id or idempotency_key
    if data.lot_id is not None:
        bid = await service.place_lot_bid(bidder_id=user_id, lot_id=data.lot_id, amount=data.amount, request_id=request_id)
    else:
        bid = await service.place_bid(bidder_id=user_id, auction_id=data.auction_id, amount=data.amount, request_id=request_id)
    result = BidOut.model_validate(bid, from_attributes=True)
    # This HTTP request owns the session. The idempotency lookup can start
    # its outer transaction before the service's nested mutation scope.
    await db.commit()
    return result


@router.get(
    "/",
    response_model=BidsPaginatedResponse,
    summary="List all bids",
    description="Returns a paginated list of all bids placed by the authenticated user."
)
async def read_bids(
    limit: int = Query(10, ge=1, le=100, description="Items per page (max 100)"),
    offset: int = Query(0, ge=0, description="Items to skip"),
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    service = BidService(db)
    result = await service.list_bids(user_id=current_user["user_id"], limit=limit, offset=offset)
    
    return {
        "items": [BidOut.model_validate(b, from_attributes=True) for b in result["items"]],
        "total": result["total"],
        "limit": result["limit"],
        "offset": result["offset"]
    }


@router.get(
    "/{bid_id}",
    response_model=BidOut,
    summary="Get bid by ID",
    description="Returns detailed information about a specific bid by its ID."
)
async def read_bid(bid_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    service = BidService(db)
    bid = await service.get_bid(bid_id)
    if not bid or bid.bidder_id != current_user["user_id"]:
        raise HTTPException(404, "Bid not found")
    return BidOut.model_validate(bid, from_attributes=True)


@router.delete(
    "/{bid_id}",
    dependencies=[limit_bids],
    response_model=BidOut,
    summary="Delete a bid",
    description="Deletes a bid by its ID. Only the owner or an admin can delete bids."
)
async def delete_bid(bid_id: int, db: AsyncSession = Depends(get_session), current_user = Depends(get_current_user_info)):
    service = BidService(db)
    deleted = await service.delete_bid(bid_id, actor_id=current_user["user_id"], is_admin=current_user.get("role") == "admin")
    if not deleted:
        raise HTTPException(404, "Bid not found")
    return BidOut.model_validate(deleted, from_attributes=True)
