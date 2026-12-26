from __future__ import annotations

import json
import pytest

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2 import simulation_context
from app.services.combat_v2 import simulation_kernel
from app.services.combat_v2.arena.arena_checksum import compute_arena_checksum, validate_arena_checksum
from app.services.combat_v2.arena.arena_loader import load_arena_definition, validate_arena_identity
from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_arena_v2_phase8_search_ambush_backpedal import (
    _initial_state,
    _participant,
    _skill,
)
from tests.test_combat_v2_current_behavior_smoke import _open_arena_definition, _state


def _patch_open_arena(monkeypatch) -> None:
    # The smoke arena is a checked-in fixture consumed by the real production
    # loader; retain this helper name for the existing test call sites.
    assert simulation_context.load_arena_definition("smoke_open_arena").checksum == _open_arena_definition().checksum


def test_smoke_arena_fixture_has_independent_deterministic_identity() -> None:
    default = load_arena_definition("arena_skirmish_v2")
    default_identity = (default.arena_id, default.checksum)
    first = _open_arena_definition()
    second = _open_arena_definition()

    assert first.arena_id == "smoke_open_arena"
    assert first.checksum == compute_arena_checksum(first)
    assert validate_arena_checksum(first)
    assert first.checksum == second.checksum
    assert first.checksum != default.checksum
    accepted = validate_arena_identity(
        arena_id=first.arena_id,
        arena_version=first.arena_version,
        arena_checksum=first.checksum,
        definition=first,
    )
    assert accepted.arena_id == first.arena_id

    changed = first.model_dump(mode="json")
    changed["bounds"]["max_x"] += 1
    changed_definition = type(first).model_validate(changed)
    assert compute_arena_checksum(changed_definition) != first.checksum

    presentation = first.model_dump(mode="json")
    presentation["client_metadata"]["visual_asset"] = "res://alternate.glb"
    assert compute_arena_checksum(presentation) == first.checksum
    assert (default.arena_id, default.checksum) == default_identity


def test_default_arena_old_checksum_rejects_altered_gameplay_geometry() -> None:
    default = load_arena_definition("arena_skirmish_v2")
    altered = default.model_dump(mode="json")
    altered["bounds"]["max_x"] += 1
    altered_definition = type(default).model_validate(altered)
    assert altered_definition.checksum == default.checksum
    assert not validate_arena_checksum(altered_definition)


def test_stale_default_checksum_for_custom_arena_is_rejected() -> None:
    custom = _open_arena_definition()
    default = load_arena_definition("arena_skirmish_v2")
    with pytest.raises(RuntimeError, match="identity mismatch"):
        validate_arena_identity(
            arena_id=custom.arena_id,
            arena_version=custom.arena_version,
            arena_checksum=default.checksum,
            definition=custom,
        )


def _attack_variants(result) -> list[str]:
    return [
        str(event.payload.get("attack_variant"))
        for event in result.events
        if event.event_type == CombatV2EventType.ATTACK
        and event.payload.get("attack_type") == "basic"
    ]


def test_combat_trace_export_creates_json_when_enabled(monkeypatch, tmp_path) -> None:
    _patch_open_arena(monkeypatch)
    monkeypatch.setenv("COMBAT_V2_TRACE_EXPORT_ENABLED", "true")
    monkeypatch.setenv("COMBAT_V2_TRACE_EXPORT_DIR", str(tmp_path))

    result = run_battle(_state(), max_ticks=20)

    files = sorted(tmp_path.glob("battle_*.json"))
    assert files
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    assert payload["debug_only"] is True
    assert payload["battle_uuid"] == result.battle_uuid
    assert payload["seed_fingerprint"]
    assert payload["arena_id"] == "smoke_open_arena"
    assert payload["mode"] == "one_v_one"
    assert payload["events"]
    assert payload["final_combatant_states"]
    assert payload["decision_trace"] is not None


def test_combat_trace_export_failure_does_not_fail_battle(monkeypatch) -> None:
    _patch_open_arena(monkeypatch)
    monkeypatch.setenv("COMBAT_V2_TRACE_EXPORT_ENABLED", "true")

    def _raise_export(**_kwargs):
        raise OSError("trace path unavailable")

    monkeypatch.setattr(simulation_kernel, "write_combat_v2_battle_trace", _raise_export)

    result = run_battle(_state(), max_ticks=5)

    assert result.total_events > 0
    assert result.battle_uuid == "combat-v2-current-behavior-smoke"


def test_basic_attacks_include_semantic_attack_variant(monkeypatch) -> None:
    _patch_open_arena(monkeypatch)

    result = run_battle(_state(), max_ticks=600)
    attack_events = [
        event
        for event in result.events
        if event.event_type == CombatV2EventType.ATTACK and event.payload.get("attack_type") == "basic"
    ]

    assert attack_events
    for event in attack_events:
        assert event.payload.get("attack_variant") in {"jab", "cross", "hook", "heavy", "tired_light"}
        assert str(event.payload.get("animation_hint", "")).startswith("basic_")
        assert str(event.presentation_hints.get("animation_hint", "")).startswith("basic_")


def test_basic_attack_variant_sequence_is_deterministic(monkeypatch) -> None:
    _patch_open_arena(monkeypatch)

    first = run_battle(_state(), max_ticks=600)
    second = run_battle(_state(), max_ticks=600)

    assert _attack_variants(first) == _attack_variants(second)


def test_basic_attack_variants_vary_over_long_enough_battle(monkeypatch) -> None:
    _patch_open_arena(monkeypatch)

    result = run_battle(_state(), max_ticks=600)
    variants = _attack_variants(result)

    assert len(variants) >= 2
    assert len(set(variants)) > 1


def test_skill_candidate_diagnostics_appear_in_decision_trace(monkeypatch) -> None:
    _patch_open_arena(monkeypatch)
    fireball = _skill(
        skill_instance_id=9101,
        skill_code="phase1_fireball",
        metadata={"uses_projectile": True, "projectile_speed_cm_per_tick": 120},
    )
    state = _initial_state(
        battle_uuid="phase1-skill-diagnostics",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="CONTROLLER",
                spawn_x_cm=-400,
                spawn_z_cm=0,
                skills=[fireball],
                vision_base=30,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="VANGUARD",
                spawn_x_cm=400,
                spawn_z_cm=0,
                vision_base=30,
            ),
        ],
    )

    result = run_battle(state, max_ticks=5, enable_decision_trace=True)

    assert result.decision_trace is not None
    rows = [row for row in result.decision_trace.rows if row.event_type == "DECISION" and row.skill_candidates]
    assert rows
    candidate = rows[0].skill_candidates[0]
    assert candidate["skill_id"] == 9101
    assert candidate["skill_name"] == "phase1_fireball"
    assert "range_cm" in candidate
    assert "cooldown_ready" in candidate
    assert "stamina_or_resource_available" in candidate
    assert "target_in_range" in candidate
    assert "vision_ok" in candidate
    assert "score" in candidate
    assert "rejected_reason" in candidate
