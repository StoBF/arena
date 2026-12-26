from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.runtime_models import CompiledEffect, CompiledSkill
from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def _fireball() -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=8001,
        catalog_skill_id=7001,
        skill_code="fireball",
        name="Fireball",
        family="COMBAT",
        slot_index=0,
        source_type="GENERATION",
        target_type="SINGLE",
        target_team="ENEMY",
        cast_type="INSTANT",
        cast_time_ticks=0,
        cooldown_ticks=10,
        stamina_cost=5,
        range_cm=1200,
        radius_cm=0,
        requires_vision=False,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=24,
        effects=[
            CompiledEffect(
                effect_row_id=9001,
                effect_type="damage",
                effect_target="health",
                magnitude=24.0,
            )
        ],
        metadata={
            "range_cm": 1200,
            "uses_projectile": True,
            "projectile_speed_cm_per_tick": 900,
            "arc_projectile": True,
        },
    )


def _state():
    caster = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        role="CONTROLLER",
        spawn_x_cm=0,
        spawn_z_cm=0,
        basic_attack_range_cm=130,
        preferred_range_cm=1200,
    ).model_copy(update={"skills": [_fireball()], "vision_range_cm": 5000})
    target = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        role="VANGUARD",
        spawn_x_cm=900,
        spawn_z_cm=0,
        basic_attack_range_cm=130,
        preferred_range_cm=130,
    ).model_copy(update={"vision_range_cm": 5000})
    return _initial_state(
        battle_uuid="fireball-candidate",
        seed_fingerprint="fireball-candidate-seed",
        participants=[caster, target],
    )


def test_fireball_skill_appears_in_decision_candidates() -> None:
    result = run_battle(_state(), max_ticks=2, enable_decision_trace=True)
    rows = result.decision_trace.to_dict()["rows"]
    candidates = [
        candidate
        for row in rows
        if row["actor"] == "a0"
        for candidate in row.get("skill_candidates", [])
    ]

    fireball_candidates = [candidate for candidate in candidates if candidate["skill_code"] == "fireball"]
    assert fireball_candidates
    for candidate in fireball_candidates:
        if candidate.get("rejected_reason") is not None:
            assert candidate["rejected_reason"] in {
                "cooldown",
                "no_vision",
                "out_of_range",
                "not_enough_stamina",
                "lower_score_than_basic",
                "lower_score_than_selected",
                "projectile_line_blocked",
            }


def test_legal_fireball_emits_skill_projectile_and_damage_events() -> None:
    result = run_battle(_state(), max_ticks=12, enable_decision_trace=True)
    event_types = [event.event_type for event in result.events]

    assert CombatV2EventType.SKILL_CAST_START in event_types
    assert CombatV2EventType.PROJECTILE_SPAWNED in event_types
    assert CombatV2EventType.PROJECTILE_IMPACT in event_types
    assert CombatV2EventType.DAMAGE in event_types

    projectile_spawn = next(event for event in result.events if event.event_type == CombatV2EventType.PROJECTILE_SPAWNED)
    projectile_impact = next(event for event in result.events if event.event_type == CombatV2EventType.PROJECTILE_IMPACT)
    assert projectile_spawn.payload["spawn_position"]
    assert projectile_spawn.payload["impact_position"]
    assert projectile_spawn.payload["impact_position"] == projectile_impact.payload["impact_position"]
