"""
Server-side hero operational state: queue, tactical rooms, and unified validation.

Used to enforce mutually exclusive states (auction vs combat pipeline vs soft-delete).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Set

from fastapi import HTTPException
from sqlalchemy import select, or_, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.battle import BattleQueueEntry
from app.database.models.battle_room import BattleRoom, BattleRoomStatus
from app.database.models.hero import Hero
from app.database.models.raid_canonical import RaidHeroReservation
from app.services.hero_activity import assert_idle

# Rooms that tie a hero to the tactical pipeline (not yet resolved).
ACTIVE_BATTLE_ROOM_STATUSES: Set[BattleRoomStatus] = {
    BattleRoomStatus.waiting,
    BattleRoomStatus.planning,
    BattleRoomStatus.simulating,
}


@dataclass(frozen=True)
class HeroOperationalSnapshot:
    """Cheap snapshot for eligibility checks (derive-on-read, no persistence)."""

    in_queue: bool
    queue_entry_id: Optional[int]
    active_room_id: Optional[int]
    active_room_status: Optional[str]
    active_raid_room_id: Optional[str] = None


def _hero_ids_in_room(room: BattleRoom) -> list[int]:
    out: list[int] = []
    for raw in list(room.team_a_hero_ids or []) + list(room.team_b_hero_ids or []):
        try:
            out.append(int(raw))
        except (TypeError, ValueError):
            continue
    return out


async def fetch_hero_operational_snapshot(
    session: AsyncSession,
    hero_id: int,
    *,
    room_scan_limit: int = 1200,
) -> HeroOperationalSnapshot:
    """Detect queue membership and first active tactical room containing the hero."""
    raid_room_id = await session.scalar(select(RaidHeroReservation.room_id).where(
        RaidHeroReservation.hero_id == hero_id,
        RaidHeroReservation.state.in_(("PREPARING", "LOCKED", "READY_COUNTDOWN", "STARTING", "RUNNING")),
    ).limit(1))
    qe = await session.execute(
        select(BattleQueueEntry).where(BattleQueueEntry.hero_id == hero_id)
    )
    row = qe.scalars().first()
    in_q = row is not None
    qid = int(row.id) if row else None

    # Bind native enum columns with Python enum members (driver-safe vs raw strings).
    res = await session.execute(
        select(BattleRoom)
        .where(BattleRoom.status.in_(tuple(ACTIVE_BATTLE_ROOM_STATUSES)))
        .order_by(BattleRoom.id.desc())
    )
    for room in res.scalars().all():
        if hero_id in _hero_ids_in_room(room):
            return HeroOperationalSnapshot(
                in_queue=in_q,
                queue_entry_id=qid,
                active_room_id=int(room.id),
                active_room_status=str(room.status.value if room.status else ""),
                active_raid_room_id=str(raid_room_id) if raid_room_id is not None else None,
            )

    return HeroOperationalSnapshot(
        in_queue=in_q,
        queue_entry_id=qid,
        active_room_id=None,
        active_room_status=None,
        active_raid_room_id=str(raid_room_id) if raid_room_id is not None else None,
    )


def _deny_raid_reservation(snapshot: HeroOperationalSnapshot, *, allow_raid_room_id: Optional[str] = None) -> None:
    room_id = getattr(snapshot, "active_raid_room_id", None)
    if room_id is not None and str(room_id) != str(allow_raid_room_id):
        raise HTTPException(status_code=409, detail=f"Hero is reserved in Raid room {room_id}.")


def raise_if_hero_dead_or_auction(hero: Hero) -> None:
    """Synchronous checks that only need ORM fields (no DB fan-out)."""
    if hero.is_on_auction:
        raise HTTPException(
            status_code=400,
            detail="Hero cannot enter battle while listed on auction.",
        )
    if hero.is_dead:
        raise HTTPException(
            status_code=400,
            detail=f"Hero {hero.name} is dead and cannot enter combat.",
        )
    if getattr(hero, "is_permadead", False):
        raise HTTPException(
            status_code=400,
            detail=f"Hero {hero.name} cannot enter combat.",
        )


def raise_if_hero_soft_deleted(hero: Hero) -> None:
    if getattr(hero, "is_deleted", False):
        raise HTTPException(
            status_code=400,
            detail="Hero is deleted and cannot be used for this action.",
        )


async def validate_hero_for_combat_engagement(
    session: AsyncSession,
    hero: Hero,
    *,
    allow_tactical_room_id: Optional[int] = None,
    allow_raid_room_id: Optional[str] = None,
) -> None:
    """
    Player-initiated combat paths: duel, queue, planning orders, etc.

    ``allow_tactical_room_id``: when re-rostering inside an existing tactical room, the hero may
    already appear on that room's JSON roster. Treat assignment to *that same* room as allowed.
    """
    raise_if_hero_soft_deleted(hero)
    raise_if_hero_dead_or_auction(hero)
    snap = await fetch_hero_operational_snapshot(session, int(hero.id))
    _deny_raid_reservation(snap, allow_raid_room_id=allow_raid_room_id)
    if snap.in_queue:
        raise HTTPException(
            status_code=400,
            detail="Hero cannot enter battle while in the matchmaking queue. Leave the queue first.",
        )
    if snap.active_room_id is not None:
        if (
            allow_tactical_room_id is not None
            and int(snap.active_room_id) == int(allow_tactical_room_id)
        ):
            pass
        else:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Hero is already assigned to another tactical room (room "
                    f"{snap.active_room_id}, {snap.active_room_status}). Finish or leave before doing this."
                ),
            )
    await assert_idle(session, hero.id, room_id=allow_tactical_room_id, raid_room_id=allow_raid_room_id)


async def validate_hero_for_raid_engagement(
    session: AsyncSession, hero: Hero, *, allow_raid_room_id: Optional[str] = None,
) -> None:
    """Raid callers hold the Hero lock; only their own reservation may remain.

    This does not depend on activation flags: a committed reservation remains
    authoritative across restarts or when new Raid admission is disabled.
    """
    await validate_hero_for_combat_engagement(session, hero, allow_raid_room_id=allow_raid_room_id)
    from app.domain.management_health import health_reference, ManagementHealthError
    try:
        full = health_reference(hero).full
    except ManagementHealthError as exc:
        raise HTTPException(status_code=400, detail="Raid hero lacks valid canonical health.") from exc
    if not full:
        raise HTTPException(status_code=400, detail="Raid hero must be at full canonical health.")
    if await hero_has_active_paid_recovery(session, int(hero.id)):
        raise HTTPException(status_code=409, detail="Hero has an active paid recovery reservation.")


async def hero_has_active_paid_recovery(session: AsyncSession, hero_id: int) -> bool:
    """Read treatment reservations without completing or changing an order."""
    from app.database.models.game_systems import HeroHealOrder, HealStatus
    active = await session.scalar(select(HeroHealOrder.id).where(
        HeroHealOrder.hero_id == hero_id,
        or_(HeroHealOrder.status == HealStatus.queued,
            and_(HeroHealOrder.status == HealStatus.in_progress,
                 HeroHealOrder.completes_at > datetime.utcnow())),
    ).limit(1))
    return active is not None


async def validate_hero_for_auction_listing(session: AsyncSession, hero: Hero) -> None:
    """Hero auction lot creation."""
    raise_if_hero_soft_deleted(hero)
    if hero.is_dead or getattr(hero, "is_permadead", False):
        raise HTTPException(status_code=400, detail="Cannot auction a dead hero.")
    if hero.is_on_auction:
        raise HTTPException(status_code=400, detail="Hero already has an auction listing.")
    if await hero_has_active_paid_recovery(session, int(hero.id)):
        raise HTTPException(status_code=409, detail="Hero has an active paid recovery reservation.")
    snap = await fetch_hero_operational_snapshot(session, int(hero.id))
    _deny_raid_reservation(snap)
    if snap.in_queue:
        raise HTTPException(
            status_code=400,
            detail="Hero cannot be listed on auction while in the matchmaking queue.",
        )
    if snap.active_room_id is not None:
        raise HTTPException(
            status_code=400,
            detail="Hero cannot be listed on auction while assigned to a tactical battle.",
        )
    await assert_idle(session, hero.id)


async def validate_hero_for_deletion(session: AsyncSession, hero: Hero) -> None:
    """Soft-delete hero: block illegal overlaps."""
    if hero.is_dead or hero.is_permadead:
        raise HTTPException(409, detail={"code": "HERO_LIFE_DECISION_REQUIRED"})
    if getattr(hero, "is_deleted", False):
        raise HTTPException(status_code=400, detail="Hero is already deleted.")
    if hero.is_on_auction:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete hero while listed on auction. Cancel the listing first.",
        )
    snap = await fetch_hero_operational_snapshot(session, int(hero.id))
    _deny_raid_reservation(snap)
    if snap.in_queue:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete hero while they are in the matchmaking queue.",
        )
    if snap.active_room_id is not None:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete hero while they are assigned to a tactical battle.",
        )
    await assert_idle(session, hero.id)


async def validate_hero_for_room_member_actions(
    session: AsyncSession,
    hero: Hero,
    room_id: int,
) -> None:
    """
    Actions while the hero is (or should be) rostered in a specific room: planning orders, UI helpers.
    Allows the hero to be active in *this* room; blocks queue or a *different* active room.
    """
    raise_if_hero_soft_deleted(hero)
    raise_if_hero_dead_or_auction(hero)
    snap = await fetch_hero_operational_snapshot(session, int(hero.id))
    _deny_raid_reservation(snap)
    if snap.in_queue:
        raise HTTPException(
            status_code=400,
            detail="Hero cannot use planning actions while in the matchmaking queue.",
        )
    if snap.active_room_id is not None and snap.active_room_id != int(room_id):
        raise HTTPException(
            status_code=400,
            detail=(
                "Hero is already assigned to another tactical room (room "
                f"{snap.active_room_id}, {snap.active_room_status}). "
                "Leave that room before using this room."
            ),
        )


async def hero_loadout_change_denial_reason(session: AsyncSession, hero: Hero) -> Optional[str]:
    """
    Return a human-readable reason why loadout cannot change, or None if allowed.
    Used by item-level helpers and hero equip paths.
    """
    if getattr(hero, "is_deleted", False):
        return "Hero is deleted and cannot change equipment."
    if hero.is_on_auction:
        return "Cannot change equipment while the hero is listed on auction."
    snap = await fetch_hero_operational_snapshot(session, int(hero.id))
    if getattr(snap, "active_raid_room_id", None) is not None:
        return f"Cannot change equipment while the hero is reserved in Raid room {snap.active_raid_room_id}."
    if snap.in_queue:
        return "Cannot change equipment while the hero is in the matchmaking queue."
    if snap.active_room_id is not None:
        return (
            "Cannot change equipment while the hero is in an active tactical battle "
            f"(room {snap.active_room_id}, {snap.active_room_status})."
        )
    return None


async def validate_hero_for_loadout_change(session: AsyncSession, hero: Hero) -> None:
    """Equip / unequip: avoid mutating gear during tactical pipeline."""
    reason = await hero_loadout_change_denial_reason(session, hero)
    if reason:
        raise HTTPException(status_code=400, detail=reason)
    if getattr(hero, "is_dead", False) or getattr(hero, "is_permadead", False):
        raise HTTPException(409, detail={"code": "HERO_LIFE_DECISION_REQUIRED"})
    await assert_idle(session, hero.id)


async def validate_heroes_for_room_roster(
    session: AsyncSession,
    hero_ids: list[int],
) -> None:
    """Creating or joining a room: every hero must be eligible as if entering combat."""
    for hid in hero_ids:
        h = await session.get(Hero, hid)
        if not h:
            raise HTTPException(status_code=400, detail=f"Hero {hid} not found")
        await validate_hero_for_combat_engagement(session, h)
