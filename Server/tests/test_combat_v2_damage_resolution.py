from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_kernel import run_battle


def _effect(
    *,
    effect_type: str = "damage",
    magnitude: float = 10.0,
    effect_target: str = "health",
) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=1,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=magnitude,
        duration_ticks=0,
        tick_interval_ticks=None,
        stack_policy="refresh",
        payload={},
    )


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    base_power: int,
    metadata: dict[str, Any] | None = None,
    cast_type: str = "INSTANT",
    cast_time_ticks: int = 0,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=skill_code,
        name=skill_code.title(),
        family="combat",
        slot_index=0,
        source_type="damage_resolution_test",
        target_type="SINGLE",
        target_team="ENEMY",
        cast_type=cast_type,
        cast_time_ticks=cast_time_ticks,
        cooldown_ticks=99,
        stamina_cost=1,
        range_cm=900,
        radius_cm=0,
        requires_vision=True,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=base_power,
        effects=[_effect(magnitude=float(base_power))],
        metadata=dict(metadata or {}),
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    max_hp: int = 100,
    attack_power: int = 10,
    defense_base: int = 0,
    armor_efficiency: float = 0.0,
    accuracy: int = 10,
    evasion: int = 10,
    critical_chance_pct: float = 0.0,
    critical_resistance_pct: float = 0.0,
    spawn_z_cm: int = 0,
    skills: list[CompiledSkill] | None = None,
    basic_attack_range_cm: int = 200,
    basic_attack_interval_ticks: int = 1,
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
        health_base=max_hp,
        stamina_base=100,
        defense_base=defense_base,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=5,
        willpower_base=5,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        starting_hp=max_hp,
        starting_stamina=100,
        accuracy=accuracy,
        evasion=evasion,
        critical_chance_pct=critical_chance_pct,
        critical_resistance_pct=critical_resistance_pct,
        armor_efficiency=armor_efficiency,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=100,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=basic_attack_interval_ticks,
        preferred_range_cm=basic_attack_range_cm,
        occupancy_radius_cm=60,
        spawn_x_cm=0,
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
        skills=list(skills or []),
    )


