"""Combat V2 Phase 5A AoE and multi-target integration tests."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.aoe_runtime import build_aoe_profile, select_affected_targets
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


def _aoe_metadata(**kwargs) -> dict:
    normalized, issues = normalize_skill_metadata(kwargs)
    assert issues == ()
    return normalized


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    effects: list[CompiledEffect],
    target_type: str = "AOE",
    target_team: str = "ENEMY",
    cast_type: str = "INSTANT",
    cast_time_ticks: int = 0,
    cooldown_ticks: int = 3,
    stamina_cost: int = 4,
    range_cm: int = 250,
    base_power: int = 0,
    metadata: dict | None = None,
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
        metadata=dict(metadata or {}),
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
        sim_version="combat_v2_phase5a",
        snapshot_checksum=snapshot_checksum or f"checksum-{uuid4().hex}",
        seed_fingerprint=seed_fingerprint or f"seed-{uuid4().hex}",
        team_a_user_ids=[participant.user_id for participant in participants if participant.team_id == "a"],
        team_b_user_ids=[participant.user_id for participant in participants if participant.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _context(participants: list[CombatantSnapshot], *, seed_fingerprint: str | None = None) -> SimulationContext:
    context = SimulationContext.from_initial_state(_initial_state(participants, seed_fingerprint=seed_fingerprint))
    if context.perception_runtime is not None:
        context.perception_runtime.update_all(context)
        context.events.clear()
    return context


def _events_of_type(events, event_type: CombatV2EventType):
    return [event for event in events if event.event_type == event_type]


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


def test_classify_skill_supports_circle_line_and_cone_area_skills():
    circle_damage = _skill(
        skill_instance_id=1,
        skill_code="shockwave",
        effects=[_effect(effect_type="damage", magnitude=16)],
        metadata=_aoe_metadata(
            aoe_shape="circle",
            aoe_radius_cm=90,
            target_anchor="primary_target",
        ),
    )
    line_heal = _skill(
        skill_instance_id=2,
        skill_code="healing_line",
        target_team="ALLY",
        effects=[_effect(effect_type="heal", magnitude=12)],
        metadata=_aoe_metadata(
            aoe_shape="line",
            aoe_length_cm=220,
            aoe_radius_cm=35,
            target_anchor="primary_target",
        ),
    )
    cone_control = _skill(
        skill_instance_id=3,
        skill_code="dazing_roar",
        effects=[
            _effect(
                effect_type="control",
                duration_ticks=2,
                payload={"control_type": "stun"},
            )
        ],
        metadata=_aoe_metadata(
            aoe_shape="cone",
            aoe_length_cm=180,
            aoe_angle_deg=90,
            target_anchor="primary_target",
        ),
    )

    circle = classify_skill(circle_damage)
    line = classify_skill(line_heal)
    cone = classify_skill(cone_control)

    assert circle is not None
    assert circle.kind == "offensive_area"
    assert build_aoe_profile(circle_damage).shape == "circle"
    assert line is not None
    assert line.kind == "healing_area"
    assert build_aoe_profile(line_heal).shape == "line"
    assert cone is not None
    assert cone.kind == "control_area"
    assert build_aoe_profile(cone_control).shape == "cone"


def test_select_affected_targets_circle_order_is_deterministic():
    caster = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=1,
        user_id=101,
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    primary = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=2,
        user_id=102,
        spawn_x_cm=120,
        spawn_z_cm=0,
    )
    near_low = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=3,
        user_id=103,
        spawn_x_cm=120,
        spawn_z_cm=-20,
    )
    near_high = _participant(
        combatant_id="b2",
        team_id="b",
        slot_index=2,
        hero_id=4,
        user_id=104,
        spawn_x_cm=120,
        spawn_z_cm=20,
    )
    outside = _participant(
        combatant_id="b3",
        team_id="b",
        slot_index=3,
        hero_id=5,
        user_id=105,
        spawn_x_cm=210,
        spawn_z_cm=0,
    )
    context = _context([caster, primary, near_low, near_high, outside], seed_fingerprint="phase5a-aoe-damage")
    profile = build_aoe_profile(
        _skill(
            skill_instance_id=11,
            skill_code="circle_probe",
            effects=[_effect(effect_type="damage", magnitude=1)],
            metadata=_aoe_metadata(
                aoe_shape="circle",
                aoe_radius_cm=40,
                target_anchor="primary_target",
            ),
        )
    )

    selected = select_affected_targets(
        context=context,
        caster=context.combatants_by_id["a0"],
        primary_target=context.combatants_by_id["b0"],
        profile=profile,
        target_group="enemy",
    )

    assert [target.snapshot.combatant_id for target in selected] == ["b0", "b1", "b2"]


def test_select_affected_targets_line_respects_geometry_and_max_targets():
    caster = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=6,
        user_id=106,
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    primary = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=7,
        user_id=107,
        spawn_x_cm=200,
        spawn_z_cm=0,
    )
    inline_near = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=8,
        user_id=108,
        spawn_x_cm=80,
        spawn_z_cm=10,
    )
    inline_mid = _participant(
        combatant_id="b2",
        team_id="b",
        slot_index=2,
        hero_id=9,
        user_id=109,
        spawn_x_cm=140,
        spawn_z_cm=-10,
    )
    outside = _participant(
        combatant_id="b3",
        team_id="b",
        slot_index=3,
        hero_id=10,
        user_id=110,
        spawn_x_cm=120,
        spawn_z_cm=60,
    )
    context = _context([caster, primary, inline_near, inline_mid, outside])
    profile = build_aoe_profile(
        _skill(
            skill_instance_id=12,
            skill_code="line_probe",
            effects=[_effect(effect_type="damage", magnitude=1)],
            metadata=_aoe_metadata(
                aoe_shape="line",
                aoe_length_cm=220,
                aoe_radius_cm=30,
                max_targets=2,
                target_anchor="primary_target",
            ),
        )
    )

    selected = select_affected_targets(
        context=context,
        caster=context.combatants_by_id["a0"],
        primary_target=context.combatants_by_id["b0"],
        profile=profile,
        target_group="enemy",
    )

    assert [target.snapshot.combatant_id for target in selected] == ["b0", "b1"]


def test_select_affected_targets_cone_respects_geometry():
    caster = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=11,
        user_id=111,
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    primary = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=12,
        user_id=112,
        spawn_x_cm=100,
        spawn_z_cm=0,
    )
    within_cone = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=13,
        user_id=113,
        spawn_x_cm=90,
        spawn_z_cm=40,
    )
    outside_angle = _participant(
        combatant_id="b2",
        team_id="b",
        slot_index=2,
        hero_id=14,
        user_id=114,
        spawn_x_cm=30,
        spawn_z_cm=120,
    )
    outside_length = _participant(
        combatant_id="b3",
        team_id="b",
        slot_index=3,
        hero_id=15,
        user_id=115,
        spawn_x_cm=220,
        spawn_z_cm=0,
    )
    context = _context([caster, primary, within_cone, outside_angle, outside_length])
    profile = build_aoe_profile(
        _skill(
            skill_instance_id=13,
            skill_code="cone_probe",
            effects=[_effect(effect_type="damage", magnitude=1)],
            metadata=_aoe_metadata(
                aoe_shape="cone",
                aoe_length_cm=160,
                aoe_angle_deg=90,
                target_anchor="primary_target",
            ),
        )
    )

    selected = select_affected_targets(
        context=context,
        caster=context.combatants_by_id["a0"],
        primary_target=context.combatants_by_id["b0"],
        profile=profile,
        target_group="enemy",
    )

    assert [target.snapshot.combatant_id for target in selected] == ["b0", "b1"]


def test_ally_area_heal_emits_deterministic_per_target_heal_events():
    heal = _skill(
        skill_instance_id=21,
        skill_code="restoration_wave",
        target_team="ALLY",
        effects=[_effect(effect_type="heal", magnitude=18)],
        metadata=_aoe_metadata(
            aoe_shape="circle",
            aoe_radius_cm=60,
            target_anchor="primary_target",
        ),
        family="support",
    )
    healer = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=16,
        user_id=116,
        skills=[heal],
        primary_role="SUPPORT",
        order_stance="support",
        order_primary_action="heal",
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    primary_ally = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=17,
        user_id=117,
        spawn_x_cm=120,
        spawn_z_cm=0,
    )
    nearby_ally = _participant(
        combatant_id="a2",
        team_id="a",
        slot_index=2,
        hero_id=18,
        user_id=118,
        spawn_x_cm=150,
        spawn_z_cm=0,
    )
    distant_ally = _participant(
        combatant_id="a3",
        team_id="a",
        slot_index=3,
        hero_id=19,
        user_id=119,
        spawn_x_cm=240,
        spawn_z_cm=0,
    )
    enemy = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=20,
        user_id=120,
        spawn_x_cm=120,
        spawn_z_cm=140,
    )
    context = _context([healer, primary_ally, nearby_ally, distant_ally, enemy])
    context.combatants_by_id["a1"].hp = 20
    context.combatants_by_id["a2"].hp = 25
    context.combatants_by_id["a3"].hp = 50

    result = _start_and_commit(
        context=context,
        caster_id="a0",
        current_enemy_target_id="b0",
    )
    commit = _events_of_type(context.events, CombatV2EventType.SKILL_CAST_COMMIT)[0]
    heals = _events_of_type(context.events, CombatV2EventType.HEAL)

    assert result.succeeded is True
    assert result.affected_target_ids == ["a1", "a2"]
    assert commit.payload["affected_target_ids"] == ["a1", "a2"]
    assert commit.payload["total_affected"] == 2
    assert commit.payload["aoe_shape"] == "circle"
    assert [event.payload["target_id"] for event in heals] == ["a1", "a2"]
    assert heals[0].payload == {
        "skill_id": 21,
        "skill_code": "restoration_wave",
        "amount": 18,
        "raw_amount": 18,
        "resulting_hp": 38,
        "target_id": "a1",
        "source_kind": "skill",
        "source_skill_id": 21,
        "source_skill_code": "restoration_wave",
        "affected_index": 0,
        "total_affected": 2,
        "aoe_shape": "circle",
    }
    assert heals[1].payload["affected_index"] == 1
    assert heals[1].payload["total_affected"] == 2
    assert context.combatants_by_id["a1"].hp == 38
    assert context.combatants_by_id["a2"].hp == 43
    assert context.combatants_by_id["a3"].hp == 50


def test_enemy_area_damage_emits_deterministic_per_target_damage_events():
    damage = _skill(
        skill_instance_id=22,
        skill_code="shockwave",
        effects=[_effect(effect_type="damage", magnitude=14)],
        metadata=_aoe_metadata(
            aoe_shape="circle",
            aoe_radius_cm=45,
            target_anchor="primary_target",
        ),
        base_power=14,
    )
    caster = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=21,
        user_id=121,
        skills=[damage],
        attack_power=0,
    )
    primary = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=22,
        user_id=122,
        spawn_x_cm=120,
        spawn_z_cm=0,
        max_hp=40,
    )
    near_low = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=23,
        user_id=123,
        spawn_x_cm=120,
        spawn_z_cm=-20,
        max_hp=40,
    )
    near_high = _participant(
        combatant_id="b2",
        team_id="b",
        slot_index=2,
        hero_id=24,
        user_id=124,
        spawn_x_cm=120,
        spawn_z_cm=20,
        max_hp=40,
    )
    outside = _participant(
        combatant_id="b3",
        team_id="b",
        slot_index=3,
        hero_id=25,
        user_id=125,
        spawn_x_cm=220,
        spawn_z_cm=0,
        max_hp=40,
    )
    state = _initial_state(
        [caster, primary, near_low, near_high, outside],
        battle_uuid="phase5a-enemy-area-damage",
        seed_fingerprint="phase5a-enemy-area-0",
    )
    context = SimulationContext.from_initial_state(state)
    if context.perception_runtime is not None:
        context.perception_runtime.update_all(context)
        context.events.clear()

    result = _start_and_commit(
        context=context,
        caster_id="a0",
        current_enemy_target_id="b0",
    )
    commit = _events_of_type(context.events, CombatV2EventType.SKILL_CAST_COMMIT)[0]
    damages = _events_of_type(context.events, CombatV2EventType.DAMAGE)

    assert result.succeeded is True
    assert result.affected_target_ids == ["b0", "b1", "b2"]
    assert commit.payload["affected_target_ids"] == ["b0", "b1", "b2"]
    resolved_events = [
        event
        for event in context.events
        if event.event_type in {CombatV2EventType.DAMAGE, CombatV2EventType.MISS, CombatV2EventType.DODGE}
    ]
    assert [event.payload["target_id"] for event in resolved_events] == ["b0", "b1", "b2"]
    assert {event.payload["target_id"] for event in damages}.issubset({"b0", "b1", "b2"})
    assert [event.payload["affected_index"] for event in damages] == [
        event.payload["affected_index"] for event in resolved_events if event.event_type == CombatV2EventType.DAMAGE
    ]
    assert all(event.payload["total_affected"] == 3 for event in damages)
    assert all(event.payload["aoe_shape"] == "circle" for event in damages)
    assert all(event.payload["source_kind"] == "skill" for event in damages)
    assert context.combatants_by_id["b0"].hp == 26
    assert context.combatants_by_id["b1"].hp == 26
    assert context.combatants_by_id["b2"].hp == 26
    assert context.combatants_by_id["b3"].hp == 40


def test_area_buff_debuff_and_control_apply_to_each_target():
    buff = _skill(
        skill_instance_id=31,
        skill_code="war_hymn",
        target_team="ALLY",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="buff",
                effect_target="attack_power",
                magnitude=5,
                duration_ticks=3,
            )
        ],
        metadata=_aoe_metadata(
            aoe_shape="circle",
            aoe_radius_cm=80,
            target_anchor="caster",
        ),
    )
    debuff = _skill(
        skill_instance_id=32,
        skill_code="weakening_cloud",
        effects=[
            _effect(
                effect_row_id=2,
                effect_type="debuff",
                effect_target="attack_power",
                magnitude=4,
                duration_ticks=2,
            )
        ],
        metadata=_aoe_metadata(
            aoe_shape="circle",
            aoe_radius_cm=60,
            target_anchor="primary_target",
        ),
    )
    control = _skill(
        skill_instance_id=33,
        skill_code="binding_shout",
        effects=[
            _effect(
                effect_row_id=3,
                effect_type="control",
                duration_ticks=2,
                payload={"control_type": "root"},
            )
        ],
        metadata=_aoe_metadata(
            aoe_shape="cone",
            aoe_length_cm=180,
            aoe_angle_deg=90,
            target_anchor="primary_target",
        ),
    )

    buff_context = _context(
        [
            _participant(
                combatant_id="a0",
                team_id="a",
                slot_index=0,
                hero_id=26,
                user_id=126,
                skills=[buff],
                spawn_x_cm=0,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="a1",
                team_id="a",
                slot_index=1,
                hero_id=27,
                user_id=127,
                spawn_x_cm=40,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="a2",
                team_id="a",
                slot_index=2,
                hero_id=28,
                user_id=128,
                spawn_x_cm=140,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                slot_index=0,
                hero_id=29,
                user_id=129,
                spawn_x_cm=120,
                spawn_z_cm=120,
            ),
        ]
    )
    _start_and_commit(context=buff_context, caster_id="a0", current_enemy_target_id="b0")
    buff_events = _events_of_type(buff_context.events, CombatV2EventType.BUFF_APPLIED)

    assert [event.payload["target_id"] for event in buff_events] == ["a0", "a1"]
    assert buff_events[0].payload["affected_index"] == 0
    assert buff_events[1].payload["affected_index"] == 1
    assert len(buff_context.combatants_by_id["a0"].active_effects) == 1
    assert len(buff_context.combatants_by_id["a1"].active_effects) == 1
    assert buff_context.combatants_by_id["a2"].active_effects == []

    debuff_context = _context(
        [
            _participant(
                combatant_id="a0",
                team_id="a",
                slot_index=0,
                hero_id=30,
                user_id=130,
                skills=[debuff],
                spawn_x_cm=0,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                slot_index=0,
                hero_id=31,
                user_id=131,
                spawn_x_cm=120,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="b1",
                team_id="b",
                slot_index=1,
                hero_id=32,
                user_id=132,
                spawn_x_cm=150,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="b2",
                team_id="b",
                slot_index=2,
                hero_id=33,
                user_id=133,
                spawn_x_cm=240,
                spawn_z_cm=0,
            ),
        ]
    )
    _start_and_commit(context=debuff_context, caster_id="a0", current_enemy_target_id="b0")
    debuff_events = _events_of_type(debuff_context.events, CombatV2EventType.DEBUFF_APPLIED)

    assert [event.payload["target_id"] for event in debuff_events] == ["b0", "b1"]
    assert len(debuff_context.combatants_by_id["b0"].active_effects) == 1
    assert len(debuff_context.combatants_by_id["b1"].active_effects) == 1
    assert debuff_context.combatants_by_id["b2"].active_effects == []

    control_context = _context(
        [
            _participant(
                combatant_id="a0",
                team_id="a",
                slot_index=0,
                hero_id=34,
                user_id=134,
                skills=[control],
                spawn_x_cm=0,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                slot_index=0,
                hero_id=35,
                user_id=135,
                spawn_x_cm=120,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="b1",
                team_id="b",
                slot_index=1,
                hero_id=36,
                user_id=136,
                spawn_x_cm=130,
                spawn_z_cm=40,
            ),
            _participant(
                combatant_id="b2",
                team_id="b",
                slot_index=2,
                hero_id=37,
                user_id=137,
                spawn_x_cm=60,
                spawn_z_cm=130,
            ),
        ]
    )
    _start_and_commit(context=control_context, caster_id="a0", current_enemy_target_id="b0")
    control_events = _events_of_type(control_context.events, CombatV2EventType.CONTROL_APPLIED)

    assert [event.payload["target_id"] for event in control_events] == ["b0", "b1"]
    assert control_context.combatants_by_id["b0"].control_state == "root"
    assert control_context.combatants_by_id["b1"].control_state == "root"
    assert control_context.combatants_by_id["b2"].control_state == "none"


def test_area_kernel_runs_are_deterministic_and_final_state_serialization_is_stable():
    ember_cloud = _skill(
        skill_instance_id=41,
        skill_code="ember_cloud",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="damage",
                magnitude=3,
                duration_ticks=5,
                tick_interval_ticks=2,
            )
        ],
        metadata=_aoe_metadata(
            aoe_shape="circle",
            aoe_radius_cm=40,
            target_anchor="primary_target",
        ),
        cooldown_ticks=99,
        base_power=0,
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=38,
        user_id=138,
        skills=[ember_cloud],
        spawn_x_cm=0,
        spawn_z_cm=0,
    )
    primary = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=39,
        user_id=139,
        spawn_x_cm=120,
        spawn_z_cm=0,
        max_hp=20,
    )
    secondary = _participant(
        combatant_id="b1",
        team_id="b",
        slot_index=1,
        hero_id=40,
        user_id=140,
        spawn_x_cm=150,
        spawn_z_cm=0,
        max_hp=18,
    )
    outside = _participant(
        combatant_id="b2",
        team_id="b",
        slot_index=2,
        hero_id=41,
        user_id=141,
        spawn_x_cm=260,
        spawn_z_cm=0,
        max_hp=22,
    )
    initial = _initial_state(
        [attacker, primary, secondary, outside],
        battle_uuid=str(uuid4()),
        snapshot_checksum="phase5a-checksum",
        seed_fingerprint="phase5a-seed",
    )

    first = run_battle(initial, max_ticks=1)
    second = run_battle(initial, max_ticks=1)

    assert first.winner_team == second.winner_team
    assert first.total_ticks == second.total_ticks
    assert first.total_events == second.total_events
    assert [event.model_dump(mode="json") for event in first.events] == [
        event.model_dump(mode="json") for event in second.events
    ]
    assert first.final_combatant_states == second.final_combatant_states

    final_by_id = {
        state["combatant_id"]: state
        for state in first.final_combatant_states
    }
    assert len(final_by_id["b0"]["active_effects"]) == 1
    assert len(final_by_id["b1"]["active_effects"]) == 1
    assert final_by_id["b2"]["active_effects"] == []
    assert final_by_id["b0"]["active_effects"][0]["payload"] == {
        "affected_index": 0,
        "aoe_shape": "circle",
        "source_kind": "periodic",
        "source_skill_code": "ember_cloud",
        "tick_interval_ticks": 2,
        "total_affected": 2,
    }
    assert final_by_id["b1"]["active_effects"][0]["payload"] == {
        "affected_index": 1,
        "aoe_shape": "circle",
        "source_kind": "periodic",
        "source_skill_code": "ember_cloud",
        "tick_interval_ticks": 2,
        "total_affected": 2,
    }
