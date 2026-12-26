"""Tactical recap / debrief JSON built from battle simulator logs."""
from __future__ import annotations

from app.domain.tactical_recap import (
    RECAP_SCHEMA_VERSION,
    RECAP_SCHEMA_VERSION_HEURISTIC_ONLY,
    build_tactical_recap,
    directive_brief_for_recap,
)
from app.domain.tactical_marker_categories import (
    DIRECTIVE_FOCUS,
    PLAN_BREAK,
    PLAN_FOLLOW,
    TRUST_ASSIST,
)


def test_directive_brief_handles_empty():
    assert "No team plan" in directive_brief_for_recap({}, {1: "A"})


def test_build_tactical_recap_shape():
    log = [
        {
            "round": 1,
            "actor_id": 10,
            "actor_name": "Alpha",
            "action": "basic_attack",
            "target_id": 20,
            "target_name": "Beta",
            "damage": 5,
            "note": "Engagement · followed plan (discipline check passed) · target · team focus (directive priority)",
        },
        {
            "round": 2,
            "actor_id": 10,
            "actor_name": "Alpha",
            "action": "basic_attack",
            "target_id": 20,
            "target_name": "Beta",
            "damage": 3,
            "note": "Engagement · broke plan · fallback (discipline check failed) · broken will (morale)",
        },
        {
            "round": 10,
            "actor_id": 11,
            "actor_name": "Gamma",
            "action": "rest",
            "target_id": None,
            "target_name": None,
            "damage": 0,
            "note": "Fatigue · reactive (rx1) · rest/conserve stamina",
        },
    ]
    recap = build_tactical_recap(
        battle_log=log,
        winner_team="a",
        rounds_played=10,
        team_directive_a={"board_markers": {"primary_target_hero_id": 20}},
        team_directive_b={},
        hero_names={10: "Alpha", 11: "Gamma", 20: "Beta"},
        hero_team={10: "a", 11: "a", 20: "b"},
    )
    assert recap["schema_version"] == RECAP_SCHEMA_VERSION_HEURISTIC_ONLY
    assert recap.get("recap_source") == "heuristic"
    assert recap["summary"]["winner_team"] == "a"
    assert recap["summary"]["rounds_played"] == 10
    assert "phase_recaps" in recap and len(recap["phase_recaps"]) == 3
    assert recap["phase_recaps"][0]["phase"] == "Engagement"
    assert isinstance(recap["timeline"], list)
    assert recap["timeline"]
    assert any("directive" in e.get("tags", []) for e in recap["timeline"])
    assert any("plan_break" in e.get("tags", []) for e in recap["timeline"])
    assert recap["narrative"]
    assert isinstance(recap["trust_highlights"], list)


def test_timeline_capped_still_tagged():
    log = []
    for r in range(1, 30):
        log.append(
            {
                "round": r,
                "actor_id": 1,
                "actor_name": "A",
                "action": "basic_attack",
                "target_id": 2,
                "target_name": "B",
                "damage": 1,
                "note": "Engagement · followed plan (discipline check passed) · dmg vs B",
            }
        )
    recap = build_tactical_recap(
        battle_log=log,
        winner_team="draw",
        rounds_played=29,
        team_directive_a={},
        team_directive_b={},
        hero_names={1: "A", 2: "B"},
        hero_team={1: "a", 2: "b"},
    )
    assert len(recap["timeline"]) <= 50


def test_empty_markers_falls_back_to_heuristic():
    log = [
        {
            "round": 1,
            "actor_id": 10,
            "actor_name": "Alpha",
            "action": "basic_attack",
            "target_id": 20,
            "target_name": "Beta",
            "damage": 5,
            "note": "Engagement · followed plan (discipline check passed)",
        },
    ]
    recap = build_tactical_recap(
        battle_log=log,
        winner_team="a",
        rounds_played=1,
        team_directive_a={},
        team_directive_b={},
        hero_names={10: "Alpha", 20: "Beta"},
        hero_team={10: "a", 20: "b"},
        tactical_markers=[],
    )
    assert recap["schema_version"] == RECAP_SCHEMA_VERSION_HEURISTIC_ONLY
    assert recap.get("recap_source") == "heuristic"


def test_build_tactical_recap_prefers_structured_markers():
    log = [
        {
            "round": 1,
            "actor_id": 10,
            "actor_name": "Alpha",
            "action": "basic_attack",
            "target_id": 20,
            "target_name": "Beta",
            "damage": 5,
            "note": "Engagement · noise that would confuse heuristics xyz",
        },
    ]
    markers = [
        {
            "round": 1,
            "phase": "Engagement",
            "category": PLAN_FOLLOW,
            "actor_id": 10,
            "text": "Followed planned action",
        },
        {
            "round": 1,
            "phase": "Engagement",
            "category": DIRECTIVE_FOCUS,
            "actor_id": 10,
            "target_id": 20,
            "text": "Directive focus swing",
        },
        {
            "round": 2,
            "phase": "Engagement",
            "category": TRUST_ASSIST,
            "actor_id": 10,
            "target_id": 20,
            "text": "Bond assist",
        },
        {
            "round": 2,
            "phase": "Engagement",
            "category": PLAN_BREAK,
            "actor_id": 10,
            "text": "Drift",
        },
    ]
    recap = build_tactical_recap(
        battle_log=log,
        winner_team="a",
        rounds_played=2,
        team_directive_a={},
        team_directive_b={},
        hero_names={10: "Alpha", 20: "Beta"},
        hero_team={10: "a", 20: "b"},
        tactical_markers=markers,
    )
    assert recap["schema_version"] == RECAP_SCHEMA_VERSION
    assert recap.get("recap_source") == "markers"
    assert recap.get("structured_events") == markers
    assert recap["summary"]["adherence_team_a"]["followed_events"] == 1
    assert recap["summary"]["adherence_team_a"]["broke_plan_events"] == 1
    tl = recap["timeline"]
    assert any(r.get("tactic_category") == DIRECTIVE_FOCUS for r in tl)
    assert recap["summary"]["counts"]["trust_tagged_events"] == 1
