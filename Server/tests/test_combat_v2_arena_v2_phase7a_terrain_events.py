"""Arena V2 Phase 7A terrain membership event tests."""

from __future__ import annotations

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.arena.arena_schema import (
    ArenaCoverZone,
    ArenaElevationZone,
    ArenaHazardZone,
    ArenaWaterZone,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel, run_battle
from app.services.combat_v2.zone_membership_runtime import (
    initialize_zone_memberships,
    update_zone_memberships,
)
from tests.test_combat_v2_arena_v2_phase6_tactical_movement import _initial_state, _participant


def _context_at(*, battle_uuid: str, x: int, z: int) -> SimulationContext:
    state = _initial_state(
        battle_uuid=battle_uuid,
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="STRIKER",
                spawn_x_cm=x,
                spawn_z_cm=z,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="VANGUARD",
                spawn_x_cm=900,
                spawn_z_cm=0,
            ),
        ],
    )
    return SimulationContext.from_initial_state(state)


def _terrain_events(context: SimulationContext) -> list:
    return [
        event
        for event in context.events
        if event.event_type in {CombatV2EventType.TERRAIN_ENTERED, CombatV2EventType.TERRAIN_EXITED}
    ]


def test_combatant_starting_outside_custom_zones_has_empty_memberships() -> None:
    context = _context_at(battle_uuid="phase7a-empty-memberships", x=0, z=0)
    arena = load_arena_definition("arena_skirmish_v2").model_copy(
        update={
            "terrain_zones": [],
            "water_zones": [],
            "hazard_zones": [],
            "elevation_zones": [],
            "cover_zones": [],
        }
    )
    context.arena_runtime = ArenaRuntime(arena)

    initialize_zone_memberships(context)
    actor = context.combatants_by_id["a0"]

    assert actor.current_terrain_zone_ids == []
    assert actor.current_water_zone_ids == []
    assert actor.current_hazard_zone_ids == []
    assert actor.current_elevation_zone_ids == []
    assert actor.current_cover_zone_ids == []
    assert _terrain_events(context) == []


def test_moving_into_water_emits_one_enter_and_no_duplicate_while_staying_inside() -> None:
    context = _context_at(battle_uuid="phase7a-water-enter", x=-1600, z=800)
    initialize_zone_memberships(context)
    actor = context.combatants_by_id["a0"]

    actor.position_x_cm = -1200
    actor.position_z_cm = 800
    update_zone_memberships(context=context, combatant=actor, current_tick=3)
    update_zone_memberships(context=context, combatant=actor, current_tick=4)

    events = _terrain_events(context)
    assert len(events) == 1
    assert events[0].event_type == CombatV2EventType.TERRAIN_ENTERED
    assert events[0].tick == 3
    assert events[0].payload["zone_type"] == "water"
    assert events[0].payload["zone_id"] == "shallow_west_pool"
    assert "water" in events[0].payload["tags"]


def test_moving_out_of_water_emits_exit() -> None:
    context = _context_at(battle_uuid="phase7a-water-exit", x=-1200, z=800)
    initialize_zone_memberships(context)
    actor = context.combatants_by_id["a0"]

    actor.position_x_cm = -1600
    actor.position_z_cm = 800
    update_zone_memberships(context=context, combatant=actor, current_tick=5)

    events = _terrain_events(context)
    assert len(events) == 1
    assert events[0].event_type == CombatV2EventType.TERRAIN_EXITED
    assert events[0].payload["zone_type"] == "water"
    assert events[0].payload["zone_id"] == "shallow_west_pool"


def test_moving_into_hazard_emits_enter_but_no_damage() -> None:
    context = _context_at(battle_uuid="phase7a-hazard-enter", x=900, z=-800)
    initialize_zone_memberships(context)
    actor = context.combatants_by_id["a0"]

    actor.position_x_cm = 1200
    actor.position_z_cm = -800
    update_zone_memberships(context=context, combatant=actor, current_tick=7)

    events = _terrain_events(context)
    assert len(events) == 1
    assert events[0].event_type == CombatV2EventType.TERRAIN_ENTERED
    assert events[0].payload["zone_type"] == "hazard"
    assert events[0].payload["zone_id"] == "small_fire_east_breach"
    assert not [event for event in context.events if event.event_type == CombatV2EventType.DAMAGE]


