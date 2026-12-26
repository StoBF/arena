"""Verify existing content and provision exactly two canonical test instances.

No public endpoint, arbitrary ownership INSERT, reward system or template writes.
The explicit guarded development command owns the transaction.
"""
from sqlalchemy import select
from app.core.mvp_equipment import CONTENT_DIGEST, CONTENT_REVISION, GRANT_SOURCE, ITEM_CONTRACTS
from app.database.models.models import Item, ItemInstance, ItemOwnership
from app.database.models.user import User
from app.services.item_ownership import ItemOwnershipService


class EquipmentSetupConflict(ValueError):
    pass


async def verify_existing_templates(session, armor_template_id, artifact_template_id, *, lock=False):
    ids = {"graphite_helmet": int(armor_template_id), "resonance_token": int(artifact_template_id)}
    if min(ids.values()) < 1 or len(set(ids.values())) != 2:
        raise EquipmentSetupConflict("Two distinct positive existing template IDs are required")
    query = select(Item).where(Item.id.in_(ids.values())).order_by(Item.id)
    if lock:
        query = query.with_for_update()
    rows = {row.id: row for row in (await session.scalars(query)).all()}
    result = {}
    for alias, template_id in ids.items():
        row = rows.get(template_id)
        if row is None:
            raise EquipmentSetupConflict(f"Missing existing template for {alias}")
        contract = ITEM_CONTRACTS[alias]
        changed = [key for key, expected in contract.items() if key != "name_prefix"
                   and getattr(getattr(row, key), "value", getattr(row, key)) != expected]
        if not row.name.startswith(contract["name_prefix"]) or not row.name[len(contract["name_prefix"]):]:
            changed.append("name")
        if changed:
            raise EquipmentSetupConflict(f"Conflicting existing definition for {alias}: {','.join(changed)}")
        result[alias] = row
    return result


def _instance_result(alias, row, template, *, created):
    return dict(alias=alias, template_item_id=template.id, template_name=template.name,
        item_instance_id=row.item_instance_id, current_owner_user_id=row.owner_user_id,
        location_type=row.location_type, version=row.version, hero_id=row.hero_id,
        equipment_slot=row.equipment_slot, warehouse_x=row.warehouse_x, warehouse_y=row.warehouse_y,
        created=created)


async def provision_development_equipment(session, user_id, expected_email, armor_template_id, artifact_template_id):
    """Repeat-safe fixed grant under a selected new task account's row lock.

    Provenance survives equip, escrow, consumption and transfer; a retry reports
    the original instances wherever they now are, never grants replacements.
    """
    user = (await session.scalars(select(User).where(User.id == int(user_id)).with_for_update())).first()
    if user is None or user.email != expected_email or not expected_email.startswith("mvp02_") or not expected_email.endswith("@example.com"):
        raise EquipmentSetupConflict("Select the exact new mvp02_ development account and email")
    templates = await verify_existing_templates(session, armor_template_id, artifact_template_id, lock=True)
    reference = f"hm-mvp-02-owned-equipment-v1:user:{user.id}"
    existing = list((await session.scalars(select(ItemOwnership).where(
        ItemOwnership.provenance_snapshot["grant_reference"].as_string() == reference,
    ))).all())
    # The selected User lock serializes grants; reconciliation is read-only.
    # Do not acquire an item lock after User when an equip may hold that item
    # while initializing the account's sparse Warehouse projection.
    if existing and len(existing) != len(templates):
        raise EquipmentSetupConflict("Incomplete or duplicated development grant provenance")
    by_alias = {}
    for row in existing:
        provenance = row.provenance_snapshot
        alias = provenance.get("content_alias")
        template = templates.get(alias)
        instance = await session.get(ItemInstance, row.item_instance_id)
        if (template is None or alias in by_alias or instance is None or instance.stack_qty != 1
            or instance.template_item_id != template.id or instance.owner_user_id != row.owner_user_id
            or provenance != dict(source=GRANT_SOURCE, grant_reference=reference,
                granted_to_user_id=user.id, content_alias=alias, content_digest=CONTENT_DIGEST)):
            raise EquipmentSetupConflict("Conflicting development grant provenance")
        by_alias[alias] = row
    results = []
    for alias, template in templates.items():
        row = by_alias.get(alias)
        created = row is None
        if created:
            transition = await ItemOwnershipService(session).create_reward_item(user.id, template.id,
                quantity=1, provenance=dict(source=GRANT_SOURCE, grant_reference=reference,
                    granted_to_user_id=user.id, content_alias=alias, content_digest=CONTENT_DIGEST))
            row = await ItemOwnershipService(session).get(transition.item_instance_id)
        results.append(_instance_result(alias, row, template, created=created))
    return dict(setup=GRANT_SOURCE, revision=CONTENT_REVISION, content_digest=CONTENT_DIGEST,
        grant_reference=reference, granted_to_user_id=user.id, instances=results)
