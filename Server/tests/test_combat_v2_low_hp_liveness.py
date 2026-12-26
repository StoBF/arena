from __future__ import annotations

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import (
    RETREAT_MODE_BUDGET_TICKS,
    CombatV2SimulationKernel,
    run_battle,
)
from app.services.combat_v2.threat_runtime import record_damage_threat
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def _low_hp_support_duel_state(*, battle_uuid: str):
    return _initial_state(
        battle_uuid=battle_uuid,
        seed_fingerprint=f"{battle_uuid}-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=16,
                user_id=1,
                role="SUPPORT",
                max_hp=183,
                starting_hp=183,
                attack_power=12,
                spawn_x_cm=-300,
                spawn_z_cm=0,
                move_speed_cm_per_tick=46,
                basic_attack_range_cm=130,
                preferred_range_cm=130,
            ).model_copy(update={"stamina_base": 131, "starting_stamina": 131}),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=20,
                user_id=2,
                role="SUPPORT",
                max_hp=236,
                starting_hp=236,
                attack_power=14,
                spawn_x_cm=300,
                spawn_z_cm=0,
                move_speed_cm_per_tick=48,
                basic_attack_range_cm=130,
                preferred_range_cm=130,
            ).model_copy(update={"stamina_base": 147, "starting_stamina": 147}),
        ],
    )


def test_ready_melee_attack_preempts_low_hp_recent_damage_reposition() -> None:
    state = _initial_state(
        battle_uuid="low-hp-ready-attack-preempts-reposition",
        seed_fingerprint="low-hp-ready-attack-preempts-reposition-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="SUPPORT",
                max_hp=180,
                starting_hp=48,
                spawn_x_cm=0,
                spawn_z_cm=-500,
                basic_attack_range_cm=130,
                preferred_range_cm=130,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="SUPPORT",
                max_hp=180,
                spawn_x_cm=100,
                spawn_z_cm=-500,
                basic_attack_range_cm=130,
                preferred_range_cm=130,
            ),
        ],
    )
    context = SimulationContext.from_initial_state(state, enable_decision_trace=True)
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    actor.last_attacker_id = target.snapshot.combatant_id
    record_damage_threat(source=target, target=actor, amount=24)

    CombatV2SimulationKernel(max_ticks=1)._process_tick(context)

    assert any(
        event.event_type == CombatV2EventType.ATTACK_START and event.actor_combatant_id == "a0"
        for event in context.events
    )
    assert actor.pending_basic_attack is not None  # Attack starts before any low-HP reposition.
    assert not any(
        event.event_type == CombatV2EventType.MOVE
        and event.actor_combatant_id == "a0"
        and event.payload.get("movement_reason") == "reposition"
        for event in context.events
    )


def test_low_hp_recent_damage_reposition_exits_after_budget_and_arms_cooldown() -> None:
    state = _initial_state(
        battle_uuid="low-hp-reposition-budget",
        seed_fingerprint="low-hp-reposition-budget-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="SUPPORT",
                max_hp=180,
                starting_hp=48,
                spawn_x_cm=0,
                spawn_z_cm=-500,
                basic_attack_range_cm=130,
                preferred_range_cm=130,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="SUPPORT",
                max_hp=180,
                spawn_x_cm=100,
                spawn_z_cm=-500,
                basic_attack_range_cm=130,
                preferred_range_cm=130,
            ),
        ],
    )
    context = SimulationContext.from_initial_state(state, enable_decision_trace=True)
    kernel = CombatV2SimulationKernel(max_ticks=20)
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    actor.last_attacker_id = target.snapshot.combatant_id
    actor.next_basic_attack_tick = 999
    record_damage_threat(source=target, target=actor, amount=24)

    for tick in range(RETREAT_MODE_BUDGET_TICKS + 2):
        context.current_tick = tick
        kernel._move_for_positioning(
            context=context,
            combatant=actor,
            target=target,
            selected_combat_action="basic_attack",
            combat_action_ready=False,
        )
        actor.next_basic_attack_tick = 999

    exits = [event for event in context.events if event.event_type == CombatV2EventType.RETREAT_EXIT]
    assert exits
    assert exits[-1].payload["exit_reason"] in {"budget_expired", "no_distance_gain"}
    assert actor.retreat_mode_active is False
    assert actor.retreat_cooldown_until_tick > context.current_tick
    assert actor.forced_reengage_until_tick > context.current_tick


def test_stamina_reserve_blocks_chase_until_recovery_allows_future_attack() -> None:
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        role="STRIKER",
        max_hp=100,
        attack_power=5,
        move_speed_cm_per_tick=60,
        basic_attack_range_cm=130,
        preferred_range_cm=130,
        spawn_x_cm=-300,
        spawn_z_cm=-500,
    ).model_copy(update={"stamina_base": 20, "starting_stamina": 4})
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        role="VANGUARD",
        max_hp=300,
        attack_power=1,
        spawn_x_cm=-120,
        spawn_z_cm=-500,
        move_speed_cm_per_tick=0,
        basic_attack_range_cm=130,
        preferred_range_cm=130,
    )
    result = run_battle(
        _initial_state(
            battle_uuid="stamina-reserve-recovers-to-attack",
            seed_fingerprint="stamina-reserve-recovers-to-attack-seed",
            participants=[attacker, defender],
        ),
        max_ticks=30,
        enable_decision_trace=True,
    )
    assert result.decision_trace is not None
    reserve_rows = [
        row
        for row in result.decision_trace.rows
        if row.actor == "a0" and row.reason in {"engage_blocked_stamina_reserve", "movement_blocked_stamina_reserve"}
    ]
    attack_ticks = [
        int(event.tick)
        for event in result.events
        if event.event_type == CombatV2EventType.ATTACK and event.actor_combatant_id == "a0"
    ]

    assert reserve_rows
    assert reserve_rows[0].raw_payload is not None
    assert reserve_rows[0].raw_payload["stamina_reserved_for_attack"] is True
    assert reserve_rows[0].raw_payload["movement_stamina_cost"] > 0
    assert attack_ticks
    assert attack_ticks[0] > int(reserve_rows[0].tick or 0)


def test_low_hp_1v1_does_not_spend_700_ticks_moving_without_damage_after_contact() -> None:
    result = run_battle(
        _low_hp_support_duel_state(battle_uuid="low-hp-no-endless-chase"),
        max_ticks=1200,
        enable_decision_trace=True,
    )
    damage_ticks = [
        int(event.tick)
        for event in result.events
        if event.event_type == CombatV2EventType.DAMAGE and int(event.payload.get("amount", 0)) > 0
    ]
    move_ticks = [
        int(event.tick)
        for event in result.events
        if event.event_type == CombatV2EventType.MOVE
    ]

    assert damage_ticks
    assert move_ticks
    assert result.end_reason != "time_limit"
    boundaries = damage_ticks + [int(result.total_ticks)]
    max_gap = max(later - earlier for earlier, later in zip(boundaries, boundaries[1:]))
    assert max_gap < 700
