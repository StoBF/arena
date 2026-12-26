"""Combat V2 Phase 6A tactical decision and targeting tests."""

from __future__ import annotations

from uuid import uuid4

from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.decision_runtime import (
    decide_combat_action,
    select_best_skill_action,
)
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.targeting_runtime import (
    score_enemy_target,
    select_best_enemy_target,
)
from app.services.combat_v2.threat_runtime import (
    record_damage_threat,
    threat_against_combatant,
)


def _effect(
    *,
    effect_row_id: int = 1,
    effect_type: str,
    effect_target: str = "health",
    magnitude: float = 10.0,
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
    target_type: str = "SINGLE",
    target_team: str = "ENEMY",
    family: str = "combat",
    slot_index: int = 0,
    cast_type: str = "INSTANT",
    cast_time_ticks: int = 0,
    cooldown_ticks: int = 0,
    stamina_cost: int = 0,
    range_cm: int = 250,
    base_power: int = 0,
    metadata: dict | None = None,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=skill_code,
        name=skill_code.title(),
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
        effects=list(effects),
        metadata=dict(metadata or {}),
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
    primary_role: str = "STRIKER",
    order_stance: str = "attack",
    order_primary_action: str = "basic_attack",
    order_primary_target: str | None = None,
    team_directive: dict | None = None,
    skills: list[CompiledSkill] | None = None,
    max_hp: int = 60,
    starting_hp: int | None = None,
    stamina_base: int = 50,
    attack_power: int = 10,
    defense_base: int = 0,
    spawn_x_cm: int = 0,
    spawn_z_cm: int = 0,
    spawn_facing_deg: int | None = None,
    move_speed_cm_per_tick: int = 0,
    basic_attack_range_cm: int = 100,
    basic_attack_interval_ticks: int = 1,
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
        defense_base=defense_base,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=0,
        willpower_base=0,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        starting_hp=max_hp if starting_hp is None else starting_hp,
        starting_stamina=stamina_base,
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
        preferred_range_cm=max(basic_attack_range_cm, range_cm if False else basic_attack_range_cm),
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=spawn_facing_deg if spawn_facing_deg is not None else (0 if team_id == "a" else 180),
        order_stance=order_stance,
        order_primary_action=order_primary_action,
        order_primary_target=order_primary_target,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive=dict(team_directive or {}),
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=list(skills or []),
    )


def _initial_state(
    participants: list[CombatantSnapshot],
    *,
    battle_uuid: str | None = None,
    snapshot_checksum: str | None = None,
    seed_fingerprint: str | None = None,
) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid or str(uuid4()),
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase6a",
        snapshot_checksum=snapshot_checksum or f"checksum-{uuid4().hex}",
        seed_fingerprint=seed_fingerprint or f"seed-{uuid4().hex}",
        team_a_user_ids=[participant.user_id for participant in participants if participant.team_id == "a"],
        team_b_user_ids=[participant.user_id for participant in participants if participant.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _context(participants: list[CombatantSnapshot]) -> SimulationContext:
    return SimulationContext.from_initial_state(_initial_state(participants))


def _events_of_type(events, event_type: CombatV2EventType):
    return [event for event in events if event.event_type == event_type]


def test_threat_accumulates_locally_and_changes_target_scoring():
    actor = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=1,
        user_id=101,
        primary_role="VANGUARD",
    )
    enemy_one = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=2,
        user_id=102,
        primary_role="STRIKER",
        spawn_x_cm=100,
    )
    enemy_two = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=3,
        user_id=103,
        primary_role="STRIKER",
        spawn_x_cm=90,
    )
    context = _context([actor, enemy_one, enemy_two])
    actor_runtime = context.combatants_by_id["a0"]
    enemy_one_runtime = context.combatants_by_id["b0"]
    enemy_two_runtime = context.combatants_by_id["b1"]

    record_damage_threat(source=enemy_one_runtime, target=actor_runtime, amount=18)
    record_damage_threat(source=enemy_one_runtime, target=actor_runtime, amount=7)

    assert threat_against_combatant(
        target=actor_runtime,
        source_combatant_id="b0",
    ) == 25
    assert select_best_enemy_target(
        context=context,
        actor=actor_runtime,
    ).snapshot.combatant_id == "b0"


