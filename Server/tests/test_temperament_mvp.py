"""Temperament derivation, CombatHero fields, emotional markers in recap narrative."""
from __future__ import annotations

from app.domain.tactical_marker_categories import ALLY_DEATH_SHOCK, ALL_CATEGORIES, VENGEANCE_SURGE
from app.domain.tactical_recap import RECAP_SCHEMA_VERSION, build_tactical_recap
from app.domain.temperament import (
    AGGRESSIVE,
    DEFAULT,
    LOYAL,
    derive_temperament,
    temperament_hint,
)
from app.services.battle_sim import CombatHero


def test_derive_temperament_tag_wins_role():
    assert derive_temperament(["vengeful", "striker"], "STRIKER") == "vengeful"


def test_derive_temperament_role_fallback():
    assert derive_temperament([], "STRIKER") == AGGRESSIVE
    assert derive_temperament([], "SUPPORT") == LOYAL


def test_temperament_hint_non_empty():
    assert len(temperament_hint(derive_temperament(["loyal"], "STRIKER"))) > 10


def test_combat_hero_has_temperament_and_bond_defaults():
    h = CombatHero(
        hero_id=1,
        user_id=1,
        team="a",
        name="T",
        hp=10,
        max_hp=10,
        stamina=50,
        willpower=5,
        strength=10,
        agility=10,
        defense=5,
    )
    assert h.temperament == DEFAULT
    assert h.bond_ally_id is None


def test_build_tactical_recap_emotion_narrative_when_markers():
    markers = [
        {
            "round": 1,
            "phase": "Engagement",
            "category": VENGEANCE_SURGE,
            "actor_id": 1,
            "target_id": 2,
            "text": "Vengeful surge",
        },
        {
            "round": 2,
            "phase": "Engagement",
            "category": ALLY_DEATH_SHOCK,
            "actor_id": 1,
            "target_id": 3,
            "text": "Shock",
        },
    ]
    recap = build_tactical_recap(
        battle_log=[],
        winner_team="a",
        rounds_played=2,
        team_directive_a={},
        team_directive_b={},
        hero_names={1: "A", 2: "B", 3: "C"},
        hero_team={1: "a", 2: "b", 3: "a"},
        tactical_markers=markers,
    )
    assert recap["schema_version"] == RECAP_SCHEMA_VERSION
    nar = " ".join(recap.get("narrative", []))
    assert "Temperament" in nar or "emotional" in nar.lower()
    assert recap.get("emotional_highlights")


def test_emotion_categories_in_all_categories():
    assert VENGEANCE_SURGE in ALL_CATEGORIES
    assert ALLY_DEATH_SHOCK in ALL_CATEGORIES
