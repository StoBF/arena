"""Deterministic direct-hit reactions, independent of HP damage and hard control.

All tuning lives here. Modifier *_pct values are fractional deltas (0.2 = +20%).
Snapshot perk/passive maps and active effect payloads can supply these keys; no
production perk identifiers are required. Skill metadata may set impact_multiplier.
"""

from __future__ import annotations

import math

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.effect_runtime import current_attack_power, current_basic_attack_range_cm, current_move_speed_cm_per_tick
from app.services.combat_v2.movement_legalize import legalize_movement_segment
from app.services.combat_v2.runtime_models import CombatantRuntime, CompiledSkill
from app.services.combat_v2.simulation_context import SimulationContext


VARIANT_IMPACT_MULTIPLIERS = {
    "basic_jab": 0.55, "basic_cross": 0.90, "basic_hook": 1.15,
    "counter_punch": 1.20, "basic_heavy": 1.25, "basic_tired_light": 0.40,
}
BASE_RESISTANCE = 10.0
DEFENSE_RESISTANCE_WEIGHT = 1.0
CRITICAL_IMPACT_MULTIPLIER = 1.20
GUARD_RESISTANCE_MULTIPLIER = 1.20
FLINCH_RATIO = 0.65
STAGGER_RATIO = 0.90
KNOCKBACK_RATIO = 1.15
MEDIUM_RATIO = 1.45
STRONG_RATIO = 1.90
STRONG_STAGGER_RATIO_STEP = 0.4
MAX_STAGGER_TICKS = 6
REACTION_IMMUNITY_TICKS = 3
KNOCKBACK_OFFSET = 0.70
KNOCKBACK_SCALE_CM = 90.0
MAX_KNOCKBACK_CM = 240
CAST_INTERRUPT_RATIO = 1.45


def _modifier(combatant: CombatantRuntime, key: str, tick: int) -> float:
    from app.services.combat_v2.rational_math import active
    if active(combatant):
        from app.services.combat_v2.rational_runtime import modifier
        return modifier(combatant,key,tick)
    values = [combatant.snapshot.perk_bonus.get(key, 0.0),
              combatant.snapshot.passive_modifiers.get(key, 0.0)]
    values.extend(effect.payload.get(key, 0.0) * effect.stack_count
                  for effect in combatant.active_effects if effect.expires_at_tick > tick)
    if key in {"stagger_received_pct", "guard_posture_received_pct"}:
        from app.services.combat_v2.trauma_runtime import injury_penalty
        values.append(injury_penalty(combatant, "HEAD" if key == "stagger_received_pct" else "ARMS"))
    return sum(float(value) for value in values if math.isfinite(float(value)))


def compute_impact_power(*, context, source, attack_variant, is_critical=False, skill=None):
    from app.services.combat_v2.rational_math import active
    if active(context):
        from app.services.combat_v2.rational_impact import compute_impact_power as exact
        return exact(context=context,source=source,attack_variant=attack_variant,is_critical=is_critical,skill=skill)
    variant = "basic_" + attack_variant if attack_variant in {"jab", "cross", "hook", "heavy", "tired_light"} else attack_variant
    power = max(0.0, current_attack_power(source) + _modifier(source, "impact_power", context.current_tick))
    power *= VARIANT_IMPACT_MULTIPLIERS.get(variant, 1.0)
    power *= max(0.0, float(skill.metadata.get("impact_multiplier", 1.0))) if skill else 1.0
    power *= CRITICAL_IMPACT_MULTIPLIER if is_critical else 1.0
    return power * max(0.0, 1.0 + _modifier(source, "impact_power_pct", context.current_tick))


