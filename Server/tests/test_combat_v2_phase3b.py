"""Combat V2 Phase 3B effect-runtime and kernel integration tests."""

from __future__ import annotations

from uuid import uuid4

from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.effect_runtime import (
    SupportedEffectSpec,
    apply_supported_effects,
    can_basic_attack,
    can_move,
    can_start_skill_cast,
    classify_supported_effect,
    current_attack_power,
    current_basic_attack_range_cm,
    current_move_speed_cm_per_tick,
    expire_due_effects,
)
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle


def _effect(
    *,
    effect_row_id: int = 1,
    effect_type: str,
    effect_target: str = "health",
    magnitude: float = 10.0,
    duration_ticks: int = 0,
    stack_policy: str = "refresh",
    payload: dict | None = None,
) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=effect_row_id,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=magnitude,
        duration_ticks=duration_ticks,
        stack_policy=stack_policy,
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
    base_power: int = 0,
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
        accuracy=10,
        evasion=10,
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
) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid or str(uuid4()),
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase3b",
        snapshot_checksum=f"checksum-{uuid4().hex}",
        seed_fingerprint=f"seed-{uuid4().hex}",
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


def _events_for_actor(events, *, actor_id: str, event_type: CombatV2EventType | None = None):
    filtered = [event for event in events if event.actor_combatant_id == actor_id]
    if event_type is not None:
        filtered = [event for event in filtered if event.event_type == event_type]
    return filtered


def test_effect_classification_and_application_are_supported_and_deterministic():
    attack_buff = _effect(
        effect_row_id=2,
        effect_type="buff",
        effect_target="attack_power",
        magnitude=5,
        duration_ticks=3,
    )
    range_buff = _effect(
        effect_row_id=1,
        effect_type="buff",
        effect_target="range",
        magnitude=15,
        duration_ticks=3,
    )
    speed_debuff = _effect(
        effect_row_id=3,
        effect_type="debuff",
        effect_target="speed",
        magnitude=8,
        duration_ticks=2,
    )
    root_control = _effect(
        effect_row_id=4,
        effect_type="control",
        effect_target="health",
        duration_ticks=2,
        payload={"control_type": "root"},
    )
    unsupported = _effect(
        effect_row_id=5,
        effect_type="buff",
        effect_target="vision",
        magnitude=10,
        duration_ticks=4,
    )

    assert classify_supported_effect(attack_buff) == SupportedEffectSpec(
        kind="buff",
        stat_key="attack_power",
    )
    assert classify_supported_effect(speed_debuff) == SupportedEffectSpec(
        kind="debuff",
        stat_key="move_speed_cm_per_tick",
    )
    assert classify_supported_effect(root_control) == SupportedEffectSpec(
        kind="control",
        control_state="root",
    )
    assert classify_supported_effect(unsupported) is None

    source = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=1,
        user_id=101,
    )
    target = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=2,
        user_id=102,
    )
    context = _context([source, target])
    skill = _skill(
        skill_instance_id=11,
        skill_code="battle_song",
        target_team="ALLY",
        effects=[attack_buff, unsupported, range_buff],
    )

    updated = apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["a1"],
        skill=skill,
    )

    assert len(updated) == 2
    assert [effect.effect_instance_id for effect in context.combatants_by_id["a1"].active_effects] == [
        "a0:a1:11:1:buff:basic_attack_range_cm",
        "a0:a1:11:2:buff:attack_power",
    ]
    assert _event_types(context.events) == [
        CombatV2EventType.BUFF_APPLIED,
        CombatV2EventType.BUFF_APPLIED,
    ]