def _initial_state(
    *,
    seed_fingerprint: str,
    participants: list[CombatantSnapshot],
    battle_uuid: str | None = None,
) -> InitialBattleState:
    resolved_battle_uuid = battle_uuid or f"damage-resolution-{seed_fingerprint}"
    return InitialBattleState(
        battle_uuid=resolved_battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_damage_resolution",
        snapshot_checksum=f"checksum-{resolved_battle_uuid}",
        seed_fingerprint=seed_fingerprint,
        team_a_user_ids=[participant.user_id for participant in participants if participant.team_id == "a"],
        team_b_user_ids=[participant.user_id for participant in participants if participant.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _basic_duel_state(seed_fingerprint: str) -> InitialBattleState:
    return _initial_state(
        seed_fingerprint=seed_fingerprint,
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=101,
                user_id=201,
                max_hp=200,
                attack_power=5,
                accuracy=0,
                evasion=0,
                spawn_z_cm=-50,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=102,
                user_id=202,
                max_hp=200,
                attack_power=1,
                accuracy=0,
                evasion=150,
                spawn_z_cm=50,
            ),
        ],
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


def _run_until_event(event_type: CombatV2EventType) -> tuple[InitialBattleState, list[BattleEvent]]:
    for index in range(300):
        initial_state = _basic_duel_state(f"avoidance-{event_type.value}-{index}")
        result = run_battle(initial_state, max_ticks=20)
        events = _events_of_type(result.events, event_type, actor_id="a0")
        if events:
            return initial_state, result.events
    raise AssertionError(f"Could not find deterministic {event_type.value} sample.")


def test_basic_attack_emits_attack_start_and_miss_dodge_events() -> None:
    _, miss_stream = _run_until_event(CombatV2EventType.MISS)
    _, dodge_stream = _run_until_event(CombatV2EventType.DODGE)

    miss_types = [event.event_type for event in miss_stream if event.actor_combatant_id == "a0"]
    dodge_types = [event.event_type for event in dodge_stream if event.actor_combatant_id == "a0"]

    assert CombatV2EventType.BASIC_ATTACK_START in miss_types
    assert CombatV2EventType.ATTACK_START in miss_types
    assert miss_types.index(CombatV2EventType.ATTACK_START) < miss_types.index(CombatV2EventType.MISS)
    assert dodge_types.index(CombatV2EventType.ATTACK_START) < dodge_types.index(CombatV2EventType.DODGE)

    miss = _events_of_type(miss_stream, CombatV2EventType.MISS, actor_id="a0")[0]
    dodge = _events_of_type(dodge_stream, CombatV2EventType.DODGE, actor_id="a0")[0]
    basic_start = _events_of_type(miss_stream, CombatV2EventType.BASIC_ATTACK_START, actor_id="a0")[0]
    attack_start = _events_of_type(miss_stream, CombatV2EventType.ATTACK_START, actor_id="a0")[0]
    attack = _events_of_type(miss_stream, CombatV2EventType.ATTACK, actor_id="a0")[0]

    interval = basic_start.payload["startup_ticks"] + 1 + basic_start.payload["recovery_ticks"]
    assert basic_start.payload["effective_attack_interval_ticks"] == interval
    assert basic_start.payload["attack_variant"] in {"jab", "cross", "hook", "heavy"}
    assert basic_start.payload["animation_hint"] in {"basic_jab", "basic_cross", "basic_hook", "basic_heavy"}
    assert basic_start.presentation_hints["animation_hint"] == basic_start.payload["animation_hint"]
    assert basic_start.presentation_hints["attack_variant"] == basic_start.payload["attack_variant"]
    assert basic_start.presentation_hints["effective_attack_interval_ticks"] == interval
    assert attack_start.presentation_hints["animation_hint"] == basic_start.payload["animation_hint"]
    assert attack.presentation_hints["animation_hint"] == basic_start.payload["animation_hint"]

    assert miss.payload["amount"] == 0
    assert miss.payload["missed"] is True
    assert miss.payload["was_missed"] is True
    assert miss.presentation_hints["was_missed"] is True
    miss_start = max((e for e in miss_stream if e.event_type == CombatV2EventType.BASIC_ATTACK_START
                     and e.actor_combatant_id == "a0" and e.seq < miss.seq), key=lambda e: e.seq)
    assert miss.presentation_hints["effective_attack_interval_ticks"] == miss_start.payload["effective_attack_interval_ticks"]
    assert dodge.payload["amount"] == 0
    assert dodge.payload["dodged"] is True
    assert dodge.payload["was_dodged"] is True
    assert dodge.presentation_hints["was_dodged"] is True


def test_basic_attack_uses_crit_and_unified_mitigation() -> None:
    initial_state = _initial_state(
        seed_fingerprint="crit-basic",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=201,
                user_id=301,
                attack_power=40,
                accuracy=100,
                critical_chance_pct=100.0,
                spawn_z_cm=-50,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=202,
                user_id=302,
                max_hp=120,
                defense_base=10,
                armor_efficiency=0.25,
                evasion=0,
                spawn_z_cm=50,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=6)
    damage = _events_of_type(result.events, CombatV2EventType.DAMAGE, actor_id="a0")[0]

    assert damage.payload["raw_power"] == 40
    assert damage.payload["is_critical"] is True
    assert damage.payload["is_crit"] is True
    assert damage.presentation_hints["is_crit"] is True
    assert damage.presentation_hints["animation_hint"] == "hit_react"
    start = _events_of_type(result.events, CombatV2EventType.BASIC_ATTACK_START, actor_id="a0")[0]
    assert damage.tick == start.payload["active_tick"]
    assert damage.presentation_hints["effective_attack_interval_ticks"] == start.payload["startup_ticks"] + 1 + start.payload["recovery_ticks"]
    assert damage.payload["damage_after_crit"] == 60
    assert damage.payload["damage_after_armor"] == 40
    assert damage.payload["defense_block"] == 0
    assert damage.payload["amount"] == 40
    assert damage.payload["remaining_hp"] == 80


def test_instant_skill_direct_damage_uses_same_pipeline() -> None:
    skill = _skill(skill_instance_id=10, skill_code="pierce", base_power=50)
    initial_state = _initial_state(
        seed_fingerprint="skill-mitigation",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=301,
                user_id=401,
                attack_power=1,
                accuracy=100,
                skills=[skill],
                basic_attack_range_cm=0,
                spawn_z_cm=-100,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=302,
                user_id=402,
                max_hp=100,
                defense_base=20,
                armor_efficiency=0.5,
                evasion=0,
                basic_attack_range_cm=0,
                spawn_z_cm=100,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=1)
    attack_start = _events_of_type(result.events, CombatV2EventType.ATTACK_START, actor_id="a0")[0]
    damage = _events_of_type(result.events, CombatV2EventType.DAMAGE, actor_id="a0")[0]

    assert attack_start.payload["skill_id"] == 10
    assert attack_start.payload["cast_time_ticks"] == 0
    assert attack_start.presentation_hints["animation_hint"] == "cast"
    assert attack_start.presentation_hints["cast_time_ticks"] == 0
    assert damage.payload["attack_type"] == "skill"
    assert damage.presentation_hints["cast_time_ticks"] == 0
    assert damage.payload["raw_power"] == 50
    assert damage.payload["damage_after_armor"] == 17
    assert damage.payload["defense_block"] == 0
    assert damage.payload["amount"] == 17


def test_more_evasion_produces_more_avoids_across_deterministic_samples() -> None:
    low_avoids = 0
    high_avoids = 0
    sample_count = 64

    for index in range(sample_count):
        low_state = _initial_state(
            seed_fingerprint=f"evasion-low-{index}",
            participants=[
                _participant(
                    combatant_id="a0",
                    team_id="a",
                    hero_id=401,
                    user_id=501,
                    attack_power=8,
                    accuracy=60,
                    spawn_z_cm=-50,
                ),
                _participant(
                    combatant_id="b0",
                    team_id="b",
                    hero_id=402,
                    user_id=502,
                    evasion=20,
                    spawn_z_cm=50,
                ),
            ],
        )
        high_state = _initial_state(
            seed_fingerprint=f"evasion-high-{index}",
            participants=[
                _participant(
                    combatant_id="a0",
                    team_id="a",
                    hero_id=403,
                    user_id=503,
                    attack_power=8,
                    accuracy=60,
                    spawn_z_cm=-50,
                ),
                _participant(
                    combatant_id="b0",
                    team_id="b",
                    hero_id=404,
                    user_id=504,
                    evasion=140,
                    spawn_z_cm=50,
                ),
            ],
        )

        low_result = run_battle(low_state, max_ticks=6)
        high_result = run_battle(high_state, max_ticks=6)
        low_avoids += len(_events_of_type(low_result.events, CombatV2EventType.MISS, actor_id="a0"))
        low_avoids += len(_events_of_type(low_result.events, CombatV2EventType.DODGE, actor_id="a0"))
        high_avoids += len(_events_of_type(high_result.events, CombatV2EventType.MISS, actor_id="a0"))
        high_avoids += len(_events_of_type(high_result.events, CombatV2EventType.DODGE, actor_id="a0"))

    assert high_avoids > low_avoids


def test_more_defense_and_armor_reduce_damage() -> None:
    low_defense_state = _initial_state(
        seed_fingerprint="defense-low",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=501,
                user_id=601,
                attack_power=30,
                accuracy=100,
                spawn_z_cm=-50,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=502,
                user_id=602,
                defense_base=0,
                armor_efficiency=0.0,
                evasion=0,
                spawn_z_cm=50,
            ),
        ],
    )
    high_defense_state = _initial_state(
        seed_fingerprint="defense-high",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=503,
                user_id=603,
                attack_power=30,
                accuracy=100,
                spawn_z_cm=-50,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=504,
                user_id=604,
                defense_base=20,
                armor_efficiency=0.5,
                evasion=0,
                spawn_z_cm=50,
            ),
        ],
    )

    low_damage = _events_of_type(run_battle(low_defense_state, max_ticks=6).events, CombatV2EventType.DAMAGE, actor_id="a0")[0]
    high_damage = _events_of_type(run_battle(high_defense_state, max_ticks=6).events, CombatV2EventType.DAMAGE, actor_id="a0")[0]

    assert int(high_damage.payload["amount"]) < int(low_damage.payload["amount"])


