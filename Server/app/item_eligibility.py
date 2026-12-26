"""Physical eligibility shared by the warehouse and headless combat worker.

Successful read-only checks must not load the HTTP and inventory command stack
while holding the job row. Failures still use the original public exception.
"""
from app.database.models.models import Item, ItemInstance, SlotType


def item_error(code: str, message: str, status_code: int = 409):
    from app.services.item_ownership import ItemOwnershipError
    return ItemOwnershipError(code, message, status_code)


def require_equippable_item_type(template: Item) -> None:
    """A legacy slot on a material does not make that material equipment."""
    item_type = str(getattr(template.type, "value", template.type))
    if item_type not in {"equipment", "artifact", "weapon", "armor", "helmet"}:
        raise item_error(
            "ITEM_TYPE_NOT_EQUIPPABLE", "Resources, materials and consumables cannot be equipped.", 422
        )


def require_equippable_instance(template: Item | None, instance: ItemInstance, slot: str) -> None:
    if template is None or template.id != instance.template_item_id:
        raise item_error("ITEM_SOURCE_CHANGED", "Refresh the physical item and template")
    require_equippable_item_type(template)
    if instance.stack_qty != 1:
        raise item_error("ITEM_QUANTITY_NOT_EQUIPPABLE", "Only one physical copy can be equipped", 422)
    if slot not in SlotType._value2member_map_ or template.slot_type != slot:
        raise item_error("ITEM_SLOT_INCOMPATIBLE", "Item cannot be equipped in that slot", 422)
