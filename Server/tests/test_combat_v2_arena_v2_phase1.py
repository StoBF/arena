"""Arena V2 Phase 1 schema, checksum, loader, and replay identity tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.arena.arena_checksum import compute_arena_checksum
from app.services.combat_v2.arena.arena_loader import (
    ArenaDefinitionLoadError,
    get_default_arena_id,
    load_arena_definition,
    load_default_arena_definition,
)
from app.services.combat_v2.arena.arena_schema import ArenaDefinition
from app.services.combat_v2.room_bridge import CombatV2RoomBridge


_ARENA_PATH = Path(__file__).resolve().parents[1] / "data" / "combat_v2" / "arenas" / "arena_skirmish_v2.json"


def test_valid_prototype_arena_json_loads() -> None:
    arena = load_arena_definition("arena_skirmish_v2")

    assert arena.arena_id == "arena_skirmish_v2"
    assert arena.arena_version == 1
    assert arena.units == "cm"
    assert arena.spawn_zones
    assert arena.obstacles
    assert arena.water_zones
    assert arena.hazard_zones
    assert arena.elevation_zones
    assert arena.jumpable_barriers


def test_invalid_missing_required_fields_fail_clearly() -> None:
    raw = json.loads(_ARENA_PATH.read_text(encoding="utf-8"))
    raw.pop("bounds")

    with pytest.raises(ValidationError) as exc_info:
        ArenaDefinition.model_validate(raw)

    assert "bounds" in str(exc_info.value)


def test_checksum_is_stable_across_repeated_loads() -> None:
    first = load_default_arena_definition()
    second = load_default_arena_definition()

    assert first.checksum == second.checksum
    assert compute_arena_checksum(first) == first.checksum


def test_client_metadata_does_not_affect_gameplay_checksum() -> None:
    raw = json.loads(_ARENA_PATH.read_text(encoding="utf-8"))
    original = compute_arena_checksum(raw)
    raw["client_metadata"]["debug_name"] = "Changed visual-only title"
    raw["client_metadata"]["new_visual_hint"] = {"color": "blue"}

    assert compute_arena_checksum(raw) == original


def test_shape_metadata_does_not_affect_gameplay_checksum() -> None:
    raw = json.loads(_ARENA_PATH.read_text(encoding="utf-8"))
    original = compute_arena_checksum(raw)
    raw["obstacles"][0]["metadata"]["visual_prefab"] = "changed_visual_only_prefab"

    assert compute_arena_checksum(raw) == original


def test_unknown_arena_id_fails_clearly() -> None:
    with pytest.raises(ArenaDefinitionLoadError) as exc_info:
        load_arena_definition("missing_arena_v2")

    assert "Unknown Arena V2 arena_id" in str(exc_info.value)


def test_spawn_zones_are_inside_bounds() -> None:
    arena = load_default_arena_definition()

    for spawn_zone in arena.spawn_zones:
        min_x, max_x, min_z, max_z = spawn_zone.bounding_box()
        assert arena.bounds.min_x <= min_x <= max_x <= arena.bounds.max_x
        assert arena.bounds.min_z <= min_z <= max_z <= arena.bounds.max_z


def test_default_arena_loader_returns_skirmish_v2() -> None:
    assert get_default_arena_id() == "arena_skirmish_v2"
    assert load_default_arena_definition().arena_id == "arena_skirmish_v2"


def test_prepared_replay_manifest_includes_arena_identity_fields() -> None:
    arena = load_default_arena_definition()
    initial_state = InitialBattleState(
        battle_uuid="battle-arena-v2-phase1",
        room_id=1,
        mode="one_v_one",
        arena_id=arena.arena_id,
        arena_version=arena.arena_version,
        arena_checksum=arena.checksum,
        tick_rate=10,
        sim_version="combat_v2_phase1",
        snapshot_checksum="snapshot-checksum",
        seed_fingerprint="seed-fingerprint",
        participants=[],
    )

    manifest = CombatV2RoomBridge(None)._build_prepared_manifest(initial_state)  # type: ignore[arg-type]

    assert manifest.arena_id == arena.arena_id
    assert manifest.arena_version == arena.arena_version
    assert manifest.arena_checksum == arena.checksum
    assert manifest.initial_state.arena_version == arena.arena_version
    assert manifest.initial_state.arena_checksum == arena.checksum
