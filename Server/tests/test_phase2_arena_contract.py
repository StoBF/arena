from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.services.combat_v2.arena.arena_checksum import (
    canonical_arena_json,
    compute_arena_checksum,
    validate_arena_checksum,
)
from app.services.combat_v2.arena.arena_loader import ArenaDefinitionLoadError, load_default_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.arena.arena_schema import ArenaDefinition
from app.services.combat_v2.phase8d_realistic_fixture import build_phase8d_realistic_1v1_initial_state
from app.services.combat_v2.simulation_context import SimulationContext
from scripts.arena_contract_fixtures import build_parity_fixtures


SERVER_ROOT = Path(__file__).resolve().parents[1]
ARENA_PATH = SERVER_ROOT / "data" / "combat_v2" / "arenas" / "arena_skirmish_v2.json"
CLIENT_ARENA_PATH = SERVER_ROOT.parent / "client" / "generated" / "arenas" / "arena_skirmish_v2.json"


def _raw() -> dict:
    return json.loads(ARENA_PATH.read_text(encoding="utf-8"))


def test_godot_exported_client_definition_matches_server_gameplay_contract() -> None:
    server = _raw()
    client = json.loads(CLIENT_ARENA_PATH.read_text(encoding="utf-8"))
    assert client["checksum"] == server["checksum"]
    assert canonical_arena_json(client) == canonical_arena_json(server)
    assert compute_arena_checksum(client) == compute_arena_checksum(server)


def test_eight_parity_fixtures_have_expected_checksum_invariants() -> None:
    fixtures = {item["name"]: item["definition"] for item in build_parity_fixtures(_raw())}
    checksums = {name: compute_arena_checksum(value) for name, value in fixtures.items()}
    assert len(checksums) == 8
    assert checksums["presentation_only"] == checksums["default"]
    assert checksums["reordered_object_keys"] == checksums["default"]
    assert checksums["reordered_nonsemantic_objects"] == checksums["default"]
    for name in ("obstacle_moved", "blocking_flag_changed", "spawn_changed", "hazard_changed"):
        assert checksums[name] != checksums["default"]


def test_numeric_canonicalization_is_explicit_and_stable() -> None:
    raw = _raw()
    equivalent = copy.deepcopy(raw)
    equivalent["terrain_zones"][0]["movement_cost_multiplier"] = 1
    negative_zero = copy.deepcopy(raw)
    negative_zero["terrain_zones"][0]["movement_cost_multiplier"] = -0.0
    negative_zero["terrain_zones"][0]["movement_cost_multiplier"] = 1.0
    assert compute_arena_checksum(equivalent) == compute_arena_checksum(raw)
    assert compute_arena_checksum(negative_zero) == compute_arena_checksum(raw)
    changed = copy.deepcopy(raw)
    changed["water_zones"][0]["movement_cost_multiplier"] = 1.350002
    assert compute_arena_checksum(changed) != compute_arena_checksum(raw)


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_nan_and_infinity_are_rejected(value: float) -> None:
    raw = _raw()
    raw["water_zones"][0]["movement_cost_multiplier"] = value
    with pytest.raises((ValidationError, ValueError)):
        compute_arena_checksum(raw)


def test_unknown_schema_version_is_rejected() -> None:
    raw = _raw()
    raw["arena_version"] = 2
    with pytest.raises(ValidationError, match="arena_version"):
        ArenaDefinition.model_validate(raw)


