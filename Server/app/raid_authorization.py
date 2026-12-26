"""Reusable raid principal/resource authorization checks.

These checks intentionally resolve database ownership instead of trusting
IDs supplied in raid payloads.  They are usable by both routers and services.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.clan import ClanMember
from app.database.models.hero import Hero
from app.database.models.raid_v2 import RaidParticipant, RaidRoom, RaidCoalitionClan


def _user_id(user: Any) -> int:
    return int(user.get("user_id") if isinstance(user, dict) else getattr(user, "id", 0))


def _role(user: Any) -> str:
    return str(user.get("role") if isinstance(user, dict) else getattr(user, "role", ""))


def require_admin_principal(user: Any) -> None:
    if _role(user) != "admin":
        raise HTTPException(403, detail={"code": "RAID_ADMIN_REQUIRED", "message": "Administrator principal required."})


def require_moderator_auditor(user: Any) -> None:
    if _role(user) not in {"admin", "moderator"}:
        raise HTTPException(403, detail={"code": "RAID_AUDITOR_REQUIRED", "message": "Moderator/auditor principal required."})


async def require_hero_owner(db: AsyncSession, user: Any, hero_id: int) -> Hero:
    hero = await db.get(Hero, hero_id)
    if not hero or int(hero.owner_id) != _user_id(user):
        raise HTTPException(403, detail={"code": "RAID_HERO_OWNERSHIP_FORBIDDEN", "message": "Authenticated user does not own this hero."})
    return hero


async def require_clan_member(db: AsyncSession, user: Any, clan_id: int, *, officer: bool = False) -> ClanMember:
    result = await db.execute(select(ClanMember).where(and_(ClanMember.clan_id == clan_id, ClanMember.user_id == _user_id(user))))
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(403, detail={"code": "RAID_PRIVATE_ACCESS_FORBIDDEN", "message": "Authenticated user is not a member of this clan."})
    if officer and str(getattr(member.role, "value", member.role)) not in {"leader", "co_leader", "officer", "raid_captain"}:
        raise HTTPException(403, detail={"code": "RAID_PRIVATE_ACCESS_FORBIDDEN", "message": "Clan officer role required."})
    return member


async def require_room_access(db: AsyncSession, user: Any, room: RaidRoom) -> None:
    if _role(user) == "admin" or int(room.creator_user_id) == _user_id(user):
        return
    result = await db.execute(select(RaidParticipant.id).where(and_(RaidParticipant.room_id == room.id, RaidParticipant.user_id == _user_id(user))))
    if result.scalar_one_or_none() is None:
        raise HTTPException(403, detail={"code": "RAID_PRIVATE_ACCESS_FORBIDDEN", "message": "Room is private to its creator and participants."})


def require_room_creator(user: Any, room: RaidRoom) -> None:
    if _role(user) != "admin" and int(room.creator_user_id) != _user_id(user):
        raise HTTPException(403, detail={"code": "RAID_PRIVATE_ACCESS_FORBIDDEN", "message": "Only the room creator may change its lifecycle."})


async def require_coalition_access(db: AsyncSession, user: Any, coalition_id: int, leader_clan_id: int) -> None:
    if _role(user) == "admin":
        return
    await require_clan_member(db, user, leader_clan_id, officer=False)
    result = await db.execute(select(RaidCoalitionClan.id).where(RaidCoalitionClan.coalition_id == coalition_id))
    # Membership in any invited clan is resolved by caller once clan context
    # is known; leader membership remains the minimum safe read permission.
    if result.first() is None:
        raise HTTPException(403, detail={"code": "RAID_PRIVATE_ACCESS_FORBIDDEN", "message": "Coalition is private."})
