"""Battle simulator: directives, discipline, seeded RNG, phase labels."""
from __future__ import annotations

from app.domain.tactical_marker_categories import ALL_CATEGORIES
from app.domain.tactical_planning import normalize_ally_directive
from app.services.battle_sim import (
    BattleSimulator,
    CombatHero,
    battle_phase_name,
    derive_discipline,
    _parse_rx1_effect,
)


def _hero(
    hid: int,
    team: str,
    *,
    discipline: int = 12,
    willpower: int = 8,
    agility: int = 10,
    primary_target: str | None = "2",
    reactive_trigger: str | None = None,
) -> CombatHero:
    return CombatHero(
        hero_id=hid,
        user_id=hid,
        team=team,
        name=f"H{hid}",
        hp=100,
        max_hp=100,
        stamina=80,
        willpower=willpower,
        strength=12,
        agility=agility,
        defense=8,
        discipline=discipline,
        primary_target=primary_target,
        reactive_trigger=reactive_trigger,
    )


def test_derive_discipline_clamped():
    assert 4 <= derive_discipline(5, 10, 8) <= 18


def test_battle_phase_names():
    assert battle_phase_name(1) == "Engagement"
    assert battle_phase_name(6) == "Mid-fight"
    assert battle_phase_name(10) == "Fatigue"


def test_normalize_directive_fills_board_markers():
    d = normalize_ally_directive({"priority_target": "7", "protected_ally": "3", "control_target": "9"})
    bm = d.get("board_markers") or {}
    assert bm.get("primary_target_hero_id") == 7
    assert bm.get("protect_hero_id") == 3
    assert bm.get("control_target_hero_id") == 9


def test_sim_deterministic_same_seed():
    a = [_hero(1, "a", primary_target="2"), _hero(3, "a", primary_target="2")]
    b = [_hero(2, "b", primary_target="1"), _hero(4, "b", primary_target="1")]
    td = {
        "a": normalize_ally_directive({"priority_target": "2"}),
        "b": normalize_ally_directive({"priority_target": "1"}),
    }
    r1 = BattleSimulator(a, b, team_directives=td, room_id=99).run()
    a2 = [_hero(1, "a", primary_target="2"), _hero(3, "a", primary_target="2")]
    b2 = [_hero(2, "b", primary_target="1"), _hero(4, "b", primary_target="1")]
    r2 = BattleSimulator(a2, b2, team_directives=td, room_id=99).run()
    assert r1["winner_team"] == r2["winner_team"]
    assert len(r1["log"]) == len(r2["log"])
    for e1, e2 in zip(r1["log"], r2["log"]):
        assert e1["damage"] == e2["damage"]
        assert e1["note"] == e2["note"]


def test_log_notes_include_phase_and_context():
    a = [_hero(1, "a")]
    b = [_hero(2, "b")]
    td = {"a": normalize_ally_directive({}), "b": normalize_ally_directive({})}
    out = BattleSimulator(a, b, team_directives=td, room_id=1).run()
    assert out["log"]
    sample = " ".join(str(e.get("note", "")) for e in out["log"])
    assert "Engagement" in sample or "Mid-fight" in sample or "Fatigue" in sample


def test_reactive_rx1_phase_opening_rest_appears_in_log():
    a = [
        _hero(
            1,
            "a",
            primary_target="2",
            reactive_trigger="rx1:phase_change:phase_opening:rest",
        )
    ]
    b = [_hero(2, "b", primary_target="1")]
    td = {"a": normalize_ally_directive({}), "b": normalize_ally_directive({})}
    out = BattleSimulator(a, b, team_directives=td, room_id=42).run()
    notes = " ".join(str(e.get("note", "")) for e in out["log"])
    assert "reactive" in notes
    assert "rx1" in notes


def test_rx1_parse_protect_and_ref():
    h = _hero(
        1,
        "a",
        reactive_trigger="rx1:phase_change:phase_opening:protect_ally:3",
    )
    eff, ref = _parse_rx1_effect(h, [_hero(3, "a")], [_hero(2, "b")], 1)
    assert eff == "protect_ally"
    assert ref == 3


def test_rx1_protect_ally_heal_note():
    a1 = _hero(
        1,
        "a",
        primary_target="2",
        reactive_trigger="rx1:phase_change:phase_opening:protect_ally:3",
    )
    a2 = _hero(3, "a", primary_target="2")
    b1 = _hero(2, "b", primary_target="1")
    td = {"a": normalize_ally_directive({}), "b": normalize_ally_directive({})}
    out = BattleSimulator([a1, a2], [b1], team_directives=td, room_id=88).run()
    notes = " ".join(str(e.get("note", "")) for e in out["log"])
    assert "protect_ally" in notes


def test_rx1_skill_strike_note():
    a = [
        _hero(
            1,
            "a",
            primary_target="2",
            reactive_trigger="rx1:phase_change:phase_opening:use_skill",
        )
    ]
    b = [_hero(2, "b", primary_target="1")]
    td = {"a": normalize_ally_directive({}), "b": normalize_ally_directive({})}
    out = BattleSimulator(a, b, team_directives=td, room_id=91).run()
    notes = " ".join(str(e.get("note", "")) for e in out["log"]).lower()
    assert "coordination tempo" in notes or "reactive skill strike" in notes


def test_rx1_intercept_parse_optional_ally_ref():
    h = _hero(
        1,
        "a",
        reactive_trigger="rx1:phase_change:phase_opening:intercept_attacker:3",
    )
    eff, ref = _parse_rx1_effect(h, [_hero(3, "a")], [_hero(2, "b")], 1)
    assert eff == "intercept"
    assert ref == 3


def test_rx1_intercept_note_with_ally_hp_gate():
    a1 = _hero(
        1,
        "a",
        agility=22,
        primary_target="2",
        reactive_trigger="rx1:ally_hp:any:intercept_attacker",
    )
    a2 = _hero(3, "a", agility=6, primary_target="2")
    b1 = _hero(2, "b", agility=12, primary_target="1")
    td = {"a": normalize_ally_directive({}), "b": normalize_ally_directive({})}
    out = BattleSimulator([a1, a2], [b1], team_directives=td, room_id=104).run()
    notes = " ".join(str(e.get("note", "")) for e in out["log"]).lower()
    assert "intercept" in notes


def test_simulator_emits_structured_tactical_markers():
    a = [_hero(1, "a")]
    b = [_hero(2, "b")]
    td = {"a": normalize_ally_directive({}), "b": normalize_ally_directive({})}
    out = BattleSimulator(a, b, team_directives=td, room_id=501).run()
    markers = out.get("tactical_markers")
    assert isinstance(markers, list)
    assert markers
    for m in markers:
        assert m.get("category") in ALL_CATEGORIES
        assert int(m.get("actor_id") or 0) > 0
        assert int(m.get("round") or 0) >= 1