def test_projectile_direct_damage_uses_same_pipeline() -> None:
    projectile_skill = _skill(
        skill_instance_id=20,
        skill_code="firebolt",
        base_power=50,
        cast_type="CAST",
        cast_time_ticks=0,
        metadata={
            "uses_projectile": True,
            "projectile_speed_cm_per_tick": 1000,
            "projectile_spawn_offset_cm": 0,
        },
    )
    initial_state = _initial_state(
        seed_fingerprint="projectile-mitigation",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=401,
                user_id=501,
                attack_power=1,
                accuracy=100,
                skills=[projectile_skill],
                basic_attack_range_cm=0,
                spawn_z_cm=-100,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=402,
                user_id=502,
                max_hp=100,
                defense_base=20,
                armor_efficiency=0.5,
                evasion=0,
                basic_attack_range_cm=0,
                spawn_z_cm=100,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=3)
    projectile_spawn = _events_of_type(result.events, CombatV2EventType.PROJECTILE_SPAWNED, actor_id="a0")[0]
    projectile_impact = _events_of_type(result.events, CombatV2EventType.PROJECTILE_IMPACT, actor_id="a0")[0]
    projectile_damage = [
        event
        for event in _events_of_type(result.events, CombatV2EventType.DAMAGE, actor_id="a0")
        if event.payload.get("projectile_id")
    ][0]

    assert projectile_spawn.payload["projectile_speed_cm_per_tick"] == 1000
    assert projectile_spawn.payload["impact_time_ms"] == 100
    assert projectile_spawn.presentation_hints["animation_hint"] == "fireball_shoot"
    assert projectile_spawn.presentation_hints["projectile_speed_cm_per_tick"] == 1000
    assert projectile_impact.payload["projectile_speed_cm_per_tick"] == 1000
    assert projectile_impact.presentation_hints["animation_hint"] == "hit_react"
    assert projectile_damage.payload["source_kind"] == "projectile"
    assert projectile_damage.payload["skill_id"] == 20
    assert projectile_damage.payload["projectile_speed_cm_per_tick"] == 1000
    assert projectile_damage.presentation_hints["projectile_speed_cm_per_tick"] == 1000
    assert projectile_damage.payload["raw_power"] == 50
    assert projectile_damage.payload["damage_after_armor"] == 17
    assert projectile_damage.payload["defense_block"] == 0
    assert projectile_damage.payload["amount"] == 17
    assert projectile_damage.payload["remaining_hp"] == 83


def test_damage_resolution_rolls_are_replay_deterministic() -> None:
    initial_state, _ = _run_until_event(CombatV2EventType.DODGE)

    first = run_battle(initial_state, max_ticks=20)
    second = run_battle(initial_state, max_ticks=20)

    assert [event.model_dump(mode="json") for event in first.events] == [
        event.model_dump(mode="json") for event in second.events
    ]
    assert first.final_combatant_states == second.final_combatant_states
