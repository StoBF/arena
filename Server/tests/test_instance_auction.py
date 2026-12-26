"""Instance-bound item auctions (unique equipment/artifacts) vs stash stack auctions."""
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.database.models.models import InventorySlot, Item, ItemInstance, ItemType, Stash
from app.database.models.user import User
from app.services.auction import AuctionService
from app.services.inventory_grid import InventoryGridService


async def _user(async_session) -> User:
    u = User(
        username=f"iu_{uuid4().hex[:8]}",
        email=f"iu_{uuid4().hex[:8]}@example.com",
        balance=Decimal("2000"),
        reserved=Decimal("0"),
    )
    async_session.add(u)
    await async_session.commit()
    await async_session.refresh(u)
    return u


@pytest.mark.asyncio
async def test_weapon_must_use_instance_not_stash(async_session):
    """Non-stackable template cannot be listed without item_instance_id."""
    seller = await _user(async_session)
    it = Item(
        name="Blade",
        description="",
        type=ItemType.weapon,
        slot_type="weapon",
    )
    async_session.add(it)
    await async_session.commit()
    await async_session.refresh(it)

    from fastapi import HTTPException

    svc = AuctionService(async_session)
    with pytest.raises(HTTPException) as ei:
        await svc.create_auction(
            seller_id=seller.id,
            item_id=it.id,
            start_price=Decimal("10"),
            duration=1,
            quantity=1,
            item_instance_id=None,
        )
    assert ei.value.status_code == 400


@pytest.mark.asyncio
async def test_instance_auction_cancel_restores_to_grid(async_session):
    seller = await _user(async_session)
    it = Item(
        name="Blade2",
        description="",
        type=ItemType.weapon,
        slot_type="weapon",
    )
    async_session.add(it)
    await async_session.commit()
    await async_session.refresh(it)

    inst = ItemInstance(
        owner_user_id=seller.id,
        template_item_id=it.id,
        stack_qty=1,
        created_at=datetime.utcnow(),
    )
    async_session.add(inst)
    await async_session.commit()
    await async_session.refresh(inst)

    await InventoryGridService(async_session)._ensure_slots(seller.id)
    slot_res = await async_session.execute(
        select(InventorySlot)
        .where(InventorySlot.user_id == seller.id, InventorySlot.item_instance_id.is_(None))
        .order_by(InventorySlot.slot_index.asc())
        .limit(1)
    )
    slot = slot_res.scalars().first()
    slot.item_instance_id = inst.id
    await async_session.commit()

    svc = AuctionService(async_session)
    auc = await svc.create_auction(
        seller_id=seller.id,
        item_id=it.id,
        start_price=Decimal("15"),
        duration=2,
        quantity=1,
        item_instance_id=int(inst.id),
    )
    assert int(auc.item_instance_id or 0) == int(inst.id)

    slot_after = await async_session.execute(
        select(InventorySlot).where(InventorySlot.user_id == seller.id, InventorySlot.item_instance_id == inst.id)
    )
    assert slot_after.scalars().first() is None

    await svc.cancel_auction(int(auc.id), seller.id)

    slot_back = await async_session.execute(
        select(InventorySlot).where(InventorySlot.user_id == seller.id, InventorySlot.item_instance_id == inst.id)
    )
    assert slot_back.scalars().first() is not None


@pytest.mark.asyncio
async def test_require_free_slot_raises_when_grid_full(async_session):
    from fastapi import HTTPException

    seller = await _user(async_session)
    svc = InventoryGridService(async_session)

    async def _zero(_uid: int) -> int:
        return 0

    svc.count_free_slots = _zero  # type: ignore[method-assign]
    with pytest.raises(HTTPException) as ei:
        await svc.require_free_slot_or_raise(seller.id, context="buyer_receive")
    assert ei.value.status_code == 409
    assert "grid" in str(ei.value.detail).lower() or "inventory" in str(ei.value.detail).lower()


@pytest.mark.asyncio
async def test_auction_out_includes_lot_kind_and_list_title(async_session):
    from app.schemas.auction import AuctionOut
    from app.database.models.models import Auction as AuctionModel
    from app.core.enums import AuctionStatus
    from datetime import timedelta

    seller = await _user(async_session)
    it = Item(
        name="Blade3",
        description="",
        type=ItemType.weapon,
        slot_type="weapon",
    )
    async_session.add(it)
    await async_session.commit()
    await async_session.refresh(it)

    inst = ItemInstance(
        owner_user_id=seller.id,
        template_item_id=it.id,
        stack_qty=1,
        created_at=datetime.utcnow(),
    )
    async_session.add(inst)
    await async_session.commit()
    await async_session.refresh(inst)

    auc = AuctionModel(
        item_id=it.id,
        item_instance_id=inst.id,
        seller_id=seller.id,
        start_price=Decimal("5"),
        current_price=Decimal("5"),
        end_time=datetime.utcnow() + timedelta(hours=1),
        status=AuctionStatus.ACTIVE.value,
        quantity=1,
    )
    async_session.add(auc)
    await async_session.commit()
    await async_session.refresh(auc)

    from sqlalchemy.orm import joinedload
    from sqlalchemy import select
    from app.database.models.models import Auction

    res = await async_session.execute(
        select(Auction)
        .where(Auction.id == auc.id)
        .options(
            joinedload(Auction.item),
            joinedload(Auction.item_instance).joinedload(ItemInstance.template),
        )
    )
    row = res.unique().scalars().first()
    out = AuctionOut.model_validate(row, from_attributes=True)
    assert out.lot_kind == "unique_instance"
    assert "unique" in out.list_title.lower()


