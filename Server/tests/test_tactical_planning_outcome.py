"""Unit tests for tactical planning helpers (no DB)."""

from app.domain.tactical_planning import viewer_match_outcome


def test_viewer_match_outcome_victory() -> None:
    assert viewer_match_outcome("a", "a") == "victory"


def test_viewer_match_outcome_defeat() -> None:
    assert viewer_match_outcome("a", "b") == "defeat"


def test_viewer_match_outcome_draw() -> None:
    assert viewer_match_outcome("a", "draw") == "draw"
    assert viewer_match_outcome("b", "none") == "draw"


def test_viewer_match_outcome_unknown_viewer() -> None:
    assert viewer_match_outcome(None, "a") == "unknown"
    assert viewer_match_outcome("", "a") == "unknown"
