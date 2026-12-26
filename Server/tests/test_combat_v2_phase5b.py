"""Combat V2 Phase 5B projectile and travel-time integration tests."""

from __future__ import annotations

from uuid import uuid4

from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.projectile_runtime import build_projectile_profile
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.skill_metadata_schema import normalize_skill_metadata
from app.services.combat_v2.skill_runtime import (
    classify_skill,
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


def _metadata(**kwargs) -> dict:
    normalized, issues = normalize_skill_metadata(kwargs)
    assert issues == ()
    return normalized


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    effects: list[CompiledEffect],
    metadata: dict,
    target_type: str = "SINGLE",
    target_team: str = "ENEMY",
    range_cm: int = 250,
    base_power: int = 0,
    cooldown_ticks: int = 3,
    stamina_cost: int = 4,
    cast_type: str = "INSTANT",
    cast_time_ticks: int = 0,
    family: str = "combat",
    slot_index: int = 0,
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
        metadata=dict(metadata),
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
    skills: list[CompiledSkill] | None = None,
    max_hp: int = 60,
    stamina_base: int = 50,
    attack_power: int = 10,
    defense_base: int = 0,
    spawn_x_cm: int = 0,
    spawn_z_cm: int = 0,
    spawn_facing_deg: int | None = None,
    move_speed_cm_per_tick: int = 0,
    basic_attack_range_cm: int = 0,
    basic_attack_interval_ticks: int = 99,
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
        defense_base=defense_base,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=0,
        willpower_base=0,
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
        preferred_range_cm=max(basic_attack_range_cm, 0),
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=spawn_facing_deg if spawn_facing_deg is not None else (0 if team_id == "a" else 180),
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
    snapshot_checksum: str | None = None,
    seed_fingerprint: str | None = None,
) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid or str(uuid4()),
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase5b",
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


def _projectile_skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    effects: list[CompiledEffect],
    projectile_speed_cm_per_tick: int,
    projectile_spawn_offset_cm: int = 0,
    impact_anchor: str = "target_position",
    aoe_shape: str | None = None,
    aoe_radius_cm: int | None = None,
    target_type: str = "SINGLE",
    target_team: str = "ENEMY",
    base_power: int = 0,
    cooldown_ticks: int = 3,
    stamina_cost: int = 4,
    range_cm: int = 250,
    family: str = "combat",
) -> CompiledSkill:
    metadata = _metadata(
        uses_projectile=True,
        projectile_speed_cm_per_tick=projectile_speed_cm_per_tick,
        projectile_spawn_offset_cm=projectile_spawn_offset_cm,
        impact_anchor=impact_anchor,
        **(
            {
                "aoe_shape": aoe_shape,
                "aoe_radius_cm": aoe_radius_cm,
                "target_anchor": "primary_target",
            }
            if aoe_shape is not None
            else {}
        ),
    )
    return _skill(
        skill_instance_id=skill_instance_id,
        skill_code=skill_code,
        effects=effects,
        metadata=metadata,
        target_type=target_type,
        target_team=target_team,
        range_cm=range_cm,
        base_power=base_power,
        cooldown_ticks=cooldown_ticks,
        stamina_cost=stamina_cost,
        family=family,
    )


def _start_and_commit(
    *,
    context: SimulationContext,
    caster_id: str,
    current_enemy_target_id: str,
):
    caster = context.combatants_by_id[caster_id]
    current_enemy = context.combatants_by_id[current_enemy_target_id]
    selection = select_skill_action(
        context=context,
        caster=caster,
        current_enemy_target=current_enemy,
    )
    assert selection is not None
    start_skill_cast(context=context, caster=caster, selection=selection)
    return resolve_skill_commit(context=context, caster=caster)


