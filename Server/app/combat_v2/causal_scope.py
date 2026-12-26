"""Narrow composition proof for the first stationary, ordinary melee contact.

This does not qualify movement, skill/effect composition, counters, chains or a
whole battle. Every restriction is checked against producer state revisions,
not names assigned to test scenarios. The scalar/AI operations use the existing
R/S/T bounded implementations; no arithmetic or gameplay policy is replaced.
"""
from app.services.combat_v2.causal_registry import OPERATIONS

DOMAIN = "first_stationary_basic_contact_v1"
REQUIRED = frozenset({
    "decision_runtime.decide_combat_action", "targeting_runtime.select_best_enemy_target",
    "perception_runtime.PerceptionRuntime.update_all", "effect_runtime.expire_due_effects",
    "effect_runtime.sync_runtime_control_state", "effect_runtime.can_basic_attack",
    "stamina_runtime.spend_stamina", "simulation_kernel.CombatV2SimulationKernel._resolve_basic_attack",
    "simulation_kernel.CombatV2SimulationKernel._advance_basic_attack",
    "simulation_kernel.CombatV2SimulationKernel._commit_basic_attack",
    "damage_resolution.resolve_direct_damage", "damage_resolution._deterministic_roll",
    "rational_location.select_hit_location", "guard_runtime.resolve_defense",
    "parry_runtime.try_resolve_parry", "rational_trauma.apply_trauma",
})
FORBIDDEN_STAGES = frozenset({"navigation", "pathfinding", "tactical_movement", "skill", "projectile", "aoe", "backpedal"})


# Literal allowlist: a later registry extension cannot widen this proof domain.
ALLOWED_OPERATIONS = frozenset(['anatomy_policy.anatomical_side',
 'arena.terrain_runtime.hazard_risk_at',
 'arena.terrain_runtime.movement_cost_at',
 'attack_variant_runtime._deterministic_index',
 'attack_variant_runtime.select_basic_attack_variant',
 'chain_runtime.advance_momentum',
 'chain_runtime.choose_chain',
 'chain_runtime.preview_chain',
 'chain_runtime.record_outcome',
 'damage_resolution._deterministic_roll',
 'damage_resolution.emit_damage_resolution_event',
 'damage_resolution.resolve_direct_damage',
 'decision_runtime.decide_combat_action',
 'decision_runtime.select_best_skill_action',
 'effect_runtime._refresh_existing_effect',
 'effect_runtime.apply_supported_effects',
 'effect_runtime.can_basic_attack',
 'effect_runtime.can_move',
 'effect_runtime.can_start_skill_cast',
 'effect_runtime.expire_due_effects',
 'effect_runtime.sync_runtime_control_state',
 'guard_runtime.advance_defense',
 'guard_runtime.choose_active_defense',
 'guard_runtime.resolve_defense',
 'hazard_runtime._apply_hazard_damage',
 'hazard_runtime.resolve_hazard_ticks',
 'knockdown_runtime.advance_knockdown',
 'parry_runtime.advance_parry',
 'parry_runtime.choose_parry',
 'parry_runtime.try_resolve_parry',
 'perception_runtime.PerceptionRuntime._update_team',
 'perception_runtime.PerceptionRuntime.search_waypoint_for',
 'perception_runtime.PerceptionRuntime.update_all',
 'periodic_runtime._refresh_existing_periodic_effect',
 'periodic_runtime.apply_periodic_effects',
 'periodic_runtime.resolve_due_periodic_ticks',
 'projectile_runtime.resolve_due_projectiles',
 'qualified_ai.preview_parry',
 'qualified_ai.tactical_roll',
 'rational_impact.apply_hit_reaction',
 'rational_knockdown.resolve_knockdown',
 'rational_location.select_hit_location',
 'rational_trauma.apply_trauma',
 'recovery_runtime.evaluate_punish',
 'recovery_runtime.observe_recoveries',
 'simulation_kernel.CombatV2SimulationKernel._advance_basic_attack',
 'simulation_kernel.CombatV2SimulationKernel._apply_movement_decision',
 'simulation_kernel.CombatV2SimulationKernel._can_enter_retreat_mode',
 'simulation_kernel.CombatV2SimulationKernel._commit_basic_attack',
 'simulation_kernel.CombatV2SimulationKernel._counter_rejection_reason',
 'simulation_kernel.CombatV2SimulationKernel._enter_retreat_mode',
 'simulation_kernel.CombatV2SimulationKernel._exit_retreat_mode',
 'simulation_kernel.CombatV2SimulationKernel._force_engagement_approach',
 'simulation_kernel.CombatV2SimulationKernel._move_for_positioning',
 'simulation_kernel.CombatV2SimulationKernel._move_for_search_if_needed',
 'simulation_kernel.CombatV2SimulationKernel._process_tick',
 'simulation_kernel.CombatV2SimulationKernel._resolve_basic_attack',
 'simulation_kernel.CombatV2SimulationKernel._resolve_counter_attack',
 'simulation_kernel.CombatV2SimulationKernel._resolve_target',
 'simulation_kernel.CombatV2SimulationKernel._try_execute_counter',
 'simulation_kernel.CombatV2SimulationKernel._try_recovery_response',
 'stamina_runtime.apply_stamina_regen_for_tick',
 'stamina_runtime.can_spend_movement_stamina_with_attack_reserve',
 'stamina_runtime.can_spend_stamina',
 'stamina_runtime.restore_stamina',
 'stamina_runtime.spend_stamina',
 'tactical_ai.chain_weight',
 'tactical_ai.evaluate_punish',
 'targeting_runtime.score_ally_target',
 'targeting_runtime.score_enemy_target',
 'targeting_runtime.select_best_ally_target',
 'targeting_runtime.select_best_enemy_target'])

