from datetime import datetime
from sqlalchemy.future import select
from fastapi import HTTPException
from sqlalchemy import and_
from sqlalchemy.orm import joinedload, noload
from app.database.models.hero import Hero
from app.database.models.models import Equipment, Stash, Item, SlotType, InventorySlot, ItemInstance, ItemOwnership, ItemLocationState
from app.services.base_service import BaseService
from app.services.hero_operational_state import validate_hero_for_loadout_change
from app.services.inventory_grid import InventoryGridService
from app.services.item_operational_state import validate_item_instance_not_auction_listed
from app.services.item_ownership import ItemOwnershipService, ItemOwnershipError, require_equippable_instance
from app.services.hero_activity import assert_idle, require_owner_epoch

class EquipmentService(BaseService):

    async def equip_item(self, hero_id: int, user_id: int, item_id: int, slot: SlotType):
        """
        Equip item to hero with atomic transaction.
        Handles auto-swap of old equipment atomically.
        """
        # This historical API has no physical proof; keep the isolated
        # aggregate-only SQLite compatibility fixture, never a PostgreSQL writer.
        if self.session.get_bind().dialect.name == "postgresql":
            raise ItemOwnershipError("LEGACY_ITEM_ID_EQUIP_RETIRED", "Provide a physical instance and version", 410)
        # Normalise slot to string for DB column comparisons
        slot_str = slot.value if hasattr(slot, "value") else str(slot)
        async with self._txn():
            hr = await self.session.execute(
                select(Hero)
                .where(Hero.id == hero_id)
                .options(noload(Hero.stats))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            hero = hr.scalars().first()
            if not hero or int(hero.owner_id) != int(user_id):
                raise HTTPException(403, "You do not own this hero")
            await validate_hero_for_loadout_change(self.session, hero)
            # Lock stash entry to check availability
            stash_result = await self.session.execute(
                select(Stash)
                .where(Stash.user_id == user_id, Stash.item_id == item_id)
                .with_for_update()  # Lock stash
            )
            stash_entry = stash_result.scalars().first()
            if not stash_entry or stash_entry.quantity < 1:
                raise HTTPException(400, "Item not in user's stash")
            
            # Validate item properties
            item_result = await self.session.execute(
                select(Item).where(Item.id == item_id)
            )
            item = item_result.scalars().first()
            if not item or item.slot_type != slot_str:
                raise HTTPException(400, "Item cannot be equipped to this slot")
            
            # Check for existing equipment in slot (and lock if exists)
            old_eq_result = await self.session.execute(
                select(Equipment)
                .where(Equipment.hero_id == hero_id, Equipment.slot == slot_str)
                .with_for_update()  # Lock old equipment if exists
            )
            old_eq = old_eq_result.scalars().first()
            
            if old_eq:
                # Auto-swap: remove old equipment, return to stash
                old_item_id = old_eq.item_id
                await self.session.delete(old_eq)
                
                # Add old item back to stash (within transaction)
                old_stash_result = await self.session.execute(
                    select(Stash)
                    .where(Stash.user_id == user_id, Stash.item_id == old_item_id)
                    .with_for_update()  # Lock old stash entry
                )
                old_stash = old_stash_result.scalars().first()
                if old_stash:
                    old_stash.quantity += 1
                else:
                    self.session.add(Stash(user_id=user_id, item_id=old_item_id, quantity=1))
            
            # Reduce new item quantity or remove from stash (within transaction)
            if stash_entry.quantity > 1:
                stash_entry.quantity -= 1
            else:
                await self.session.delete(stash_entry)
            
            # Create new equipment record (within transaction)
            equipment = Equipment(hero_id=hero_id, item_id=item_id, slot=slot_str)
            self.session.add(equipment)
            await self.session.flush()
            # Transaction auto-commits
        
        await self.session.refresh(equipment)
        return equipment

    async def equip_item_instance(self, hero_id: int, user_id: int, item_instance_id: int, slot: SlotType,
                                  expected_version: int | None = None, *, expected_owner_epoch: int | None = None,
                                  expected_property_revision: int | None = None,
                                  expected_template_revision: int | None = None):
        """
        Equip an owned inventory-grid item instance onto a hero.

        Server authoritative:
        - validates instance belongs to user
        - validates instance is currently present in user's inventory grid
        - validates template slot_type matches requested slot
        - removes instance from grid slot and stores on equipment row
        """
        slot_str = slot.value if hasattr(slot, "value") else str(slot)
        if item_instance_id <= 0:
            raise HTTPException(400, "Invalid item_instance_id")
        async with self._txn():
            hr = await self.session.execute(
                select(Hero)
                .where(Hero.id == hero_id)
                .options(noload(Hero.stats))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            hero = hr.scalars().first()
            if not hero or int(hero.owner_id) != int(user_id):
                raise HTTPException(403, "You do not own this hero")
            await validate_hero_for_loadout_change(self.session, hero)

            require_owner_epoch(hero, expected_owner_epoch)
            await assert_idle(self.session, hero_id)
            # Discover both copies under the hero lock. Lock in physical ID
            # order, validate the entire swap before clearing either location.
            old_eq = await self.session.scalar(select(Equipment).where(
                Equipment.hero_id == hero_id, Equipment.slot == slot_str)
                .with_for_update().execution_options(populate_existing=True))
            ids = {int(item_instance_id)}
            if old_eq and old_eq.item_instance_id is not None:
                ids.add(old_eq.item_instance_id)
            custody = ItemOwnershipService(self.session)
            instances = {iid: await custody._locked_instance(iid) for iid in sorted(ids)}
            inst, ownership = instances[int(item_instance_id)]
            if inst.owner_user_id != user_id:
                raise HTTPException(403, "You do not own this item")
            if ownership is not None and ownership.location_type == ItemLocationState.QUARANTINED.value:
                raise HTTPException(status_code=409, detail={"code": "ITEM_QUARANTINED", "message": "This item is quarantined pending ownership conflict resolution."})
            if ownership is not None and ownership.location_type != ItemLocationState.WAREHOUSE.value:
                raise HTTPException(status_code=409, detail={"code": "ITEM_LOCATION_CONFLICT", "message": "Item is not available in the warehouse."})
            if ownership is not None and expected_version is not None and int(ownership.version) != int(expected_version):
                raise HTTPException(409, detail={"code": "STALE_ITEM_VERSION", "message": "The item changed; refresh and retry"})
            await validate_item_instance_not_auction_listed(self.session, item_instance_id)

            template = await self.session.get(Item, inst.template_item_id, with_for_update={"read": True}, populate_existing=True)
            require_equippable_instance(template, inst, slot_str)
            if (inst.property_revision != (expected_property_revision if expected_property_revision is not None else 1)
                    or template.property_revision != (expected_template_revision if expected_template_revision is not None else 1)):
                raise ItemOwnershipError("ITEM_SOURCE_CHANGED", "Refresh changed item properties before equipping")
            if old_eq and old_eq.item_instance_id is not None:
                displaced, old = instances[old_eq.item_instance_id]
                if (old.location_type != "EQUIPPED" or old.hero_id != hero_id
                        or old.equipment_slot != slot_str or displaced.owner_user_id != user_id
                        or displaced.template_item_id != old_eq.item_id):
                    raise ItemOwnershipError("ITEM_CUSTODY_MISMATCH", "Equipped copy changed; refresh the hero")
                prior = await self.session.get(Item, old_eq.item_id, with_for_update={"read": True}, populate_existing=True)
                require_equippable_instance(prior, displaced, slot_str)
            # Ensure slots exist (idempotent) and lock the slot holding this instance
            await InventoryGridService(self.session)._ensure_slots(user_id)
            slot_res = await self.session.execute(
                select(InventorySlot)
                .where(
                    and_(
                        InventorySlot.user_id == user_id,
                        InventorySlot.item_instance_id == item_instance_id,
                    )
                )
                .with_for_update()
            )
            inv_slot = slot_res.scalars().one_or_none()
            if not inv_slot:
                raise HTTPException(400, "Item is not in your inventory grid")
            if (ownership.warehouse_x, ownership.warehouse_y) != custody.slot_to_xy(inv_slot.slot_index):
                raise ItemOwnershipError("ITEM_CUSTODY_MISMATCH", "Refresh the item's warehouse position")
            # Free the incoming cell before returning the old item. Both
            # physical transitions remain in this transaction, including when
            # an occupied Warehouse has no other free cell.
            inv_slot.item_instance_id = None
            # Vacate the canonical cell before returning a displaced item.
            ownership.warehouse_x = ownership.warehouse_y = None
            await self.session.flush()
            if old_eq and old_eq.item_instance_id:
                # Return old instance to first free grid slot
                await self._return_instance_to_grid(user_id, int(old_eq.item_instance_id))
                await self.session.delete(old_eq)
            elif old_eq:
                # Legacy record: no instance id, return to stash
                old_item_id = old_eq.item_id
                await self.session.delete(old_eq)
                old_stash_res = await self.session.execute(
                    select(Stash)
                    .where(Stash.user_id == user_id, Stash.item_id == old_item_id)
                    .with_for_update()
                )
                old_stash = old_stash_res.scalars().first()
                if old_stash:
                    old_stash.quantity += 1
                else:
                    self.session.add(Stash(user_id=user_id, item_id=old_item_id, quantity=1))

            # SQLAlchemy otherwise inserts the replacement before deleting the
            # old projection, violating the existing unique hero/slot key.
            if old_eq:
                await self.session.flush()

            equipment = Equipment(
                hero_id=hero_id,
                item_id=int(inst.template_item_id),
                item_instance_id=int(inst.id),
                slot=slot_str,
            )
            self.session.add(equipment)
            await self.session.flush()
            await custody._transition(ownership, ItemLocationState.EQUIPPED.value,
                                      hero_id=int(hero_id), equipment_slot=slot_str)

        return equipment

    async def _return_instance_to_grid(self, user_id: int, item_instance_id: int) -> None:
        # One canonical helper updates both the state row and the legacy grid
        # projection atomically.
        await InventoryGridService(self.session).place_instance_in_first_free_slot(user_id, item_instance_id)

    async def unequip_item(self, hero_id: int, user_id: int, slot: SlotType):
        """
        Unequip item from hero with atomic transaction.
        Ensures equipment and stash stay synchronized.
        """
        if self.session.get_bind().dialect.name == "postgresql":
            raise ItemOwnershipError("LEGACY_EQUIPMENT_SLOT_UNEQUIP_RETIRED", "Provide a physical instance and version", 410)
        slot_str = slot.value if hasattr(slot, "value") else str(slot)
        async with self._txn():
            hr = await self.session.execute(
                select(Hero)
                .where(Hero.id == hero_id)
                .options(noload(Hero.stats))
                .with_for_update()
            )
            hero = hr.scalars().first()
            if not hero or int(hero.owner_id) != int(user_id):
                raise HTTPException(403, "You do not own this hero")
            await validate_hero_for_loadout_change(self.session, hero)
            # Lock equipment for the slot (if exists)
            equipment_result = await self.session.execute(
                select(Equipment)
                .where(Equipment.hero_id == hero_id, Equipment.slot == slot_str)
                .with_for_update()  # Lock equipment
            )
            equipment = equipment_result.scalars().first()
            if not equipment:
                raise HTTPException(404, "Nothing to unequip in this slot")
            
            item_id = equipment.item_id
            
            # Delete equipment (within transaction)
            await self.session.delete(equipment)
            
            # Return item to stash (within transaction)
            stash_result = await self.session.execute(
                select(Stash)
                .where(Stash.user_id == user_id, Stash.item_id == item_id)
                .with_for_update()  # Lock stash
            )
            stash_entry = stash_result.scalars().first()
            if stash_entry:
                stash_entry.quantity += 1
            else:
                self.session.add(Stash(user_id=user_id, item_id=item_id, quantity=1))
            # Transaction auto-commits
        
        return True

    async def unequip_item_to_grid(self, hero_id: int, user_id: int, slot: SlotType) -> bool:
        """
        Unequip from hero slot.
        - If equipment row has item_instance_id: return that instance to inventory grid.
        - Else fall back to legacy stash return using item_id.
        """
        slot_str = slot.value if hasattr(slot, "value") else str(slot)
        async with self._txn():
            hr = await self.session.execute(
                select(Hero)
                .where(Hero.id == hero_id)
                .options(noload(Hero.stats))
                .with_for_update()
            )
            hero = hr.scalars().first()
            if not hero or int(hero.owner_id) != int(user_id):
                raise HTTPException(403, "You do not own this hero")
            await validate_hero_for_loadout_change(self.session, hero)
            eq_res = await self.session.execute(
                select(Equipment)
                .where(Equipment.hero_id == hero_id, Equipment.slot == slot_str)
                .with_for_update()
            )
            equipment = eq_res.scalars().first()
            if not equipment:
                raise HTTPException(404, "Nothing to unequip in this slot")

            if equipment.item_instance_id:
                iid = int(equipment.item_instance_id)
                # Defensive: equipment rows may reference a missing instance (older data / partial deletes).
                inst_res = await self.session.execute(
                    select(ItemInstance)
                    .where(ItemInstance.id == iid)
                    .options(noload(ItemInstance.template))
                    .with_for_update()
                )
                inst = inst_res.scalars().first()
                if inst and int(inst.owner_user_id) == int(user_id):
                    await self.session.delete(equipment)
                    await self._return_instance_to_grid(user_id, iid)
                    return True
                raise ItemOwnershipError("ITEM_CUSTODY_MISMATCH", "Cannot return an unverified physical item")

            # Legacy record
            item_id = int(equipment.item_id or 0)
            await self.session.delete(equipment)
            stash_result = await self.session.execute(
                select(Stash)
                .where(Stash.user_id == user_id, Stash.item_id == item_id)
                .with_for_update()
            )
            stash_entry = stash_result.scalars().first()
            if stash_entry:
                stash_entry.quantity += 1
            else:
                self.session.add(Stash(user_id=user_id, item_id=item_id, quantity=1))
            return True

    async def get_equipment(self, hero_id: int):
        result = await self.session.execute(
            select(Equipment)
            .where(Equipment.hero_id == hero_id)
            .options(
                joinedload(Equipment.item),
                joinedload(Equipment.item_instance).joinedload(ItemInstance.template),
            )
        )
        return result.scalars().all()

    async def list_equipment(self, hero_ids: list):
        result = await self.session.execute(
            select(Equipment)
            .where(Equipment.hero_id.in_(hero_ids))
            .options(
                joinedload(Equipment.item),
                joinedload(Equipment.item_instance).joinedload(ItemInstance.template),
            )
        )
        return result.scalars().all()

    async def get_equipment_by_id(self, equipment_id: int):
        result = await self.session.execute(
            select(Equipment)
            .where(Equipment.id == equipment_id)
            .options(
                joinedload(Equipment.item),
                joinedload(Equipment.item_instance).joinedload(ItemInstance.template),
            )
        )
        return result.scalars().first()

    async def strip_entire_loadout_to_owner(self, hero_id: int, user_id: int) -> None:
        """
        Soft-delete path: return all equipment to stash or inventory grid so instances
        are not left referenced by a deleted hero.
        Caller must already have validated hero deletion (queue/battle/auction, etc.).
        """
        hr = await self.session.execute(
            select(Hero)
            .where(Hero.id == hero_id)
            .options(noload(Hero.stats))
            .with_for_update()
        )
        hero = hr.scalars().first()
        if not hero or int(hero.owner_id) != int(user_id):
            raise HTTPException(403, "You do not own this hero")

        eq_res = await self.session.execute(
            select(Equipment)
            .where(Equipment.hero_id == hero_id)
            .order_by(Equipment.id.asc())
            .with_for_update()
        )
        rows = list(eq_res.scalars().all())
        await assert_idle(self.session, hero_id)
        for equipment in sorted(rows, key=lambda row: row.item_instance_id or 0):
            if equipment.item_instance_id:
                iid = int(equipment.item_instance_id)
                inst, loc = await ItemOwnershipService(self.session)._locked_instance(iid)
                if (inst.owner_user_id != user_id or inst.template_item_id != equipment.item_id
                        or loc.location_type != "EQUIPPED" or loc.hero_id != hero_id
                        or loc.equipment_slot != equipment.slot):
                    raise ItemOwnershipError("ITEM_CUSTODY_MISMATCH", "Cannot return an unverified physical item")
                await self.session.delete(equipment)
                await InventoryGridService(self.session).place_instance_in_first_free_slot(
                    user_id, iid, allow_overflow=True)
            else:
                item_id = int(equipment.item_id or 0)
                await self.session.delete(equipment)
                stash_result = await self.session.execute(
                    select(Stash)
                    .where(Stash.user_id == user_id, Stash.item_id == item_id)
                    .with_for_update()
                )
                stash_entry = stash_result.scalars().first()
                if stash_entry:
                    stash_entry.quantity += 1
                else:
                    self.session.add(Stash(user_id=user_id, item_id=item_id, quantity=1))
