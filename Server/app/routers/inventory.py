# app/routers/inventory.py

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from app.schemas.inventory import StashCreate, StashOut
from app.schemas.inventory_grid import InventoryGridOut, InventorySlotOut, InventoryMoveIn, InventoryMoveOut
from app.services.inventory import StashService
from app.services.inventory_grid import InventoryGridService
from app.database.session import get_session
from app.auth import get_current_user_info, get_current_user

router = APIRouter(prefix="/inventory", tags=["Inventory"])

@router.post(
    "/",
    response_model=StashOut,
    summary="Add item to user's stash",
    description="Adds an item to the user's stash."
)
async def add_to_stash(data: StashCreate, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    # SECURITY: This endpoint mints items into player stash. Restrict to admin only.
    # If you need player-facing "loot" flows, implement them as server-driven rewards.
    if current_user.get("role") != "admin":
        raise HTTPException(403, "Admin privileges required")
    service = StashService(db)
    item = await service.add_to_stash(user_id=current_user["user_id"], item_id=data.item_id, quantity=data.quantity)
    return StashOut.model_validate(item, from_attributes=True)

@router.get(
    "",
    response_model=List[StashOut],
    summary="Get user's stash (no slash)",
    description="Returns a list of all items in the user's stash. Accepts optional hero_id."
)
@router.get(
    "/",
    response_model=List[StashOut],
    summary="Get user's stash (with slash)",
    description="Returns a list of all items in the user's stash. Accepts optional hero_id."
)
async def read_stash(
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
    hero_id: int = Query(None, description="Optional hero id to filter inventory")
):
    service = StashService(db)
    if hero_id:
        items = await service.list_stash(user_id=current_user["user_id"], hero_id=hero_id)
    else:
        items = await service.list_stash(user_id=current_user["user_id"])
    return [StashOut.model_validate(i, from_attributes=True) for i in items]


@router.get(
    "/grid",
    response_model=InventoryGridOut,
    summary="Get user's inventory grid (5x20)",
    description="Returns 100 inventory slots. Server authoritative.",
)
async def read_inventory_grid(
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    svc = InventoryGridService(db)
    slots = await svc.get_grid(current_user["user_id"])
    out_slots: List[InventorySlotOut] = []
    for s in slots:
        out_slots.append(
            InventorySlotOut(
                slot_index=int(s.slot_index),
                item=s.item_instance,
            )
        )
    return InventoryGridOut(slots=out_slots)


@router.post(
    "/move",
    response_model=InventoryMoveOut,
    summary="Move/swap items in inventory grid",
    description="Server validates and applies the move, returns changed slots only.",
)
async def move_inventory_item(
    payload: InventoryMoveIn,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    svc = InventoryGridService(db)
    a, b = await svc.move(current_user["user_id"], payload.from_slot, payload.to_slot)
    return InventoryMoveOut(
        ok=True,
        changed_slots=[
            InventorySlotOut(slot_index=int(a.slot_index), item=a.item_instance),
            InventorySlotOut(slot_index=int(b.slot_index), item=b.item_instance),
        ],
    )