def test_unknown_gameplay_field_rejected_but_presentation_fields_preserved() -> None:
    gameplay = _raw()
    gameplay["navigation_magic"] = 10
    with pytest.raises(ValidationError, match="navigation_magic"):
        ArenaDefinition.model_validate(gameplay)
    presentation = _raw()
    presentation["client_metadata"]["future_visual_asset"] = "res://visual-only.glb"
    loaded = ArenaDefinition.model_validate(presentation)
    assert loaded.client_metadata["future_visual_asset"] == "res://visual-only.glb"
    assert compute_arena_checksum(presentation) == compute_arena_checksum(_raw())


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda raw: raw.pop("bounds"), "bounds"),
        (lambda raw: raw["obstacles"].append(copy.deepcopy(raw["obstacles"][0])), "duplicate"),
        (lambda raw: raw["terrain_zones"].append({**copy.deepcopy(raw["terrain_zones"][0]), "id": raw["obstacles"][0]["id"]}), "duplicate"),
        (lambda raw: raw["spawn_zones"].append(copy.deepcopy(raw["spawn_zones"][0])), "duplicate"),
        (lambda raw: raw["spawn_zones"][0].update({"min_x": -2600}), "outside"),
        (lambda raw: raw["spawn_zones"][0].update({"min_x": -100, "max_x": 100, "min_z": -100, "max_z": 100}), "overlaps"),
        (lambda raw: raw["obstacles"][0].update({"max_x": 2600}), "outside"),
        (lambda raw: raw["water_zones"][0].update({"radius": -1}), "greater than 0"),
        (lambda raw: raw["jumpable_barriers"][0].update({"thickness_cm": -1}), "greater than 0"),
    ],
)
def test_corrupt_geometry_is_rejected(mutation, message: str) -> None:
    raw = _raw()
    mutation(raw)
    with pytest.raises(ValidationError, match=message):
        ArenaDefinition.model_validate(raw)


def test_malformed_json_checksum_omission_and_old_checksum_are_rejected() -> None:
    with pytest.raises(json.JSONDecodeError):
        json.loads('{"arena_id":')
    missing = _raw()
    missing.pop("checksum")
    with pytest.raises(ValidationError, match="checksum"):
        ArenaDefinition.model_validate(missing)
    changed = _raw()
    changed["hazard_zones"][0]["damage"] += 1
    definition = ArenaDefinition.model_validate(changed)
    assert not validate_arena_checksum(definition)


def test_simulation_rejects_wrong_checksum_before_runtime() -> None:
    state = build_phase8d_realistic_1v1_initial_state().model_copy(
        update={"arena_checksum": f"sha256:{'f' * 64}"}
    )
    with pytest.raises(ArenaDefinitionLoadError, match="identity mismatch"):
        SimulationContext.from_initial_state(state)


def test_runtime_geometry_sample_contract() -> None:
    runtime = ArenaRuntime(load_default_arena_definition())
    assert runtime.is_inside_bounds({"x": 0, "z": 0})
    assert not runtime.is_inside_bounds({"x": 2500, "z": 0})
    assert not runtime.is_passable({"x": 0, "z": 0}).passable
    assert runtime.get_zone_memberships_at({"x": -1200, "z": 800}).water_zone_ids == ("shallow_west_pool",)
    assert runtime.get_zone_memberships_at({"x": 1200, "z": -800}).hazard_zone_ids == ("small_fire_east_breach",)
    assert runtime.segment_intersects_blocker({"x": -500, "z": 0}, {"x": 500, "z": 0})
    assert not runtime.has_line_of_sight({"x": -500, "z": 0}, {"x": 500, "z": 0})
    assert not runtime.has_projectile_line({"x": -500, "z": 0}, {"x": 500, "z": 0})
    nearest = runtime.find_path({"x": -500, "z": 0}, {"x": 0, "z": 0})
    assert nearest.found and nearest.fallback_used
    assert runtime.find_path({"x": -2100, "z": 0}, {"x": 2100, "z": 0}).found


def test_spawn_and_path_contract_is_stable_for_twenty_isolated_runtimes() -> None:
    arena = load_default_arena_definition()
    baseline = None
    for _ in range(20):
        runtime = ArenaRuntime(arena.model_copy(deep=True))
        sample = []
        for team_size in (1, 2, 5):
            for team in ("a", "b"):
                placements = [runtime.get_spawn_position(team, slot, team_size) for slot in range(team_size)]
                assert len({(p.position_cm["x"], p.position_cm["z"]) for p in placements}) == team_size
                assert all(runtime.is_passable(p.position_cm).passable for p in placements)
                assert all(runtime.find_path(p.position_cm, {"x": 0, "z": -1200}).found for p in placements)
                sample.extend((team, team_size, p.slot_index, p.position_cm, p.facing_deg) for p in placements)
        current = (arena.checksum, sample)
        baseline = current if baseline is None else baseline
        assert current == baseline