def apply_hit_reaction(*, context: SimulationContext, source: CombatantRuntime,
                       target: CombatantRuntime, attack_variant: str = "basic_cross",
                       is_critical: bool = False, skill: CompiledSkill | None = None, defense: dict | None = None, hit_location: dict | None = None) -> dict | None:
    """Apply once after a successful direct hit; lethal hits keep existing semantics."""
    from app.services.combat_v2.rational_math import active
    if active(context):
        from app.services.combat_v2.rational_impact import apply_hit_reaction as exact
        return exact(context=context,source=source,target=target,attack_variant=attack_variant,is_critical=is_critical,skill=skill,defense=defense,hit_location=hit_location)
    if target.hp <= 0 or target.state == "dead":
        return None
    block = defense or {}
    tick = context.current_tick
    variant = attack_variant
    if variant in {"jab", "cross", "hook", "heavy", "tired_light"}:
        variant = "basic_" + variant
    variant_multiplier = VARIANT_IMPACT_MULTIPLIERS.get(variant, 1.0)
    skill_multiplier = max(0.0, float(skill.metadata.get("impact_multiplier", 1.0))) if skill else 1.0
    power_factor = max(0.0, 1.0 + _modifier(source, "impact_power_pct", tick))
    resistance_factor = max(0.0, 1.0 + _modifier(target, "impact_resistance_pct", tick))
    knockback_factor = max(0.0, 1.0 + _modifier(source, "knockback_pct", tick)) * max(
        0.0, 1.0 + _modifier(target, "knockback_received_pct", tick))
    stagger_factor = max(0.0, 1.0 + _modifier(source, "stagger_duration_pct", tick)) * max(
        0.0, 1.0 + _modifier(target, "stagger_received_pct", tick))
    interrupt_threshold = max(0.0, CAST_INTERRUPT_RATIO + _modifier(target, "cast_interrupt_threshold", tick)
                              - _modifier(source, "cast_interrupt_power", tick))
    critical_factor = CRITICAL_IMPACT_MULTIPLIER if is_critical else 1.0
    guard_factor = GUARD_RESISTANCE_MULTIPLIER if target.last_guard_tick == tick and not block else 1.0
    defense = max(0.0, (target.snapshot.defense_base + target.snapshot.equipment_bonus.get("defense", 0)
                        + target.snapshot.perk_bonus.get("defense", 0))
                  * (1.0 + target.snapshot.perk_bonus.get("defense_pct", 0)))
    power = compute_impact_power(context=context, source=source, attack_variant=attack_variant,
        is_critical=is_critical, skill=skill) * float(block.get("impact_multiplier", 1.0))
    location = hit_location or {}
    power *= float(location.get("zone_impact_multiplier", 1.0)) / float(location.get("zone_armor_impact_resistance_multiplier", 1.0))
    knockback_factor *= float(block.get("knockback_multiplier", 1.0))
    resistance = max(1.0, (BASE_RESISTANCE + DEFENSE_RESISTANCE_WEIGHT * defense
                          + _modifier(target, "impact_resistance", tick)) * resistance_factor * guard_factor)
    ratio = power / resistance
    stagger = 0
    if ratio >= STRONG_RATIO:
        stagger = min(MAX_STAGGER_TICKS, 3 + int(round((ratio - STRONG_RATIO) / STRONG_STAGGER_RATIO_STEP, 6)))
    elif ratio >= MEDIUM_RATIO:
        stagger = 3 if ratio >= (MEDIUM_RATIO + STRONG_RATIO) / 2 else 2
    elif ratio >= KNOCKBACK_RATIO:
        stagger = 2
    elif ratio >= STAGGER_RATIO:
        stagger = 1
    stagger = min(MAX_STAGGER_TICKS, max(0, int(round(stagger * stagger_factor))))
    immune = tick < target.hit_reaction_immunity_until_tick
    if immune:
        stagger = 0
    stagger = max(stagger, min(MAX_STAGGER_TICKS, int(block.get("minimum_stagger_ticks", 0))))
    requested = 0
    if ratio >= KNOCKBACK_RATIO and not immune and not target.is_downed:
        requested = min(MAX_KNOCKBACK_CM, max(0, int(round((ratio - KNOCKBACK_OFFSET)
                                                         * KNOCKBACK_SCALE_CM * knockback_factor))))
        from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
        if skill is not None and skill.skill_code == "fault_slam" and is_warden_r2(source.snapshot):
            requested = min(requested, 100)
    if stagger:
        target.hit_stagger_until_tick = tick + stagger
        from app.services.combat_v2.traversal_runtime import interrupt_traversal
        interrupt_traversal(context, target, "control_or_hit")
        # A reaction interrupts an already committed parry immediately, even
        # when a one-tick stagger would expire before the next active frame.
        if target.parry_target_id is not None:
            from app.services.combat_v2.parry_runtime import fail_parry
            fail_parry(context=context, actor=target, reason="interrupted")
        target.hit_reaction_immunity_until_tick = target.hit_stagger_until_tick + REACTION_IMMUNITY_TICKS

    interrupted = False
    if ratio >= interrupt_threshold and not immune and target.current_cast_skill_id is not None:
        # Local import avoids the skill/damage runtime import cycle.
        from app.services.combat_v2.interrupt_runtime import interrupt_active_cast
        from app.services.combat_v2.skill_runtime import lookup_cast_skill
        active_skill = lookup_cast_skill(target, target.current_cast_skill_id)
        if active_skill is not None and active_skill.interruptible:
            interrupted = interrupt_active_cast(context=context, caster=target, reason="hit_impact")

    old_x, old_z = target.position_x_cm, target.position_z_cm
    new_x, new_z, blocked_by = old_x, old_z, None
    if requested:
        dx, dz = old_x - source.position_x_cm, old_z - source.position_z_cm
        length = math.hypot(dx, dz)
        if length == 0:
            dx, dz = math.cos(math.radians(source.facing_deg)), math.sin(math.radians(source.facing_deg))
            length = 1.0
        displacement_x = int(round(dx / length * requested))
        displacement_z = int(round(dz / length * requested))
        # Integer coordinates must remain inside the requested displacement circle.
        while displacement_x ** 2 + displacement_z ** 2 > requested ** 2:
            if abs(displacement_x) >= abs(displacement_z):
                displacement_x -= 1 if displacement_x > 0 else -1
            else:
                displacement_z -= 1 if displacement_z > 0 else -1
        destination_x = old_x + displacement_x
        destination_z = old_z + displacement_z
        new_x, new_z, blocked_by = legalize_movement_segment(
            context=context, old_x=old_x, old_z=old_z,
            new_x=destination_x, new_z=destination_z, radius_cm=int(target.snapshot.occupancy_radius_cm),
            actor_id=target.snapshot.combatant_id)
        if blocked_by is None and context.arena_runtime is not None and not context.arena_runtime.is_inside_bounds(
                {"x": destination_x, "z": destination_z}):
            blocked_by = "arena_bounds"
    applied = int(round(math.hypot(new_x - old_x, new_z - old_z)))
    from_position, to_position = {"x": old_x, "z": old_z}, {"x": new_x, "z": new_z}
    if applied:
        target.position_x_cm, target.position_z_cm = new_x, new_z
        target.current_path_id = None
        target.current_path_waypoints.clear()
        target.current_path_index = 0
        target.path_goal_cm = None
        from app.services.combat_v2.zone_membership_runtime import update_zone_memberships
        update_zone_memberships(context=context, combatant=target)
        context.emitter.emit(
            tick=tick, phase=context.current_phase, event_type=CombatV2EventType.MOVE,
            actor=target, payload={"from": from_position, "to": to_position,
                "movement_reason": "forced_knockback", "movement_intent": "forced",
                **({"traversal_id": target.active_traversal["traversal_id"],
                    "arc_progress_from": target.active_traversal["progress"],
                    "arc_progress_to": target.active_traversal["progress"],
                    "arc_progress_denominator": target.active_traversal["duration_ticks"]}
                   if target.active_traversal is not None else {}),
                "target_id": source.snapshot.combatant_id,
                "distance_to_target_cm": int(round(math.hypot(new_x - source.position_x_cm, new_z - source.position_z_cm))),
                "preferred_range_cm": target.snapshot.preferred_range_cm,
                "basic_attack_range_cm": current_basic_attack_range_cm(target),
                "current_move_speed_cm_per_tick": current_move_speed_cm_per_tick(target),
                "movement_duration_ms": int(round(1000 / context.tick_rate)),
                "actual_move_delta_cm": applied, "blocked_by": blocked_by},
            presentation_hints={"animation_hint": "hit_knockback"})
    reaction = "stagger_knockback" if stagger and applied else "stagger" if stagger else (
        "knockback" if applied else "flinch" if ratio >= FLINCH_RATIO else "none")
    animation = "hit_knockback" if applied else "hit_heavy" if stagger >= 3 else (
        "hit_medium" if stagger else "hit_light" if reaction == "flinch" else "idle")
    payload = {
        **location,
        "source_id": source.snapshot.combatant_id, "target_id": target.snapshot.combatant_id,
        "reaction": reaction, "impact_power": round(power, 6), "impact_resistance": round(resistance, 6),
        "impact_ratio": round(ratio, 6), "hit_stagger_ticks": stagger,
        "hit_stagger_until_tick": target.hit_stagger_until_tick,
        "hit_reaction_immunity_until_tick": target.hit_reaction_immunity_until_tick,
        "reaction_immune": immune, "requested_knockback_cm": requested, "applied_knockback_cm": applied,
        "from_position": from_position, "to_position": to_position, "blocked_by": blocked_by,
        "animation_hint": animation, "attack_variant": attack_variant, "interrupts_cast": interrupted,
        "impact_modifiers": {"variant_multiplier": variant_multiplier, "skill_multiplier": skill_multiplier,
            "critical_multiplier": critical_factor, "guard_multiplier": guard_factor,
            "effective_attack_power": current_attack_power(source), "effective_defense": defense,
            "power_flat": _modifier(source, "impact_power", tick),
            "resistance_flat": _modifier(target, "impact_resistance", tick),
            "power_multiplier": power_factor, "resistance_multiplier": resistance_factor,
            "knockback_multiplier": knockback_factor, "stagger_multiplier": stagger_factor,
            "cast_interrupt_threshold": interrupt_threshold},
    }
    if block:
        payload["defense_modifiers"] = block
    context.emitter.emit(tick=tick, phase=context.current_phase, event_type=CombatV2EventType.HIT_REACTION,
                         actor=source, targets=[target], payload=payload,
                         presentation_hints={"animation_hint": animation}, cinematic_tags=["hit_reaction"])
    from app.services.combat_v2.knockdown_runtime import resolve_knockdown
    resolve_knockdown(context=context, source=source, target=target, impact=payload, skill=skill)
    return payload
