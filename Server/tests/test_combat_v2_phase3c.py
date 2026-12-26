"""Combat V2 Phase 3C interrupt and cast-cancellation tests."""

from __future__ import annotations

from uuid import uuid4

from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_kernel import run_battle


def _effect(
    *,
    effect_row_id: int,
    effect_type: str,
    effect_target: str = "health",
    magnitude: float = 0.0,
    duration_ticks: int = 0,
    payload: dict | None = None,
) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=effect_row_id,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=magnitude,
        duration_ticks=duration_ticks,
        payload=payload or {},
    )


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    effects: list[CompiledEffect],
    cast_time_ticks: int = 0,
    cooldown_ticks: int = 5,
    stamina_cost: int = 0,
    range_cm: int = 100,
    target_team: str = "ENEMY",
    target_type: str = "SINGLE",
    base_power: int = 0,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=skill_code,
        name=skill_code,
        family="combat",
        slot_index=0,
        source_type="hero_skill",
        target_type=target_type,
        target_team=target_team,
        cast_type="CAST" if cast_time_ticks > 0 else "INSTANT",
        cast_time_ticks=cast_time_ticks,
        cooldown_ticks=cooldown_ticks,
        stamina_cost=stamina_cost,
        range_cm=range_cm,
        radius_cm=0,
        requires_vision=True,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=base_power,
        effects=list(effects),
        metadata={},
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
    skills: list[CompiledSkill],
    spawn_z_cm: int,
    attack_power: int = 5,
    move_speed_cm_per_tick: int = 100,
    basic_attack_range_cm: int = 100,
    max_hp: int = 50,
    spawn_x_cm: int = 900,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=slot_index,
        display_name=combatant_id,
        primary_role="STRIKER",
        secondary_role=None,
        health_base=max_hp,
        stamina_base=50,
        defense_base=0,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=0,
        willpower_base=0,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        accuracy=0,
        evasion=0,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=move_speed_cm_per_tick,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=1,
        preferred_range_cm=basic_attack_range_cm,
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
        skills=list(skills),
    )


def _initial_state(
    participants: list[CombatantSnapshot],
    *,
    battle_uuid: str | None = None,
) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid or str(uuid4()),
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase3c",
        snapshot_checksum="phase3c-checksum",
        seed_fingerprint="phase3c-seed",
        team_a_user_ids=[p.user_id for p in participants if p.team_id == "a"],
        team_b_user_ids=[p.user_id for p in participants if p.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _events_for_actor(events, *, actor_id: str, event_type: CombatV2EventType | None = None):
    filtered = [event for event in events if event.actor_combatant_id == actor_id]
    if event_type is not None:
        filtered = [event for event in filtered if event.event_type == event_type]
    return filtered


def test_stun_interrupt_before_commit_clears_cast_without_spend_or_cooldown():
    stun_skill = _skill(
        skill_instance_id=1,
        skill_code="stun",
        effects=[_effect(effect_row_id=1, effect_type="stun", duration_ticks=3)],
        range_cm=100,
    )
    delayed_cast = _skill(
        skill_instance_id=2,
        skill_code="charged_bolt",
        effects=[_effect(effect_row_id=2, effect_type="damage", magnitude=20)],
        cast_time_ticks=1,
        cooldown_ticks=5,
        stamina_cost=7,
        range_cm=300,
        base_power=20,
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=1,
        user_id=101,
        skills=[stun_skill],
        spawn_z_cm=0,
    )
    caster = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=2,
        user_id=102,
        skills=[delayed_cast],
        spawn_z_cm=200,
        move_speed_cm_per_tick=0,
    )

    result = run_battle(_initial_state([attacker, caster]), max_ticks=2)
    interrupted = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_INTERRUPTED)
    commits = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_CAST_COMMIT)
    stamina_spent = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.STAMINA_SPENT)
    cooldown_started = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.COOLDOWN_STARTED)
    damage_events = [
        event
        for event in result.events
        if event.actor_combatant_id == "b0"
        and event.event_type in {CombatV2EventType.DAMAGE, CombatV2EventType.HEAL}
    ]

    assert len(interrupted) == 1
    assert interrupted[0].tick == 1
    assert interrupted[0].payload == {
        "skill_id": 2,
        "skill_code": "charged_bolt",
        "target_id": "a0",
        "reason": "interrupted",
        "interrupted_by_control": "stun",
    }
    assert commits == []
    assert stamina_spent == []
    assert cooldown_started == []
    assert damage_events == []

    final_state = next(state for state in result.final_combatant_states if state["combatant_id"] == "b0")
    assert final_state["current_cast_skill_id"] is None
    assert final_state["cast_started_tick"] is None
    assert final_state["cast_commit_tick"] is None
    assert final_state["cast_end_tick"] is None
    assert final_state["cast_target_ids"] == []
    assert final_state["stamina"] == 50
    assert final_state["cooldowns_until_tick"] == {}


