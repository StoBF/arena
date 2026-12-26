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
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_context import SimulationContext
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


def test_skirmish_v2_large_bounds_and_geometry_contract() -> None:
    arena = load_default_arena_definition()

    assert arena.bounds.min_x == -2400
    assert arena.bounds.max_x == 2400
    assert arena.bounds.min_z == -1800
    assert arena.bounds.max_z == 1800
    assert len([obstacle for obstacle in arena.obstacles if "blocking" in obstacle.tags]) >= 4
    assert len([obstacle for obstacle in arena.obstacles if "vision_blocking" in obstacle.tags]) >= 4
    assert len(arena.search_waypoints) >= 3


def test_spawn_slot_zero_is_not_mutually_visible_at_tick_zero() -> None:
    arena = load_default_arena_definition()
    runtime = ArenaRuntime(arena)
    team_a_spawn = runtime.get_spawn_position("a", 0, 1)
    team_b_spawn = runtime.get_spawn_position("b", 0, 1)

    assert not runtime.has_line_of_sight(team_a_spawn.position_cm, team_b_spawn.position_cm)

    state = InitialBattleState(
        battle_uuid="arena-skirmish-v2-initial-visibility",
        room_id=1,
        mode="one_v_one",
        arena_id=arena.arena_id,
        arena_version=arena.arena_version,
        arena_checksum=arena.checksum,
        tick_rate=10,
        sim_version="combat_v2_phase1_visibility",
        snapshot_checksum="snapshot",
        seed_fingerprint="seed",
        team_a_user_ids=[1],
        team_b_user_ids=[2],
        participants=[
            _snapshot("a0", "a", 1, 1, team_a_spawn.position_cm["x"], team_a_spawn.position_cm["z"]),
            _snapshot("b0", "b", 2, 2, team_b_spawn.position_cm["x"], team_b_spawn.position_cm["z"]),
        ],
    )
    context = SimulationContext.from_initial_state(state)
    assert context.perception_runtime is not None
    context.perception_runtime.update_all(context)

    a0 = context.combatants_by_id["a0"]
    b0 = context.combatants_by_id["b0"]
    assert not context.perception_runtime.is_enemy_visible(actor=a0, enemy=b0)
    assert not context.perception_runtime.is_enemy_visible(actor=b0, enemy=a0)


def test_default_arena_loader_returns_skirmish_v2() -> None:
    assert get_default_arena_id() == "arena_skirmish_v2"
    assert load_default_arena_definition().arena_id == "arena_skirmish_v2"


def _snapshot(
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    x_cm: int,
    z_cm: int,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=0,
        display_name=combatant_id,
        primary_role="VANGUARD",
        health_base=300,
        stamina_base=100,
        defense_base=20,
        vision_base=40,
        speed_base=20,
        agility_base=20,
        luck_base=5,
        willpower_base=10,
        equipment_bonus={},
        perk_bonus={},
        max_hp=300,
        starting_hp=300,
        starting_stamina=100,
        accuracy=100,
        evasion=0,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=10,
        move_speed_cm_per_tick=60,
        basic_attack_range_cm=180,
        basic_attack_interval_ticks=14,
        preferred_range_cm=180,
        occupancy_radius_cm=60,
        spawn_x_cm=x_cm,
        spawn_z_cm=z_cm,
        spawn_facing_deg=90 if team_id == "a" else 270,
        order_stance="attack",
        order_primary_action="basic_attack",
        order_primary_target=None,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive={},
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=[],
    )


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
