"""Combat V2 Phase 3D periodic-effect and kernel integration tests."""

from __future__ import annotations

from uuid import uuid4

from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.effect_runtime import expire_due_effects
from app.services.combat_v2.periodic_runtime import (
    SupportedPeriodicEffectSpec,
    classify_periodic_effect,
    resolve_due_periodic_ticks,
)
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.skill_runtime import (
    resolve_skill_commit,
    select_skill_action,
    start_skill_cast,
)


def _effect(
    *,
    effect_row_id: int = 1,
    effect_type: str,
    effect_target: str = "health",
    magnitude: float = 10.0,
    duration_ticks: int = 0,
    tick_interval_ticks: int | None = None,
    stack_policy: str = "refresh",
    payload: dict | None = None,
) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=effect_row_id,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=magnitude,
        duration_ticks=duration_ticks,
        tick_interval_ticks=tick_interval_ticks,
        stack_policy=stack_policy,
        payload=payload or {},
    )


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    effects: list[CompiledEffect],
    cast_time_ticks: int = 0,
    cooldown_ticks: int = 99,
    stamina_cost: int = 3,
    range_cm: int = 500,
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
    move_speed_cm_per_tick: int = 0,
    basic_attack_range_cm: int = 0,
    basic_attack_interval_ticks: int = 99,
    max_hp: int = 50,
    stamina_base: int = 50,
    primary_role: str = "STRIKER",
    order_stance: str = "attack",
    order_primary_action: str = "basic_attack",
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=slot_index,
        display_name=combatant_id,
        primary_role=primary_role,
        secondary_role=None,
        health_base=max_hp,
        stamina_base=stamina_base,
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
        basic_attack_interval_ticks=basic_attack_interval_ticks,
        preferred_range_cm=max(range_cm for range_cm in [basic_attack_range_cm, 0]),
        occupancy_radius_cm=60,
        spawn_x_cm=0,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=0 if team_id == "a" else 180,
        order_stance=order_stance,
        order_primary_action=order_primary_action,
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
    snapshot_checksum: str | None = None,
    seed_fingerprint: str | None = None,
) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid or f"battle-{uuid4().hex}",
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase3d",
        snapshot_checksum=snapshot_checksum or f"checksum-{uuid4().hex}",
        seed_fingerprint=seed_fingerprint or f"seed-{uuid4().hex}",
        team_a_user_ids=[p.user_id for p in participants if p.team_id == "a"],
        team_b_user_ids=[p.user_id for p in participants if p.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _context(participants: list[CombatantSnapshot]) -> SimulationContext:
    return SimulationContext.from_initial_state(_initial_state(participants))


def _event_types(events) -> list[CombatV2EventType]:
    return [event.event_type for event in events]


def _periodic_events(events, event_type: CombatV2EventType):
    return [
        event
        for event in events
        if event.event_type == event_type and event.payload.get("source_kind") == "periodic"
    ]


def _start_and_commit(
    *,
    context: SimulationContext,
    caster_id: str,
    current_enemy_target_id: str | None,
) -> None:
    caster = context.combatants_by_id[caster_id]
    current_enemy = (
        context.combatants_by_id[current_enemy_target_id]
        if current_enemy_target_id is not None
        else None
    )
    selection = select_skill_action(
        context=context,
        caster=caster,
        current_enemy_target=current_enemy,
    )
    assert selection is not None
    start_skill_cast(context=context, caster=caster, selection=selection)
    resolve_skill_commit(context=context, caster=caster)


def test_periodic_classification_and_periodic_only_damage_commit_emit_apply_without_direct_damage():
    dot = _effect(
        effect_row_id=1,
        effect_type="damage",
        magnitude=6,
        duration_ticks=3,
        tick_interval_ticks=1,
    )
    hot = _effect(
        effect_row_id=2,
        effect_type="heal",
        magnitude=5,
        duration_ticks=4,
        tick_interval_ticks=2,
    )

    assert classify_periodic_effect(dot) == SupportedPeriodicEffectSpec(
        kind="damage_over_time",
        effect_category="debuff",
    )
    assert classify_periodic_effect(hot) == SupportedPeriodicEffectSpec(
        kind="heal_over_time",
        effect_category="buff",
    )

    skill = _skill(skill_instance_id=1, skill_code="burn", effects=[dot], stamina_cost=4)
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=1,
        user_id=101,
        skills=[skill],
        spawn_z_cm=0,
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=2,
        user_id=102,
        skills=[],
        spawn_z_cm=200,
    )
    context = _context([attacker, defender])

    _start_and_commit(context=context, caster_id="a0", current_enemy_target_id="b0")

    assert _event_types(context.events) == [
        CombatV2EventType.SKILL_CAST_START,
        CombatV2EventType.SKILL_CAST_COMMIT,
        CombatV2EventType.STAMINA_SPENT,
        CombatV2EventType.COOLDOWN_STARTED,
        CombatV2EventType.DEBUFF_APPLIED,
        CombatV2EventType.SKILL_CAST_END,
    ]
    assert _periodic_events(context.events, CombatV2EventType.DAMAGE) == []
    active_effects = context.combatants_by_id["b0"].active_effects
    assert len(active_effects) == 1
    assert active_effects[0].next_tick_at == 1
    assert active_effects[0].expires_at_tick == 3


