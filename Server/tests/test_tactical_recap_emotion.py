"""Emotional markers in tactical recap."""
from __future__ import annotations

from app.domain.tactical_marker_categories import ALLY_DEATH_SHOCK, LOYALTY_STEADY
from app.domain.tactical_recap import RECAP_SCHEMA_VERSION, build_tactical_recap


def test_emotional_highlights_from_markers():
    markers = [
        {
            "round": 2,
            "phase": "Engagement",
            "category": LOYALTY_STEADY,
            "actor_id": 1,
            "text": "Steadfast test",
        },
        {
            "round": 3,
            "phase": "Engagement",
            "category": ALLY_DEATH_SHOCK,
            "actor_id": 2,
            "target_id": 9,
            "text": "Shock test",
        },
    ]
    recap = build_tactical_recap(
        battle_log=[],
        winner_team="a",
        rounds_played=3,
        team_directive_a={},
        team_directive_b={},
        hero_names={1: "A", 2: "B", 9: "Fallen"},
        hero_team={1: "a", 2: "a"},
        tactical_markers=markers,
    )
    assert recap["schema_version"] == RECAP_SCHEMA_VERSION
    eh = recap.get("emotional_highlights") or []
    assert len(eh) >= 2
    assert any("loyalty_steady" in x for x in eh)
    assert any("ally_death_shock" in x for x in eh)
