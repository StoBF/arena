"""Temperament derivation from tags and role fallback."""
from __future__ import annotations

from app.domain.temperament import (
    AGGRESSIVE,
    CAUTIOUS,
    LOYAL,
    STEADFAST,
    derive_temperament,
    temperament_hint,
    temperament_label,
)


def test_derive_from_tags_priority():
    assert derive_temperament(["vengeful", "aggressive"], "STRIKER") == "vengeful"


def test_derive_from_role_when_no_tag():
    assert derive_temperament([], "STRIKER") == AGGRESSIVE
    assert derive_temperament([], "CONTROLLER") == CAUTIOUS
    assert derive_temperament([], "SUPPORT") == LOYAL


def test_default_unknown_role():
    assert derive_temperament([], "UNKNOWN") == STEADFAST


def test_hint_and_label():
    assert "Pushes" in temperament_hint(AGGRESSIVE)
    assert "Aggressive" in temperament_label(AGGRESSIVE)