def test_same_tick_stun_interrupt_ordering_is_deterministic_and_replay_safe():
    stun_skill = _skill(
        skill_instance_id=1,
        skill_code="stun",
        effects=[_effect(effect_row_id=1, effect_type="stun", duration_ticks=3)],
        range_cm=100,
    )
    delayed_cast = _skill(
        skill_instance_id=2,
        skill_code="charged_bolt",
        effects=[_effect(effect_row_id=2, effect_type="damage", magnitude=20)],
        cast_time_ticks=1,
        cooldown_ticks=5,
        stamina_cost=7,
        range_cm=300,
        base_power=20,
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=3,
        user_id=103,
        skills=[stun_skill],
        spawn_z_cm=0,
    )
    caster = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=4,
        user_id=104,
        skills=[delayed_cast],
        spawn_z_cm=200,
        move_speed_cm_per_tick=0,
    )

    result = run_battle(_initial_state([attacker, caster]), max_ticks=2)
    control_applied = next(
        event
        for event in result.events
        if event.event_type == CombatV2EventType.CONTROL_APPLIED
        and event.actor_combatant_id == "a0"
    )
    interrupted = next(
        event
        for event in result.events
        if event.event_type == CombatV2EventType.SKILL_INTERRUPTED
        and event.actor_combatant_id == "b0"
    )

    assert control_applied.tick == 1
    assert interrupted.tick == 1
    assert control_applied.seq < interrupted.seq
    assert interrupted.payload["interrupted_by_control"] == "stun"


def test_root_does_not_interrupt_active_cast_and_rooted_combatant_does_not_move():
    root_skill = _skill(
        skill_instance_id=3,
        skill_code="root",
        effects=[_effect(effect_row_id=3, effect_type="root", duration_ticks=4)],
        cooldown_ticks=5,
        range_cm=300,
    )
    delayed_cast = _skill(
        skill_instance_id=4,
        skill_code="charged_bolt",
        effects=[_effect(effect_row_id=4, effect_type="damage", magnitude=20)],
        cast_time_ticks=1,
        cooldown_ticks=5,
        stamina_cost=7,
        range_cm=500,
        base_power=20,
    )
    rooter = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=5,
        user_id=105,
        skills=[root_skill],
        spawn_z_cm=0,
    )
    caster = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=6,
        user_id=106,
        skills=[delayed_cast],
        spawn_z_cm=400,
        move_speed_cm_per_tick=100,
    )

    result = run_battle(_initial_state([rooter, caster]), max_ticks=3)
    interrupted = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_INTERRUPTED)
    commits = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_CAST_COMMIT)
    moves = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.MOVE)

    assert interrupted == []
    assert len(commits) == 1
    assert commits[0].tick == 1
    assert moves == []