def test_periodic_hot_commit_emits_apply_without_direct_heal_and_caps_overheal():
    hot = _effect(
        effect_row_id=1,
        effect_type="heal",
        effect_target="self_health",
        magnitude=4,
        duration_ticks=3,
        tick_interval_ticks=1,
    )
    skill = _skill(
        skill_instance_id=2,
        skill_code="renew",
        effects=[hot],
        target_team="ALLY",
        target_type="SELF",
        stamina_cost=5,
    )
    healer = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=3,
        user_id=103,
        skills=[skill],
        spawn_z_cm=0,
        max_hp=10,
    )
    enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=4,
        user_id=104,
        skills=[],
        spawn_z_cm=300,
    )
    context = _context([healer, enemy])
    context.combatants_by_id["a0"].hp = 3

    _start_and_commit(context=context, caster_id="a0", current_enemy_target_id="b0")

    assert _event_types(context.events) == [
        CombatV2EventType.SKILL_CAST_START,
        CombatV2EventType.SKILL_CAST_COMMIT,
        CombatV2EventType.STAMINA_SPENT,
        CombatV2EventType.COOLDOWN_STARTED,
        CombatV2EventType.BUFF_APPLIED,
        CombatV2EventType.SKILL_CAST_END,
    ]
    assert _periodic_events(context.events, CombatV2EventType.HEAL) == []

    context.current_tick = 1
    resolve_due_periodic_ticks(context)
    context.current_tick = 2
    resolve_due_periodic_ticks(context)

    periodic_heals = _periodic_events(context.events, CombatV2EventType.HEAL)
    assert [event.tick for event in periodic_heals] == [1, 2]
    assert periodic_heals[0].payload == {
        "source_kind": "periodic",
        "source_skill_id": 2,
        "source_skill_code": "renew",
        "effect_instance_id": "a0:a0:2:1:heal:periodic",
        "amount": 4,
        "raw_amount": 4,
        "resulting_hp": 7,
        "target_id": "a0",
    }
    assert periodic_heals[1].payload["amount"] == 3
    assert periodic_heals[1].payload["resulting_hp"] == 10
    assert context.combatants_by_id["a0"].hp == 10
    assert context.combatants_by_id["a0"].healing_done == 7


def test_first_periodic_tick_occurs_at_apply_plus_interval_and_repeats_deterministically():
    dot_skill = _skill(
        skill_instance_id=3,
        skill_code="slow_burn",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="damage",
                magnitude=4,
                duration_ticks=5,
                tick_interval_ticks=2,
            )
        ],
        cooldown_ticks=99,
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=5,
        user_id=105,
        skills=[dot_skill],
        spawn_z_cm=0,
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=6,
        user_id=106,
        skills=[],
        spawn_z_cm=300,
        max_hp=30,
    )

    result = run_battle(_initial_state([attacker, defender]), max_ticks=5)
    periodic_damage = _periodic_events(result.events, CombatV2EventType.DAMAGE)

    assert [event.tick for event in periodic_damage] == [2, 4]
    assert all(event.payload["source_skill_code"] == "slow_burn" for event in periodic_damage)


