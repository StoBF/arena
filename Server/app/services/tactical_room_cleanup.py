from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.battle_room import BattleRoom, BattleRoomStatus, HeroOrder

logger = logging.getLogger(__name__)


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def released_hero_ids(room: BattleRoom) -> List[int]:
    out: List[int] = []
    for raw in list(room.team_a_hero_ids or []) + list(room.team_b_hero_ids or []):
        try:
            out.append(int(raw))
        except (TypeError, ValueError):
            continue
    return out


async def cleanup_room_terminal_state(
    db: AsyncSession,
    room: BattleRoom,
    *,
    final_status: BattleRoomStatus,
    reason: str,
) -> List[int]:
    released = released_hero_ids(room)

    room.team_a_hero_ids = []
    room.team_b_hero_ids = []
    room.ready_a = []
    room.ready_b = []
    room.planning_ends_at = None
    room.status = final_status
    if final_status in (BattleRoomStatus.cancelled, BattleRoomStatus.completed):
        room.finished_at = _utcnow_naive()

    await db.execute(delete(HeroOrder).where(HeroOrder.room_id == room.id))

    logger.info(
        "[ROOM CLEANUP] room_id=%s released_heroes=%s status=%s reason=%s",
        int(room.id),
        released,
        final_status.value,
        reason,
    )
    return released


async def cleanup_stale_tactical_rooms(
    db: AsyncSession,
    *,
    stale_minutes: int,
) -> Dict[str, int]:
    minutes = max(1, int(stale_minutes))
    threshold = _utcnow_naive() - timedelta(minutes=minutes)

    stale_query = select(BattleRoom).where(
        or_(
            and_(
                BattleRoom.status == BattleRoomStatus.planning,
                or_(
                    and_(
                        BattleRoom.planning_ends_at.isnot(None),
                        BattleRoom.planning_ends_at < threshold,
                    ),
                    and_(
                        BattleRoom.planning_ends_at.is_(None),
                        BattleRoom.created_at < threshold,
                    ),
                ),
            ),
            and_(
                BattleRoom.status == BattleRoomStatus.simulating,
                func.coalesce(BattleRoom.started_at, BattleRoom.created_at) < threshold,
            ),
        )
    )

    rows = await db.execute(stale_query)
    rooms = list(rows.scalars().all())
    cleaned = 0

    for room in rooms:
        await cleanup_room_terminal_state(
            db,
            room,
            final_status=BattleRoomStatus.cancelled,
            reason=f"startup_stale_recovery>{minutes}m",
        )
        cleaned += 1

    return {"checked": len(rooms), "cleaned": cleaned}
