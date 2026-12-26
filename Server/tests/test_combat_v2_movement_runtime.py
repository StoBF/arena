from __future__ import annotations

from collections.abc import Iterable

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.movement_runtime import decide_movement
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.threat_runtime import record_damage_threat


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    role: str,
    max_hp: int = 120,
    starting_hp: int | None = None,
    attack_power: int = 10,
    spawn_x_cm: int = 220,
    spawn_z_cm: int = 0,
    move_speed_cm_per_tick: int = 120,
    basic_attack_range_cm: int = 120,
    preferred_range_cm: int | None = None,
    team_directive: dict[str, object] | None = None,
) -> CombatantSnapshot:
    resolved_preferred_range_cm = (
        preferred_range_cm
        if preferred_range_cm is not None
        else basic_attack_range_cm
    )
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=0,
        display_name=combatant_id,
        primary_role=role,
        secondary_role=None,
        health_base=max_hp,
        stamina_base=100,
        defense_base=0,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=5,
        willpower_base=5,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        starting_hp=max_hp if starting_hp is None else starting_hp,
        starting_stamina=100,
        accuracy=100,
        evasion=0,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=move_speed_cm_per_tick,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=10,
        preferred_range_cm=resolved_preferred_range_cm,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=0 if team_id == "a" else 180,
        order_stance="control" if role == "CONTROLLER" else "attack",
        order_primary_action="basic_attack",
        order_primary_target=None,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive={} if team_directive is None else team_directive,
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=[],
    )


def _initial_state(
    *,
    battle_uuid: str,
    seed_fingerprint: str,
    participants: list[CombatantSnapshot],
) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_movement_runtime",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=seed_fingerprint,
        team_a_user_ids=[participant.user_id for participant in participants if participant.team_id == "a"],
        team_b_user_ids=[participant.user_id for participant in participants if participant.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _events_of_type(
    events: Iterable[BattleEvent],
    event_type: CombatV2EventType,
    *,
    actor_id: str | None = None,
) -> list[BattleEvent]:
    return [
        event
        for event in events
        if event.event_type == event_type
        and (actor_id is None or event.actor_combatant_id == actor_id)
    ]


def test_ranged_controller_kites_melee_and_movement_is_deterministic() -> None:
    initial_state = _initial_state(
        battle_uuid="movement-ranged-vs-melee",
        seed_fingerprint="movement-ranged-vs-melee-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=101,
                user_id=201,
                role="CONTROLLER",
                spawn_z_cm=0,
                basic_attack_range_cm=900,
                preferred_range_cm=900,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=102,
                user_id=202,
                role="VANGUARD",
                spawn_z_cm=300,
                basic_attack_range_cm=120,
                preferred_range_cm=120,
            ),
        ],
    )

    first = run_battle(initial_state, max_ticks=2)
    second = run_battle(initial_state, max_ticks=2)
    ranged_moves = _events_of_type(first.events, CombatV2EventType.MOVE, actor_id="a0")

    assert ranged_moves
    assert ranged_moves[0].payload["movement_reason"] == "engage"
    assert ranged_moves[0].payload["movement_duration_ms"] == 100
    assert ranged_moves[0].presentation_hints["animation_hint"] == "run"
    assert ranged_moves[0].presentation_hints["movement_reason"] == "engage"
    assert ranged_moves[0].payload["basic_attack_range_cm"] == 130
    assert ranged_moves[0].payload["melee_engage_distance_cm"] == 110
    assert ranged_moves[0].payload["to"]["z"] > ranged_moves[0].payload["from"]["z"]
    assert [event.model_dump(mode="json") for event in first.events] == [
        event.model_dump(mode="json") for event in second.events
    ]


