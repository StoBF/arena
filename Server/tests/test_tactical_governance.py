"""Captain rules, merge helper, team ready quorum."""
from __future__ import annotations

from types import SimpleNamespace

from app.domain.tactical_governance import (
    ensure_captains,
    is_captain,
    merge_directive_payload,
    pick_captain_team_a,
    pick_captain_team_b,
    team_all_members_ready,
)


def _room(**kwargs):
    base = dict(
        creator_id=1,
        team_a_ids=[1],
        team_b_ids=[2],
        team_a_captain_user_id=None,
        team_b_captain_user_id=None,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_pick_captain_team_a_prefers_creator():
    r = _room(team_a_ids=[5, 1, 9], creator_id=1)
    assert pick_captain_team_a(r) == 1


def test_pick_captain_team_a_fallback_min_id():
    r = _room(team_a_ids=[5, 9], creator_id=1)
    assert pick_captain_team_a(r) == 5


def test_pick_captain_team_b_first_in_list():
    r = _room(team_b_ids=[42, 7])
    assert pick_captain_team_b(r) == 42


def test_ensure_captains_sets_missing():
    r = _room(
        team_a_ids=[1],
        team_b_ids=[2],
        team_a_captain_user_id=None,
        team_b_captain_user_id=None,
    )
    ensure_captains(r)
    assert r.team_a_captain_user_id == 1
    assert r.team_b_captain_user_id == 2


def test_is_captain():
    r = _room(
        team_a_ids=[1],
        team_b_ids=[2],
        team_a_captain_user_id=1,
        team_b_captain_user_id=2,
    )
    assert is_captain(r, 1, "a") is True
    assert is_captain(r, 2, "a") is False


def test_merge_directive_payload():
    prev = {"board_markers": {"primary_target_hero_id": 10}}
    out = merge_directive_payload(
        prev,
        {"priority_target": "20", "protected_ally": ""},
        user_id=99,
    )
    assert out["board_markers"].get("primary_target_hero_id") == 20
    assert out["meta"]["last_edited_by_user_id"] == 99


def test_team_all_members_ready():
    assert team_all_members_ready([1, 2], [1, 2]) is True
    assert team_all_members_ready([1, 2], [1]) is False
    assert team_all_members_ready([], [1]) is False
