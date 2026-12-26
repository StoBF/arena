"""Reusable invariant assertions used by ownership/property tests."""

from sqlalchemy import func, select

from app.database.models.models import ItemLocationState, ItemOwnership


async def assert_item_has_exactly_one_location(session, item_instance_id: int):
    rows = (await session.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == int(item_instance_id)))).scalars().all()
    assert len(rows) == 1, f"item {item_instance_id} has {len(rows)} canonical locations"
    row = rows[0]
    assert row.location_type in {state.value for state in ItemLocationState}
    if row.location_type == ItemLocationState.WAREHOUSE.value:
        assert (row.warehouse_x is None) == (row.warehouse_y is None)
    if row.location_type == ItemLocationState.EQUIPPED.value:
        assert row.hero_id is not None and row.equipment_slot
    return row


async def assert_no_duplicate_grid_cells(session):
    duplicates = (await session.execute(
        select(ItemOwnership.owner_user_id, ItemOwnership.warehouse_x, ItemOwnership.warehouse_y, func.count())
        .where(ItemOwnership.location_type == ItemLocationState.WAREHOUSE.value, ItemOwnership.warehouse_x.is_not(None))
        .group_by(ItemOwnership.owner_user_id, ItemOwnership.warehouse_x, ItemOwnership.warehouse_y)
        .having(func.count() > 1)
    )).all()
    assert not duplicates, duplicates


async def assert_no_duplicate_equipment_slots(session):
    duplicates = (await session.execute(
        select(ItemOwnership.hero_id, ItemOwnership.equipment_slot, func.count())
        .where(ItemOwnership.location_type == ItemLocationState.EQUIPPED.value)
        .group_by(ItemOwnership.hero_id, ItemOwnership.equipment_slot)
        .having(func.count() > 1)
    )).all()
    assert not duplicates, duplicates


async def assert_no_cross_user_equipment(session):
    from app.database.models.hero import Hero
    rows = (await session.execute(
        select(ItemOwnership.item_instance_id)
        .join(Hero, Hero.id == ItemOwnership.hero_id)
        .where(ItemOwnership.location_type == ItemLocationState.EQUIPPED.value, ItemOwnership.owner_user_id != Hero.owner_id)
    )).all()
    assert not rows, rows


async def assert_no_live_item_in_multiple_workflows(session):
    duplicates = (await session.execute(
        select(ItemOwnership.item_instance_id, func.count())
        .where(ItemOwnership.location_type.in_([ItemLocationState.WAREHOUSE.value, ItemLocationState.EQUIPPED.value, ItemLocationState.AUCTION_ESCROW.value, ItemLocationState.CRAFT_RESERVED.value]))
        .group_by(ItemOwnership.item_instance_id)
        .having(func.count() > 1)
    )).all()
    assert not duplicates, duplicates

