"""Hero pair trust: domain math, DB apply, planning payload, sim hooks."""
from __future__ import annotations

import pytest
from sqlalchemy import delete, select

from app.database.models.battle_room import HeroPairTrust
from app.database.models.hero import Hero
from app.database.models.user import User
from app.domain.hero_synergy import (
    TRUST_MAX,
    build_ally_pair_bonds,
    build_ally_synergy_entries,
    normalize_pair,
    tier_from_points,
    trust_gain_increment,
)
from app.services.battle_sim import BattleSimulator, CombatHero
from app.domain.tactical_planning import normalize_ally_directive
from app.services.hero_pair_trust import apply_trust_after_pvp_battle
from decimal import Decimal
from uuid import uuid4


def test_normalize_pair_orders_ids():
    assert normalize_pair(5, 2) == (2, 5)


def test_tier_from_points_buckets():
    assert tier_from_points(0) == 0
    assert tier_from_points(25) == 0
    assert tier_from_points(26) == 1
    assert tier_from_points(77) == 2
    assert tier_from_points(100) == 3


def test_trust_gain_diminishing():
    assert trust_gain_increment(TRUST_MAX) == 0
    assert trust_gain_increment(0) >= 1
    assert trust_gain_increment(95) <= 5


def test_build_ally_synergy_entries_max_with_teammate():
    t = {(1, 2): 80, (1, 3): 10}
    rows = build_ally_synergy_entries([1, 2, 3], t)
    by_id = {r["hero_id"]: r for r in rows}
    assert by_id[1]["bond_points"] == 80
    assert by_id[1]["tier"] == 3
    assert by_id[1].get("best_partner_id") == 2


def test_build_ally_pair_bonds_lists_pairs():
    t = {(1, 2): 30, (1, 3): 0, (2, 3): 50}
    rows = build_ally_pair_bonds([1, 2, 3], t)
    keys = {(r["hero_low_id"], r["hero_high_id"]) for r in rows}
    assert (1, 2) in keys and (1, 3) in keys and (2, 3) in keys
    by_pair = {(r["hero_low_id"], r["hero_high_id"]): r for r in rows}
    assert by_pair[(1, 2)]["bond_points"] == 30
    assert by_pair[(2, 3)]["tier"] == 1


def _hero(hid: int, team: str, **kwargs) -> CombatHero:
    return CombatHero(
        hero_id=hid,
        user_id=hid,
        team=team,
        name=f"H{hid}",
        hp=100,
        max_hp=100,
        stamina=80,
        willpower=10,
        strength=12,
        agility=10,
        defense=8,
        discipline=12,
        primary_target="2",
        reactive_trigger=kwargs.get("reactive_trigger"),
    )


def test_sim_shows_trust_on_protect_reactive():
    a1 = _hero(
        1,
        "a",
        reactive_trigger="rx1:phase_change:phase_opening:protect_ally:3",
    )
    a2 = _hero(3, "a")
    b1 = _hero(2, "b", primary_target="1")
    td = {"a": normalize_ally_directive({}), "b": normalize_ally_directive({})}
    trust = {(1, 3): 78}
    out = BattleSimulator(
        [a1, a2],
        [b1],
        team_directives=td,
        room_id=201,
        trust_scores=trust,
    ).run()
    notes = " ".join(str(e.get("note", "")) for e in out["log"]).lower()
    assert "trust" in notes
    assert "protect_ally" in notes
    assert "bolstered" in notes or "guard" in notes


@pytest.mark.asyncio
async def test_apply_trust_creates_and_caps_row(async_session):
    sfx = uuid4().hex[:8]
    u = User(
        username=f"sy_{sfx}",
        email=f"sy_{sfx}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add(u)
    await async_session.commit()
    await async_session.refresh(u)
    h1 = Hero(name="S1", owner_id=u.id, primary_role="STRIKER", locale="en")
    h2 = Hero(name="S2", owner_id=u.id, primary_role="STRIKER", locale="en")
    async_session.add(h1)
    async_session.add(h2)
    await async_session.commit()
    await async_session.refresh(h1)
    await async_session.refresh(h2)
    h1_id, h2_id = h1.id, h2.id

    await async_session.execute(delete(HeroPairTrust))
    await async_session.commit()

    await apply_trust_after_pvp_battle([h1_id, h2_id], [999], 5, room_id=42)
    res = await async_session.execute(
        select(HeroPairTrust).where(
            HeroPairTrust.hero_a_id == min(h1_id, h2_id),
            HeroPairTrust.hero_b_id == max(h1_id, h2_id),
        )
    )
    row = res.scalars().first()
    assert row is not None
    assert 0 < row.trust_points <= TRUST_MAX

    # Second apply same pair — still capped
    prev = row.trust_points
    await apply_trust_after_pvp_battle([h1_id, h2_id], [999], 5, room_id=43)
    async_session.expire_all()
    res2 = await async_session.execute(
        select(HeroPairTrust).where(
            HeroPairTrust.hero_a_id == min(h1_id, h2_id),
            HeroPairTrust.hero_b_id == max(h1_id, h2_id),
        )
    )
    row2 = res2.scalars().first()
    assert row2 is not None
    assert row2.trust_points >= prev
    assert row2.trust_points <= TRUST_MAX


@pytest.mark.asyncio
async def test_apply_trust_skips_short_battle(async_session):
    await async_session.execute(delete(HeroPairTrust))
    await async_session.commit()
    await apply_trust_after_pvp_battle([1, 2], [3], 2, room_id=9)
    res = await async_session.execute(select(HeroPairTrust))
    assert len(list(res.scalars().all())) == 0