def test_overlapping_zones_emit_deterministic_order() -> None:
    context = _context_at(battle_uuid="phase7a-overlap-order", x=-900, z=800)
    base = load_arena_definition("arena_skirmish_v2")
    arena = base.model_copy(
        update={
            "water_zones": [
                ArenaWaterZone(
                    id="z_water",
                    shape="circle",
                    tags=["water"],
                    center_x=0,
                    center_z=0,
                    radius=120,
                )
            ],
            "hazard_zones": [
                ArenaHazardZone(
                    id="a_hazard",
                    shape="circle",
                    tags=["hazard.fire"],
                    center_x=0,
                    center_z=0,
                    radius=120,
                    hazard_type="fire",
                )
            ],
            "elevation_zones": [
                ArenaElevationZone(
                    id="m_elevation",
                    shape="circle",
                    tags=["elevation.high"],
                    center_x=0,
                    center_z=0,
                    radius=120,
                )
            ],
            "cover_zones": [
                ArenaCoverZone(
                    id="b_cover",
                    shape="circle",
                    tags=["cover.light"],
                    center_x=0,
                    center_z=0,
                    radius=120,
                )
            ],
        }
    )
    context.arena_runtime = ArenaRuntime(arena)
    initialize_zone_memberships(context)
    actor = context.combatants_by_id["a0"]

    actor.position_x_cm = 0
    actor.position_z_cm = 0
    update_zone_memberships(context=context, combatant=actor, current_tick=9)

    assert [
        (event.payload["zone_type"], event.payload["zone_id"])
        for event in _terrain_events(context)
    ] == [
        ("water", "z_water"),
        ("hazard", "a_hazard"),
        ("elevation", "m_elevation"),
        ("cover", "b_cover"),
    ]


def test_repeated_membership_updates_produce_identical_terrain_event_sequence() -> None:
    def run_sequence() -> list[tuple[str, int, str, str]]:
        context = _context_at(battle_uuid="phase7a-repeatable", x=-1600, z=800)
        initialize_zone_memberships(context)
        actor = context.combatants_by_id["a0"]
        actor.position_x_cm = -1200
        actor.position_z_cm = 800
        update_zone_memberships(context=context, combatant=actor, current_tick=3)
        actor.position_x_cm = -1600
        actor.position_z_cm = 800
        update_zone_memberships(context=context, combatant=actor, current_tick=8)
        return [
            (event.event_type.value, event.tick, event.payload["zone_type"], event.payload["zone_id"])
            for event in _terrain_events(context)
        ]

    assert run_sequence() == run_sequence()


def test_final_runtime_serialization_includes_active_zone_memberships() -> None:
    context = _context_at(battle_uuid="phase7a-serialize", x=-1200, z=800)
    initialize_zone_memberships(context)
    actor = context.combatants_by_id["a0"]

    serialized = CombatV2SimulationKernel(max_ticks=1)._serialize_combatant_state(actor)

    assert serialized["current_terrain_zone_ids"] == ["worn_stone_floor"]
    assert serialized["current_water_zone_ids"] == ["shallow_west_pool"]
    assert serialized["current_hazard_zone_ids"] == []
    assert serialized["current_elevation_zone_ids"] == []
    assert serialized["current_cover_zone_ids"] == []


def test_integration_movement_into_water_emits_terrain_entered() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="phase7a-integration-water",
            participants=[
                _participant(
                    combatant_id="a0",
                    team_id="a",
                    hero_id=1,
                    user_id=1,
                    role="VANGUARD",
                    spawn_x_cm=-1600,
                    spawn_z_cm=800,
                    basic_attack_range_cm=120,
                    move_speed_cm_per_tick=80,
                ),
                _participant(
                    combatant_id="b0",
                    team_id="b",
                    hero_id=2,
                    user_id=2,
                    role="VANGUARD",
                    spawn_x_cm=-900,
                    spawn_z_cm=800,
                    basic_attack_range_cm=120,
                    move_speed_cm_per_tick=20,
                ),
            ],
        ),
        max_ticks=8,
    )

    assert [
        event.payload["zone_id"]
        for event in result.events
        if event.event_type == CombatV2EventType.TERRAIN_ENTERED
        and event.actor_combatant_id == "a0"
        and event.payload["zone_type"] == "water"
    ] == ["shallow_west_pool"]
