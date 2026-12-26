"""
Match the two oldest battle queue entries into a tactical BattleRoom (planning phase).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.models.battle import BattleQueueEntry
from app.database.models.battle_room import BattleRoom, BattleRoomStatus

PLANNING_SECONDS = max(30, int(settings.BATTLE_PLANNING_SECONDS))


async def try_match_battle_queue(db: AsyncSession) -> Optional[int]:
    """
    If at least two queue rows from different players exist, remove the two oldest
    and create a BattleRoom in *planning* with rosters set. Returns new room id.
    """
    res = await db.execute(
        select(BattleQueueEntry).order_by(
            BattleQueueEntry.created_at.asc(),
            BattleQueueEntry.id.asc(),
        ).limit(2)
    )
    pair = list(res.scalars().all())
    if len(pair) < 2:
        return None
    a, b = pair[0], pair[1]
    if a.player_id == b.player_id:
        return None

    await db.execute(delete(BattleQueueEntry).where(BattleQueueEntry.id.in_([a.id, b.id])))

    ends = datetime.utcnow() + timedelta(seconds=max(30, PLANNING_SECONDS))
    room = BattleRoom(
        creator_id=a.player_id,
        team_a_ids=[a.player_id],
        team_b_ids=[b.player_id],
        team_a_hero_ids=[a.hero_id],
        team_b_hero_ids=[b.hero_id],
        team_a_directives={},
        team_b_directives={},
        ready_a=[],
        ready_b=[],
        status=BattleRoomStatus.planning,
        planning_ends_at=ends,
    )
    db.add(room)
    await db.flush()
    return int(room.id)
