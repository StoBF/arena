# app/routers/inventory.py

from fastapi import APIRouter, Depends, HTTPException, Query, Header
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from app.schemas.inventory import StashCreate, StashOut
from app.schemas.inventory_grid import InventoryGridOut, InventorySlotOut, InventoryMoveOut, InventoryMoveIn, ItemInstanceOut, ItemOwnershipOut, InventoryOverflowOut, ItemTemplateOut
from app.services.inventory import StashService
from app.services.inventory_grid import InventoryGridService, _item_is_stackable
from app.database.session import get_session
from app.auth import get_current_user_info, get_current_user, require_current_operator
from app.database.models.models import ItemOwnership, ItemInstance, ItemLocationState, Item, Stash
from app.services.item_ownership import ItemOwnershipService, ItemOwnershipError, retired_item_api_error
from app.services.item_commands import ItemCommand
from sqlalchemy import select, text
from sqlalchemy.orm import joinedload

router = APIRouter(prefix="/inventory", tags=["Inventory"])


async def _inventory_slot_outputs(db: AsyncSession, slots):
    """Use the same canonical state/version for full and changed-slot reads."""
    instance_ids = [int(slot.item_instance_id) for slot in slots if slot.item_instance_id]
    ownership_by_instance = {}
    if instance_ids:
        ownership_rows = await db.execute(
            select(ItemOwnership).where(ItemOwnership.item_instance_id.in_(instance_ids))
        )
        ownership_by_instance = {int(row.item_instance_id): row for row in ownership_rows.scalars().all()}
    result = []
    for slot in slots:
        item_out = None
        if slot.item_instance is not None:
            item_out = ItemInstanceOut.model_validate(slot.item_instance, from_attributes=True)
            ownership = ownership_by_instance.get(int(slot.item_instance_id or 0))
            if ownership is not None:
                item_out = item_out.model_copy(update={
                    "location_type": str(ownership.location_type), "version": int(ownership.version),
                })
        result.append(InventorySlotOut(slot_index=int(slot.slot_index), item=item_out))
    return result

@router.post(
    "/",
    response_model=StashOut,
    summary="Add item to user's stash",
    description="Admin-only physical item grant. Creates canonical ItemInstance ownership rows; the returned stash row is a zeroed reporting projection.",
)
async def add_to_stash(data: StashCreate, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info),
                       intent: str | None = Header(default=None, alias="Idempotency-Key")):
    # SECURITY: This endpoint mints items into player stash. Restrict to admin only.
    # If you need player-facing "loot" flows, implement them as server-driven rewards.
    if current_user.get("role") != "admin":
        raise HTTPException(403, "Admin privileges required")
    if int(data.quantity) <= 0:
        raise HTTPException(status_code=422, detail={"code": "INVALID_GRANT_QUANTITY", "message": "quantity must be positive"})
    if not intent:
        raise HTTPException(422, detail={"code": "ITEM_GRANT_INTENT_REQUIRED", "message": "Supply Idempotency-Key for the admin grant."})
    actor = int(current_user["user_id"])
    command = ItemCommand(db, actor, "admin_grant", intent, [data.item_id, data.quantity])
    prior = await command.prior()
    await require_current_operator(db, actor, admin_only=True)
    if prior is not None:
        return StashOut.model_validate(prior)
    template = await db.get(Item, int(data.item_id), with_for_update={"read": True}, populate_existing=True)
    if template is None:
        raise HTTPException(status_code=404, detail={"code": "ITEM_TEMPLATE_NOT_FOUND", "message": "Item template not found"})
    grid = InventoryGridService(db)
    await grid._ensure_slots(int(current_user["user_id"]))
    stackable = _item_is_stackable(template)
    granted = []
    for _ in range(1 if stackable else int(data.quantity)):
        transition = await ItemOwnershipService(db).create_reward_item(
            actor, template.id, quantity=int(data.quantity) if stackable else 1,
            provenance={"kind": "admin_grant", "actor_id": actor})
        granted.append(transition.item_instance_id)
    # Preserve an aggregate row for historical/admin reporting only.
    stash = (await db.execute(
        select(Stash).where(Stash.user_id == int(current_user["user_id"]), Stash.item_id == int(template.id)).with_for_update()
    )).scalars().first()
    if stash is None:
        stash = Stash(user_id=int(current_user["user_id"]), item_id=int(template.id), quantity=0)
        db.add(stash)
    elif stash.quantity:
        raise ItemOwnershipError("ITEM_STASH_UNRECONCILED", "Reconcile aggregate stock before minting.")
    await db.flush()
    result = StashOut.model_validate(stash, from_attributes=True)
    await command.save(result.model_dump(mode="json"), granted)
    await db.commit()
    return result