def test_classify_skill_supports_projectile_single_target_and_aoe_skills():
    bolt = _projectile_skill(
        skill_instance_id=1,
        skill_code="arcane_bolt",
        effects=[_effect(effect_type="damage", magnitude=12)],
        projectile_speed_cm_per_tick=60,
        base_power=12,
    )
    blast = _projectile_skill(
        skill_instance_id=2,
        skill_code="ember_shell",
        effects=[_effect(effect_type="damage", magnitude=10)],
        projectile_speed_cm_per_tick=50,
        aoe_shape="circle",
        aoe_radius_cm=45,
        target_type="AOE",
        base_power=10,
    )

    bolt_classification = classify_skill(bolt)
    blast_classification = classify_skill(blast)

    assert bolt_classification is not None
    assert bolt_classification.kind == "offensive_single_target"
    assert bolt_classification.projectile_profile is not None
    assert build_projectile_profile(bolt).speed_cm_per_tick == 60

    assert blast_classification is not None
    assert blast_classification.kind == "offensive_area"
    assert blast_classification.projectile_profile is not None
    assert build_projectile_profile(blast).impact_anchor == "target_position"


def test_projectile_commit_spawns_projectile_and_defers_damage_until_future_impact_tick():
    bolt = _projectile_skill(
        skill_instance_id=3,
        skill_code="arcane_bolt",
        effects=[_effect(effect_type="damage", magnitude=15)],
        projectile_speed_cm_per_tick=50,
        base_power=15,
    )
    caster = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=1,
        user_id=101,
        skills=[bolt],
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    target = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=2,
        user_id=102,
        skills=[],
        spawn_x_cm=120,
        spawn_z_cm=0,
    )
    context = _context([caster, target])

    result = _start_and_commit(
        context=context,
        caster_id="a0",
        current_enemy_target_id="b0",
    )
    event_types = [event.event_type for event in context.events]
    spawn_event = _events_of_type(context.events, CombatV2EventType.PROJECTILE_SPAWNED)[0]

    assert result.succeeded is True
    assert result.applied_amount == 0
    assert result.spawned_projectile is not None
    assert result.spawned_projectile.impact_tick == 3
    assert event_types == [
        CombatV2EventType.SKILL_CAST_START,
        CombatV2EventType.SKILL_CAST_COMMIT,
        CombatV2EventType.STAMINA_SPENT,
        CombatV2EventType.COOLDOWN_STARTED,
        CombatV2EventType.PROJECTILE_SPAWNED,
        CombatV2EventType.SKILL_CAST_END,
    ]
    assert CombatV2EventType.DAMAGE not in event_types
    assert spawn_event.payload["projectile_id"] == result.spawned_projectile.projectile_id
    assert spawn_event.payload["impact_tick"] == 3
    assert spawn_event.payload["impact_position"] == {"x": 120, "z": 0}


def test_projectile_damage_resolves_on_impact_tick():
    bolt = _projectile_skill(
        skill_instance_id=4,
        skill_code="arcane_bolt",
        effects=[_effect(effect_type="damage", magnitude=11)],
        projectile_speed_cm_per_tick=50,
        base_power=11,
        cooldown_ticks=99,
    )
    caster = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=3,
        user_id=103,
        skills=[bolt],
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    target = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=4,
        user_id=104,
        skills=[],
        spawn_x_cm=100,
        spawn_z_cm=0,
        max_hp=30,
    )

    result = run_battle(_initial_state([caster, target]), max_ticks=3)
    impacts = _events_of_type(result.events, CombatV2EventType.PROJECTILE_IMPACT)
    damages = _events_of_type(result.events, CombatV2EventType.DAMAGE)
    resolved = [
        event
        for event in result.events
        if event.event_type in {CombatV2EventType.DAMAGE, CombatV2EventType.MISS, CombatV2EventType.DODGE}
    ]

    assert [event.tick for event in impacts] == [2]
    assert [event.tick for event in resolved] == [2]
    assert impacts[0].seq < resolved[0].seq
    assert {
        key: resolved[0].payload[key]
        for key in (
            "attack_type",
            "target_id",
            "skill_id",
            "skill_code",
            "source_kind",
            "source_skill_id",
            "source_skill_code",
            "projectile_id",
        )
    } == {
        "attack_type": "skill",
        "target_id": "b0",
        "skill_id": 4,
        "skill_code": "arcane_bolt",
        "source_kind": "projectile",
        "source_skill_id": 4,
        "source_skill_code": "arcane_bolt",
        "projectile_id": "a0:4:b0:0:2",
    }


