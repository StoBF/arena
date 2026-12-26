from types import SimpleNamespace

from app.services.combat_v2.combat_trace_export import build_combat_v2_battle_trace_payload
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.services.combat_v2.skill_compiler import compile_hero_skills
from app.schemas.combat_v2_replay import InitialBattleState


def _catalog(skill_code: str = "fireball") -> SimpleNamespace:
    return SimpleNamespace(
        id=7001,
        skill_code=skill_code,
        display_name="Fireball",
        skill_family="COMBAT",
        target_type="SINGLE",
        target_team="ENEMY",
        cast_type="INSTANT",
        stamina_cost_base=5,
        cooldown_base=1.0,
        duration_base=0.0,
        power_base=18,
        radius_base=0.0,
        requires_vision=False,
        is_interruptible=True,
        is_redirectable=False,
        control_tier=None,
        has_kill_trigger=False,
        metadata_json={"range_cm": 1200, "uses_projectile": True, "projectile_speed_cm_per_tick": 900},
    )


def _hero_skill(skill_code: str = "fireball") -> SimpleNamespace:
    return SimpleNamespace(
        id=7101,
        skill_code=skill_code,
        slot_index=0,
        catalog_entry=_catalog(skill_code),
        effects=[],
        payload_json={},
        duration_value=0.0,
        cooldown_value=1.0,
        stamina_cost_value=5,
        radius_value=0.0,
        power_value=18,
        generation_level=1,
        cost_generation_level=1,
        upgrade_count=0,
        is_signature=True,
        source_type="GENERATION",
    )


def _snapshot(*, skills, diagnostics: dict) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id="a0",
        hero_id=1,
        user_id=1,
        team_id="a",
        slot_index=0,
        display_name="caster",
        primary_role="CONTROLLER",
        secondary_role=None,
        health_base=120,
        stamina_base=100,
        defense_base=10,
        vision_base=50,
        speed_base=12,
        agility_base=12,
        luck_base=5,
        willpower_base=5,
        equipment_bonus={},
        perk_bonus={},
        max_hp=120,
        starting_hp=120,
        starting_stamina=100,
        accuracy=100,
        evasion=0,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        initiative=10,
        vision_range_cm=5000,
        attack_power=10,
        move_speed_cm_per_tick=40,
        basic_attack_range_cm=130,
        basic_attack_interval_ticks=10,
        preferred_range_cm=1200,
        occupancy_radius_cm=60,
        spawn_x_cm=0,
        spawn_z_cm=0,
        spawn_facing_deg=90,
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
        snapshot_diagnostics=diagnostics,
    )


def test_combatant_snapshot_loads_fireball_skill_and_exports_diagnostics() -> None:
    hero = SimpleNamespace(id=1, skills=[_hero_skill()])

    skills, warnings = compile_hero_skills(hero=hero, tick_rate=10)

    assert skills
    assert skills[0].skill_code == "fireball"
    assert skills[0].effects
    assert any(warning.code == "skill_missing_effect_rows" for warning in warnings)

    diagnostics = {
        "hero_id": 1,
        "combatant_id": "a0",
        "skills_loaded": [{"skill_id": skills[0].skill_instance_id, "skill_code": "fireball", "effect_count": 1}],
        "skills_expected_from_catalog": [{"skill_id": 7101, "skill_code": "fireball", "catalog_loaded": True, "effect_rows": 0}],
        "skill_load_failure_reasons": [],
        "skills_compile_errors": [warning.as_text() for warning in warnings],
        "perks_loaded": [],
        "perks_compile_errors": [],
        "hero_order_loaded": False,
        "loadout_source": "generation",
        "role_preferred_range_cm": 700,
        "effective_preferred_range_cm": 1200,
        "preferred_range_reason": "ranged_skill_available",
        "has_ranged_action": True,
        "has_melee_action": True,
    }
    participant = _snapshot(skills=skills, diagnostics=diagnostics)
    initial_state = InitialBattleState(
        battle_uuid="snapshot-loads-skills",
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="snapshot-loads-skills",
        snapshot_checksum="snapshot-loads-skills-checksum",
        seed_fingerprint="snapshot-loads-skills-seed",
        team_a_user_ids=[1],
        team_b_user_ids=[2],
        team_directives={"a": {}, "b": {}},
        participants=[participant],
        build_warnings=[],
    )
    payload = build_combat_v2_battle_trace_payload(
        initial_state=initial_state,
        simulation_result=SimpleNamespace(events=[], final_combatant_states=[], winner_team="draw", end_reason="test", total_ticks=0, total_events=0, decision_trace=None),
        exported_at_utc="20260525T000000Z",
    )

    exported = payload["snapshot_diagnostics_by_combatant"]["a0"]
    assert exported["combatant_id"] == "a0"
    assert exported["skills_loaded"][0]["skill_code"] == "fireball"
    assert exported["skill_load_failure_reasons"] == []
    assert exported["loadout_source"] == "generation"
    assert exported["has_ranged_action"] is True


def test_inactive_skill_is_reported_and_not_compiled() -> None:
    skill = _hero_skill()
    skill.is_active = False
    hero = SimpleNamespace(id=1, skills=[skill])

    skills, warnings = compile_hero_skills(hero=hero, tick_rate=10)

    assert skills == []
    assert any(warning.code == "inactive_skill" for warning in warnings)


def test_skill_load_failure_reasons_are_explicit() -> None:
    builder = CombatSnapshotBuilder(session=None)  # type: ignore[arg-type]
    inactive = _hero_skill()
    inactive.is_active = False

    assert builder._skill_load_failure_reasons(
        hero=SimpleNamespace(id=1, skills=[]),
        compiled_skill_count=0,
        skill_compile_errors=[],
        skill_compile_codes=[],
    ) == ["no_hero_skills_rows"]
    assert builder._skill_load_failure_reasons(
        hero=SimpleNamespace(id=1, skills=[inactive]),
        compiled_skill_count=0,
        skill_compile_errors=["[inactive_skill hero=1 skill=7101] skipped"],
        skill_compile_codes=["inactive_skill"],
    ) == ["inactive_skill"]
    assert builder._skill_load_failure_reasons(
        hero=SimpleNamespace(id=1),
        compiled_skill_count=0,
        skill_compile_errors=[],
        skill_compile_codes=[],
    ) == ["loadout_not_found"]
