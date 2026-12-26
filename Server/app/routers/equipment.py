from fastapi import APIRouter, Depends, HTTPException, Header
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from app.schemas.equipment import EquipmentCreate, EquipmentOut, EquipmentUnequipIn
from app.services.equipment import EquipmentService
from app.database.session import get_session
from app.auth import get_current_user_info
from app.database.models.hero import Hero
from app.database.models.models import Equipment
from app.database.models.models import ItemOwnership
from sqlalchemy import select
from app.services.hero import HeroService
from app.services.item_ownership import ItemOwnershipService, retired_item_api_error
from app.services.item_commands import ItemCommand
from app.schemas.item import SlotType

router = APIRouter(prefix="/equipment", tags=["Equipment"])

def get_equipment_service(db: AsyncSession = Depends(get_session)):
    return EquipmentService(db)


async def _equipment_outputs(db: AsyncSession, rows):
    """Serialize canonical physical state rather than ItemInstanceOut defaults."""
    ids = [int(row.item_instance_id) for row in rows if row.item_instance_id]
    ownership = {}
    if ids:
        ownership = {int(row.item_instance_id): row for row in (await db.scalars(
            select(ItemOwnership).where(ItemOwnership.item_instance_id.in_(ids))
        )).all()}
    result = []
    for row in rows:
        output = EquipmentOut.model_validate(row, from_attributes=True)
        canonical = ownership.get(int(row.item_instance_id or 0))
        if output.item_instance is not None and canonical is not None:
            output.item_instance = output.item_instance.model_copy(update={
                "location_type": str(canonical.location_type), "version": int(canonical.version),
            })
        result.append(output)
    return result

@router.post("/", response_model=EquipmentOut, summary="Equip a concrete item instance to hero", description="Canonical equip requires item_instance_id and expected_version. Template item_id requests are retired.")
async def equip_item(data: EquipmentCreate, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info),
                     intent: str | None = Header(default=None, alias="Idempotency-Key")):
    service = EquipmentService(db)
    if data.item_instance_id is None or data.expected_version is None:
        raise retired_item_api_error(
            "LEGACY_ITEM_ID_EQUIP_RETIRED" if data.item_id is not None else "CANONICAL_ITEM_VERSION_REQUIRED",
            "Physical item mutations require item_instance_id and expected_version; template item_id cannot select an instance.",
            "POST /equipment/ with item_instance_id, expected_version, hero_id and slot",
        )
    actor = current_user["user_id"]
    command = ItemCommand(db, actor, "equip", intent, data.model_dump(mode="json", exclude={"item_id"}))
    async with db.begin():
        prior = await command.prior()
        if prior is not None:
            return prior
        equipment = await service.equip_item_instance(
            hero_id=data.hero_id, user_id=actor, item_instance_id=int(data.item_instance_id),
            slot=data.slot, expected_version=data.expected_version,
            expected_owner_epoch=data.expected_owner_epoch,
            expected_property_revision=data.expected_property_revision,
            expected_template_revision=data.expected_template_revision,
        )
        loaded = await service.get_equipment_by_id(int(equipment.id))
        output = (await _equipment_outputs(db, [loaded]))[0].model_dump(mode="json")
        return await command.save(output, [data.item_instance_id, output["item_instance"]["version"]])

@router.delete("/{equipment_id}", deprecated=True, summary="Retired projection-ID unequip", description="Retired: projection equipment_id cannot provide canonical item identity/version. Use POST /equipment/unequip with item_instance_id and expected_version.")
async def unequip_item(equipment_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    raise retired_item_api_error(
        "LEGACY_EQUIPMENT_ID_UNEQUIP_RETIRED",
        "Projection equipment_id is no longer a physical item identity.",
        "POST /equipment/unequip with item_instance_id and expected_version",
    )


@router.post(
    "/unequip",
    summary="Unequip a concrete item instance",
    description="Canonical unequip requires item_instance_id and expected_version. Supply both warehouse_x and warehouse_y for an exact empty cell, or neither for the first free cell. Occupied destinations are rejected.",
)
async def unequip_by_slot(payload: EquipmentUnequipIn, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info),
                          intent: str | None = Header(default=None, alias="Idempotency-Key")):
    if payload.item_instance_id is None or payload.expected_version is None:
        raise retired_item_api_error(
            "LEGACY_EQUIPMENT_SLOT_UNEQUIP_RETIRED",
            "Physical item mutations require item_instance_id and expected_version.",
            "POST /equipment/unequip with item_instance_id and expected_version",
        )
    if (payload.warehouse_x is None) != (payload.warehouse_y is None):
        raise HTTPException(status_code=422, detail={"code": "INVALID_WAREHOUSE_COORDINATES", "message": "warehouse_x and warehouse_y must be supplied together"})
    actor = current_user["user_id"]
    command = ItemCommand(db, actor, "unequip", intent, payload.model_dump(mode="json", exclude={"hero_id", "slot"}))
    async with db.begin():
        prior = await command.prior()
        if prior is not None:
            return prior
        transition = await ItemOwnershipService(db).unequip_item(
            int(actor), int(payload.item_instance_id), expected_version=int(payload.expected_version),
            x=payload.warehouse_x, y=payload.warehouse_y, expected_owner_epoch=payload.expected_owner_epoch)
        output = {"ok": True, "item_instance_id": transition.item_instance_id, "version": transition.version}
        return await command.save(output, [transition.item_instance_id, transition.version])

@router.get("/", response_model=List[EquipmentOut], summary="Get equipped items for current user", description="Returns a list of all equipped items for all heroes owned by the authenticated user.")
async def list_equipment(db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    hero_service = HeroService(db)
    result = await hero_service.list_heroes(current_user["user_id"])
    hero_ids = [h.id for h in result["items"]]
    service = EquipmentService(db)
    equipment_list = await service.list_equipment(hero_ids)
    return await _equipment_outputs(db, equipment_list)

@router.get("/hero/{hero_id}", response_model=List[EquipmentOut], summary="Get equipped items for a hero", description="Returns a list of all equipped items for a specific hero. Only the owner of the hero can view equipment.")
async def get_hero_equipment(hero_id: int, db: AsyncSession = Depends(get_session), current_user=Depends(get_current_user_info)):
    hero = await db.get(Hero, hero_id)
    if not hero or hero.owner_id != current_user["user_id"]:
        raise HTTPException(403, "Forbidden: You do not own this hero")
    service = EquipmentService(db)
    equipment_list = await service.get_equipment(hero_id)
    return await _equipment_outputs(db, equipment_list)