def test_expiry_boundary_prevents_periodic_tick_when_effect_expires_on_current_tick():
    dot = _effect(
        effect_row_id=1,
        effect_type="damage",
        magnitude=5,
        duration_ticks=2,
        tick_interval_ticks=1,
    )
    skill = _skill(skill_instance_id=4, skill_code="ember", effects=[dot], cooldown_ticks=99)
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=7,
        user_id=107,
        skills=[skill],
        spawn_z_cm=0,
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=8,
        user_id=108,
        skills=[],
        spawn_z_cm=200,
        max_hp=30,
    )
    context = _context([attacker, defender])

    _start_and_commit(context=context, caster_id="a0", current_enemy_target_id="b0")

    context.current_tick = 1
    tick_one = resolve_due_periodic_ticks(context)
    assert len(tick_one) == 1
    assert tick_one[0].applied_amount == 5

    context.current_tick = 2
    expired = expire_due_effects(context)
    tick_two = resolve_due_periodic_ticks(context)

    assert len(expired) == 1
    assert expired[0].effect_instance_id == "a0:b0:4:1:damage:periodic"
    assert tick_two == []
    assert _periodic_events(context.events, CombatV2EventType.DAMAGE)[0].tick == 1
    assert len(_periodic_events(context.events, CombatV2EventType.DAMAGE)) == 1
    assert context.events[-1].event_type == CombatV2EventType.DEBUFF_EXPIRED
    assert context.events[-1].tick == 2


def test_lethal_dot_emits_periodic_damage_payload_and_stops_after_target_death():
    dot_skill = _skill(
        skill_instance_id=5,
        skill_code="poison",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="damage",
                magnitude=4,
                duration_ticks=5,
                tick_interval_ticks=1,
            )
        ],
        cooldown_ticks=99,
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=9,
        user_id=109,
        skills=[dot_skill],
        spawn_z_cm=0,
    )
    primary_target = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=10,
        user_id=110,
        skills=[],
        spawn_z_cm=100,
        max_hp=7,
    )
    backup_target = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=11,
        user_id=111,
        skills=[],
        spawn_z_cm=300,
        max_hp=20,
    )

    result = run_battle(_initial_state([attacker, primary_target, backup_target]), max_ticks=4)
    b0_periodic_damage = [
        event
        for event in _periodic_events(result.events, CombatV2EventType.DAMAGE)
        if event.payload["target_id"] == "b0"
    ]
    death_events = [
        event
        for event in result.events
        if event.event_type == CombatV2EventType.DEATH and event.actor_combatant_id == "b0"
    ]
    kill_events = [
        event
        for event in result.events
        if event.event_type == CombatV2EventType.KILL and event.actor_combatant_id == "a0"
    ]

    assert [event.tick for event in b0_periodic_damage] == [1, 2]
    assert b0_periodic_damage[0].payload["source_kind"] == "periodic"
    assert b0_periodic_damage[0].payload["source_skill_id"] == 5
    assert b0_periodic_damage[0].payload["source_skill_code"] == "poison"
    assert b0_periodic_damage[0].payload["effect_instance_id"] == "a0:b0:5:1:damage:periodic"
    assert len(death_events) == 1
    assert death_events[0].tick == 2
    assert len(kill_events) == 1
    assert kill_events[0].tick == 2
    assert all(event.tick <= 2 for event in b0_periodic_damage)


