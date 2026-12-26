"""Deterministic smoke coverage for current playable Combat V2 behavior."""

from __future__ import annotations

from collections.abc import Iterable

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.arena.arena_checksum import compute_arena_checksum
from app.services.combat_v2.arena.arena_schema import ArenaBounds, ArenaDefinition
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.stat_formulas import BASIC_MELEE_ATTACK_RANGE_CM


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    spawn_x_cm: int,
    spawn_z_cm: int,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=0,
        display_name=combatant_id,
        primary_role="STRIKER",
        secondary_role=None,
        health_base=220,
        stamina_base=100,
        defense_base=20,
        vision_base=20,
        speed_base=18,
        agility_base=18,
        luck_base=5,
        willpower_base=8,
        equipment_bonus={},
        perk_bonus={},
        max_hp=220,
        starting_hp=220,
        starting_stamina=100,
        accuracy=130,
        evasion=15,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=32,
        move_speed_cm_per_tick=55,
        basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        basic_attack_interval_ticks=8,
        preferred_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=0 if team_id == "a" else 180,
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


def _state() -> InitialBattleState:
    arena = _open_arena_definition()
    return InitialBattleState(
        battle_uuid="combat-v2-current-behavior-smoke",
        room_id=1,
        mode="one_v_one",
        arena_id=arena.arena_id,
        arena_version=arena.arena_version,
        arena_checksum=arena.checksum,
        tick_rate=10,
        sim_version="combat_v2_current_behavior_smoke",
        snapshot_checksum="checksum-combat-v2-current-behavior-smoke",
        seed_fingerprint="seed-combat-v2-current-behavior-smoke",
        team_a_user_ids=[1],
        team_b_user_ids=[2],
        team_directives={"a": {}, "b": {}},
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-600, spawn_z_cm=0),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=600, spawn_z_cm=0),
        ],
        build_warnings=[],
    )


def _open_arena_definition() -> ArenaDefinition:
    definition = ArenaDefinition(
        arena_id="smoke_open_arena",
        arena_version=1,
        checksum="sha256:" + "0" * 64,
        units="cm",
        bounds=ArenaBounds(min_x=-2000, max_x=2000, min_z=-1200, max_z=1200),
        spawn_zones=[],
        obstacles=[],
        terrain_zones=[],
        cover_zones=[],
        elevation_zones=[],
        water_zones=[],
        hazard_zones=[],
        jumpable_barriers=[],
        search_waypoints=[],
        client_metadata={},
    )
    return ArenaDefinition.model_validate(
        {
            **definition.model_dump(mode="json"),
            "checksum": compute_arena_checksum(definition),
        }
    )


def _events_of_type(events: Iterable[BattleEvent], event_type: CombatV2EventType) -> list[BattleEvent]:
    return [event for event in events if event.event_type == event_type]


def _max_consecutive_hold_range_move_ticks(events: Iterable[BattleEvent]) -> int:
    best = 0
    by_actor: dict[str, list[int]] = {}
    for event in events:
        if event.event_type != CombatV2EventType.MOVE:
            continue
        if event.payload.get("movement_reason") != "hold_range":
            continue
        actor_id = str(event.actor_combatant_id or "")
        by_actor.setdefault(actor_id, []).append(int(event.tick))

    for ticks in by_actor.values():
        previous_tick: int | None = None
        current = 0
        for tick in sorted(ticks):
            current = current + 1 if previous_tick is not None and tick == previous_tick + 1 else 1
            best = max(best, current)
            previous_tick = tick
    return best


def test_current_1v1_combat_behavior_smoke(monkeypatch) -> None:
    result = run_battle(_state(), max_ticks=600, enable_decision_trace=True)
    move_events = _events_of_type(result.events, CombatV2EventType.MOVE)
    attack_or_skill_events = [
        event
        for event in result.events
        if event.event_type
        in {
            CombatV2EventType.ATTACK,
            CombatV2EventType.SKILL_CAST_START,
            CombatV2EventType.SKILL_CAST_COMMIT,
        }
    ]

    assert result.end_reason == "elimination"
    assert move_events
    assert attack_or_skill_events
    assert _max_consecutive_hold_range_move_ticks(result.events) <= 10

    for event in move_events:
        payload = event.payload
        assert "movement_reason" in payload
        assert "distance_to_target_cm" in payload
        assert "preferred_range_cm" in payload
        assert "basic_attack_range_cm" in payload
        assert "current_move_speed_cm_per_tick" in payload
