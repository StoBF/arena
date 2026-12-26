"""
Load battle + trust aggregates and build tactical market profile (derive-on-read).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.battle_room import BattleResult, BattleRoom, BattleRoomStatus, HeroPairTrust
from app.database.models.hero import Hero
from app.domain.tactical_market_profile import (
    HeroBattleRollup,
    accumulate_recap_for_hero,
    build_tactical_market_profile_dict,
)
from app.schemas.tactical_market_profile import TacticalMarketProfileOut

logger = logging.getLogger(__name__)

# Cap scanned battles for aggregation (recent history dominates MVP reputation).
MAX_BATTLE_ROWS_SCAN = 1200


def _hero_in_room(hero_id: int, team_a: Any, team_b: Any) -> bool:
    try:
        a = [int(x) for x in (team_a or [])]
        b = [int(x) for x in (team_b or [])]
    except (TypeError, ValueError):
        return False
    return hero_id in a or hero_id in b


def _hero_team(hero_id: int, team_a: Any, team_b: Any) -> Optional[str]:
    try:
        a = [int(x) for x in (team_a or [])]
        b = [int(x) for x in (team_b or [])]
    except (TypeError, ValueError):
        return None
    if hero_id in a:
        return "a"
    if hero_id in b:
        return "b"
    return None


async def _trust_stats_for_heroes(
    session: AsyncSession, hero_ids: Set[int]
) -> Dict[int, Tuple[int, float]]:
    """Per hero: (max_partner_trust, mean_partner_trust over pairs)."""
    if not hero_ids:
        return {}
    q = select(HeroPairTrust).where(
        or_(
            HeroPairTrust.hero_a_id.in_(hero_ids),
            HeroPairTrust.hero_b_id.in_(hero_ids),
        )
    )
    res = await session.execute(q)
    rows = res.scalars().all()
    max_t: Dict[int, int] = {h: 0 for h in hero_ids}
    sum_t: Dict[int, int] = {h: 0 for h in hero_ids}
    cnt: Dict[int, int] = {h: 0 for h in hero_ids}
    for r in rows:
        for hid, other, tp in (
            (r.hero_a_id, r.hero_b_id, r.trust_points),
            (r.hero_b_id, r.hero_a_id, r.trust_points),
        ):
            if hid not in hero_ids:
                continue
            max_t[hid] = max(max_t.get(hid, 0), int(tp or 0))
            sum_t[hid] = sum_t.get(hid, 0) + int(tp or 0)
            cnt[hid] = cnt.get(hid, 0) + 1
    out: Dict[int, Tuple[int, float]] = {}
    for hid in hero_ids:
        n = max(1, cnt.get(hid, 0))
        out[hid] = (max_t.get(hid, 0), float(sum_t.get(hid, 0)) / n)
    return out


async def _rollup_battles_for_heroes(
    session: AsyncSession, hero_ids: Set[int]
) -> Dict[int, HeroBattleRollup]:
    """Scan recent completed tactical battles and aggregate per hero."""
    roll: Dict[int, HeroBattleRollup] = {h: HeroBattleRollup() for h in hero_ids}
    if not hero_ids:
        return roll

    stmt = (
        select(BattleResult, BattleRoom)
        .join(BattleRoom, BattleRoom.id == BattleResult.room_id)
        .where(BattleRoom.status == BattleRoomStatus.completed)
        .order_by(BattleResult.id.desc())
        .limit(MAX_BATTLE_ROWS_SCAN)
    )
    res = await session.execute(stmt)
    pairs = res.all()

    for br, room in pairs:
        for hid in hero_ids:
            if not _hero_in_room(hid, room.team_a_hero_ids, room.team_b_hero_ids):
                continue
            team = _hero_team(hid, room.team_a_hero_ids, room.team_b_hero_ids)
            won = False
            w = br.winner_team
            if w and team and str(w).lower() == team:
                won = True
            elif str(w or "").lower() == "draw":
                won = False
            recap = br.tactical_recap if isinstance(br.tactical_recap, dict) else {}
            blog = br.battle_log if isinstance(br.battle_log, list) else []
            accumulate_recap_for_hero(hid, recap, blog, roll[hid], won)
    return roll


async def get_hero_tactical_context(
    session: AsyncSession, hero: Hero
) -> Tuple[TacticalMarketProfileOut, HeroBattleRollup, int, float]:
    """
    Single rollup + trust pass for market profile and downstream biography/history.
    Returns profile, battle rollup, max partner trust, mean partner trust.
    """
    hid = int(hero.id)
    tag_codes = [t.tag_code for t in (hero.tags or []) if getattr(t, "tag_code", None)]

    roll_map = await _rollup_battles_for_heroes(session, {hid})
    trust_map = await _trust_stats_for_heroes(session, {hid})
    max_tr, mean_tr = trust_map.get(hid, (0, 0.0))
    r = roll_map.get(hid, HeroBattleRollup())

    role = hero.primary_role.value if getattr(hero.primary_role, "value", None) else str(hero.primary_role or "")
    data = build_tactical_market_profile_dict(
        hero_id=hid,
        primary_role=role,
        tag_codes=tag_codes,
        hero_stability=float(hero.stability or 1.0),
        rollup=r,
        max_trust=max_tr,
        mean_trust=mean_tr,
    )
    return TacticalMarketProfileOut.model_validate(data), r, max_tr, mean_tr


async def build_profile_for_hero(session: AsyncSession, hero: Hero) -> TacticalMarketProfileOut:
    profile, _, _, _ = await get_hero_tactical_context(session, hero)
    return profile


async def build_profiles_for_heroes(
    session: AsyncSession, heroes: Sequence[Hero]
) -> Dict[int, TacticalMarketProfileOut]:
    """Batch several heroes with one battle scan + one trust query."""
    ids = {int(h.id) for h in heroes if h and getattr(h, "id", None)}
    out: Dict[int, TacticalMarketProfileOut] = {}
    if not ids:
        return out

    roll_map = await _rollup_battles_for_heroes(session, ids)
    trust_map = await _trust_stats_for_heroes(session, ids)

    for hero in heroes:
        hid = int(hero.id)
        tag_codes = [t.tag_code for t in (hero.tags or []) if getattr(t, "tag_code", None)]
        max_tr, mean_tr = trust_map.get(hid, (0, 0.0))
        r = roll_map.get(hid, HeroBattleRollup())
        role = hero.primary_role.value if getattr(hero.primary_role, "value", None) else str(hero.primary_role or "")
        data = build_tactical_market_profile_dict(
            hero_id=hid,
            primary_role=role,
            tag_codes=tag_codes,
            hero_stability=float(hero.stability or 1.0),
            rollup=r,
            max_trust=max_tr,
            mean_trust=mean_tr,
        )
        out[hid] = TacticalMarketProfileOut.model_validate(data)
    return out
