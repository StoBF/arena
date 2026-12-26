"""Hero tactical biography — domain rules + payload shape."""
import pytest

from app.domain.hero_tactical_biography import (
    biography_teaser,
    career_summary,
    compose_biography_sections,
    notable_moments,
)
from app.domain.tactical_market_profile import HeroBattleRollup


def _minimal_profile_dict(battles: int = 5, tags=None):
    return {
        "signature_identity": "Reliable frontline protector",
        "tactical_battles": battles,
        "confidence": "medium",
        "filter_tags": tags or ["reliable", "protector"],
    }


def test_compose_biography_sections_shape():
    r = HeroBattleRollup()
    r.battles_total = 6
    r.battles_won = 4
    r.plan_follow = 8
    r.plan_break = 2
    r.protect = 5
    pd = _minimal_profile_dict(battles=6)
    payload, teaser = compose_biography_sections(
        primary_role="VANGUARD",
        temperament_id="steadfast",
        profile_dict=pd,
        rollup=r,
    )
    assert "overview" in payload
    assert payload["overview"]["identity_line"] == pd["signature_identity"]
    assert "combat_pattern" in payload
    assert "notable_moments" in payload
    assert isinstance(teaser, str)
    assert len(teaser) > 0


def test_notable_moments_high_plan_follow():
    r = HeroBattleRollup()
    r.battles_total = 5
    r.plan_follow = 10
    r.plan_break = 1
    m = notable_moments(r, "steadfast")
    assert any("focus" in x.lower() or "pressure" in x.lower() for x in m)


def test_biography_teaser_prefers_career_sentence():
    cs = "A Vanguard known as: X. Across 3 battles, allies tag their style as reliable."
    t = biography_teaser("ignored when career present", cs)
    assert t.startswith("A Vanguard")


def test_career_summary_zero_battles():
    r = HeroBattleRollup()
    s = career_summary(
        primary_role="STRIKER",
        signature_identity="Capable attacker",
        battles=0,
        wins=0,
        filter_tags=[],
    )
    assert "not yet" in s.lower() or "recorded" in s.lower()


def test_recent_battles_payload_fields():
    from app.schemas.hero_tactical_biography import RecentBattleBriefOut

    x = RecentBattleBriefOut(
        room_id=1,
        battle_result_id=2,
        outcome="win",
        summary_line="Battle ended round 12 — winner: team a.",
    )
    d = x.model_dump()
    assert set(d.keys()) >= {"room_id", "battle_result_id", "outcome", "summary_line"}