def test_silence_does_not_interrupt_active_cast_and_blocks_later_cast_start():
    silence_skill = _skill(
        skill_instance_id=5,
        skill_code="silence",
        effects=[_effect(effect_row_id=5, effect_type="silence", duration_ticks=3)],
        cooldown_ticks=5,
        range_cm=100,
    )
    delayed_cast = _skill(
        skill_instance_id=6,
        skill_code="charged_bolt",
        effects=[_effect(effect_row_id=6, effect_type="damage", magnitude=20)],
        cast_time_ticks=1,
        cooldown_ticks=0,
        stamina_cost=7,
        range_cm=300,
        base_power=20,
    )
    silencer = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=7,
        user_id=107,
        skills=[silence_skill],
        spawn_z_cm=0,
    )
    caster = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=8,
        user_id=108,
        skills=[delayed_cast],
        spawn_z_cm=200,
        move_speed_cm_per_tick=0,
        attack_power=6,
    )

    result = run_battle(_initial_state([silencer, caster]), max_ticks=3)
    cast_starts = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_CAST_START)
    cast_commits = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_CAST_COMMIT)
    interrupted = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_INTERRUPTED)
    attacks = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.BASIC_ATTACK_START)

    assert len(cast_starts) == 1
    assert len(cast_commits) == 1
    assert interrupted == []
    assert attacks
    assert attacks[0].tick == 2
    assert attacks[0].payload["attack_type"] == "basic"


def test_multiple_stuns_same_tick_produce_only_one_interruption_event():
    stun_one = _skill(
        skill_instance_id=7,
        skill_code="stun_one",
        effects=[_effect(effect_row_id=7, effect_type="stun", duration_ticks=3)],
        cooldown_ticks=5,
        range_cm=100,
    )
    stun_two = _skill(
        skill_instance_id=8,
        skill_code="stun_two",
        effects=[_effect(effect_row_id=8, effect_type="stun", duration_ticks=3)],
        cooldown_ticks=5,
        range_cm=100,
    )
    delayed_cast = _skill(
        skill_instance_id=9,
        skill_code="charged_bolt",
        effects=[_effect(effect_row_id=9, effect_type="damage", magnitude=20)],
        cast_time_ticks=1,
        cooldown_ticks=5,
        stamina_cost=7,
        range_cm=300,
        base_power=20,
    )
    stunner_one = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=9,
        user_id=109,
        skills=[stun_one],
        spawn_z_cm=0,
    )
    stunner_two = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=10,
        user_id=110,
        skills=[stun_two],
        spawn_z_cm=0,
    )
    caster = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=11,
        user_id=111,
        skills=[delayed_cast],
        spawn_z_cm=200,
        move_speed_cm_per_tick=0,
    )

    result = run_battle(_initial_state([stunner_one, stunner_two, caster]), max_ticks=2)
    interrupted = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_INTERRUPTED)
    commits = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_CAST_COMMIT)

    assert len(interrupted) == 1
    assert commits == []


def test_interrupted_final_state_and_event_order_are_deterministic_across_runs():
    stun_skill = _skill(
        skill_instance_id=10,
        skill_code="stun",
        effects=[_effect(effect_row_id=10, effect_type="stun", duration_ticks=3)],
        cooldown_ticks=5,
        range_cm=100,
    )
    delayed_cast = _skill(
        skill_instance_id=11,
        skill_code="charged_bolt",
        effects=[_effect(effect_row_id=11, effect_type="damage", magnitude=20)],
        cast_time_ticks=1,
        cooldown_ticks=5,
        stamina_cost=7,
        range_cm=300,
        base_power=20,
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=12,
        user_id=112,
        skills=[stun_skill],
        spawn_z_cm=0,
    )
    caster = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=13,
        user_id=113,
        skills=[delayed_cast],
        spawn_z_cm=200,
        move_speed_cm_per_tick=0,
    )
    initial_state = _initial_state([attacker, caster], battle_uuid=str(uuid4()))

    first = run_battle(initial_state, max_ticks=2)
    second = run_battle(initial_state, max_ticks=2)

    assert [event.model_dump(mode="json") for event in first.events] == [
        event.model_dump(mode="json") for event in second.events
    ]
    assert first.final_combatant_states == second.final_combatant_states

    caster_state = next(state for state in first.final_combatant_states if state["combatant_id"] == "b0")
    assert caster_state["current_cast_skill_id"] is None
    assert caster_state["cast_started_tick"] is None
    assert caster_state["cast_commit_tick"] is None
    assert caster_state["cast_end_tick"] is None
    assert caster_state["cast_target_ids"] == []
    assert caster_state["stamina"] == 50
    assert caster_state["cooldowns_until_tick"] == {}