def test_projectile_heal_resolves_on_impact_tick():
    renew = _projectile_skill(
        skill_instance_id=5,
        skill_code="renewing_orb",
        effects=[_effect(effect_type="heal", effect_target="health", magnitude=14)],
        projectile_speed_cm_per_tick=50,
        target_team="ALLY",
        base_power=14,
        family="support",
        cooldown_ticks=99,
    )
    healer = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=5,
        user_id=105,
        skills=[renew],
        spawn_x_cm=0,
        spawn_z_cm=0,
        primary_role="SUPPORT",
        order_stance="support",
        order_primary_action="heal",
    )
    ally = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=6,
        user_id=106,
        skills=[],
        spawn_x_cm=100,
        spawn_z_cm=0,
        max_hp=40,
    )
    enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=7,
        user_id=107,
        skills=[],
        spawn_x_cm=120,
        spawn_z_cm=120,
    )
    result = run_battle(
        _initial_state(
            [
                healer,
                ally.model_copy(update={"starting_hp": 10}),
                enemy,
            ]
        ),
        max_ticks=3,
    )
    heals = _events_of_type(result.events, CombatV2EventType.HEAL)

    assert [event.tick for event in heals] == [2]
    assert heals[0].payload["target_id"] == "a1"
    assert heals[0].payload["amount"] == 14
    assert heals[0].payload["resulting_hp"] == 24
    assert heals[0].payload["source_kind"] == "projectile"


def test_projectile_target_death_before_impact_uses_stored_position_and_has_no_single_target_effect():
    delayed_bolt = _projectile_skill(
        skill_instance_id=6,
        skill_code="delayed_bolt",
        effects=[_effect(effect_type="damage", magnitude=12)],
        projectile_speed_cm_per_tick=50,
        base_power=12,
        cooldown_ticks=99,
    )
    finisher = _skill(
        skill_instance_id=7,
        skill_code="finisher",
        effects=[_effect(effect_type="damage", magnitude=20)],
        metadata={},
        base_power=20,
        cooldown_ticks=99,
        range_cm=120,
    )
    projectile_caster = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=8,
        user_id=108,
        skills=[delayed_bolt],
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    killer = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=9,
        user_id=109,
        skills=[finisher],
        spawn_x_cm=0,
        spawn_z_cm=10,
    )
    doomed = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=10,
        user_id=110,
        skills=[],
        spawn_x_cm=100,
        spawn_z_cm=0,
        max_hp=10,
    )
    survivor = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=11,
        user_id=111,
        skills=[],
        spawn_x_cm=260,
        spawn_z_cm=0,
        max_hp=30,
    )

    result = run_battle(
        _initial_state(
            [projectile_caster, killer, doomed, survivor],
            battle_uuid="phase5b-target-death-before-impact",
            seed_fingerprint="phase5b-target-death-before-impact-seed",
        ),
        max_ticks=3,
    )
    impacts = [
        event
        for event in _events_of_type(result.events, CombatV2EventType.PROJECTILE_IMPACT)
        if event.actor_combatant_id == "a0"
    ]
    projectile_damage = [
        event
        for event in _events_of_type(result.events, CombatV2EventType.DAMAGE)
        if event.actor_combatant_id == "a0"
    ]

    assert len(impacts) == 1
    assert impacts[0].tick == 2
    assert impacts[0].payload["target_alive"] is False
    assert impacts[0].payload["impact_position"] == {"x": 100, "z": 0}
    assert projectile_damage == []


def test_multi_projectile_same_tick_impacts_are_deterministically_ordered():
    bolt_a = _projectile_skill(
        skill_instance_id=8,
        skill_code="alpha_bolt",
        effects=[_effect(effect_type="damage", magnitude=5)],
        projectile_speed_cm_per_tick=50,
        base_power=5,
        cooldown_ticks=99,
    )
    bolt_b = _projectile_skill(
        skill_instance_id=9,
        skill_code="beta_bolt",
        effects=[_effect(effect_type="damage", magnitude=5)],
        projectile_speed_cm_per_tick=50,
        base_power=5,
        cooldown_ticks=99,
    )
    attacker_a = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=12,
        user_id=112,
        skills=[bolt_a],
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    attacker_b = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=13,
        user_id=113,
        skills=[bolt_b],
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    target = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=14,
        user_id=114,
        skills=[],
        spawn_x_cm=100,
        spawn_z_cm=0,
        max_hp=30,
    )

    result = run_battle(_initial_state([attacker_a, attacker_b, target]), max_ticks=3)
    impacts = _events_of_type(result.events, CombatV2EventType.PROJECTILE_IMPACT)
    resolved = [
        event
        for event in result.events
        if event.event_type in {CombatV2EventType.DAMAGE, CombatV2EventType.MISS, CombatV2EventType.DODGE}
        and event.payload.get("projectile_id")
    ]

    assert [event.actor_combatant_id for event in impacts] == ["a0", "a1"]
    assert [event.payload["projectile_id"] for event in impacts] == [
        "a0:8:b0:0:2",
        "a1:9:b0:0:2",
    ]
    assert [event.actor_combatant_id for event in resolved] == ["a0", "a1"]


