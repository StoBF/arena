"""
Server-side operational invariants for owned item instances and auctions.

Identity model (see docs/ITEM_IDENTITY_AND_OPERATIONAL_STATE.md):
- ``Item`` / ``items.id``: catalog template.
- ``Stash`` (user_id, item_id, quantity): unbound template stacks (legacy / aggregate).
- ``ItemInstance`` / ``item_instances.id``: concrete owned unit or stack; lives in
  ``InventorySlot`` OR is referenced by ``Equipment.item_instance_id``, OR is held in
  escrow for an active **instance-bound** ``Auction`` (not on grid, not equipped).
- ``Auction`` (item lots): either stash-backed ``item_id`` + ``quantity``, or
  ``item_instance_id`` set for unique equipment/artifacts (quantity must be 1).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.enums import AuctionStatus
from app.database.models.hero import Hero
from app.database.models.models import Auction, Equipment, InventorySlot, Item, ItemInstance, Stash, ItemOwnership, ItemLocationState

from app.services.hero_operational_state import hero_loadout_change_denial_reason


def item_template_uses_stash_stack_auctions(template: Item) -> bool:
    """Resources/materials/consumables: list from stash by template + quantity."""
    t = getattr(template, "type", None)
    v = t.value if hasattr(t, "value") else str(t)
    v = (v or "").lower()
    return v in ("resource", "material", "consumable")


@dataclass(frozen=True)
class ItemOperationalSnapshot:
    """Derived snapshot for a concrete ``ItemInstance`` (no extra persisted FSM)."""

    item_instance_id: int
    template_item_id: int
    owner_user_id: int
    in_inventory_grid: bool
    equipped_hero_id: Optional[int]
    equipped_slot: Optional[str]
    active_auction_id: Optional[int]
    lock_reason: Optional[str]


def item_current_lock_reason(snapshot: ItemOperationalSnapshot) -> Optional[str]:
    """Stable string for APIs/logging; None means no server-side lock on this instance."""
    return snapshot.lock_reason


def item_instance_current_lock_reason(snapshot: ItemOperationalSnapshot) -> Optional[str]:
    """Alias for naming consistency with validate_item_instance_* helpers."""
    return item_current_lock_reason(snapshot)


async def _active_instance_auction_id(session: AsyncSession, item_instance_id: int) -> Optional[int]:
    now = datetime.utcnow()
    res = await session.execute(
        select(Auction.id).where(
            Auction.item_instance_id == item_instance_id,
            Auction.status == AuctionStatus.ACTIVE.value,
            Auction.end_time > now,
        )
    )
    row = res.scalars().first()
    return int(row[0]) if row else None


async def fetch_item_operational_snapshot(
    session: AsyncSession,
    item_instance_id: int,
) -> Optional[ItemOperationalSnapshot]:
    inst = await session.get(ItemInstance, item_instance_id)
    if not inst:
        return None

    canonical = (await session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == int(item_instance_id))
    )).scalars().first()
    if canonical is not None:
        state = str(canonical.location_type)
        lock_reason = {
            ItemLocationState.AUCTION_ESCROW.value: "This item is listed on auction and cannot be used.",
            ItemLocationState.CRAFT_RESERVED.value: "This item is reserved for crafting and cannot be moved.",
            ItemLocationState.EQUIPPED.value: "This item is equipped and cannot be moved from the warehouse.",
            ItemLocationState.QUARANTINED.value: "This item is quarantined pending ownership conflict resolution.",
        }.get(state)
        if state == ItemLocationState.EQUIPPED.value and canonical.hero_id is not None:
            hero = await session.get(Hero, int(canonical.hero_id))
            if hero is not None:
                lock_reason = await hero_loadout_change_denial_reason(session, hero) or lock_reason
        return ItemOperationalSnapshot(
            item_instance_id=int(inst.id), template_item_id=int(inst.template_item_id),
            owner_user_id=int(canonical.owner_user_id),
            in_inventory_grid=state == ItemLocationState.WAREHOUSE.value,
            equipped_hero_id=int(canonical.hero_id) if canonical.hero_id is not None else None,
            equipped_slot=str(canonical.equipment_slot) if canonical.equipment_slot else None,
            active_auction_id=int(canonical.auction_id) if canonical.auction_id is not None else None,
            lock_reason=lock_reason,
        )

    grid = await session.execute(
        select(InventorySlot.id).where(InventorySlot.item_instance_id == item_instance_id).limit(1)
    )
    in_grid = grid.scalars().first() is not None

    eq_row = await session.execute(
        select(Equipment)
        .where(Equipment.item_instance_id == item_instance_id)
        .options(joinedload(Equipment.hero))
        .limit(1)
    )
    eq = eq_row.scalars().first()
    hero: Optional[Hero] = getattr(eq, "hero", None) if eq else None
    equipped_hero_id = int(eq.hero_id) if eq else None
    equipped_slot = str(eq.slot) if eq else None

    auction_id = await _active_instance_auction_id(session, item_instance_id)

    lock_reason: Optional[str] = None
    if auction_id is not None:
        lock_reason = "This item is listed on auction and cannot be used."
    elif hero is not None:
        lock_reason = await hero_loadout_change_denial_reason(session, hero)

    return ItemOperationalSnapshot(
        item_instance_id=int(inst.id),
        template_item_id=int(inst.template_item_id),
        owner_user_id=int(inst.owner_user_id),
        in_inventory_grid=in_grid,
        equipped_hero_id=equipped_hero_id,
        equipped_slot=equipped_slot,
        active_auction_id=auction_id,
        lock_reason=lock_reason,
    )


async def fetch_item_instance_operational_snapshot(
    session: AsyncSession,
    item_instance_id: int,
) -> Optional[ItemOperationalSnapshot]:
    """Alias for API naming consistency."""
    return await fetch_item_operational_snapshot(session, item_instance_id)


async def validate_item_instance_owner(session: AsyncSession, user_id: int, item_instance_id: int) -> ItemInstance:
    inst = await session.get(ItemInstance, item_instance_id)
    if not inst or int(inst.owner_user_id) != int(user_id):
        raise HTTPException(status_code=403, detail="You do not own this item instance.")
    return inst


async def validate_item_instance_not_auction_listed(session: AsyncSession, item_instance_id: int) -> None:
    canonical = (await session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == int(item_instance_id)).with_for_update()
    )).scalars().first()
    if canonical is not None and canonical.location_type == ItemLocationState.AUCTION_ESCROW.value:
        raise HTTPException(status_code=409, detail={"code": "ITEM_AUCTION_RESERVED", "message": "This item is reserved by an auction."})
    aid = await _active_instance_auction_id(session, item_instance_id)
    if aid is not None:
        raise HTTPException(
            status_code=400,
            detail="This item is currently listed on auction and cannot be moved, equipped, or used until the listing ends or is cancelled.",
        )


async def validate_item_instance_not_equipped_elsewhere(session: AsyncSession, item_instance_id: int) -> None:
    """Grid-only mutations: an instance must not still be referenced by equipment."""
    canonical = (await session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == int(item_instance_id)).with_for_update()
    )).scalars().first()
    if canonical is not None and canonical.location_type == ItemLocationState.EQUIPPED.value:
        raise HTTPException(status_code=409, detail={"code": "ITEM_ALREADY_EQUIPPED", "message": "This item is equipped and cannot be moved."})
    res = await session.execute(select(Equipment.id).where(Equipment.item_instance_id == item_instance_id).limit(1))
    if res.scalars().first() is not None:
        raise HTTPException(
            status_code=400,
            detail="This item is equipped on a hero and cannot be moved in the inventory grid.",
        )


async def validate_item_instance_for_mutation_while_equipped(
    session: AsyncSession,
    user_id: int,
    item_instance_id: int,
) -> None:
    """
    If the instance is equipped, the owning hero must allow loadout changes
    (not queue / planning / battle / hero auction / deleted).
    """
    await validate_item_instance_owner(session, user_id, item_instance_id)
    await validate_item_instance_not_auction_listed(session, item_instance_id)
    res = await session.execute(
        select(Equipment)
        .where(Equipment.item_instance_id == item_instance_id)
        .options(joinedload(Equipment.hero))
    )
    eq = res.scalars().first()
    if not eq:
        return
    hero = eq.hero
    if hero is None:
        hero = await session.get(Hero, eq.hero_id)
    if not hero:
        raise HTTPException(status_code=500, detail="Equipment references missing hero.")
    reason = await hero_loadout_change_denial_reason(session, hero)
    if reason:
        raise HTTPException(status_code=400, detail=reason)


async def validate_item_for_equip_instance_to_hero(
    session: AsyncSession,
    user_id: int,
    item_instance_id: int,
    hero_id: int,
) -> Tuple[ItemInstance, Hero]:
    """Pre-checks for equipping a grid instance (caller still validates slot/template)."""
    inst = await validate_item_instance_owner(session, user_id, item_instance_id)
    canonical = (await session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == int(item_instance_id)).with_for_update()
    )).scalars().first()
    if canonical is not None and canonical.location_type != ItemLocationState.WAREHOUSE.value:
        code = "ITEM_AUCTION_RESERVED" if canonical.location_type == ItemLocationState.AUCTION_ESCROW.value else "ITEM_LOCATION_CONFLICT"
        raise HTTPException(status_code=409, detail={"code": code, "message": "Item is not available in the warehouse."})
    await validate_item_instance_not_auction_listed(session, item_instance_id)
    hr = await session.execute(select(Hero).where(Hero.id == hero_id))
    hero = hr.scalars().first()
    if not hero or int(hero.owner_id) != int(user_id):
        raise HTTPException(status_code=403, detail="You do not own this hero.")
    reason = await hero_loadout_change_denial_reason(session, hero)
    if reason:
        raise HTTPException(status_code=400, detail=reason)
    return inst, hero


async def validate_item_for_unequip_or_transfer_from_hero(
    session: AsyncSession,
    hero_id: int,
    user_id: int,
) -> Hero:
    """Unequip / transfer-from: hero must allow loadout changes."""
    hr = await session.execute(select(Hero).where(Hero.id == hero_id))
    hero = hr.scalars().first()
    if not hero or int(hero.owner_id) != int(user_id):
        raise HTTPException(status_code=403, detail="You do not own this hero.")
    reason = await hero_loadout_change_denial_reason(session, hero)
    if reason:
        raise HTTPException(status_code=400, detail=reason)
    return hero


async def validate_item_for_transfer_to_hero(
    session: AsyncSession,
    user_id: int,
    item_instance_id: int,
    target_hero_id: int,
) -> Tuple[ItemInstance, Hero]:
    """Transfer == equipping onto another hero; re-use equip target checks."""
    return await validate_item_for_equip_instance_to_hero(session, user_id, item_instance_id, target_hero_id)


async def validate_item_for_stash_auction(
    session: AsyncSession,
    seller_id: int,
    item_id: int,
    quantity: int,
) -> None:
    """
    Stash-backed template auctions: validate positive quantity and stash availability
    (caller holds stash lock).
    """
    if quantity <= 0:
        raise HTTPException(status_code=400, detail="Auction quantity must be positive.")
    stash_res = await session.execute(
        select(Stash).where(Stash.user_id == seller_id, Stash.item_id == item_id).with_for_update()
    )
    stash = stash_res.scalars().first()
    if not stash or int(stash.quantity or 0) < int(quantity):
        raise HTTPException(
            status_code=403,
            detail="You do not have enough of this item in stash to list on auction.",
        )


async def validate_item_instance_for_auction_listing(
    session: AsyncSession,
    seller_id: int,
    item_id: int,
    item_instance_id: int,
    expected_version: int | None = None,
) -> ItemInstance:
    """
    Unique item lot: instance must be owned, match template, sit in seller grid,
    not be equipped, and not already listed.
    """
    inst = await session.execute(
        select(ItemInstance)
        .where(ItemInstance.id == item_instance_id)
        .with_for_update()
    )
    row = inst.scalars().first()
    if not row or int(row.owner_user_id) != int(seller_id):
        raise HTTPException(
            status_code=400,
            detail="Invalid item_instance_id: not found, not yours, or no longer in your inventory.",
        )
    if int(row.template_item_id) != int(item_id):
        raise HTTPException(
            status_code=400,
            detail="item_id does not match this item_instance (wrong template).",
        )
    tpl = await session.get(Item, item_id)
    if not tpl:
        raise HTTPException(status_code=400, detail="Item template not found.")
    canonical = (await session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == int(item_instance_id)).with_for_update()
    )).scalars().first()
    if canonical is not None and canonical.location_type == ItemLocationState.QUARANTINED.value:
        raise HTTPException(status_code=409, detail={"code": "ITEM_QUARANTINED", "message": "This item is quarantined pending ownership conflict resolution."})
    if canonical is not None and expected_version is not None and int(canonical.version) != int(expected_version):
        raise HTTPException(status_code=409, detail={"code": "STALE_ITEM_VERSION", "message": "The item changed; refresh and retry."})
    if canonical is not None and canonical.location_type != ItemLocationState.WAREHOUSE.value:
        raise HTTPException(status_code=409, detail={"code": "ITEM_LOCATION_CONFLICT", "message": "Only a warehouse item can be listed."})
    eq = await session.execute(
        select(Equipment.id).where(Equipment.item_instance_id == item_instance_id).limit(1)
    )
    if eq.scalars().first() is not None:
        raise HTTPException(
            status_code=400,
            detail="Cannot list this item while it is equipped. Unequip it first (or resolve battle/planning locks on that hero).",
        )
    slot = await session.execute(
        select(InventorySlot)
        .where(InventorySlot.user_id == seller_id, InventorySlot.item_instance_id == item_instance_id)
        .with_for_update()
    )
    if not slot.scalars().first():
        raise HTTPException(
            status_code=400,
            detail="This instance is not in your inventory grid (it may already be listed on auction or not owned).",
        )
    now = datetime.utcnow()
    existing = await session.execute(
        select(Auction.id).where(
            Auction.item_instance_id == item_instance_id,
            Auction.status == AuctionStatus.ACTIVE.value,
            Auction.end_time > now,
        )
    )
    if existing.scalars().first() is not None:
        raise HTTPException(status_code=400, detail="This item instance already has an active auction listing.")
    return row


async def validate_item_for_dismantle_or_consume_instance(
    session: AsyncSession,
    user_id: int,
    item_instance_id: int,
) -> None:
    """Dismantle/salvage/consume paths that target a concrete instance."""
    await validate_item_instance_for_mutation_while_equipped(session, user_id, item_instance_id)
    await validate_item_instance_not_auction_listed(session, item_instance_id)


def can_item_be_auctioned_stash_only() -> bool:
    """Stackable categories use stash-backed template lots; unique gear uses instance-bound auctions."""
    return True


# Aliases (router/service documentation)
validate_item_for_auction = validate_item_for_stash_auction
validate_item_for_equip = validate_item_for_equip_instance_to_hero
validate_item_for_unequip = validate_item_for_unequip_or_transfer_from_hero
validate_item_for_transfer = validate_item_for_transfer_to_hero
validate_item_for_dismantle = validate_item_for_dismantle_or_consume_instance
validate_item_for_consume = validate_item_for_dismantle_or_consume_instance
validate_item_instance_for_equip = validate_item_for_equip_instance_to_hero
validate_item_instance_for_unequip = validate_item_for_unequip_or_transfer_from_hero
validate_item_instance_for_transfer = validate_item_for_transfer_to_hero
validate_item_instance_for_dismantle = validate_item_for_dismantle_or_consume_instance
validate_item_instance_for_consume = validate_item_for_dismantle_or_consume_instance
validate_item_instance_for_auction = validate_item_instance_for_auction_listing
