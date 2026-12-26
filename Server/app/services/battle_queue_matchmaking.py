"""
Match the two oldest battle queue entries into a tactical BattleRoom (planning phase).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import and_, cast, delete, select, String, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.database.models.battle import BattleQueueEntry
from app.database.models.battle_room import BattleRoom, BattleRoomMode, BattleRoomStatus
from app.services.battle_execution.contract import ExecutionPolicy

PLANNING_SECONDS = max(30, int(settings.BATTLE_PLANNING_SECONDS))


async def lock_battle_queue(db: AsyncSession) -> None:
    """Serialize opt-in matchmaking and cancellation until the caller COMMIT."""
    await db.execute(text("SELECT pg_advisory_xact_lock(72469021, 1)"))


async def cancel_owned_queue(db: AsyncSession, player_id: int, queue_id: int) -> int:
    """Remove only this player's waiting entry; a committed room is untouched."""
    await lock_battle_queue(db)
    removed = await db.execute(delete(BattleQueueEntry).where(
        BattleQueueEntry.player_id == int(player_id),
        BattleQueueEntry.id == int(queue_id)).returning(BattleQueueEntry.id))
    return len(removed.all())


async def _record_assignment(db, entry, room_id):
    """Append the link in the same transaction that consumes this exact ticket.

    Queue submit receipts are immutable, including the first actor's original
    WAITING response. As for cancellation, the queue ID is the command key.
    This receipt is not a wallet posting and creates no separate claim.
    """
    from app.services.wallet import Wallet
    journal = Wallet(db)
    prior, receipt = await journal.receipt(
        entry.player_id, "hero_activity", "queue_assign", str(entry.id),
        entry.id, entry.hero_id, room_id)
    if prior is None:
        await journal.save(receipt, {"queue_id": entry.id, "hero_id": entry.hero_id, "room_id": room_id})


async def queue_operation(db, actor, operation_key):
    """One READ COMMITTED statement, not a race between room and queue polls."""
    from app.database.models.wallet import WalletReceipt
    submit = WalletReceipt
    linked, cancelled = aliased(WalletReceipt), aliased(WalletReceipt)
    queue_id = submit.result["queue_id"].as_integer()
    hero_id = submit.result["hero_id"].as_integer()

    def receipt_for(alias, action):
        return and_(alias.actor_id == actor, alias.command == "hero_activity",
                    alias.action == action, alias.intent_id == cast(queue_id, String))

    row = (await db.execute(
        select(submit.result, BattleQueueEntry.id, linked.result, cancelled.result)
        .select_from(submit)
        .outerjoin(BattleQueueEntry, and_(BattleQueueEntry.id == queue_id,
                   BattleQueueEntry.player_id == actor, BattleQueueEntry.hero_id == hero_id))
        .outerjoin(linked, receipt_for(linked, "queue_assign"))
        .outerjoin(cancelled, receipt_for(cancelled, "queue_cancel"))
        .where(submit.actor_id == actor, submit.command == "hero_activity",
               submit.action == "queue_submit", submit.intent_id == operation_key)
    )).one_or_none()
    if not row:
        # A first POST can still be uncommitted. Do not infer rejection or
        # reveal whether another user has submitted the same key.
        return {"state": "PENDING", "queue_id": None, "hero_id": None}
    original, waiting, assignment, cancellation = row
    result = {"queue_id": original["queue_id"], "hero_id": original["hero_id"]}
    if waiting is not None:
        return dict(result, state="WAITING")
    if cancellation and cancellation.get("cancelled_count") == 1:
        return dict(result, state="CANCELLED")
    if assignment is not None:
        if all(assignment.get(k) == v for k, v in result.items()):
            return dict(result, state="ASSIGNED", room_id=assignment["room_id"])
    elif original.get("matched_room_id") is not None:
        # Pre-link second submitters have explicit room evidence. Never guess
        # a first submitter's room from today's hero, activity or latest match.
        return dict(result, state="ASSIGNED", room_id=original["matched_room_id"])
    return dict(result, state="PENDING")


async def try_match_battle_queue(db: AsyncSession, *, execution_policy: ExecutionPolicy | None = None) -> Optional[int]:
    """
    If at least two queue rows from different players exist, remove the two oldest
    and create a BattleRoom in *planning* with rosters set. Returns new room id.
    """
    enabled = execution_policy is not None and execution_policy.enabled
    if enabled:
        # Shared by opt-in API instances, released only by the caller's commit.
        # FIFO selection/eligibility below is the original matchmaking policy.
        await lock_battle_queue(db)
    selection = (
        select(BattleQueueEntry).order_by(
            BattleQueueEntry.created_at.asc(),
            BattleQueueEntry.id.asc(),
        ).limit(2)
    )
    res = await db.execute(selection.with_for_update() if enabled else selection)
    pair = list(res.scalars().all())
    if len(pair) < 2:
        return None
    a, b = pair[0], pair[1]
    if a.player_id == b.player_id:
        return None

    if enabled:
        from app.services.arena_approach import apply_approach, read_ticket_order
        approaches = [await read_ticket_order(db, entry) for entry in pair]
    await db.execute(delete(BattleQueueEntry).where(BattleQueueEntry.id.in_([a.id, b.id])))

    ends = datetime.utcnow() + timedelta(seconds=max(30, PLANNING_SECONDS))
    room = BattleRoom(
        mode=BattleRoomMode.one_v_one,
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
        planning_ends_at=None if enabled else ends,
    )
    db.add(room)
    await db.flush()
    if enabled:
        from app.services.battle_execution.planning import admit_automatic_duel
        for entry, approach in zip(pair, approaches, strict=True):
            await apply_approach(db, room.id, entry.player_id, [entry.hero_id], approach)
        await db.flush()
        # A bound room with empty ready flags is permanently invisible to
        # the automatic duel sweep. Use the same admission as direct join.
        await admit_automatic_duel(db, room, execution_policy)
        for entry in pair:
            await _record_assignment(db, entry, int(room.id))
    return int(room.id)