@pytest.mark.asyncio
async def test_list_auctions_filters_by_item_auction_kind(async_session):
    from app.services.auction import AuctionService
    from app.services.inventory_grid import InventoryGridService

    seller = await _user(async_session)
    res_item = Item(name="OreChunk", description="", type=ItemType.resource, slot_type="gadget")
    wpn = Item(name="PlasmaGun", description="", type=ItemType.weapon, slot_type="weapon")
    async_session.add_all([res_item, wpn])
    await async_session.commit()
    await async_session.refresh(res_item)
    await async_session.refresh(wpn)

    async_session.add(Stash(user_id=seller.id, item_id=res_item.id, quantity=10))
    await async_session.commit()

    svc = AuctionService(async_session)
    stash_auc = await svc.create_auction(
        seller_id=seller.id,
        item_id=res_item.id,
        start_price=Decimal("1"),
        duration=2,
        quantity=2,
        item_instance_id=None,
    )

    inst = ItemInstance(
        owner_user_id=seller.id,
        template_item_id=wpn.id,
        stack_qty=1,
        created_at=datetime.utcnow(),
    )
    async_session.add(inst)
    await async_session.commit()
    await async_session.refresh(inst)

    await InventoryGridService(async_session)._ensure_slots(seller.id)
    slot_res = await async_session.execute(
        select(InventorySlot)
        .where(InventorySlot.user_id == seller.id, InventorySlot.item_instance_id.is_(None))
        .order_by(InventorySlot.slot_index.asc())
        .limit(1)
    )
    slot = slot_res.scalars().first()
    assert slot is not None
    slot.item_instance_id = inst.id
    await async_session.commit()

    uniq_auc = await svc.create_auction(
        seller_id=seller.id,
        item_id=wpn.id,
        start_price=Decimal("5"),
        duration=2,
        quantity=1,
        item_instance_id=inst.id,
    )

    u = await svc.list_auctions(active_only=True, limit=50, offset=0, item_auction_kind="unique_instance")
    assert uniq_auc.id in {a.id for a in u["items"]}
    assert stash_auc.id not in {a.id for a in u["items"]}

    s = await svc.list_auctions(active_only=True, limit=50, offset=0, item_auction_kind="stash_stack")
    assert stash_auc.id in {a.id for a in s["items"]}
    assert uniq_auc.id not in {a.id for a in s["items"]}

    sr = await svc.list_auctions(
        active_only=True,
        limit=50,
        offset=0,
        item_auction_kind="stash_stack",
        stash_item_type="resource",
    )
    assert stash_auc.id in {a.id for a in sr["items"]}


@pytest.mark.asyncio
async def test_unique_instance_create_persists_buyout_price(async_session):
    from app.services.auction import AuctionService
    from app.services.inventory_grid import InventoryGridService

    seller = await _user(async_session)
    wpn = Item(name="BuyoutBlade", description="", type=ItemType.weapon, slot_type="weapon")
    async_session.add(wpn)
    await async_session.commit()
    await async_session.refresh(wpn)

    inst = ItemInstance(
        owner_user_id=seller.id,
        template_item_id=wpn.id,
        stack_qty=1,
        created_at=datetime.utcnow(),
    )
    async_session.add(inst)
    await async_session.commit()
    await async_session.refresh(inst)

    await InventoryGridService(async_session)._ensure_slots(seller.id)
    slot_res = await async_session.execute(
        select(InventorySlot)
        .where(InventorySlot.user_id == seller.id, InventorySlot.item_instance_id.is_(None))
        .order_by(InventorySlot.slot_index.asc())
        .limit(1)
    )
    slot = slot_res.scalars().first()
    assert slot is not None
    slot.item_instance_id = inst.id
    await async_session.commit()

    svc = AuctionService(async_session)
    auc = await svc.create_auction(
        seller_id=seller.id,
        item_id=wpn.id,
        start_price=Decimal("10"),
        duration=2,
        quantity=1,
        item_instance_id=inst.id,
        buyout_price=Decimal("99"),
    )
    await async_session.refresh(auc)
    assert auc.buyout_price is not None
    assert Decimal(str(auc.buyout_price)) == Decimal("99")
