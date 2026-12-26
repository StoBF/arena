"""Canonical Phase 8D realistic 1v1 encounter fixture (deterministic, server-side)."""

from __future__ import annotations

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.stat_formulas import (
    BASIC_MELEE_ATTACK_RANGE_CM,
    compute_basic_attack_interval_ticks,
    compute_move_speed_cm_per_tick,
)


def _striker_snapshot(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    spawn_x_cm: int,
    spawn_z_cm: int,
    attack_power: int,
    initiative: int,
) -> CombatantSnapshot:
    role = "STRIKER"
    snap = CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=0,
        display_name=combatant_id,
        primary_role=role,
        secondary_role=None,
        health_base=380,
        stamina_base=140,
        defense_base=46,
        vision_base=11,
        speed_base=19,
        agility_base=21,
        luck_base=6,
        willpower_base=10,
        initiative=initiative,
        equipment_bonus={},
        perk_bonus={},
        max_hp=380,
        starting_hp=380,
        starting_stamina=140,
        accuracy=132,
        evasion=34,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=0,
        basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        basic_attack_interval_ticks=10,
        preferred_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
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
        skills=[],
    )
    interval = compute_basic_attack_interval_ticks(snap)
    move = compute_move_speed_cm_per_tick(snap)
    return snap.model_copy(
        update={
            "basic_attack_interval_ticks": int(interval),
            "move_speed_cm_per_tick": int(move),
        }
    )


def build_phase8d_realistic_1v1_initial_state(
    *,
    battle_uuid: str = "phase8d-realistic-1v1",
    seed_fingerprint: str = "phase8d-realistic-1v1-seed",
) -> InitialBattleState:
    """Two STRIKERs at opposite east/west spawns; moderate DPS and defense; no one-shot."""

    participants = [
        _striker_snapshot(
            combatant_id="a-0-hero-11",
            team_id="a",
            hero_id=11,
            user_id=5011,
            spawn_x_cm=-2050,
            spawn_z_cm=0,
            attack_power=30,
            initiative=12,
        ),
        _striker_snapshot(
            combatant_id="b-0-hero-19",
            team_id="b",
            hero_id=19,
            user_id=5019,
            spawn_x_cm=2050,
            spawn_z_cm=0,
            attack_power=28,
            initiative=11,
        ),
    ]
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase8d_realistic_1v1",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=seed_fingerprint,
        team_a_user_ids=[5011],
        team_b_user_ids=[5019],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
        trace_fixture_name="phase8d_realistic_1v1",
    )


__all__ = ["build_phase8d_realistic_1v1_initial_state"]