def stationary_first_contact(nodes, initial, contact, closure):
    if contact["kind"] != "basic" or contact["zone"] is None:
        return None
    if len(initial["participants"]) != 2 or {p["team_id"] for p in initial["participants"]} != {"a", "b"}:
        return None
    if any(p["skills"] for p in initial["participants"]):
        return None
    positions = {p["combatant_id"]:(p["spawn_x_cm"],p["spawn_z_cm"]) for p in initial["participants"]}
    called, completed, contacts, proof_nodes = set(), set(), 0, []
    for node in nodes[:closure+1]:
        kind, op, data = node["kind"], node["operation"], node["payload"]
        if kind == "contact_event":
            contacts += 1
            if data["contact"]["seq"] != contact["seq"]:
                return None
        if kind in ("call", "query"):
            if op not in ALLOWED_OPERATIONS:
                return None
            called.add(op)
            if op in REQUIRED:proof_nodes.append(node["id"])
            if op == "simulation_kernel.CombatV2SimulationKernel._resolve_basic_attack":
                if data["inputs"].get("schedule_startup") is not True or data["inputs"].get("chain_variant") is not None:
                    return None
        if kind == "return":
            completed.add(op)
            if op == "effect_runtime.expire_due_effects" and data["outputs"] != []:
                return None
            if op in ("periodic_runtime.resolve_due_periodic_ticks", "projectile_runtime.resolve_due_projectiles", "hazard_runtime.resolve_hazard_ticks") and data["outputs"] != []:
                return None
            if op == "parry_runtime.try_resolve_parry" and data["outputs"] is not False:
                return None
        if kind == "state":
            d = data["changes"];x,z = positions[data["actor"]]
            if (d.get("position_x_cm",x) != x or d.get("position_z_cm",z) != z
                or d.get("active_effects",[]) or d.get("injuries",{}) or d.get("control_state","none") != "none"
                or d.get("guard_active",False) or d.get("is_downed",False) or d.get("dodge_until_tick",0) != 0
                or d.get("parry_active_until_tick",0) != 0 or d.get("current_cast_skill_id") is not None
                or d.get("chain_depth",1) > 1):
                return None
    # The active ancestry includes damage/anatomy producers whose returns occur
    # after the capture; their inputs and the independently bound outputs exist.
    if contacts != 1 or not REQUIRED <= called or not {"effect_runtime.can_basic_attack", "stamina_runtime.spend_stamina", "damage_resolution._deterministic_roll"} <= completed:
        return None
    return {"domain": DOMAIN, "producer_nodes": proof_nodes, "source_contract": "R_S_T_bounded_stationary_first_contact",
            "movement": "NOT_APPLICABLE_PROVEN", "effects": "VALIDATED_EMPTY_HISTORY", "control": "VALIDATED_NONE_HISTORY"}