def test_low_hp_support_retreats_to_safe_point() -> None:
    initial_state = _initial_state(
        battle_uuid="movement-low-hp-retreat",
        seed_fingerprint="movement-low-hp-retreat-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=201,
                user_id=301,
                role="SUPPORT",
                max_hp=100,
                starting_hp=15,
                spawn_z_cm=-100,
                basic_attack_range_cm=80,
                preferred_range_cm=1000,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=202,
                user_id=302,
                role="VANGUARD",
                spawn_z_cm=0,
                basic_attack_range_cm=120,
                preferred_range_cm=120,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=1)
    support_moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")

    assert support_moves
    assert support_moves[0].payload["movement_reason"] == "retreat"
    assert support_moves[0].presentation_hints["animation_hint"] == "run"
    assert support_moves[0].presentation_hints["movement_reason"] == "retreat"
    safe_point = support_moves[0].payload["safe_point"]
    assert safe_point["z"] == -1600
    assert isinstance(safe_point["x"], int)
    assert support_moves[0].payload["to"]["z"] < support_moves[0].payload["from"]["z"]


def test_out_of_attack_range_forces_engage_not_hold_jitter() -> None:
    initial_state = _initial_state(
        battle_uuid="movement-forced-engage-outside-attack-range",
        seed_fingerprint="movement-forced-engage-outside-attack-range-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=301,
                user_id=401,
                role="STRIKER",
                spawn_z_cm=0,
                basic_attack_range_cm=100,
                preferred_range_cm=100,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=302,
                user_id=402,
                role="STRIKER",
                spawn_z_cm=200,
                basic_attack_range_cm=100,
                preferred_range_cm=100,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=1)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")

    assert moves
    assert moves[0].payload["movement_reason"] == "engage"
    assert moves[0].payload["distance_cm"] == 200
    assert moves[0].payload["to"]["z"] > moves[0].payload["from"]["z"]


def test_engage_when_distance_exceeds_preferred_or_attack_threshold() -> None:
    initial_state = _initial_state(
        battle_uuid="movement-forced-engage-outside-threshold",
        seed_fingerprint="movement-forced-engage-outside-threshold-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=311,
                user_id=411,
                role="STRIKER",
                spawn_z_cm=0,
                basic_attack_range_cm=100,
                preferred_range_cm=60,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=312,
                user_id=412,
                role="STRIKER",
                spawn_z_cm=120,
                basic_attack_range_cm=100,
                preferred_range_cm=100,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=1)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")

    assert moves
    assert moves[0].payload["movement_reason"] == "engage"
    assert moves[0].payload["distance_cm"] == 120


def test_hold_range_only_within_narrow_stabilization_band() -> None:
    initial_state = _initial_state(
        battle_uuid="movement-hold-band-narrow-stabilization",
        seed_fingerprint="movement-hold-band-narrow-stabilization-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=321,
                user_id=421,
                role="STRIKER",
                spawn_z_cm=0,
                basic_attack_range_cm=100,
                preferred_range_cm=100,
                move_speed_cm_per_tick=20,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=322,
                user_id=422,
                role="STRIKER",
                spawn_z_cm=100,
                basic_attack_range_cm=100,
                preferred_range_cm=100,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=1)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")
    attacks = _events_of_type(result.events, CombatV2EventType.ATTACK_START, actor_id="a0")

    assert moves == []
    assert attacks


def test_ranged_fireball_user_maintains_preferred_range_over_basic_range() -> None:
    initial_state = _initial_state(
        battle_uuid="movement-ranged-preferred-over-basic",
        seed_fingerprint="movement-ranged-preferred-over-basic-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=331,
                user_id=431,
                role="CONTROLLER",
                spawn_z_cm=0,
                basic_attack_range_cm=120,
                preferred_range_cm=900,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=332,
                user_id=432,
                role="VANGUARD",
                spawn_z_cm=500,
                basic_attack_range_cm=120,
                preferred_range_cm=120,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=1)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")

    assert moves
    assert moves[0].payload["movement_reason"] == "engage"
    assert moves[0].payload["basic_attack_range_cm"] == 120
    assert moves[0].payload["to"]["z"] > moves[0].payload["from"]["z"]