def test_same_source_same_skill_refresh_updates_ticks_deterministically():
    source = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=3,
        user_id=103,
    )
    target = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=4,
        user_id=104,
    )
    context = _context([source, target])
    first_skill = _skill(
        skill_instance_id=12,
        skill_code="focus",
        target_team="ALLY",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="buff",
                effect_target="attack_power",
                magnitude=4,
                duration_ticks=3,
                stack_policy="refresh",
            )
        ],
    )
    second_skill = _skill(
        skill_instance_id=12,
        skill_code="focus",
        target_team="ALLY",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="buff",
                effect_target="attack_power",
                magnitude=9,
                duration_ticks=5,
                stack_policy="refresh",
            )
        ],
    )

    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["a1"],
        skill=first_skill,
    )
    context.current_tick = 2
    updated = apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["a1"],
        skill=second_skill,
    )

    active = context.combatants_by_id["a1"].active_effects
    assert len(active) == 1
    assert len(updated) == 1
    assert active[0].applied_at_tick == 2
    assert active[0].expires_at_tick == 7
    assert active[0].magnitude == 9.0
    assert _event_types(context.events) == [
        CombatV2EventType.BUFF_APPLIED,
        CombatV2EventType.BUFF_REFRESHED,
    ]


def test_replace_stronger_only_replaces_on_stronger_or_equal_with_longer_duration():
    source = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=5,
        user_id=105,
    )
    target = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=6,
        user_id=106,
    )
    context = _context([source, target])

    strong = _skill(
        skill_instance_id=13,
        skill_code="shackle",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="debuff",
                effect_target="attack_power",
                magnitude=7,
                duration_ticks=4,
                stack_policy="replace_stronger",
            )
        ],
    )
    weaker = _skill(
        skill_instance_id=13,
        skill_code="shackle",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="debuff",
                effect_target="attack_power",
                magnitude=4,
                duration_ticks=10,
                stack_policy="replace_stronger",
            )
        ],
    )
    equal_longer = _skill(
        skill_instance_id=13,
        skill_code="shackle",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="debuff",
                effect_target="attack_power",
                magnitude=7,
                duration_ticks=6,
                stack_policy="replace_stronger",
            )
        ],
    )

    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=strong,
    )
    context.current_tick = 1
    unchanged = apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=weaker,
    )
    active = context.combatants_by_id["b0"].active_effects[0]
    assert unchanged == []
    assert active.magnitude == -7.0
    assert active.expires_at_tick == 4

    context.current_tick = 2
    replaced = apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=equal_longer,
    )
    active = context.combatants_by_id["b0"].active_effects[0]
    assert len(replaced) == 1
    assert active.magnitude == -7.0
    assert active.applied_at_tick == 2
    assert active.expires_at_tick == 8
    assert _event_types(context.events) == [
        CombatV2EventType.DEBUFF_APPLIED,
        CombatV2EventType.DEBUFF_REFRESHED,
    ]


def test_non_replace_stronger_stack_policy_uses_conservative_refresh_behavior():
    source = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=7,
        user_id=107,
    )
    target = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=8,
        user_id=108,
    )
    context = _context([source, target])
    first = _skill(
        skill_instance_id=14,
        skill_code="swiftstep",
        target_team="ALLY",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="buff",
                effect_target="speed",
                magnitude=10,
                duration_ticks=2,
                stack_policy="stack",
            )
        ],
    )
    second = _skill(
        skill_instance_id=14,
        skill_code="swiftstep",
        target_team="ALLY",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="buff",
                effect_target="speed",
                magnitude=12,
                duration_ticks=4,
                stack_policy="stack",
            )
        ],
    )

    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["a1"],
        skill=first,
    )
    context.current_tick = 1
    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["a1"],
        skill=second,
    )

    active = context.combatants_by_id["a1"].active_effects
    assert len(active) == 1
    assert active[0].magnitude == 12.0
    assert active[0].expires_at_tick == 5
    assert _event_types(context.events) == [
        CombatV2EventType.BUFF_APPLIED,
        CombatV2EventType.BUFF_REFRESHED,
    ]


