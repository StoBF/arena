"""Shared movement segment legalization (must match ``CombatV2SimulationKernel``)."""

from __future__ import annotations

from app.services.combat_v2.simulation_context import SimulationContext


def legalize_movement_segment(
    *,
    context: SimulationContext,
    old_x: int,
    old_z: int,
    new_x: int,
    new_z: int,
    radius_cm: int = 0,
    actor_id: str | None = None,
) -> tuple[int, int, str | None]:
    from app.services.combat_v2.footprint_navigation import active as footprint_active, legalize_with_actors
    if footprint_active(context.arena_runtime):
        actor = context.combatants_by_id.get(actor_id) if actor_id else None
        state = getattr(actor, "active_traversal", None)
        if state:
            from app.services.combat_v2.traversal_runtime import legalize_airborne_impact, interrupt_for_forced_movement
            if state["progress"] < state["duration_ticks"]:
                result=legalize_airborne_impact(context, actor, {"x": new_x, "z": new_z})
            else:
                # The final XZ MOVE has committed but LAND is scheduled at the
                # next tick; a forced ground displacement updates the landing.
                result=legalize_with_actors(context, {"x": old_x, "z": old_z},
                    {"x": new_x, "z": new_z}, radius_cm, actor_id)
                state["landing"]={"x":result[0],"z":result[1]}
            interrupt_for_forced_movement(context,actor)
            return result
        return legalize_with_actors(context, {"x": old_x, "z": old_z},
                                    {"x": new_x, "z": new_z}, radius_cm, actor_id)
    from app.services.combat_v2.qualified_contract import active
    if active(context):
        from app.services.combat_v2.qualified_spatial import legalize
        return legalize(context,old_x,old_z,new_x,new_z)
    if context.arena_runtime is None:
        return new_x, new_z, None
    start = {"x": old_x, "z": old_z}
    end = {"x": new_x, "z": new_z}
    passability = context.arena_runtime.is_passable(end)
    blockers = context.arena_runtime.get_blockers_for_segment(start, end)
    if passability.passable and not blockers:
        return new_x, new_z, None
    blocked_by = passability.blocked_by or (blockers[0].blocker_id if blockers else None)
    dx = int(new_x) - int(old_x)
    dz = int(new_z) - int(old_z)
    steps = max(abs(dx), abs(dz), 1)
    last_x = old_x
    last_z = old_z
    for step in range(1, steps + 1):
        t = float(step) / float(steps)
        candidate_x = int(round(float(old_x) + float(dx) * t))
        candidate_z = int(round(float(old_z) + float(dz) * t))
        candidate = {"x": candidate_x, "z": candidate_z}
        if not context.arena_runtime.is_passable(candidate).passable:
            break
        if context.arena_runtime.get_blockers_for_segment(start, candidate):
            break
        last_x = candidate_x
        last_z = candidate_z
    return last_x, last_z, blocked_by
