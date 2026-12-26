"""
Persisted trust between heroes on the same team; apply gains after PvP room completion.

Trust updates run in a **separate DB session** after ``BattleResult`` is committed so a trust
failure never rolls back battle outcomes.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.battle_room import HeroPairTrust
from app.domain.hero_synergy import (
    MIN_ROUNDS_FOR_TRUST_GAIN,
    normalize_pair,
    trust_gain_increment,
)
from app.database.session import AsyncSessionLocal

log = logging.getLogger(__name__)


async def load_trust_map_for_hero_ids(
    db: AsyncSession,
    hero_ids: Sequence[int],
) -> Dict[Tuple[int, int], int]:
    """All pair rows where both endpoints appear in ``hero_ids``."""
    ids = sorted({int(x) for x in hero_ids if int(x) > 0})
    if len(ids) < 2:
        return {}
    res = await db.execute(
        select(HeroPairTrust).where(
            HeroPairTrust.hero_a_id.in_(ids),
            HeroPairTrust.hero_b_id.in_(ids),
        )
    )
    rows = list(res.scalars().all())
    return {(r.hero_a_id, r.hero_b_id): int(r.trust_points or 0) for r in rows}


def _pairs_on_team(hero_ids: List[int]) -> List[Tuple[int, int]]:
    h = sorted({int(x) for x in hero_ids if int(x) > 0})
    out: List[Tuple[int, int]] = []
    for i in range(len(h)):
        for j in range(i + 1, len(h)):
            out.append((h[i], h[j]))
    return out


async def apply_trust_after_pvp_battle(
    team_a_hero_ids: List[int],
    team_b_hero_ids: List[int],
    rounds_fought: int,
    *,
    room_id: int = 0,
) -> None:
    """
    Increment trust for each cohabiting pair on team A and team B.

    Valid battle (MVP):
    - At least ``MIN_ROUNDS_FOR_TRUST_GAIN`` simulated rounds.
    - Both teams had non-empty hero rosters (caller already ensured for sim).

    Anti-abuse (MVP):
    - Hard cap per pair (``TRUST_MAX``) via ORM + diminishing ``trust_gain_increment``.
    - One increment per **completed** room per pair this call (no per-hit farming).
    """
    if rounds_fought < MIN_ROUNDS_FOR_TRUST_GAIN:
        log.debug(
            "hero_pair_trust skip room_id=%s rounds=%s (min %s)",
            room_id,
            rounds_fought,
            MIN_ROUNDS_FOR_TRUST_GAIN,
        )
        return

    pairs_a = _pairs_on_team(list(team_a_hero_ids or []))
    pairs_b = _pairs_on_team(list(team_b_hero_ids or []))
    all_pairs = pairs_a + pairs_b
    if not all_pairs:
        return

    async with AsyncSessionLocal() as db:
        for ha, hb in all_pairs:
            low, high = normalize_pair(ha, hb)
            res = await db.execute(
                select(HeroPairTrust).where(
                    HeroPairTrust.hero_a_id == low,
                    HeroPairTrust.hero_b_id == high,
                )
            )
            row = res.scalars().first()
            cur = int(row.trust_points or 0) if row else 0
            delta = trust_gain_increment(cur)
            if delta <= 0:
                continue
            new_val = cur + delta
            if row is None:
                db.add(
                    HeroPairTrust(
                        hero_a_id=low,
                        hero_b_id=high,
                        trust_points=new_val,
                    )
                )
            else:
                row.trust_points = new_val
            log.info(
                "hero_pair_trust room_id=%s pair=%s/%s +%s -> %s",
                room_id,
                low,
                high,
                delta,
                new_val,
            )
        await db.commit()


async def apply_trust_in_transaction(db, team_a_hero_ids, team_b_hero_ids, rounds_fought):
    """Same gain rule, fenced together with the first durable room result."""
    if rounds_fought < MIN_ROUNDS_FOR_TRUST_GAIN:
        return
    for low,high in sorted(set(_pairs_on_team(team_a_hero_ids)+_pairs_on_team(team_b_hero_ids))):
        row=await db.scalar(select(HeroPairTrust).where(HeroPairTrust.hero_a_id==low,
            HeroPairTrust.hero_b_id==high).with_for_update().execution_options(populate_existing=True))
        current=int(row.trust_points or 0) if row else 0
        gain=trust_gain_increment(current)
        if gain<=0:
            continue
        if row is None:
            db.add(HeroPairTrust(hero_a_id=low,hero_b_id=high,trust_points=current+gain))
        else:
            row.trust_points=current+gain