def test_expire_due_effects_removes_stats_and_recomputes_control_state():
    source = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=9,
        user_id=109,
    )
    target = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=10,
        user_id=110,
        attack_power=11,
    )
    context = _context([source, target])
    stun_skill = _skill(
        skill_instance_id=15,
        skill_code="bash",
        effects=[_effect(effect_row_id=1, effect_type="stun", duration_ticks=2)],
    )
    silence_skill = _skill(
        skill_instance_id=16,
        skill_code="hush",
        effects=[
            _effect(
                effect_row_id=2,
                effect_type="silence",
                duration_ticks=5,
            )
        ],
    )
    buff_skill = _skill(
        skill_instance_id=17,
        skill_code="fury",
        target_team="ALLY",
        effects=[
            _effect(
                effect_row_id=3,
                effect_type="buff",
                effect_target="attack_power",
                magnitude=6,
                duration_ticks=2,
            )
        ],
    )

    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=stun_skill,
    )
    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=silence_skill,
    )
    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=buff_skill,
    )

    assert current_attack_power(context.combatants_by_id["b0"]) == 17
    assert context.combatants_by_id["b0"].control_state == "stun"
    assert context.combatants_by_id["b0"].control_ends_at_tick == 2

    context.current_tick = 2
    expired = expire_due_effects(context)
    expired_types = _event_types(context.events)[3:]

    assert len(expired) == 2
    assert expired_types == [
        CombatV2EventType.CONTROL_EXPIRED,
        CombatV2EventType.BUFF_EXPIRED,
    ]
    assert current_attack_power(context.combatants_by_id["b0"]) == 11
    assert context.combatants_by_id["b0"].control_state == "silence"
    assert context.combatants_by_id["b0"].control_ends_at_tick == 5

    context.current_tick = 5
    expire_due_effects(context)
    assert context.combatants_by_id["b0"].control_state == "none"
    assert context.combatants_by_id["b0"].control_ends_at_tick is None
    assert _event_types(context.events)[-1] == CombatV2EventType.CONTROL_EXPIRED


def test_effective_stat_modifiers_sum_deterministically():
    source = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=11,
        user_id=111,
    )
    target = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=12,
        user_id=112,
        attack_power=10,
        move_speed_cm_per_tick=80,
        basic_attack_range_cm=90,
    )
    ally = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=13,
        user_id=113,
    )
    context = _context([source, ally, target])

    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=_skill(
            skill_instance_id=18,
            skill_code="cripple",
            effects=[
                _effect(effect_row_id=1, effect_type="debuff", effect_target="attack_power", magnitude=2, duration_ticks=4),
                _effect(effect_row_id=2, effect_type="debuff", effect_target="speed", magnitude=10, duration_ticks=4),
            ],
        ),
    )
    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a1"],
        target=context.combatants_by_id["b0"],
        skill=_skill(
            skill_instance_id=19,
            skill_code="mark",
            effects=[
                _effect(effect_row_id=3, effect_type="buff", effect_target="attack_power", magnitude=5, duration_ticks=4),
                _effect(effect_row_id=4, effect_type="buff", effect_target="basic_attack_range_cm", magnitude=20, duration_ticks=4),
                _effect(effect_row_id=5, effect_type="debuff", effect_target="basic_attack_range_cm", magnitude=15, duration_ticks=4),
            ],
        ),
    )

    target_runtime = context.combatants_by_id["b0"]
    assert current_attack_power(target_runtime) == 13
    assert current_move_speed_cm_per_tick(target_runtime) == 70
    assert current_basic_attack_range_cm(target_runtime) == 95


def test_control_legality_and_precedence_are_enforced():
    source = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=14,
        user_id=114,
    )
    target = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=15,
        user_id=115,
    )
    context = _context([source, target])

    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=_skill(
            skill_instance_id=20,
            skill_code="silence_hex",
            effects=[_effect(effect_row_id=1, effect_type="silence", duration_ticks=5)],
        ),
    )
    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=_skill(
            skill_instance_id=21,
            skill_code="snare",
            effects=[_effect(effect_row_id=2, effect_type="root", duration_ticks=3)],
        ),
    )
    apply_supported_effects(
        context=context,
        source=context.combatants_by_id["a0"],
        target=context.combatants_by_id["b0"],
        skill=_skill(
            skill_instance_id=22,
            skill_code="stagger",
            effects=[_effect(effect_row_id=3, effect_type="stun", duration_ticks=2)],
        ),
    )

    target_runtime = context.combatants_by_id["b0"]
    assert target_runtime.control_state == "stun"
    assert target_runtime.control_ends_at_tick == 2
    assert can_start_skill_cast(target_runtime) is False
    assert can_basic_attack(target_runtime) is False
    assert can_move(target_runtime) is False

    context.current_tick = 2
    expire_due_effects(context)
    assert target_runtime.control_state == "root"
    assert target_runtime.control_ends_at_tick == 3
    assert can_start_skill_cast(target_runtime) is True
    assert can_basic_attack(target_runtime) is True
    assert can_move(target_runtime) is False

    context.current_tick = 3
    expire_due_effects(context)
    assert target_runtime.control_state == "silence"
    assert target_runtime.control_ends_at_tick == 5
    assert can_start_skill_cast(target_runtime) is False
    assert can_basic_attack(target_runtime) is True
    assert can_move(target_runtime) is True


