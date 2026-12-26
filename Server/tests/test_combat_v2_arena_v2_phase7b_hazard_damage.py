"""Arena V2 Phase 7B hazard damage tick tests."""

from __future__ import annotations

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.hazard_runtime import (
    initialize_hazard_schedules,
    resolve_hazard_ticks,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.zone_membership_runtime import (
    initialize_zone_memberships,
    update_zone_memberships,
)
from tests.test_combat_v2_arena_v2_phase6_tactical_movement import _initial_state, _participant


def _context_at(
    *,
    battle_uuid: str,
    x: int,
    z: int,
    hp: int = 40,
    tags: list[str] | None = None,
) -> SimulationContext:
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
                max_hp=hp,
                starting_hp=hp,
                tag_codes=tags or [],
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


def _hazard_events(context: SimulationContext) -> list:
    return [event for event in context.events if event.event_type == CombatV2EventType.HAZARD_DAMAGE]


def test_entering_hazard_schedules_first_tick() -> None:
    context = _context_at(battle_uuid="phase7b-schedule-enter", x=900, z=-800)
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)
    actor = context.combatants_by_id["a0"]

    actor.position_x_cm = 1200
    actor.position_z_cm = -800
    update_zone_memberships(context=context, combatant=actor, current_tick=2)

    assert actor.hazard_next_tick_by_zone_id == {"small_fire_east_breach": 7}


def test_no_damage_before_first_tick_delay() -> None:
    context = _context_at(battle_uuid="phase7b-no-early-damage", x=1200, z=-800)
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)

    resolve_hazard_ticks(context=context, current_tick=4)

    assert _hazard_events(context) == []
    assert context.combatants_by_id["a0"].hp == 40


def test_hazard_damage_applies_at_deterministic_interval() -> None:
    context = _context_at(battle_uuid="phase7b-interval", x=1200, z=-800)
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)
    actor = context.combatants_by_id["a0"]

    resolve_hazard_ticks(context=context, current_tick=5)
    resolve_hazard_ticks(context=context, current_tick=9)
    resolve_hazard_ticks(context=context, current_tick=10)

    events = _hazard_events(context)
    assert [event.tick for event in events] == [5, 10]
    assert [event.payload["amount"] for event in events] == [8, 8]
    assert actor.hp == 24
    assert actor.hazard_next_tick_by_zone_id == {"small_fire_east_breach": 15}


def test_exiting_hazard_cancels_future_ticks() -> None:
    context = _context_at(battle_uuid="phase7b-exit-cancel", x=1200, z=-800)
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)
    actor = context.combatants_by_id["a0"]

    actor.position_x_cm = 900
    actor.position_z_cm = -800
    update_zone_memberships(context=context, combatant=actor, current_tick=3)
    resolve_hazard_ticks(context=context, current_tick=10)

    assert actor.hazard_next_tick_by_zone_id == {}
    assert _hazard_events(context) == []
    assert actor.hp == 40


def test_dead_combatants_do_not_receive_hazard_ticks() -> None:
    context = _context_at(battle_uuid="phase7b-dead-skip", x=1200, z=-800)
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)
    actor = context.combatants_by_id["a0"]
    actor.state = "dead"
    actor.hp = 0

    resolve_hazard_ticks(context=context, current_tick=5)

    assert _hazard_events(context) == []


def test_hazard_damage_can_kill_and_emit_death_without_enemy_kill() -> None:
    context = _context_at(battle_uuid="phase7b-kill", x=1200, z=-800, hp=8)
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)
    result = resolve_hazard_ticks(context=context, current_tick=5)[0]

    CombatV2SimulationKernel(max_ticks=10)._handle_environment_death(
        context=context,
        hazard_result=result,
    )
    assert context.check_terminal_state()

    event_types = [event.event_type for event in context.events]
    death = [event for event in context.events if event.event_type == CombatV2EventType.DEATH][0]
    assert CombatV2EventType.HAZARD_DAMAGE in event_types
    assert CombatV2EventType.KILL not in event_types
    assert death.payload["killer_id"] is None
    assert death.payload["source_type"] == "hazard"
    assert death.payload["source_zone_id"] == "small_fire_east_breach"
    assert context.winner_team == "b"


def test_repeated_hazard_resolution_is_identical() -> None:
    def run_sequence() -> list[tuple[int, str, int, int]]:
        context = _context_at(battle_uuid="phase7b-repeatable", x=1200, z=-800)
        initialize_zone_memberships(context)
        initialize_hazard_schedules(context)
        for tick in range(0, 16):
            resolve_hazard_ticks(context=context, current_tick=tick)
        return [
            (
                event.tick,
                event.payload["zone_id"],
                event.payload["amount"],
                event.payload["remaining_hp"],
            )
            for event in _hazard_events(context)
        ]

    assert run_sequence() == run_sequence()


def test_hazard_payload_includes_required_fields() -> None:
    context = _context_at(battle_uuid="phase7b-payload", x=1200, z=-800)
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)

    resolve_hazard_ticks(context=context, current_tick=5)
    payload = _hazard_events(context)[0].payload

    assert payload["zone_id"] == "small_fire_east_breach"
    assert payload["hazard_type"] == "fire"
    assert payload["damage_type"] == "fire"
    assert payload["amount"] == 8
    assert payload["remaining_hp"] == 32
    assert payload["position"] == {"x": 1200, "z": -800}
    assert payload["resisted"] is False


def test_water_zone_does_not_create_hazard_tick() -> None:
    context = _context_at(battle_uuid="phase7b-water-no-hazard", x=-1200, z=800)
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)
    actor = context.combatants_by_id["a0"]

    assert actor.current_water_zone_ids == ["shallow_west_pool"]
    assert actor.current_hazard_zone_ids == []
    assert actor.hazard_next_tick_by_zone_id == {}
    resolve_hazard_ticks(context=context, current_tick=20)
    assert _hazard_events(context) == []


def test_fire_immune_combatant_emits_resisted_zero_damage() -> None:
    context = _context_at(
        battle_uuid="phase7b-fire-immune",
        x=1200,
        z=-800,
        tags=["fire_immune"],
    )
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)
    actor = context.combatants_by_id["a0"]

    resolve_hazard_ticks(context=context, current_tick=5)

    event = _hazard_events(context)[0]
    assert event.payload["amount"] == 0
    assert event.payload["remaining_hp"] == 40
    assert event.payload["resisted"] is True
    assert actor.hp == 40