def test_projectile_aoe_impacts_resolve_with_deterministic_target_order():
    shell = _projectile_skill(
        skill_instance_id=10,
        skill_code="ember_shell",
        effects=[_effect(effect_type="damage", magnitude=9)],
        projectile_speed_cm_per_tick=50,
        aoe_shape="circle",
        aoe_radius_cm=40,
        target_type="AOE",
        base_power=9,
        cooldown_ticks=99,
    )
    caster = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=15,
        user_id=115,
        skills=[shell],
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    primary = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=16,
        user_id=116,
        skills=[],
        spawn_x_cm=100,
        spawn_z_cm=0,
        max_hp=25,
    )
    nearby = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=17,
        user_id=117,
        skills=[],
        spawn_x_cm=130,
        spawn_z_cm=0,
        max_hp=25,
    )
    outside = _participant(
        combatant_id="b2",
        team_id="b",
        slot_index=2,
        hero_id=18,
        user_id=118,
        skills=[],
        spawn_x_cm=220,
        spawn_z_cm=0,
        max_hp=25,
    )

    result = run_battle(
        _initial_state(
            [caster, primary, nearby, outside],
            battle_uuid="phase5b-projectile-aoe-order",
            seed_fingerprint="projectile-aoe-order",
        ),
        max_ticks=3,
    )
    commit = _events_of_type(result.events, CombatV2EventType.SKILL_CAST_COMMIT)[0]
    impact = _events_of_type(result.events, CombatV2EventType.PROJECTILE_IMPACT)[0]
    damages = _events_of_type(result.events, CombatV2EventType.DAMAGE)

    assert commit.payload["uses_projectile"] is True
    assert commit.payload["aoe_shape"] == "circle"
    assert impact.tick == 2
    assert [event.payload["target_id"] for event in damages] == ["b0", "b1"]
    assert [event.payload["affected_index"] for event in damages] == [0, 1]
    assert all(event.payload["projectile_id"] == "a0:10:b0:0:2" for event in damages)


def test_projectile_repeated_runs_are_deterministic():
    shell = _projectile_skill(
        skill_instance_id=11,
        skill_code="ember_shell",
        effects=[_effect(effect_type="damage", magnitude=8)],
        projectile_speed_cm_per_tick=50,
        aoe_shape="circle",
        aoe_radius_cm=40,
        target_type="AOE",
        base_power=8,
        cooldown_ticks=99,
    )
    caster = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=19,
        user_id=119,
        skills=[shell],
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    primary = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=20,
        user_id=120,
        skills=[],
        spawn_x_cm=100,
        spawn_z_cm=0,
        max_hp=25,
    )
    nearby = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=21,
        user_id=121,
        skills=[],
        spawn_x_cm=130,
        spawn_z_cm=0,
        max_hp=25,
    )
    initial = _initial_state(
        [caster, primary, nearby],
        battle_uuid=str(uuid4()),
        snapshot_checksum="phase5b-checksum",
        seed_fingerprint="phase5b-seed",
    )

    first = run_battle(initial, max_ticks=3)
    second = run_battle(initial, max_ticks=3)

    assert first.winner_team == second.winner_team
    assert first.total_ticks == second.total_ticks
    assert first.total_events == second.total_events
    assert [event.model_dump(mode="json") for event in first.events] == [
        event.model_dump(mode="json") for event in second.events
    ]
    assert first.final_combatant_states == second.final_combatant_states