def test_dead_targets_do_not_receive_hot_ticks():
    hot_skill = _skill(
        skill_instance_id=6,
        skill_code="regrowth",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="heal",
                magnitude=4,
                duration_ticks=4,
                tick_interval_ticks=1,
            )
        ],
        target_team="ALLY",
        cooldown_ticks=99,
    )
    healer = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=12,
        user_id=112,
        skills=[hot_skill],
        spawn_z_cm=0,
        primary_role="SUPPORT",
        order_stance="support",
        order_primary_action="heal",
    )
    ally = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=13,
        user_id=113,
        skills=[],
        spawn_z_cm=50,
        max_hp=15,
    )
    enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=14,
        user_id=114,
        skills=[],
        spawn_z_cm=300,
    )
    context = _context([healer, ally, enemy])
    context.combatants_by_id["a1"].hp = 5

    _start_and_commit(context=context, caster_id="a0", current_enemy_target_id="b0")
    context.combatants_by_id["a1"].state = "dead"
    context.combatants_by_id["a1"].hp = 0
    context.current_tick = 1

    tick_results = resolve_due_periodic_ticks(context)

    assert tick_results == []
    assert _periodic_events(context.events, CombatV2EventType.HEAL) == []
    assert context.combatants_by_id["a0"].healing_done == 0


def test_same_tick_periodic_tick_occurs_before_cast_commit_in_kernel_order():
    dot_skill = _skill(
        skill_instance_id=7,
        skill_code="burn",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="damage",
                magnitude=2,
                duration_ticks=4,
                tick_interval_ticks=1,
            )
        ],
        cooldown_ticks=99,
    )
    delayed_cast = _skill(
        skill_instance_id=8,
        skill_code="bolt",
        effects=[_effect(effect_row_id=2, effect_type="damage", magnitude=6)],
        cast_time_ticks=1,
        cooldown_ticks=99,
        stamina_cost=4,
        range_cm=500,
        base_power=6,
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=15,
        user_id=115,
        skills=[dot_skill],
        spawn_z_cm=0,
    )
    caster = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=16,
        user_id=116,
        skills=[delayed_cast],
        spawn_z_cm=200,
        max_hp=20,
    )

    result = run_battle(_initial_state([attacker, caster]), max_ticks=2)
    tick_one_periodic = next(
        event
        for event in result.events
        if event.tick == 1
        and event.event_type == CombatV2EventType.DAMAGE
        and event.payload.get("source_kind") == "periodic"
    )
    tick_one_commit = next(
        event
        for event in result.events
        if event.tick == 1
        and event.event_type == CombatV2EventType.SKILL_CAST_COMMIT
        and event.actor_combatant_id == "b0"
    )

    assert tick_one_periodic.payload["target_id"] == "b0"
    assert tick_one_periodic.seq < tick_one_commit.seq


def test_periodic_final_state_serialization_is_deterministic_with_active_effects():
    dot_skill = _skill(
        skill_instance_id=9,
        skill_code="ember_mark",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="damage",
                magnitude=3,
                duration_ticks=5,
                tick_interval_ticks=2,
            )
        ],
        cooldown_ticks=99,
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=17,
        user_id=117,
        skills=[dot_skill],
        spawn_z_cm=0,
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=18,
        user_id=118,
        skills=[],
        spawn_z_cm=300,
        max_hp=20,
    )
    initial = _initial_state(
        [attacker, defender],
        battle_uuid=f"battle-{uuid4().hex}",
        snapshot_checksum="phase3d-checksum",
        seed_fingerprint="phase3d-seed",
    )

    first = run_battle(initial, max_ticks=1)
    second = run_battle(initial, max_ticks=1)

    assert [event.model_dump(mode="json") for event in first.events] == [
        event.model_dump(mode="json") for event in second.events
    ]
    assert first.final_combatant_states == second.final_combatant_states

    defender_state = next(state for state in first.final_combatant_states if state["combatant_id"] == "b0")
    assert len(defender_state["active_effects"]) == 1
    assert defender_state["active_effects"][0] == {
        "effect_instance_id": "a0:b0:9:1:damage:periodic",
        "source_combatant_id": "a0",
        "target_combatant_id": "b0",
        "source_skill_instance_id": 9,
        "effect_type": "damage",
        "effect_target": "health",
        "effect_category": "debuff",
        "magnitude": 3.0,
        "stack_count": 1,
        "applied_at_tick": 0,
        "expires_at_tick": 5,
        "stack_policy": "refresh",
        "stat_key": None,
        "control_state": None,
        "next_tick_at": 2,
        "payload": {
            "source_kind": "periodic",
            "source_skill_code": "ember_mark",
            "tick_interval_ticks": 2,
        },
    }
