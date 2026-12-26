"""Real service/SQL projection regression on an owned SQLite unit fixture.

This verifies item/cell persistence, not PostgreSQL locking or concurrency.
Run with unittest to avoid the shared PostgreSQL integration-test fixture.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database.base import Base
import app.database.models  # Register the actual model relationships.
from app.database.models.craft import CraftInputReservation, CraftOutbox, CraftQueue, CraftRecipe, CraftRecipeResource
from app.database.models.models import InventorySlot, Item, ItemInstance, ItemOwnership
from app.database.models.resource import GameResource
from app.database.models.user import User
from app.services.craft import CraftService
from app.services.inventory_grid import InventoryGridService
from app.services.item_ownership import ItemOwnershipError, ItemOwnershipService


class SparseCraftWarehouseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        scratch = Path(__file__).resolve().parents[1] / "test-results"
        scratch.mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix="craft-sparse-unit-", dir=scratch)
        self.addCleanup(self.temporary.cleanup)
        database = Path(self.temporary.name) / "sparse_warehouse_test.sqlite"
        self.engine = create_async_engine("sqlite+aiosqlite:///" + database.as_posix())
        self.addAsyncCleanup(self.engine.dispose)
        # Use the actual tables relevant to this projection regression; unrelated
        # PostgreSQL-only DDL is outside this SQLite service test's scope.
        models = (User, Item, ItemInstance, InventorySlot, ItemOwnership, GameResource,
                  CraftRecipe, CraftRecipeResource, CraftQueue, CraftInputReservation, CraftOutbox)
        async with self.engine.begin() as connection:
            await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[model.__table__ for model in models]))
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def _start_sparse_craft(self, db, quantity=2):
        user = User(username="sparse_fixture", email="sparse_fixture@example.invalid")
        material = Item(name="Distinct craft material", type="material", slot_type="artifact")
        output = Item(name="Distinct crafted output", type="artifact", slot_type="artifact")
        boots = Item(name="Stationary boots", type="equipment", slot_type="boots")
        resource = GameResource(code="sparse_fixture", name="Sparse resource", category="basic")
        db.add_all([user, material, output, boots, resource])
        await db.flush()
        recipe = CraftRecipe(name="Sparse cancellation recipe", item_type="artifact", grade=1,
                             craft_time_sec=100, result_item_id=output.id)
        db.add(recipe)
        await db.flush()
        db.add(CraftRecipeResource(recipe_id=recipe.id, resource_id=resource.id,
                                  item_template_id=material.id, quantity=quantity, type="physical"))
        grant = await ItemOwnershipService(db).create_reward_item(user.id, material.id, quantity=5)
        stationary = ItemInstance(owner_user_id=user.id, template_item_id=boots.id, stack_qty=1)
        db.add(stationary)
        await db.flush()
        db.add_all([
            ItemOwnership(item_instance_id=stationary.id, owner_user_id=user.id, location_type="WAREHOUSE",
                          warehouse_x=3, warehouse_y=4, version=7),
            InventorySlot(user_id=user.id, slot_index=23, item_instance_id=stationary.id),
        ])
        await db.commit()
        user_id, original_id, stationary_id = user.id, grant.item_instance_id, stationary.id
        self.assertEqual(await db.scalar(select(func.count()).select_from(InventorySlot)), 2)
        job = await CraftService(db).start_craft(user_id, recipe.id,
            [{"item_instance_id": original_id, "expected_version": 1, "quantity": quantity}], operation_key="sparse-start")
        await db.commit()
        reservation = await db.scalar(select(CraftInputReservation).where(CraftInputReservation.craft_job_id == job.id))
        return user_id, original_id, stationary_id, reservation.reserved_item_instance_id, job.id

    async def test_cancelled_split_input_remains_visible_and_persists_in_sparse_grid(self):
        async with self.sessions() as db:
            user_id, original_id, stationary_id, returned_id, job_id = await self._start_sparse_craft(db)
            service = CraftService(db)
            await service.cancel_craft(user_id, job_id, operation_key="sparse-cancel")
            await db.commit()
            returned = await db.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == returned_id))
            self.assertEqual((returned.location_type, returned.warehouse_x, returned.warehouse_y, returned.version),
                             ("WAREHOUSE", 1, 0, 2))
            grid = await InventoryGridService(db).get_grid(user_id)
            await db.commit()
            cells = {row.slot_index: row.item_instance_id for row in grid}
            self.assertEqual(len(cells), 100)
            self.assertEqual(cells[0], original_id)
            self.assertEqual(cells[1], returned_id, "Cancelled split material disappeared from its canonical Warehouse cell")
            self.assertEqual(cells[23], stationary_id)
            self.assertTrue(all(cells[index] is None for index in range(2, 23)))
            # A lost cancellation acknowledgment is safe to retry: no extra
            # quantity, version change, cell move or cancellation event.
            await service.cancel_craft(user_id, job_id, operation_key="sparse-cancel")
            await db.commit()
            self.assertEqual(await db.scalar(select(func.count()).select_from(CraftOutbox).where(
                CraftOutbox.craft_job_id == job_id, CraftOutbox.event_type == "CRAFT_CANCELLED")), 1)

        # Fresh session models a refresh/reconnect without an ORM identity map.
        async with self.sessions() as db:
            grid = await InventoryGridService(db).get_grid(user_id)
            cells = {row.slot_index: row.item_instance_id for row in grid}
            self.assertEqual((cells[0], cells[1], cells[23]), (original_id, returned_id, stationary_id))
            instances = (await db.scalars(select(ItemInstance).where(ItemInstance.id.in_([original_id, returned_id])))).all()
            self.assertEqual({row.id: row.stack_qty for row in instances}, {original_id: 3, returned_id: 2})
            owners = (await db.scalars(select(ItemOwnership).where(ItemOwnership.item_instance_id.in_([
                original_id, returned_id, stationary_id])))).all()
            self.assertEqual({row.item_instance_id: row.version for row in owners},
                             {original_id: 2, returned_id: 2, stationary_id: 7})

    async def test_cancelled_full_input_reuses_original_cell_without_shifting_other_items(self):
        async with self.sessions() as db:
            user_id, original_id, stationary_id, returned_id, job_id = await self._start_sparse_craft(db, quantity=5)
            self.assertEqual(returned_id, original_id)
            await CraftService(db).cancel_craft(user_id, job_id, operation_key="cancel-full")
            await db.commit()
        async with self.sessions() as db:
            grid = await InventoryGridService(db).get_grid(user_id)
            cells = {row.slot_index: row.item_instance_id for row in grid}
            self.assertEqual((len(cells), cells[0], cells[23]), (100, original_id, stationary_id))
            self.assertTrue(all(cells[index] is None for index in range(1, 23)))
            owner = await db.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == original_id))
            self.assertEqual((owner.location_type, owner.warehouse_x, owner.warehouse_y, owner.version), ("WAREHOUSE", 0, 0, 3))
            self.assertEqual((await db.get(ItemInstance, original_id)).stack_qty, 5)
            self.assertEqual((await db.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == stationary_id))).version, 7)

    async def test_occupied_legacy_projection_rejects_cancel_and_rolls_back_whole_transition(self):
        async with self.sessions() as db:
            user_id, original_id, stationary_id, returned_id, job_id = await self._start_sparse_craft(db)
            source = await db.get(ItemInstance, original_id)
            # A pre-canonical legacy instance is still a real visible occupant.
            collision = ItemInstance(owner_user_id=user_id, template_item_id=source.template_item_id, stack_qty=9)
            db.add(collision)
            await db.flush()
            collision_id = collision.id
            db.add(InventorySlot(user_id=user_id, slot_index=1, item_instance_id=collision_id))
            await db.commit()
            with self.assertRaises(ItemOwnershipError) as raised:
                await CraftService(db).cancel_craft(user_id, job_id, operation_key="collision-cancel")
            self.assertEqual(raised.exception.code, "WAREHOUSE_CELL_OCCUPIED")
        async with self.sessions() as db:
            owner = await db.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == returned_id))
            self.assertEqual((owner.location_type, owner.craft_job_id, owner.version), ("CRAFT_RESERVED", job_id, 1))
            self.assertIsNone(owner.warehouse_x)
            self.assertIsNone(owner.warehouse_y)
            self.assertEqual((await db.get(CraftQueue, job_id)).status, "IN_PROGRESS")
            self.assertEqual((await db.scalar(select(CraftInputReservation).where(CraftInputReservation.craft_job_id == job_id))).state,
                             "RESERVED")
            self.assertEqual(await db.scalar(select(func.count()).select_from(CraftOutbox).where(
                CraftOutbox.craft_job_id == job_id, CraftOutbox.event_type == "CRAFT_CANCELLED")), 0)
            cells = {row.slot_index: row.item_instance_id for row in (await db.scalars(select(InventorySlot))).all()}
            self.assertEqual(cells, {0: original_id, 1: collision_id, 23: stationary_id})
            self.assertEqual((await db.get(ItemInstance, collision_id)).stack_qty, 9)


if __name__ == "__main__":
    unittest.main()