def test_role_aware_selection_differs_between_vanguard_and_striker():
    near_vanguard = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=10,
        user_id=110,
        primary_role="VANGUARD",
        spawn_x_cm=80,
        max_hp=100,
    )
    far_support = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=11,
        user_id=111,
        primary_role="SUPPORT",
        spawn_x_cm=220,
        max_hp=100,
    )
    vanguard_actor = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=12,
        user_id=112,
        primary_role="VANGUARD",
        spawn_x_cm=0,
    )
    striker_actor = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=13,
        user_id=113,
        primary_role="STRIKER",
        spawn_x_cm=0,
    )
    context = _context([vanguard_actor, striker_actor, near_vanguard, far_support])

    assert select_best_enemy_target(
        context=context,
        actor=context.combatants_by_id["a0"],
    ).snapshot.combatant_id == "b0"
    assert select_best_enemy_target(
        context=context,
        actor=context.combatants_by_id["a1"],
    ).snapshot.combatant_id == "b1"


def test_priority_target_directive_overrides_default_scoring():
    actor = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=20,
        user_id=120,
        primary_role="STRIKER",
        spawn_x_cm=0,
        team_directive={"priority_target": "22"},
    )
    near_enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=21,
        user_id=121,
        primary_role="VANGUARD",
        spawn_x_cm=80,
    )
    called_target = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=22,
        user_id=122,
        primary_role="SUPPORT",
        spawn_x_cm=220,
    )
    context = _context([actor, near_enemy, called_target])

    selected = select_best_enemy_target(
        context=context,
        actor=context.combatants_by_id["a0"],
    )

    assert selected is not None
    assert selected.snapshot.combatant_id == "b1"


def test_protected_ally_bias_focuses_enemy_with_highest_threat_on_marked_ally():
    guardian = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=30,
        user_id=130,
        primary_role="VANGUARD",
        team_directive={"protected_ally": "31"},
    )
    protected = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=31,
        user_id=131,
        primary_role="SUPPORT",
        spawn_x_cm=20,
    )
    enemy_one = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=32,
        user_id=132,
        primary_role="STRIKER",
        spawn_x_cm=140,
    )
    enemy_two = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=33,
        user_id=133,
        primary_role="STRIKER",
        spawn_x_cm=90,
    )
    context = _context([guardian, protected, enemy_one, enemy_two])
    protected_runtime = context.combatants_by_id["a1"]

    record_damage_threat(source=context.combatants_by_id["b0"], target=protected_runtime, amount=25)
    record_damage_threat(source=context.combatants_by_id["b1"], target=protected_runtime, amount=5)

    selected = select_best_enemy_target(
        context=context,
        actor=context.combatants_by_id["a0"],
    )

    assert selected is not None
    assert selected.snapshot.combatant_id == "b0"


def test_fallback_when_priority_target_is_invalid_uses_next_best_enemy():
    actor = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=40,
        user_id=140,
        primary_role="STRIKER",
        team_directive={"priority_target": "42"},
    )
    fallback_enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=41,
        user_id=141,
        primary_role="STRIKER",
        spawn_x_cm=100,
    )
    dead_priority = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=42,
        user_id=142,
        primary_role="SUPPORT",
        spawn_x_cm=80,
    )
    context = _context([actor, fallback_enemy, dead_priority])
    context.combatants_by_id["b1"].state = "dead"
    context.combatants_by_id["b1"].hp = 0

    selected = select_best_enemy_target(
        context=context,
        actor=context.combatants_by_id["a0"],
    )

    assert selected is not None
    assert selected.snapshot.combatant_id == "b0"


def test_select_best_skill_action_prefers_heal_for_support_over_lower_slot_attack_skill():
    attack_skill = _skill(
        skill_instance_id=1,
        skill_code="jab",
        slot_index=0,
        effects=[_effect(effect_type="damage", magnitude=8)],
        base_power=8,
        range_cm=200,
    )
    heal_skill = _skill(
        skill_instance_id=2,
        skill_code="mend",
        slot_index=1,
        target_team="ALLY",
        family="support",
        effects=[_effect(effect_type="heal", magnitude=20)],
        base_power=20,
        range_cm=200,
    )
    support = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=50,
        user_id=150,
        primary_role="SUPPORT",
        order_stance="support",
        skills=[attack_skill, heal_skill],
    )
    ally = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=51,
        user_id=151,
        primary_role="VANGUARD",
        spawn_x_cm=50,
        starting_hp=20,
        max_hp=60,
    )
    enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=52,
        user_id=152,
        spawn_x_cm=120,
    )
    context = _context([support, ally, enemy])

    selection = select_best_skill_action(
        context=context,
        caster=context.combatants_by_id["a0"],
        current_enemy_target=context.combatants_by_id["b0"],
    )

    assert selection is not None
    assert selection.skill.skill_code == "mend"
    assert selection.target_id == "a1"