def test_rooted_low_hp_unit_cannot_retreat() -> None:
    initial_state = _initial_state(
        battle_uuid="movement-rooted-low-hp",
        seed_fingerprint="movement-rooted-low-hp-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=341,
                user_id=441,
                role="SUPPORT",
                max_hp=100,
                starting_hp=10,
                spawn_z_cm=0,
                preferred_range_cm=900,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=342,
                user_id=442,
                role="VANGUARD",
                spawn_z_cm=80,
            ),
        ],
    )
    context = SimulationContext.from_initial_state(initial_state)
    rooted = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    rooted.control_state = "root"

    decision = decide_movement(
        context=context,
        combatant=rooted,
        target=target,
        move_speed_cm=120,
    )

    assert decision is None


def test_faster_ranged_unit_creates_distance_faster() -> None:
    slow_state = _initial_state(
        battle_uuid="movement-slow-kite",
        seed_fingerprint="movement-kite-speed-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=351,
                user_id=451,
                role="CONTROLLER",
                spawn_z_cm=0,
                move_speed_cm_per_tick=40,
                basic_attack_range_cm=120,
                preferred_range_cm=900,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=352,
                user_id=452,
                role="VANGUARD",
                    spawn_z_cm=300,
            ),
        ],
    )
    fast_state = slow_state.model_copy(
        update={
            "battle_uuid": "movement-fast-kite",
            "participants": [
                slow_state.participants[0].model_copy(update={"move_speed_cm_per_tick": 140}),
                slow_state.participants[1],
            ],
        }
    )

    slow_result = run_battle(slow_state, max_ticks=1)
    fast_result = run_battle(fast_state, max_ticks=1)
    slow_move = _events_of_type(slow_result.events, CombatV2EventType.MOVE, actor_id="a0")[0]
    fast_move = _events_of_type(fast_result.events, CombatV2EventType.MOVE, actor_id="a0")[0]

    assert slow_move.payload["movement_reason"] == "engage"
    assert fast_move.payload["movement_reason"] == "engage"
    assert int(fast_move.payload["to"]["z"]) > int(slow_move.payload["to"]["z"])


def test_protect_ally_directive_repositions_guardian_toward_guard_position() -> None:
    initial_state = _initial_state(
        battle_uuid="movement-protect-ally",
        seed_fingerprint="movement-protect-ally-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=361,
                user_id=461,
                role="VANGUARD",
                spawn_x_cm=-900,
                spawn_z_cm=0,
                team_directive={"protected_ally": "362"},
            ),
            _participant(
                combatant_id="a1",
                team_id="a",
                hero_id=362,
                user_id=462,
                role="SUPPORT",
                spawn_x_cm=220,
                spawn_z_cm=0,
                preferred_range_cm=900,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=363,
                user_id=463,
                role="STRIKER",
                spawn_x_cm=240,
                spawn_z_cm=0,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=1)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")

    assert moves
    assert moves[0].payload["movement_reason"] == "reposition"
    assert moves[0].payload["protected_ally_id"] == "a1"
    assert moves[0].payload["to"]["x"] > moves[0].payload["from"]["x"]


def test_recent_damage_source_triggers_reposition_away_from_source() -> None:
    initial_state = _initial_state(
        battle_uuid="movement-recent-damage-reposition",
        seed_fingerprint="movement-recent-damage-reposition-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=371,
                user_id=471,
                role="STRIKER",
                spawn_z_cm=0,
                basic_attack_range_cm=120,
                preferred_range_cm=120,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=372,
                user_id=472,
                role="STRIKER",
                spawn_z_cm=80,
            ),
        ],
    )
    context = SimulationContext.from_initial_state(initial_state)
    actor = context.combatants_by_id["a0"]
    source = context.combatants_by_id["b0"]
    actor.last_attacker_id = "b0"
    record_damage_threat(source=source, target=actor, amount=12)

    decision = decide_movement(
        context=context,
        combatant=actor,
        target=source,
        move_speed_cm=120,
    )

    assert decision is not None
    assert decision.movement_reason == "reposition"
    assert decision.recent_damage_source_id == "b0"
    assert decision.next_z_cm < actor.position_z_cm
