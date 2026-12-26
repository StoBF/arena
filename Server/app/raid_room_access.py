"""Read-only canonical room membership shared by history and presentation.

The immutable lock binds accounts at commitment. Current hero ownership never
confers access to an earlier encounter and advertising never changes a Raid.
"""
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import select

from app.database.models.raid_canonical import RaidRoomLockSnapshot, RaidRoomParticipant
from app.database.models.user import User


async def canonical_room_principal(db, room, user):
    try:
        uid = int((user or {}).get("user_id", (user or {}).get("id")))
    except (ValueError, TypeError):
        raise HTTPException(403, detail={"code": "RAID_ROOM_PRIVATE"})
    account = await db.scalar(select(User).where(User.id == uid).execution_options(populate_existing=True))
    if account is None or not account.is_active:
        raise HTTPException(403, detail={"code": "RAID_ROOM_PRIVATE"})
    lock = await db.scalar(select(RaidRoomLockSnapshot).where(RaidRoomLockSnapshot.room_id == room.id))
    if lock is not None:
        snapshot = lock.snapshot_json
        valid = isinstance(snapshot, dict) and snapshot.get("room_id") == room.id and snapshot.get("incarnation_id") == room.incarnation_id
        if valid:
            expected = hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
            valid = expected == lock.snapshot_checksum and isinstance(snapshot.get("participants"), list)
        if not valid:
            raise HTTPException(409, detail={"code": "RAID_HISTORY_IDENTITY_INVALID"})
        member = any(isinstance(entry, dict) and type(entry.get("user_id")) is int and entry["user_id"] == uid
            for entry in snapshot["participants"])
        return {"user_id": uid, "role": account.role, "participant": member, "committed": True}
    state = str(getattr(room.state, "value", room.state))
    if state not in {"PREPARING", "CANCELLED", "EXPIRED"}:
        raise HTTPException(409, detail={"code": "RAID_HISTORY_IDENTITY_INVALID"})
    participant = await db.scalar(select(RaidRoomParticipant.id).where(
        RaidRoomParticipant.room_id == room.id, RaidRoomParticipant.user_id == uid,
        RaidRoomParticipant.participant_state.in_(("ACTIVE", "DISCONNECTED"))))
    return {"user_id": uid, "role": account.role,
        "participant": participant is not None or room.creator_user_id == uid, "committed": False}