def test_controller_prefers_control_skill_against_enemy_caster():
    damage_skill = _skill(
        skill_instance_id=3,
        skill_code="blast",
        slot_index=0,
        effects=[_effect(effect_type="damage", magnitude=9)],
        base_power=9,
        range_cm=250,
    )
    control_skill = _skill(
        skill_instance_id=4,
        skill_code="snare",
        slot_index=1,
        effects=[
            _effect(
                effect_type="control",
                duration_ticks=2,
                payload={"control_type": "root"},
            )
        ],
        range_cm=250,
    )
    controller = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=60,
        user_id=160,
        primary_role="CONTROLLER",
        order_stance="control",
        skills=[damage_skill, control_skill],
    )
    enemy_caster = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=61,
        user_id=161,
        primary_role="SUPPORT",
        spawn_x_cm=120,
    )
    enemy_other = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=62,
        user_id=162,
        primary_role="STRIKER",
        spawn_x_cm=80,
    )
    context = _context([controller, enemy_caster, enemy_other])
    context.combatants_by_id["b0"].state = "casting"
    context.combatants_by_id["b0"].current_cast_skill_id = 99
    context.combatants_by_id["b0"].cast_commit_tick = 1

    selection = select_best_skill_action(
        context=context,
        caster=context.combatants_by_id["a0"],
        current_enemy_target=context.combatants_by_id["b1"],
    )

    assert selection is not None
    assert selection.skill.skill_code == "snare"
    assert selection.target_id == "b0"


def test_kernel_support_decision_layer_heals_ally_and_is_deterministic():
    attack_skill = _skill(
        skill_instance_id=5,
        skill_code="jab",
        slot_index=0,
        effects=[_effect(effect_type="damage", magnitude=7)],
        base_power=7,
        range_cm=200,
    )
    heal_skill = _skill(
        skill_instance_id=6,
        skill_code="mend",
        slot_index=1,
        target_team="ALLY",
        family="support",
        effects=[_effect(effect_type="heal", magnitude=18)],
        base_power=18,
        range_cm=200,
    )
    support = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=70,
        user_id=170,
        primary_role="SUPPORT",
        order_stance="support",
        skills=[attack_skill, heal_skill],
    )
    ally = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=71,
        user_id=171,
        primary_role="VANGUARD",
        spawn_x_cm=40,
        max_hp=60,
        starting_hp=15,
    )
    enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=72,
        user_id=172,
        spawn_x_cm=120,
        spawn_z_cm=0,
        max_hp=60,
    )
    initial = _initial_state(
        [support, ally, enemy],
        battle_uuid=str(uuid4()),
        snapshot_checksum="phase6a-checksum",
        seed_fingerprint="phase6a-seed",
    )

    first = run_battle(initial, max_ticks=1)
    second = run_battle(initial, max_ticks=1)
    first_heals = _events_of_type(first.events, CombatV2EventType.HEAL)

    assert first_heals
    assert first_heals[0].actor_combatant_id == "a0"
    assert first_heals[0].payload["target_id"] == "a1"
    assert not [
        event
        for event in _events_of_type(first.events, CombatV2EventType.ATTACK)
        if event.actor_combatant_id == "a0"
    ]
    assert [event.model_dump(mode="json") for event in first.events] == [
        event.model_dump(mode="json") for event in second.events
    ]
    assert first.final_combatant_states == second.final_combatant_states


def test_decision_layer_exposes_deterministic_enemy_score_components():
    actor = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=80,
        user_id=180,
        primary_role="CONTROLLER",
        order_stance="control",
        team_directive={"control_target": "82"},
    )
    enemy_control = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=81,
        user_id=181,
        primary_role="STRIKER",
        spawn_x_cm=90,
    )
    enemy_called = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=82,
        user_id=182,
        primary_role="SUPPORT",
        spawn_x_cm=140,
    )
    context = _context([actor, enemy_control, enemy_called])
    context.combatants_by_id["b1"].state = "casting"
    context.combatants_by_id["b1"].current_cast_skill_id = 77

    score = score_enemy_target(
        context=context,
        actor=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b1"],
        preferred_target=context.combatants_by_id["b0"],
        purpose="control",
    )
    decision = decide_combat_action(
        context=context,
        caster=context.combatants_by_id["a0"],
    )

    assert score.directive_control > 0
    assert score.casting_bonus > 0
    assert decision.enemy_target_id == "b1"
