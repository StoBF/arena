"""
Derive hero tactical biography on read (battle recaps, trust pairs, market profile text).
"""
from __future__ import annotations

import logging
from typing import List, Set

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.battle_room import BattleResult, BattleRoom, BattleRoomStatus, HeroPairTrust
from app.database.models.hero import Hero
from app.domain.hero_tactical_biography import compose_biography_sections
from app.domain.tactical_market_profile import HeroBattleRollup
from app.schemas.hero_tactical_biography import (
    BiographyOverviewOut,
    BondAllyOut,
    CombatPatternOut,
    HeroTacticalBiographyOut,
    RecentBattleBriefOut,
)
from app.schemas.tactical_market_profile import TacticalMarketProfileOut
from app.services.tactical_market_profile_service import (
    _hero_in_room,
    _hero_team,
)

logger = logging.getLogger(__name__)

RECENT_BATTLES_LIMIT = 5
SCAN_CAP = 500
MAX_BONDS = 3


def _bond_label(points: int) -> str:
    if points >= 45:
        return "Unbreakable partnership"
    if points >= 28:
        return "Strong partnership"
    if points >= 12:
        return "Growing bond"
    return "Early trust"


def _coordination_note(points: int) -> str:
    if points >= 28:
        return "Coordinates often on focus, intercept, and sustain timing."
    if points >= 12:
        return "Shows up for bonded assists in clutch moments."
    return "Building coordination habits together."


def _one_liner_from_recap(recap: Dict[str, Any]) -> str:
    narrative = recap.get("narrative")
    if isinstance(narrative, list) and narrative:
        line = str(narrative[0]).strip()
        if line:
            return line[:200]
    timeline = recap.get("timeline")
    if isinstance(timeline, list) and timeline:
        row0 = timeline[0]
        if isinstance(row0, dict):
            tx = str(row0.get("text") or row0.get("compact") or "").strip()
            if tx:
                return tx[:200]
    return "Tactical engagement — debrief recorded."


async def fetch_recent_tactical_battles(
    session: AsyncSession,
    hero_id: int,
    limit: int = RECENT_BATTLES_LIMIT,
) -> List[RecentBattleBriefOut]:
    stmt = (
        select(BattleResult, BattleRoom)
        .join(BattleRoom, BattleRoom.id == BattleResult.room_id)
        .where(BattleRoom.status == BattleRoomStatus.completed)
        .order_by(BattleResult.id.desc())
        .limit(SCAN_CAP)
    )
    res = await session.execute(stmt)
    rows = res.all()
    out: List[RecentBattleBriefOut] = []
    for br, room in rows:
        if not _hero_in_room(hero_id, room.team_a_hero_ids, room.team_b_hero_ids):
            continue
        team = _hero_team(hero_id, room.team_a_hero_ids, room.team_b_hero_ids)
        w = str(br.winner_team or "").lower()
        outcome = "draw"
        if w and w != "draw" and team:
            outcome = "win" if w == team else "loss"
        recap = br.tactical_recap if isinstance(br.tactical_recap, dict) else {}
        line = _one_liner_from_recap(recap)
        out.append(
            RecentBattleBriefOut(
                room_id=int(room.id),
                battle_result_id=int(br.id),
                outcome=outcome,
                summary_line=line,
            )
        )
        if len(out) >= limit:
            break
    return out


async def fetch_top_bonds(
    session: AsyncSession,
    hero_id: int,
    limit: int = MAX_BONDS,
) -> List[BondAllyOut]:
    q = (
        select(HeroPairTrust)
        .where(
            or_(
                HeroPairTrust.hero_a_id == hero_id,
                HeroPairTrust.hero_b_id == hero_id,
            )
        )
        .order_by(HeroPairTrust.trust_points.desc())
        .limit(max(8, limit * 2))
    )
    res = await session.execute(q)
    rows = res.scalars().all()
    partners: List[tuple[int, int]] = []
    for r in rows:
        other = r.hero_b_id if r.hero_a_id == hero_id else r.hero_a_id
        partners.append((int(other), int(r.trust_points or 0)))
    if not partners:
        return []
    seen: Set[int] = set()
    uniq: List[tuple[int, int]] = []
    for oid, tp in partners:
        if oid in seen:
            continue
        seen.add(oid)
        uniq.append((oid, tp))
        if len(uniq) >= limit:
            break
    ids = [p[0] for p in uniq]
    if not ids:
        return []
    hr = await session.execute(select(Hero.id, Hero.name).where(Hero.id.in_(ids)))
    names = {int(r[0]): str(r[1]) for r in hr.all()}
    bond_out: List[BondAllyOut] = []
    for oid, tp in uniq:
        bond_out.append(
            BondAllyOut(
                ally_hero_id=oid,
                ally_name=names.get(oid, f"Hero #{oid}"),
                trust_points=tp,
                bond_label=_bond_label(tp),
                coordination_note=_coordination_note(tp),
            )
        )
    return bond_out


async def build_tactical_biography(
    session: AsyncSession,
    hero: Hero,
    profile: TacticalMarketProfileOut,
    rollup: HeroBattleRollup,
) -> HeroTacticalBiographyOut:
    role = hero.primary_role.value if getattr(hero.primary_role, "value", None) else str(hero.primary_role or "")
    pd = profile.model_dump(mode="json")
    payload, _teaser = compose_biography_sections(
        primary_role=role,
        temperament_id=profile.temperament_id,
        profile_dict=pd,
        rollup=rollup,
    )

    recent = await fetch_recent_tactical_battles(session, int(hero.id), RECENT_BATTLES_LIMIT)
    bonds = await fetch_top_bonds(session, int(hero.id), MAX_BONDS)

    return HeroTacticalBiographyOut(
        overview=BiographyOverviewOut(**payload["overview"]),
        combat_pattern=CombatPatternOut(**payload["combat_pattern"]),
        bonds=bonds,
        notable_moments=list(payload["notable_moments"]),
        recent_battles=recent,
        tactical_reputation_line=str(payload["tactical_reputation_line"]),
        temperament_note=str(payload["temperament_note"]),
    )


def biography_teaser_from_profile(
    profile: TacticalMarketProfileOut,
    career_summary: str,
) -> str:
    from app.domain.hero_tactical_biography import biography_teaser

    return biography_teaser(profile.signature_identity, career_summary)