def test_kernel_expires_effects_before_acting_on_tick():
    stun_skill = _skill(
        skill_instance_id=23,
        skill_code="short_stun",
        base_power=0,
        cooldown_ticks=5,
        effects=[_effect(effect_row_id=1, effect_type="stun", duration_ticks=1)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=16,
        user_id=116,
        attack_power=6,
        skills=[stun_skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=17,
        user_id=117,
        attack_power=7,
        spawn_z_cm=50,
        spawn_facing_deg=180,
        skills=[],
    )

    result = run_battle(_initial_state([attacker, defender]), max_ticks=2)
    defender_attacks = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.ATTACK_START)
    control_expired = [
        event
        for event in result.events
        if event.event_type == CombatV2EventType.CONTROL_EXPIRED
        and event.payload.get("target_id") == "b0"
    ]

    assert defender_attacks
    assert defender_attacks[0].tick == 1
    assert control_expired
    assert control_expired[0].tick == 1
    assert control_expired[0].seq < defender_attacks[0].seq


def test_kernel_buffed_attack_power_affects_later_damage_output():
    buff_skill = _skill(
        skill_instance_id=24,
        skill_code="battle_cry",
        target_type="SELF",
        target_team="ALLY",
        cooldown_ticks=5,
        effects=[_effect(effect_row_id=1, effect_type="buff", effect_target="attack_power", magnitude=7, duration_ticks=8)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=18,
        user_id=118,
        attack_power=10,
        skills=[buff_skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=19,
        user_id=119,
        attack_power=0,
        spawn_z_cm=50,
        spawn_facing_deg=180,
    )

    state = _initial_state(
        [attacker, defender], battle_uuid="phase3b-buffed-attack"
    ).model_copy(
        update={"seed_fingerprint": "phase3b-buffed-attack-0"}
    )
    result = run_battle(state, max_ticks=6)
    attacker_attacks = _events_for_actor(result.events, actor_id="a0", event_type=CombatV2EventType.ATTACK)
    attacker_damage = [
        event
        for event in result.events
        if event.event_type == CombatV2EventType.DAMAGE
        and event.actor_combatant_id == "a0"
        and event.payload.get("attack_type") == "basic"
    ]

    assert attacker_attacks
    start = next(e for e in result.events if e.event_type == CombatV2EventType.BASIC_ATTACK_START and e.actor_combatant_id == "a0")
    assert start.tick == 1
    assert attacker_attacks[0].tick == start.payload["active_tick"]
    assert attacker_attacks[0].payload["raw_power"] == 17
    # The buff changes raw power; contact location then modifies ordinary damage.
    from app.services.combat_v2.hit_location_config import MODIFIERS
    zone = attacker_attacks[0].payload["hit_zone"]
    expected_damage = round(17 * MODIFIERS[zone][0])
    assert attacker_attacks[0].payload["damage"] == expected_damage
    assert attacker_damage[0].payload["amount"] == expected_damage


def test_kernel_rooted_combatant_does_not_emit_move_while_rooted():
    root_skill = _skill(
        skill_instance_id=25,
        skill_code="entangle",
        cooldown_ticks=5,
        range_cm=500,
        effects=[_effect(effect_row_id=1, effect_type="root", duration_ticks=2)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=20,
        user_id=120,
        move_speed_cm_per_tick=0,
        skills=[root_skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=21,
        user_id=121,
        attack_power=6,
        spawn_z_cm=400,
        spawn_facing_deg=180,
        move_speed_cm_per_tick=120,
        basic_attack_range_cm=100,
        skills=[],
    )

    result = run_battle(_initial_state([attacker, defender]), max_ticks=3)
    defender_moves = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.MOVE)

    assert defender_moves
    assert defender_moves[0].tick == 2
    assert all(event.tick >= 2 for event in defender_moves)


def test_kernel_silenced_combatant_falls_back_to_basic_attack():
    silence_skill = _skill(
        skill_instance_id=26,
        skill_code="mute",
        cooldown_ticks=5,
        effects=[_effect(effect_row_id=1, effect_type="silence", duration_ticks=2)],
    )
    offensive_skill = _skill(
        skill_instance_id=27,
        skill_code="jab_spell",
        stamina_cost=3,
        base_power=9,
        effects=[_effect(effect_row_id=2, effect_type="damage", effect_target="health", magnitude=9)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=22,
        user_id=122,
        skills=[silence_skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=23,
        user_id=123,
        attack_power=8,
        spawn_z_cm=50,
        spawn_facing_deg=180,
        skills=[offensive_skill],
    )

    result = run_battle(_initial_state([attacker, defender]), max_ticks=1)

    assert not _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.SKILL_CAST_START)
    defender_attacks = _events_for_actor(result.events, actor_id="b0", event_type=CombatV2EventType.ATTACK_START)
    assert defender_attacks
    assert defender_attacks[0].tick == 0


def test_final_state_serialization_with_effects_is_stable_across_repeated_runs():
    buff_skill = _skill(
        skill_instance_id=28,
        skill_code="long_focus",
        target_type="SELF",
        target_team="ALLY",
        cooldown_ticks=5,
        effects=[_effect(effect_row_id=1, effect_type="buff", effect_target="attack_power", magnitude=5, duration_ticks=5)],
    )
    root_skill = _skill(
        skill_instance_id=29,
        skill_code="pin",
        cooldown_ticks=5,
        range_cm=500,
        effects=[_effect(effect_row_id=2, effect_type="root", duration_ticks=5)],
    )
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        slot_index=0,
        hero_id=24,
        user_id=124,
        attack_power=10,
        move_speed_cm_per_tick=0,
        skills=[buff_skill],
    )
    controller = _participant(
        combatant_id="a1",
        team_id="a",
        slot_index=1,
        hero_id=25,
        user_id=125,
        move_speed_cm_per_tick=0,
        skills=[root_skill],
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        slot_index=0,
        hero_id=26,
        user_id=126,
        attack_power=0,
        move_speed_cm_per_tick=120,
        basic_attack_range_cm=100,
        spawn_z_cm=400,
        spawn_facing_deg=180,
        skills=[],
    )
    initial = _initial_state(
        [attacker, controller, defender],
        battle_uuid=str(uuid4()),
    ).model_copy(
        update={
            "snapshot_checksum": "phase3b-checksum",
            "seed_fingerprint": "phase3b-seed",
        }
    )

    first = run_battle(initial, max_ticks=1)
    second = run_battle(initial, max_ticks=1)

    assert first.final_combatant_states == second.final_combatant_states
    attacker_state = next(state for state in first.final_combatant_states if state["combatant_id"] == "a0")
    defender_state = next(state for state in first.final_combatant_states if state["combatant_id"] == "b0")

    for state in (attacker_state, defender_state):
        assert "control_state" in state
        assert "control_ends_at_tick" in state
        assert "effective_attack_power" in state
        assert "effective_move_speed_cm_per_tick" in state
        assert "effective_basic_attack_range_cm" in state
        assert "active_effects" in state

    assert attacker_state["effective_attack_power"] == 15
    assert attacker_state["active_effects"][0]["effect_category"] == "buff"
    assert defender_state["control_state"] == "root"
    assert defender_state["control_ends_at_tick"] == 5
    assert defender_state["active_effects"][0]["control_state"] == "root"
