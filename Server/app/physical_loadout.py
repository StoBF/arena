"""Private, immutable physical evidence beside (not inside) the replay/seed.

Lock order: all hero rows, equipment, instances and ownership by instance ID,
then referenced templates. Never trust a client-supplied aggregate or a matching
template to prove which copy was committed. The caller owns the transaction.
"""
from sqlalchemy import select, text
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.database.models.hero import Hero
from app.database.models.models import Equipment, Item, ItemInstance, ItemOwnership
from app.services.item_eligibility import item_error, require_equippable_instance


def _changed():
    return item_error("ITEM_SOURCE_CHANGED", "The committed physical loadout changed; refresh the roster.")


async def _locked_heroes(session, ids):
    ordered = sorted(set(map(int, ids)))
    # Read scalar columns: refreshing a loaded Hero with noload("*") would
    # silently discard the same transaction's roster relationships.
    heroes = (await session.execute(
        select(Hero.id, Hero.owner_id, Hero.owner_epoch, Hero.life_version)
        .where(Hero.id.in_(ordered)).order_by(Hero.id).with_for_update(of=Hero)
    )).all()
    if [h.id for h in heroes] != ordered:
        raise _changed()
    return heroes


async def _items(session, owners):
    gear = list((await session.scalars(
        select(Equipment).where(Equipment.hero_id.in_(owners))
        .order_by(Equipment.hero_id, Equipment.slot).with_for_update()
        .execution_options(populate_existing=True)
    )).all())
    result = {hero: [] for hero in owners}
    if not gear:
        return result
    ids = [row.item_instance_id for row in gear]
    if None in ids or len(ids) != len(set(ids)):
        raise item_error("ITEM_SOURCE_AMBIGUOUS", "Equipment requires a unique, physical item instance.")
    # Do not rely on the join planner for the order of row locks.
    instances = {v.id: v for v in (await session.scalars(
        select(ItemInstance).where(ItemInstance.id.in_(ids)).order_by(ItemInstance.id)
        .with_for_update().execution_options(populate_existing=True))).all()}
    locations = {v.item_instance_id: v for v in (await session.scalars(
        select(ItemOwnership).where(ItemOwnership.item_instance_id.in_(ids))
        .order_by(ItemOwnership.item_instance_id).with_for_update()
        .execution_options(populate_existing=True))).all()}
    templates = {v.id: v for v in (await session.scalars(
        select(Item).where(Item.id.in_([r.item_id for r in gear])).order_by(Item.id)
        .with_for_update(read=True).execution_options(populate_existing=True))).all()}
    for eq in gear:
        inst, loc = instances.get(eq.item_instance_id), locations.get(eq.item_instance_id)
        if (inst is None or loc is None or eq.item_id != inst.template_item_id
                or loc.location_type != "EQUIPPED" or loc.hero_id != eq.hero_id
                or loc.equipment_slot != eq.slot or loc.owner_user_id != owners[eq.hero_id]
                or inst.owner_user_id != loc.owner_user_id):
            raise _changed()
        template = templates.get(eq.item_id)
        require_equippable_instance(template, inst, eq.slot)
        result[eq.hero_id].append({
            "slot": eq.slot, "item_instance_id": inst.id, "template_item_id": eq.item_id,
            "ownership_version": loc.version, "owner_user_id": loc.owner_user_id,
            "property_revision": inst.property_revision, "template_revision": template.property_revision,
            "quantity": inst.stack_qty,
        })
    return result


async def lock_loadouts(session, owners):
    heroes = await _locked_heroes(session, owners)
    if {h.id: h.owner_id for h in heroes} != owners:
        raise _changed()
    return await _items(session, owners)


async def verify_loadouts(session, owners, expected):
    if await lock_loadouts(session, owners) != expected:
        raise _changed()


async def capture_sources(session, hero_ids):
    heroes = await _locked_heroes(session, hero_ids)
    equipment = await _items(session, {h.id: h.owner_id for h in heroes})
    return [{"hero_id": h.id, "owner_id": h.owner_id, "owner_epoch": h.owner_epoch,
             "life_version": h.life_version, "items": equipment[h.id]} for h in heroes]


async def verify_sources(session, frozen):
    if not frozen or await capture_sources(session, [s["hero_id"] for s in frozen]) != frozen:
        raise _changed()


def raid_battle_identity(linkage_id, snapshot_checksum):
    from uuid import uuid5, NAMESPACE_URL
    return str(uuid5(NAMESPACE_URL, f"raid-combat-v2:{linkage_id}:{snapshot_checksum}"))


async def verify_execution_sources(session, payload):
    """Old detached simulations are not a grant of newly discovered ownership."""
    from app.services.battle_execution.contract import ExecutionError
    frozen = payload.get("physical_sources")
    if frozen is None:
        # Historically admitted work did not capture authority; never fill it in
        # on delivery. Synthetic jobs without a player reservation have no gear.
        if payload.get("reservation") is not None:
            raise ExecutionError("EXECUTION_RESERVATION_MISMATCH", "Missing physical authority")
        return
    try:
        from app.services.combat_v2.profile_binding import physical_only
        await verify_sources(session, physical_only(frozen))
        reservation = payload.get("reservation")
        for source in frozen:
            expected_kind = "room" if reservation else "raid"
            claim = (await session.execute(text("""
                SELECT operation_id FROM hero_activity_claims
                 WHERE hero_id=:hero AND owner_id=:actor AND owner_epoch=:epoch AND kind=:kind
                 FOR UPDATE
            """), dict(hero=source["hero_id"], actor=source["owner_id"],
                       epoch=source["owner_epoch"], kind=expected_kind))).first()
            if claim is None or (reservation and claim.operation_id != str(reservation["room_id"])):
                raise _changed()
            if not reservation:
                # The same unchanged roster may enter another room later.
                # Equal equipment alone is not consent for the earlier battle.
                from app.database.models.raid_canonical import RaidCombatLinkage, RaidRoomLockSnapshot
                stored = (await session.execute(select(
                    RaidRoomLockSnapshot.physical_sources, RaidRoomLockSnapshot.snapshot_checksum,
                    RaidCombatLinkage.id,
                ).join(RaidCombatLinkage, RaidCombatLinkage.room_id == RaidRoomLockSnapshot.room_id)
                  .where(RaidRoomLockSnapshot.room_id == claim.operation_id))).one_or_none()
                if (not stored or stored.physical_sources != frozen
                        or raid_battle_identity(stored.id, stored.snapshot_checksum) != payload.get("battle_uuid")):
                    raise _changed()
    except StarletteHTTPException as exc:
        from app.services.item_ownership import ItemOwnershipError
        if not isinstance(exc, ItemOwnershipError):
            raise
        raise ExecutionError("EXECUTION_RESERVATION_MISMATCH", exc.code) from exc
