"""Combat V2 Phase 3A skill-runtime and kernel integration tests."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.skill_runtime import (
    choose_skill_target,
    classify_skill,
    resolve_skill_commit,
    select_skill_action,
    start_skill_cast,
)


def _effect(
    *,
    effect_type: str,
    effect_target: str = "health",
    magnitude: float = 10.0,
    payload: dict | None = None,
) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=1,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=magnitude,
        payload=payload or {},
    )


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    name: str | None = None,
    family: str = "combat",
    slot_index: int = 0,
    target_type: str = "SINGLE",
    target_team: str = "ENEMY",
    cast_type: str = "INSTANT",
    cast_time_ticks: int = 0,
    cooldown_ticks: int = 0,
    stamina_cost: int = 0,
    range_cm: int = 200,
    base_power: int = 10,
    effects: list[CompiledEffect] | None = None,
    metadata: dict | None = None,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=skill_code,
        name=name or skill_code.title(),
        family=family,
        slot_index=slot_index,
        source_type="hero_skill",
        target_type=target_type,
        target_team=target_team,
        cast_type=cast_type,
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
        effects=list(effects or []),
        metadata=dict(metadata or {}),
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
    attack_power: int = 12,
    max_hp: int = 60,
    stamina_base: int = 50,
    defense_base: int = 0,
    spawn_x_cm: int = 0,
    spawn_z_cm: int = 0,
    spawn_facing_deg: int = 0,
    move_speed_cm_per_tick: int = 100,
    basic_attack_range_cm: int = 100,
    basic_attack_interval_ticks: int = 1,
    primary_role: str = "STRIKER",
    order_stance: str = "attack",
    order_primary_action: str = "basic_attack",
    skills: list[CompiledSkill] | None = None,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=slot_index,
        display_name=f"Hero {hero_id}",
        primary_role=primary_role,
        secondary_role=None,
        health_base=max_hp,
        stamina_base=stamina_base,
        defense_base=defense_base,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=5,
        willpower_base=5,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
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
        basic_attack_interval_ticks=basic_attack_interval_ticks,
        preferred_range_cm=basic_attack_range_cm,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=spawn_facing_deg,
        order_stance=order_stance,
        order_primary_action=order_primary_action,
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
    participants: list[CombatantSnapshot],
    *,
    battle_uuid: str | None = None,
    seed_fingerprint: str | None = None,
) -> InitialBattleState:
    return InitialBattleState(
        # Hit-roll material includes battle identity; keep the default fixture
        # identity stable so this deterministic skill contract never depends
        # on a random UUID. Callers may still provide an explicit identity.
        battle_uuid=battle_uuid or "phase3a-instant-cast",
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase3a",
        snapshot_checksum="checksum-phase3a-default",
        seed_fingerprint=seed_fingerprint or "phase3a-seed",
        team_a_user_ids=[p.user_id for p in participants if p.team_id == "a"],
        team_b_user_ids=[p.user_id for p in participants if p.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _context(participants: list[CombatantSnapshot]) -> SimulationContext:
    context = SimulationContext.from_initial_state(_initial_state(participants))
    if context.perception_runtime is not None:
        context.perception_runtime.update_all(context)
        context.events.clear()
    return context


def _event_types(events) -> list[CombatV2EventType]:
    return [event.event_type for event in events]


def _event_payloads(events, event_type: CombatV2EventType) -> list[dict]:
    return [dict(event.payload) for event in events if event.event_type == event_type]


def test_classify_skill_supports_offensive_and_healing_single_target_skills():
    offensive = _skill(
        skill_instance_id=1,
        skill_code="pierce",
        effects=[_effect(effect_type="damage", magnitude=14)],
    )
    healing = _skill(
        skill_instance_id=2,
        skill_code="mend",
        family="support",
        target_team="ALLY",
        effects=[_effect(effect_type="heal", magnitude=18)],
    )

    offensive_kind = classify_skill(offensive)
    healing_kind = classify_skill(healing)

    assert offensive_kind is not None
    assert offensive_kind.kind == "offensive_single_target"
    assert healing_kind is not None
    assert healing_kind.kind == "healing_single_target"
    assert healing_kind.target_is_self is False


def test_select_skill_action_skips_unsupported_skills_and_uses_deterministic_order():
    unsupported = _skill(
        skill_instance_id=7,
        skill_code="ward",
        slot_index=0,
        target_team="ALLY",
        effects=[_effect(effect_type="buff", effect_target="health", magnitude=5)],
    )
    later_valid = _skill(
        skill_instance_id=5,
        skill_code="zeta",
        slot_index=1,
        effects=[_effect(effect_type="damage", magnitude=12)],
    )
    chosen_by_code_tiebreak = _skill(
        skill_instance_id=5,
        skill_code="alpha",
        slot_index=1,
        effects=[_effect(effect_type="damage", magnitude=12)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=101,
        user_id=201,
        skills=[later_valid, unsupported, chosen_by_code_tiebreak],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=102,
        user_id=202,
        spawn_z_cm=50,
        spawn_facing_deg=180,
        skills=[],
    )
    context = _context([attacker, defender])

    selection = select_skill_action(
        context=context,
        caster=context.combatants_by_id["a0"],
        current_enemy_target=context.combatants_by_id["b0"],
    )

    assert classify_skill(unsupported) is None
    assert selection is not None
    assert selection.skill.skill_code == "alpha"
    assert selection.skill.slot_index == 1
    assert selection.target_id == "b0"


def test_instant_cast_commits_on_same_tick_and_emits_expected_events():
    skill = _skill(
        skill_instance_id=1,
        skill_code="burst",
        cooldown_ticks=3,
        stamina_cost=7,
        base_power=16,
        effects=[_effect(effect_type="damage", magnitude=16)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=101,
        user_id=201,
        skills=[skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=102,
        user_id=202,
        spawn_z_cm=50,
        spawn_facing_deg=180,
    )
    context = _context([attacker, defender])
    caster = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]

    selection = select_skill_action(
        context=context,
        caster=caster,
        current_enemy_target=target,
    )
    assert selection is not None

    start_skill_cast(context=context, caster=caster, selection=selection)
    result = resolve_skill_commit(context=context, caster=caster)

    assert result.succeeded is True
    assert result.applied_amount == 16
    assert _event_types(context.events) == [
        CombatV2EventType.SKILL_CAST_START,
        CombatV2EventType.SKILL_CAST_COMMIT,
        CombatV2EventType.STAMINA_SPENT,
        CombatV2EventType.COOLDOWN_STARTED,
        CombatV2EventType.ATTACK_START,
        CombatV2EventType.DAMAGE,
        CombatV2EventType.SKILL_CAST_END,
    ]
    assert context.events[0].tick == 0
    assert context.events[1].tick == 0
    assert context.events[-1].payload["success"] is True
    assert caster.stamina == 43
    assert caster.cooldowns_until_tick == {1: 3}
    assert caster.current_cast_skill_id is None
    assert caster.cast_started_tick is None
    assert caster.cast_commit_tick is None
    assert caster.cast_end_tick is None
    assert caster.cast_target_ids == []


def test_delayed_cast_commits_on_later_tick_and_clears_runtime_cast_fields():
    skill = _skill(
        skill_instance_id=2,
        skill_code="delayed_strike",
        cast_type="CAST",
        cast_time_ticks=2,
        cooldown_ticks=4,
        stamina_cost=6,
        base_power=11,
        effects=[_effect(effect_type="damage", magnitude=11)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=103,
        user_id=203,
        skills=[skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=104,
        user_id=204,
        spawn_z_cm=50,
        spawn_facing_deg=180,
    )
    context = _context([attacker, defender])
    caster = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]

    selection = select_skill_action(
        context=context,
        caster=caster,
        current_enemy_target=target,
    )
    assert selection is not None

    start_skill_cast(context=context, caster=caster, selection=selection)
    assert caster.current_cast_skill_id == 2
    assert caster.cast_started_tick == 0
    assert caster.cast_commit_tick == 2
    assert caster.cast_target_ids == ["b0"]

    context.current_tick = 2
    resolve_skill_commit(context=context, caster=caster)

    assert [event.tick for event in context.events] == [0, 2, 2, 2, 2, 2, 2]
    assert _event_types(context.events)[0] == CombatV2EventType.SKILL_CAST_START
    assert _event_types(context.events)[-1] == CombatV2EventType.SKILL_CAST_END
    assert caster.current_cast_skill_id is None
    assert caster.cast_started_tick is None
    assert caster.cast_commit_tick is None
    assert caster.cast_end_tick is None
    assert caster.cast_target_ids == []


def test_insufficient_stamina_blocks_cast_and_kernel_falls_back_to_basic_attack():
    skill = _skill(
        skill_instance_id=3,
        skill_code="expensive_shot",
        stamina_cost=99,
        base_power=20,
        effects=[_effect(effect_type="damage", magnitude=20)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=105,
        user_id=205,
        stamina_base=10,
        attack_power=9,
        skills=[skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=106,
        user_id=206,
        max_hp=40,
        spawn_z_cm=50,
        spawn_facing_deg=180,
    )

    result = run_battle(_initial_state([attacker, defender]), max_ticks=6)
    event_types = _event_types(result.events)

    assert CombatV2EventType.SKILL_CAST_START not in event_types
    assert CombatV2EventType.ATTACK in event_types
    assert CombatV2EventType.DAMAGE in event_types


def test_active_cooldown_blocks_repeated_cast_and_kernel_falls_back_to_basic_attack():
    skill = _skill(
        skill_instance_id=4,
        skill_code="jab_spell",
        cooldown_ticks=5,
        stamina_cost=5,
        base_power=6,
        effects=[_effect(effect_type="damage", magnitude=6)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=107,
        user_id=207,
        attack_power=8,
        skills=[skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=108,
        user_id=208,
        max_hp=35,
        spawn_z_cm=50,
        spawn_facing_deg=180,
        attack_power=0,
        move_speed_cm_per_tick=0,
    )

    result = run_battle(_initial_state([attacker, defender]), max_ticks=6)
    skill_starts = [event for event in result.events if event.event_type == CombatV2EventType.SKILL_CAST_START]
    attacks = [
        event
        for event in result.events
        if event.event_type == CombatV2EventType.ATTACK
        and event.actor_combatant_id == "a0"
    ]

    assert len(skill_starts) == 1
    assert skill_starts[0].tick == 0
    assert attacks
    start = next(e for e in result.events if e.event_type == CombatV2EventType.BASIC_ATTACK_START and e.actor_combatant_id == "a0")
    assert start.tick == 1
    assert attacks[0].tick == start.payload["active_tick"]


def test_offensive_skill_kill_emits_death_and_kill_once_and_updates_final_state():
    skill = _skill(
        skill_instance_id=5,
        skill_code="finisher",
        cooldown_ticks=2,
        stamina_cost=4,
        base_power=60,
        effects=[_effect(effect_type="damage", magnitude=60)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=109,
        user_id=209,
        skills=[skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=110,
        user_id=210,
        max_hp=35,
        spawn_z_cm=50,
        spawn_facing_deg=180,
        attack_power=0,
        move_speed_cm_per_tick=0,
    )

    result = run_battle(_initial_state([attacker, defender], battle_uuid="phase3a-offensive-skill-kill"), max_ticks=3)
    event_types = _event_types(result.events)
    damage_index = event_types.index(CombatV2EventType.DAMAGE)

    assert event_types[damage_index - 5 : damage_index + 2] == [
        CombatV2EventType.SKILL_CAST_START,
        CombatV2EventType.SKILL_CAST_COMMIT,
        CombatV2EventType.STAMINA_SPENT,
        CombatV2EventType.COOLDOWN_STARTED,
        CombatV2EventType.ATTACK_START,
        CombatV2EventType.DAMAGE,
        CombatV2EventType.SKILL_CAST_END,
    ]
    assert event_types.count(CombatV2EventType.DEATH) == 1
    assert event_types.count(CombatV2EventType.KILL) == 1
    assert result.winner_team == "a"

    final_states = {state["combatant_id"]: state for state in result.final_combatant_states}
    assert final_states["b0"]["state"] == "dead"
    assert final_states["b0"]["hp"] == 0
    assert final_states["a0"]["kills"] == 1
    assert final_states["a0"]["current_cast_skill_id"] is None


def test_self_heal_selects_self_only_when_injured():
    self_heal = _skill(
        skill_instance_id=6,
        skill_code="self_patch",
        family="support",
        target_type="SELF",
        target_team="ALLY",
        effects=[_effect(effect_type="heal", effect_target="self_health", magnitude=12)],
    )
    healer = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=111,
        user_id=211,
        primary_role="SUPPORT",
        order_stance="support",
        order_primary_action="heal",
        skills=[self_heal],
    )
    enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=112,
        user_id=212,
        spawn_z_cm=50,
        spawn_facing_deg=180,
    )
    context = _context([healer, enemy])
    caster = context.combatants_by_id["a0"]
    current_enemy = context.combatants_by_id["b0"]

    assert select_skill_action(
        context=context,
        caster=caster,
        current_enemy_target=current_enemy,
    ) is None

    caster.hp = 30
    selection = select_skill_action(
        context=context,
        caster=caster,
        current_enemy_target=current_enemy,
    )

    assert selection is not None
    assert selection.target_id == "a0"


def test_ally_heal_targets_most_injured_living_ally_and_caps_overheal():
    heal = _skill(
        skill_instance_id=7,
        skill_code="aid",
        family="support",
        target_team="ALLY",
        cast_type="CAST",
        cast_time_ticks=1,
        cooldown_ticks=3,
        stamina_cost=5,
        base_power=50,
        effects=[_effect(effect_type="heal", magnitude=50)],
    )
    healer = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=113,
        user_id=213,
        primary_role="SUPPORT",
        order_stance="support",
        order_primary_action="heal",
        skills=[heal],
    )
    ally_one = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=114,
        user_id=214,
        max_hp=70,
        spawn_z_cm=30,
    )
    ally_two = _participant(
        combatant_id="a2",
        team_id="a",
        slot_index=2,
        hero_id=115,
        user_id=215,
        max_hp=60,
        spawn_z_cm=60,
    )
    enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=116,
        user_id=216,
        spawn_z_cm=100,
        spawn_facing_deg=180,
    )
    context = _context([healer, ally_one, ally_two, enemy])
    caster = context.combatants_by_id["a0"]
    current_enemy = context.combatants_by_id["b0"]
    context.combatants_by_id["a1"].hp = 20
    context.combatants_by_id["a2"].hp = 45

    selection = select_skill_action(
        context=context,
        caster=caster,
        current_enemy_target=current_enemy,
    )
    assert selection is not None
    assert selection.target_id == "a1"

    chosen_target = choose_skill_target(
        context=context,
        caster=caster,
        skill=heal,
        classification=classify_skill(heal),
        current_enemy_target=current_enemy,
    )
    assert chosen_target is not None
    assert chosen_target.snapshot.combatant_id == "a1"

    start_skill_cast(context=context, caster=caster, selection=selection)
    context.current_tick = 1
    resolve_skill_commit(context=context, caster=caster)

    heal_events = [event for event in context.events if event.event_type == CombatV2EventType.HEAL]
    assert len(heal_events) == 1
    assert heal_events[0].payload == {
        "skill_id": 7,
        "skill_code": "aid",
        "amount": 50,
        "raw_amount": 50,
        "resulting_hp": 70,
        "target_id": "a1",
    }
    assert context.combatants_by_id["a1"].hp == 70
    assert caster.healing_done == 50


def test_commit_failure_for_dead_target_clears_cast_without_spending_or_cooldown():
    skill = _skill(
        skill_instance_id=8,
        skill_code="delayed_blast",
        cast_type="CAST",
        cast_time_ticks=2,
        cooldown_ticks=4,
        stamina_cost=9,
        base_power=20,
        effects=[_effect(effect_type="damage", magnitude=20)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=117,
        user_id=217,
        skills=[skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=118,
        user_id=218,
        spawn_z_cm=50,
        spawn_facing_deg=180,
    )
    context = _context([attacker, defender])
    caster = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]

    selection = select_skill_action(context=context, caster=caster, current_enemy_target=target)
    assert selection is not None
    start_skill_cast(context=context, caster=caster, selection=selection)
    target.state = "dead"
    target.hp = 0
    context.current_tick = 2

    result = resolve_skill_commit(context=context, caster=caster)

    assert result.succeeded is False
    assert _event_types(context.events) == [
        CombatV2EventType.SKILL_CAST_START,
        CombatV2EventType.SKILL_CAST_END,
    ]
    assert context.events[-1].payload["success"] is False
    assert context.events[-1].payload["reason"] == "invalid_target"
    assert caster.stamina == caster.snapshot.stamina_base
    assert caster.cooldowns_until_tick == {}
    assert caster.current_cast_skill_id is None
    assert caster.cast_target_ids == []


def test_commit_failure_for_invalid_target_does_not_emit_damage_or_heal():
    skill = _skill(
        skill_instance_id=9,
        skill_code="long_charge",
        cast_type="CAST",
        cast_time_ticks=2,
        cooldown_ticks=4,
        stamina_cost=8,
        range_cm=120,
        base_power=22,
        effects=[_effect(effect_type="damage", magnitude=22)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=119,
        user_id=219,
        skills=[skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=120,
        user_id=220,
        spawn_z_cm=100,
        spawn_facing_deg=180,
    )
    context = _context([attacker, defender])
    caster = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]

    selection = select_skill_action(context=context, caster=caster, current_enemy_target=target)
    assert selection is not None
    start_skill_cast(context=context, caster=caster, selection=selection)
    target.position_z_cm = 500
    context.current_tick = 2

    result = resolve_skill_commit(context=context, caster=caster)
    event_types = _event_types(context.events)

    assert result.succeeded is False
    assert CombatV2EventType.STAMINA_SPENT not in event_types
    assert CombatV2EventType.COOLDOWN_STARTED not in event_types
    assert CombatV2EventType.DAMAGE not in event_types
    assert CombatV2EventType.HEAL not in event_types
    assert caster.stamina == caster.snapshot.stamina_base
    assert caster.cooldowns_until_tick == {}
    assert caster.current_cast_skill_id is None


def test_kernel_skill_execution_is_deterministic_across_repeated_runs():
    skill = _skill(
        skill_instance_id=10,
        skill_code="phase3a_strike",
        cooldown_ticks=3,
        stamina_cost=5,
        base_power=14,
        effects=[_effect(effect_type="damage", magnitude=14, payload={"attack_power_coeff": 0.5})],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=121,
        user_id=221,
        attack_power=10,
        max_hp=65,
        skills=[skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=122,
        user_id=222,
        attack_power=4,
        max_hp=55,
        spawn_z_cm=50,
        spawn_facing_deg=180,
        move_speed_cm_per_tick=0,
    )
    initial = _initial_state(
        [attacker, defender],
        battle_uuid=str(uuid4()),
    ).model_copy(
        update={
            "snapshot_checksum": "phase3a-checksum",
            "seed_fingerprint": "phase3a-seed",
        }
    )

    first = run_battle(initial, max_ticks=4)
    second = run_battle(initial, max_ticks=4)

    assert first.winner_team == second.winner_team
    assert first.total_ticks == second.total_ticks
    assert first.total_events == second.total_events
    assert [event.model_dump(mode="json") for event in first.events] == [
        event.model_dump(mode="json") for event in second.events
    ]
    assert first.final_combatant_states == second.final_combatant_states
    assert all("cooldowns_until_tick" in state for state in first.final_combatant_states)
    assert all("current_cast_skill_id" in state for state in first.final_combatant_states)
