"""Minimal Combat V2 cast interruption helpers."""

from __future__ import annotations

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.effect_runtime import sync_runtime_control_state
from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.skill_runtime import clear_active_cast, lookup_cast_skill


def interrupt_reason_for_cast(combatant: CombatantRuntime) -> str | None:
    """Return the deterministic interrupt cause for the active cast, if any.

    Canonical control baseline (Combat V2):
    - **Stun** interrupts an in-progress cast (cast ends with ``SKILL_INTERRUPTED``).
    - **Silence** blocks *starting* a new cast (see ``effect_runtime.can_start_skill_cast``) but does **not**
      interrupt a cast that already began on a prior tick. Root/fear/dominate likewise do not use this hook.
    """

    if combatant.current_cast_skill_id is None or combatant.state != "casting":
        return None
    if combatant.control_state == "stun":
        return "stun"
    return None


def interrupt_active_cast(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    reason: str,
) -> bool:
    """Interrupt the current cast exactly once and emit a replay-friendly event."""

    if caster.current_cast_skill_id is None or caster.state != "casting":
        return False

    skill = lookup_cast_skill(caster, caster.current_cast_skill_id)
    from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
    if is_warden_r2(caster.snapshot) and caster.warden_action_state.get("status") == "windup":
        caster.warden_action_state["status"] = "interrupted"
    target_id = caster.cast_target_ids[0] if caster.cast_target_ids else None
    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.SKILL_INTERRUPTED,
        actor=caster,
        targets=[target_id] if target_id else [],
        payload={
            "skill_id": caster.current_cast_skill_id,
            "skill_code": skill.skill_code if skill is not None else None,
            "target_id": target_id,
            "reason": "interrupted",
            "interrupted_by_control": reason,
            **({"warden_action": caster.warden_action_state["key"],
                "action_id": caster.warden_action_state["action_id"],
                "active_tick": caster.warden_action_state["impact_tick"],
                "recovery_until_tick": caster.warden_action_state["end_tick"]}
               if is_warden_r2(caster.snapshot) and caster.warden_action_state.get("action_id") else {}),
        },
        importance=28,
        cinematic_tags=["skill_interrupt"],
    )
    clear_active_cast(caster)
    sync_runtime_control_state(caster)
    return True


__all__ = ["interrupt_active_cast", "interrupt_reason_for_cast"]
