from types import SimpleNamespace

from app.services.combat_v2.combat_trace_export import build_combat_v2_battle_trace_payload
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.skill_compiler import compile_hero_skills
from app.schemas.combat_v2_replay import InitialBattleState


def _catalog(skill_code: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=501,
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
        metadata_json={"range_cm": 1200, "arc_projectile": True},
    )


def _snapshot(*, combatant_id: str, team_id: str, hero_id: int, user_id: int, skills=None) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=0,
        display_name=combatant_id,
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
        preferred_range_cm=700,
        occupancy_radius_cm=60,
        spawn_x_cm=0 if team_id == "a" else 900,
        spawn_z_cm=0,
        spawn_facing_deg=90 if team_id == "a" else 270,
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
        snapshot_diagnostics={
            "hero_id": hero_id,
            "skills_loaded": [
                {"skill_id": int(skill.skill_instance_id), "skill_code": skill.skill_code, "effect_count": len(skill.effects)}
                for skill in (skills or [])
            ],
            "skills_expected_from_catalog": [{"skill_id": 101, "skill_code": "fireball", "catalog_loaded": True, "effect_rows": 0}]
            if skills
            else [],
            "skills_compile_errors": ["[skill_missing_effect_rows hero=1 skill=101] derived fallback"],
            "perks_loaded": [],
            "perks_compile_errors": [],
            "hero_order_loaded": False,
        },
    )


def _state(participants: list[CombatantSnapshot]) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid="skill-snapshot-diagnostics",
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_skill_snapshot_diagnostics",
        snapshot_checksum="skill-snapshot-diagnostics-checksum",
        seed_fingerprint="skill-snapshot-seed",
        team_a_user_ids=[1],
        team_b_user_ids=[2],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def test_catalog_power_fallback_populates_skill_and_decision_candidate() -> None:
    skill_code = "fireball"
    hero_skill = SimpleNamespace(
        id=101,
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
    hero = SimpleNamespace(id=1, skills=[hero_skill])

    skills, warnings = compile_hero_skills(hero=hero, tick_rate=10)

    assert skills
    assert skills[0].skill_code == "fireball"
    assert skills[0].effects
    assert any(warning.code == "skill_missing_effect_rows" for warning in warnings)

    initial_state = _state(
        [
            _snapshot(combatant_id="a0", team_id="a", hero_id=1, user_id=1, skills=skills),
            _snapshot(combatant_id="b0", team_id="b", hero_id=2, user_id=2),
        ]
    )
    result = run_battle(initial_state, max_ticks=2, enable_decision_trace=True)
    rows = result.decision_trace.to_dict()["rows"]
    candidates = [
        candidate
        for row in rows
        if row["actor"] == "a0"
        for candidate in row.get("skill_candidates", [])
    ]

    assert any(candidate["skill_code"] == "fireball" for candidate in candidates)
    for candidate in candidates:
        if candidate["skill_code"] == "fireball" and candidate.get("rejected_reason") is not None:
            assert candidate["rejected_reason"] in {
                "cooldown",
                "lower_score_than_basic",
                "lower_score_than_selected",
                "no_target",
                "not_enough_stamina",
                "out_of_range",
                "projectile_line_blocked",
            }

    payload = build_combat_v2_battle_trace_payload(
        initial_state=initial_state,
        simulation_result=result,
        exported_at_utc="20260524T000000Z",
    )
    diagnostics = payload["snapshot_diagnostics_by_combatant"]["a0"]
    assert diagnostics["hero_id"] == 1
    assert diagnostics["skills_loaded"][0]["skill_code"] == "fireball"
    assert diagnostics["skills_expected_from_catalog"][0]["skill_code"] == "fireball"
    assert diagnostics["skills_compile_errors"]
    assert diagnostics["perks_loaded"] == []
    assert diagnostics["perks_compile_errors"] == []
    assert diagnostics["hero_order_loaded"] is False
