"""Consent evidence bound to room membership, not just mutable readiness flags.

No second booking authority: Stage 1's active grants prove the owner and epoch;
the room transaction serializes changes. Never include these private inputs in
a public room notification or in the simulation's identity.
"""
from datetime import timezone

from fastapi import HTTPException
from sqlalchemy import select, text

from app.database.models.battle_room import BattleRoomMode, BattleRoomStatus
from app.database.models.hero import Hero, HeroActivityClaim
from app.services.item_commands import ItemCommand, _digest


def _side(room, uid):
    if uid in (room.team_a_ids or []):
        return "a"
    if uid in (room.team_b_ids or []):
        return "b"
    raise HTTPException(403, "Not in this room")


async def _arena_roster(db, room, *, lock):
    """Match both seat lists, including ABA ownership and claim replacements."""
    roster = []
    ids = list(room.team_a_hero_ids or []) + list(room.team_b_hero_ids or [])
    if len(set(ids)) != len(ids):
        return None
    h, c = Hero, HeroActivityClaim
    if lock and ids:
        await db.execute(select(h.id).where(h.id.in_(ids)).order_by(h.id).with_for_update())
    query = select(c.hero_id, c.owner_id, c.owner_epoch, c.acquired_at).join(h, h.id == c.hero_id).where(
        c.kind == "room", c.operation_id == str(room.id), c.hero_id.in_(ids),
        c.owner_id == h.owner_id, c.owner_epoch == h.owner_epoch,
        h.is_dead.is_(False), h.is_permadead.is_(False), h.is_deleted.is_(False)
    ).order_by(c.hero_id)
    rows = (await db.execute(query.with_for_update(of=c) if lock else query)).all()
    grants = {r.hero_id: r for r in rows}
    for side in ("a", "b"):
        team = list(getattr(room, f"team_{side}_ids") or [])
        seats = []
        for hero in getattr(room, f"team_{side}_hero_ids") or []:
            row = grants.get(hero)
            if row is None or row.owner_id not in team:
                return None
            seats.append([hero, row.owner_id, row.owner_epoch, row.acquired_at.astimezone(timezone.utc).isoformat()])
        roster.append([team, seats])
    return _digest(["arena-roster-v1", room.id, roster])


def _arena_scope(room, uid, roster):
    side = _side(room, uid)
    return _digest([roster, side, uid, getattr(room, f"team_{side}_plan_version")])


async def _last_votes(db, room):
    # Existing immutable actor/action/intent ledger (also used by retention).
    # ORM state_version assigns a strictly increasing revision under the room
    # row lock; the other team's vote does not invalidate this actor's token.
    actors = list(room.team_a_ids or []) + list(room.team_b_ids or [])
    rows = (await db.execute(text("""
        SELECT DISTINCT ON (actor_id) actor_id,response FROM item_operation_receipts
         WHERE actor_id = ANY(:actors) AND action='arena_consent'
           AND response->>'room_id'=:room
         ORDER BY actor_id,(response->>'revision')::bigint DESC
    """), {"actors": actors, "room": str(room.id)})).all()
    return {r.actor_id: r.response for r in rows}


def _token(scope, last):
    return _digest(["arena-vote-v1", scope, last.get("revision", 0)])


async def arena_token(db, room, uid):
    if (room.mode != BattleRoomMode.five_v_five or room.status != BattleRoomStatus.planning
            or db.get_bind().dialect.name != "postgresql"):
        return None
    roster = await _arena_roster(db, room, lock=False)
    if not roster:
        return None
    return _token(_arena_scope(room, uid, roster), (await _last_votes(db, room)).get(uid, {}))


async def accept_arena_vote(db, room, uid, ready, token, intent):
    """Caller holds the room lock; exact replay returns current state without writing."""
    side = _side(room, uid)
    if room.mode != BattleRoomMode.five_v_five:
        raise HTTPException(409, "1v1 starts automatically after hero commitment")
    if ready and len(getattr(room, f"team_{side}_hero_ids") or []) != 5:
        raise HTTPException(400, "Assign 5 hero(es) before ready.")
    if not intent:
        raise HTTPException(409, detail={"code": "CONSENT_INTENT_REQUIRED"})
    receipt = ItemCommand(db, uid, "arena_consent", intent, [room.id, ready, token])
    try:
        if await receipt.prior() is not None:
            return False
    except HTTPException as error:
        if error.status_code == 409:
            raise HTTPException(409, detail={"code":"CONSENT_INTENT_CONFLICT"}) from error
        raise
    if room.status != BattleRoomStatus.planning:
        raise HTTPException(409, detail={"code":"CONSENT_WINDOW_CLOSED"})
    roster = await _arena_roster(db, room, lock=True)
    if not roster:
        raise HTTPException(409, detail={"code":"CONSENT_ROSTER_INVALID"})
    scope = _arena_scope(room, uid, roster)
    fresh = _token(scope, (await _last_votes(db, room)).get(uid, {}))
    if (ready or token is not None) and token != fresh:
        raise HTTPException(409, detail={"code":"READINESS_STALE", "room_id":room.id,
            "state_version":room.state_version, "consent_token":fresh,
            "ready":uid in (getattr(room, f"ready_{side}") or [])})
    flags = list(getattr(room, f"ready_{side}") or [])
    if ready and uid not in flags:
        flags.append(uid)
    if not ready:
        flags = [v for v in flags if v != uid]
    setattr(room, f"ready_{side}", flags)
    # A withdrawal while already unready is a real write, not a no-op.
    room.state_version += 1
    await receipt.save({"room_id":room.id, "ready":ready, "scope":scope, "revision":room.state_version},
                       effect=None, notify=False)
    return True


async def arena_authorized(db, room):
    if room.mode == BattleRoomMode.one_v_one:
        return True
    roster = await _arena_roster(db, room, lock=True)
    if not roster:
        return False
    votes = await _last_votes(db, room)
    for side in ("a", "b"):
        team = getattr(room, f"team_{side}_ids") or []
        if not team or set(team) != set(getattr(room, f"ready_{side}") or []):
            return False
        for uid in team:
            last = votes.get(uid, {})
            if last.get("ready") is not True or last.get("scope") != _arena_scope(room, uid, roster):
                return False
    return True
