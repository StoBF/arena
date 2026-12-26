"""Translate two public Arena choices into ordinary, persisted hero orders.

The queue and the room have different lifetimes. A queue preference belongs to
one ticket, not an account's next hero, and is consumed in the queue->room
transaction. An existing order is never changed by a delayed duplicate join.
"""
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import select, text

from app.database.models.battle_room import HeroOrder, HeroStance
from app.services.item_commands import ItemCommand

ArenaApproach = Literal["pressure", "protect"]
STANCE = {"pressure": HeroStance.attack, "protect": HeroStance.defense}


def require_supported(approach: ArenaApproach | None, execution_enabled: bool):
    if approach is None:
        return
    from app.services.arena_policy import is_selected
    if approach not in STANCE or not execution_enabled or not is_selected():
        raise HTTPException(409, detail={"code": "ARENA_APPROACH_UNAVAILABLE"})


def ticket_key(entry):
    return f"{entry.id}:{entry.hero_id}:{entry.created_at.isoformat()}"


async def save_ticket_order(db, entry, approach):
    if approach is None:
        return
    # The unique inserted ticket and the matchmaking advisory lock are held
    # until commit. No outbox, balance change, or separate booking authority.
    cmd = ItemCommand(db, entry.player_id, "arena_queue_order", ticket_key(entry), [entry.hero_id, approach])
    await cmd.save({"approach": approach}, effect=None, notify=False)


async def read_ticket_order(db, entry):
    row = await db.scalar(text("""
        SELECT response->>'approach' FROM item_operation_receipts
         WHERE actor_id=:actor AND action='arena_queue_order' AND intent_id=:ticket
    """), {"actor": entry.player_id, "ticket": ticket_key(entry)})
    if row is not None and row not in STANCE:
        raise HTTPException(409, detail={"code": "ARENA_QUEUE_ORDER_INVALID"})
    return row


async def apply_approach(db, room_id, user_id, hero_ids, approach, *, replace=False):
    """Call only for the already validated own roster under the room lock."""
    if approach is None or not hero_ids:
        return False
    current = {}
    if replace:
        rows = await db.scalars(select(HeroOrder).where(
            HeroOrder.room_id == room_id, HeroOrder.hero_id.in_(hero_ids)))
        current = {order.hero_id: order for order in rows}
    changed = False
    for hid in hero_ids:
        order = current.get(hid)
        if order is None:
            order = HeroOrder(room_id=room_id, user_id=user_id, hero_id=hid, primary_action="basic_attack")
            db.add(order)
        elif order.user_id != user_id:
            raise HTTPException(409, detail={"code": "ARENA_ORDER_OWNER_CONFLICT"})
        if order.stance != STANCE[approach]:
            order.stance = STANCE[approach]
            changed = True
    return changed