@router.get(
    "",
    response_model=List[StashOut],
    summary="Get user's stash (no slash)",
    description="Deprecated read-only aggregate stash. Rows are not physical draggable items; use /inventory/grid and /inventory/overflow.",
    deprecated=True,
)
@router.get(
    "/",
    response_model=List[StashOut],
    summary="Get user's stash (with slash)",
    description="Deprecated read-only aggregate stash. Rows are not physical draggable items; use /inventory/grid and /inventory/overflow.",
    deprecated=True,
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
    result = InventoryGridOut(slots=await _inventory_slot_outputs(db, slots))
    # The historical one-time aggregate conversion must not return transient
    # item IDs whose underlying transaction is then discarded on session close.
    await db.commit()
    return result


@router.post(
    "/move",
    response_model=InventoryMoveOut,
    summary="Move an item to an empty inventory cell",
    description="Server validates the physical item and destination, rejects occupied cells without swapping or merging, and returns changed slots.",
)
async def move_inventory_item(
    payload: InventoryMoveIn,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
    intent: str | None = Header(default=None, alias="Idempotency-Key"),
):
    if payload.item_instance_id is None or payload.expected_version is None:
        raise retired_item_api_error(
            "LEGACY_SLOT_MOVE_RETIRED",
            "Physical item mutations require item_instance_id and expected_version.",
            "POST /inventory/move with item_instance_id, expected_version and warehouse_x/warehouse_y",
        )
    svc = InventoryGridService(db)
    if payload.warehouse_x is not None or payload.warehouse_y is not None:
        if payload.warehouse_x is None or payload.warehouse_y is None:
            raise HTTPException(status_code=422, detail={"code": "INVALID_WAREHOUSE_COORDINATES", "message": "warehouse_x and warehouse_y must be supplied together"})
        x, y = int(payload.warehouse_x), int(payload.warehouse_y)
    elif payload.to_slot is not None:
        x, y = ItemOwnershipService.slot_to_xy(int(payload.to_slot))
    else:
        raise HTTPException(status_code=422, detail={"code": "WAREHOUSE_DESTINATION_REQUIRED", "message": "Supply warehouse_x and warehouse_y"})
    actor = int(current_user["user_id"])
    if intent is not None and payload.request_id is not None and intent != payload.request_id:
        raise ItemOwnershipError("ITEM_INTENT_CONFLICT", "The request IDs do not agree")
    if payload.quantity is not None:
        raise ItemOwnershipError("MOVE_SPLIT_UNSUPPORTED", "Move a complete instance; splitting is not a move", 422)
    command = ItemCommand(db, actor, "move", intent if intent is not None else payload.request_id,
                          [payload.item_instance_id, payload.expected_version, x, y])
    prior = await command.prior()
    if prior is not None:
        return InventoryMoveOut.model_validate(prior)
    ownership = await ItemOwnershipService(db).get(int(payload.item_instance_id))
    if ownership is None or int(ownership.owner_user_id) != actor:
        raise ItemOwnershipError("ITEM_NOT_OWNED", "You do not own this item instance", 403)
    source_slot = None
    if ownership.warehouse_x is not None and ownership.warehouse_y is not None:
        source_slot = ItemOwnershipService.xy_to_slot(int(ownership.warehouse_x), int(ownership.warehouse_y))
    transition = await ItemOwnershipService(db).move_warehouse_item(
        current_user["user_id"], int(payload.item_instance_id), x=x, y=y, expected_version=payload.expected_version
    )
    await db.flush()
    refreshed = await svc.get_grid(current_user["user_id"])
    changed_indices = {int(source_slot)} if source_slot is not None else set()
    changed_indices.add(ItemOwnershipService.xy_to_slot(x, y))
    changed = [s for s in refreshed if int(s.slot_index) in changed_indices]
    result = InventoryMoveOut(
        ok=True,
        changed_slots=await _inventory_slot_outputs(db, changed),
    )
    await command.save(result.model_dump(mode="json"), [transition.item_instance_id, transition.version])
    await db.commit()
    return result


@router.get(
    "/quarantine",
    summary="Inspect quarantined ownership conflicts (admin only)",
    description="Read-only migration conflict inspection. No repair or ownership mutation is exposed here.",
)
async def read_quarantine_conflicts(
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    rows = await db.execute(text("""
        SELECT id, item_instance_id, category, details, created_at
        FROM item_ownership_migration_conflicts
        ORDER BY id ASC
        LIMIT 1000
    """))
    return [dict(row._mapping) for row in rows]


@router.get(
    "/ownership/{item_instance_id}",
    response_model=ItemOwnershipOut,
    summary="Get canonical item ownership state",
    description="Read-only canonical state. Legacy projections are never authoritative.",
)
async def read_item_ownership(
    item_instance_id: int,
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    result = await db.execute(
        select(ItemOwnership)
        .join(ItemInstance, ItemInstance.id == ItemOwnership.item_instance_id)
        .where(ItemOwnership.item_instance_id == int(item_instance_id), ItemInstance.owner_user_id == int(current_user["user_id"]))
    )
    ownership = result.scalars().first()
    if ownership is None:
        raise HTTPException(404, detail={"code": "ITEM_NOT_FOUND", "message": "Item ownership state was not found"})
    return ItemOwnershipOut.model_validate(ownership, from_attributes=True)


@router.get(
    "/overflow",
    response_model=List[InventoryOverflowOut],
    summary="List unplaced warehouse overflow",
    description="Items owned by the user but not assigned to one of the 100 visible cells.",
)
async def read_inventory_overflow(
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info),
):
    rows = await db.execute(
        select(ItemOwnership, ItemInstance, Item)
        .join(ItemInstance, ItemInstance.id == ItemOwnership.item_instance_id)
        .join(Item, Item.id == ItemInstance.template_item_id)
        .where(
            ItemOwnership.owner_user_id == int(current_user["user_id"]),
            ItemOwnership.location_type == ItemLocationState.WAREHOUSE.value,
            ItemOwnership.warehouse_x.is_(None),
            ItemOwnership.warehouse_y.is_(None),
        )
        .order_by(ItemOwnership.item_instance_id.asc())
    )
    return [
        InventoryOverflowOut(
            item_instance_id=int(ownership.item_instance_id),
            template_item_id=int(instance.template_item_id),
            stack_qty=int(instance.stack_qty or 0),
            version=int(ownership.version),
            template=ItemTemplateOut.model_validate(template, from_attributes=True),
        )
        for ownership, instance, template in rows.all()
    ]
