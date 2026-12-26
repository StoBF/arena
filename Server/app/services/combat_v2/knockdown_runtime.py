"""Additive, deterministic knockdown lifecycle; never a hard-control effect."""
from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

import math

from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2.runtime_models import CombatantRuntime, CompiledSkill
from app.services.combat_v2.simulation_context import SimulationContext

KNOCKDOWN_THRESHOLD = 2.1
VARIANT_KNOCKDOWN_PRESSURE = {
    "jab": 0.25, "cross": 0.65, "hook": 1.0, "heavy": 1.0,
    "tired_light": 0.15, "counter_punch": 1.0,
}
MIN_RECOVERY_TICKS = 6
MAX_RECOVERY_TICKS = 12
BASE_RECOVERY_TICKS = 8
SEVERITY_RECOVERY_TICKS = 2.0
DEFENSE_RECOVERY_DIVISOR = 20.0
BASE_GET_UP_TICKS = 2
POST_GET_UP_IMMUNITY_TICKS = 10
MAX_IMMUNITY_TICKS = 30
WALL_IMPACT_MIN_BLOCKED_CM = 30


@causal_producer
def advance_knockdown(*, context: SimulationContext, target: CombatantRuntime) -> None:
    """Advance before tick actions so release times do not depend on actor order."""
    if not target.is_downed or target.hp <= 0 or target.state == "dead":
        return
    tick = context.current_tick
    payload = {
        "source_id": target.last_knockdown_source_id, "target_id": target.snapshot.combatant_id,
        "downed_until_tick": target.downed_until_tick,
        "knockdown_recovery_until_tick": target.knockdown_recovery_until_tick,
        "knockdown_immunity_until_tick": target.knockdown_immunity_until_tick,
        "position": {"x": target.position_x_cm, "z": target.position_z_cm},
    }
    if tick >= target.downed_until_tick and not target.knockdown_get_up_started:
        target.knockdown_get_up_started = True
        context.emitter.emit(tick=tick, phase=context.current_phase, event_type=E.GET_UP_START,
            actor=target, targets=[target], payload={**payload, "animation_hint": "get_up",
                "duration_ms": max(0, target.knockdown_recovery_until_tick - tick) * 1000 // context.tick_rate})
    if tick >= target.knockdown_recovery_until_tick:
        target.is_downed = False
        # Hits while grounded cannot extend downtime beyond the recovery cap.
        target.hit_stagger_until_tick = min(target.hit_stagger_until_tick, tick)
        from app.services.combat_v2.impact_runtime import REACTION_IMMUNITY_TICKS
        target.hit_reaction_immunity_until_tick = max(target.hit_reaction_immunity_until_tick, tick + REACTION_IMMUNITY_TICKS)
        context.emitter.emit(tick=tick, phase=context.current_phase, event_type=E.GET_UP_COMPLETE,
            actor=target, targets=[target], payload={**payload, "is_downed": False, "animation_hint": "idle"})


def resolve_knockdown(*, context: SimulationContext, source: CombatantRuntime,
                      target: CombatantRuntime, impact: dict, skill: CompiledSkill | None = None) -> None:
    """Called after HIT_REACTION and authoritative MOVE, never before displacement."""
    from app.services.combat_v2.impact_runtime import _modifier
    tick = context.current_tick
    metadata = skill.metadata if skill else {}
    variant = str(impact["attack_variant"]).removeprefix("basic_")
    variant_factor = VARIANT_KNOCKDOWN_PRESSURE.get(variant, 1.0)
    power_factor = max(0.0, 1 + _modifier(source, "knockdown_power_pct", tick))
    power_factor *= max(0.0, float(metadata.get("knockdown_power_multiplier", 1.0)))
    resistance_factor = max(0.1, 1 + _modifier(target, "knockdown_resistance_pct", tick))
    resistance_factor *= float(impact.get("defense_modifiers", {}).get("knockdown_resistance_multiplier", 1.0))
    threshold = max(0.1, KNOCKDOWN_THRESHOLD + _modifier(target, "knockdown_threshold", tick)
                    - _modifier(source, "knockdown_threshold_reduction", tick)
                    - float(metadata.get("knockdown_threshold_reduction", 0.0)))
    pressure = impact["impact_ratio"] * variant_factor * power_factor / resistance_factor
    pressure *= float(impact.get("zone_knockdown_modifier", 1.0))
    wall_factor = max(0.0, 1 + _modifier(source, "wall_impact_amplification_pct", tick))
    blocked = max(0, impact["requested_knockback_cm"] - impact["applied_knockback_cm"])
    if impact["blocked_by"] and blocked >= WALL_IMPACT_MIN_BLOCKED_CM:
        context.emitter.emit(tick=tick, phase=context.current_phase, event_type=E.WALL_IMPACT,
            actor=source, targets=[target], payload={
                "source_id": source.snapshot.combatant_id, "target_id": target.snapshot.combatant_id,
                "requested_knockback_cm": impact["requested_knockback_cm"],
                "applied_knockback_cm": impact["applied_knockback_cm"], "blocked_distance_cm": blocked,
                "blocked_by": impact["blocked_by"], "extra_stagger_ticks": 0,
                "animation_hint": "wall_impact", "wall_impact_amplification": wall_factor,
                "wall_impact_pressure": round(blocked * wall_factor, 6),
            })
    modifiers = {
        "variant_pressure_multiplier": variant_factor, "power_multiplier": power_factor,
        "resistance_multiplier": resistance_factor, "effective_threshold": threshold,
        "downed_duration_multiplier": max(0.0, 1 + _modifier(target, "downed_duration_pct", tick)),
        "get_up_speed_multiplier": max(0.1, 1 + _modifier(target, "get_up_speed_pct", tick)),
        "immunity_bonus_ticks": _modifier(target, "knockdown_immunity_ticks", tick),
        "wall_impact_amplification": wall_factor,
    }
    # A low-impact reaction, an ongoing fall/get-up, or either immunity cannot chain-lock.
    eligible = (target.hp > 0 and target.state != "dead" and not target.is_downed
                and tick >= target.knockdown_immunity_until_tick and not impact["reaction_immune"])
    qualifies = eligible and pressure >= threshold
    # Additional trace lives on this layer; the established HIT_REACTION payload is unchanged.
    context.record_decision_trace(actor=source, target=target.snapshot.combatant_id,
        reason="knockdown_resolution", raw_payload={"hit_zone": impact.get("hit_zone"),
            "zone_knockdown_modifier": impact.get("zone_knockdown_modifier", 1.0), "knockdown_pressure": round(pressure, 6),
            "eligible": eligible, "qualifies": qualifies, "knockdown_modifiers": modifiers})
    if not qualifies:
        return
    defense = impact["impact_modifiers"]["effective_defense"]
    base = BASE_RECOVERY_TICKS + max(0, pressure - threshold) * SEVERITY_RECOVERY_TICKS
    total = int(math.ceil(base * modifiers["downed_duration_multiplier"] / (1 + defense / DEFENSE_RECOVERY_DIVISOR)))
    total = max(MIN_RECOVERY_TICKS, min(MAX_RECOVERY_TICKS, total))
    get_up = max(1, min(total - 1, int(math.ceil(BASE_GET_UP_TICKS / modifiers["get_up_speed_multiplier"]))))
    # Faster get-up shortens the total downtime, still within the ordinary cap.
    downed = max(1, total - BASE_GET_UP_TICKS)
    total = max(MIN_RECOVERY_TICKS, min(MAX_RECOVERY_TICKS, downed + get_up))
    downed = total - get_up
    immunity = max(1, min(MAX_IMMUNITY_TICKS, POST_GET_UP_IMMUNITY_TICKS + int(modifiers["immunity_bonus_ticks"])))
    from app.services.combat_v2.guard_runtime import exit_guard
    exit_guard(context=context, actor=target, reason="knockdown")
    target.is_downed = True
    from app.services.combat_v2.traversal_runtime import interrupt_traversal
    interrupt_traversal(context, target, "control_or_hit")
    target.downed_until_tick = tick + downed
    target.knockdown_recovery_until_tick = tick + total
    target.knockdown_immunity_until_tick = tick + total + immunity
    target.last_knockdown_source_id = source.snapshot.combatant_id
    target.knockdown_get_up_started = False
    target.current_path_id = None
    target.current_path_waypoints.clear()
    target.current_path_index = 0
    target.path_goal_cm = None
    target.desired_x_cm = target.desired_z_cm = None
    if target.counter_window_active:
        target.counter_window_active = False
        context.emitter.emit(tick=tick, phase=context.current_phase, event_type=E.COUNTER_WINDOW_CLOSE,
            actor=target, payload={"reason": "knockdown", "counter_available": False})
    dx = source.position_x_cm - target.position_x_cm
    dz = source.position_z_cm - target.position_z_cm
    facing_dot = dx * math.cos(math.radians(target.facing_deg)) + dz * math.sin(math.radians(target.facing_deg))
    animation = "knockdown_back" if facing_dot >= 0 else "knockdown_front"
    payload = {**impact, "knockdown_pressure": round(pressure, 6), "knockdown_modifiers": modifiers,
        "downed_until_tick": target.downed_until_tick, "recovery_ticks": total,
        "get_up_ticks": get_up, "knockdown_recovery_until_tick": target.knockdown_recovery_until_tick,
        "knockdown_immunity_until_tick": target.knockdown_immunity_until_tick,
        "animation_hint": animation, "is_downed": True}
    context.emitter.emit(tick=tick, phase=context.current_phase, event_type=E.KNOCKDOWN,
        actor=source, targets=[target], payload=payload)
    context.emitter.emit(tick=tick, phase=context.current_phase, event_type=E.DOWNED,
        actor=target, targets=[target], payload={**payload, "animation_hint": "downed"})
