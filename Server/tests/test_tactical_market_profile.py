"""Tactical market profile derivation (MVP) — pure domain + payload shape."""
import pytest

from app.domain.tactical_market_profile import (
    HeroBattleRollup,
    accumulate_recap_for_hero,
    build_tactical_market_profile_dict,
    derive_signature_identity,
)


def test_low_sample_neutral_bias():
    r = HeroBattleRollup()
    r.battles_total = 1
    out = build_tactical_market_profile_dict(
        hero_id=1,
        primary_role="STRIKER",
        tag_codes=[],
        hero_stability=1.0,
        rollup=r,
        max_trust=0,
        mean_trust=0.0,
    )
    assert out["confidence"] == "low"
    assert 35 <= out["market_profile_score"] <= 62


def test_experienced_hero_higher_experience_dimension():
    r = HeroBattleRollup()
    r.battles_total = 12
    for _ in range(12):
        r.plan_follow += 2
        r.plan_break += 0
    out = build_tactical_market_profile_dict(
        hero_id=2,
        primary_role="VANGUARD",
        tag_codes=["protective"],
        hero_stability=1.05,
        rollup=r,
        max_trust=30,
        mean_trust=15.0,
    )
    assert out["battle_experience"] >= 70
    assert out["tactical_battles"] == 12


def test_signature_identity_rules():
    dims = {
        "tactical_reliability": 40.0,
        "team_synergy_potential": 70.0,
        "temperament_stability": 55.0,
        "battle_experience": 60.0,
        "signature_style": 50.0,
    }
    s = derive_signature_identity("loyal", "SUPPORT", dims, ["bonded", "reliable"])
    assert "Bonded" in s or "bonded" in s.lower()
    assert "support" in s.lower()


def test_accumulate_from_structured_markers():
    r = HeroBattleRollup()
    recap = {
        "structured_events": [
            {"actor_id": 5, "category": "plan_follow", "round": 1},
            {"actor_id": 5, "category": "plan_break", "round": 2},
            {"actor_id": 5, "category": "panic", "round": 3},
        ]
    }
    accumulate_recap_for_hero(5, recap, [], r, hero_won=True)
    assert r.battles_total == 1
    assert r.plan_follow == 1
    assert r.plan_break == 1
    assert r.panic == 1


def test_filter_tags_include_volatile_when_panic_heavy():
    r = HeroBattleRollup()
    r.battles_total = 5
    r.plan_follow = 1
    r.panic = 6
    out = build_tactical_market_profile_dict(
        hero_id=3,
        primary_role="STRIKER",
        tag_codes=["volatile"],
        hero_stability=0.9,
        rollup=r,
        max_trust=0,
        mean_trust=0.0,
    )
    assert "volatile" in out["filter_tags"]


def test_payload_explain_shape():
    r = HeroBattleRollup()
    r.battles_total = 4
    r.plan_follow = 3
    out = build_tactical_market_profile_dict(
        hero_id=4,
        primary_role="CONTROLLER",
        tag_codes=[],
        hero_stability=1.0,
        rollup=r,
        max_trust=10,
        mean_trust=10.0,
    )
    ex = out["explain"]
    assert set(ex.keys()) >= {
        "plan_follow",
        "plan_break",
        "panic",
        "max_trust_partner",
    }
