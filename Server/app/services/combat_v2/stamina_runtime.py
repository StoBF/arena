"""Minimal deterministic stamina economy for Combat V2."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from dataclasses import dataclass
from math import ceil

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext


MOVE_COST_PER_100CM = 1.0
JAB_COST = 6
CROSS_COST = 7
HOOK_COST = 8
HEAVY_COST = 10
TIRED_LIGHT_COST = 4
COUNTER_PUNCH_COST = 9
BASIC_ATTACK_STAMINA_RESERVE = JAB_COST
BLOCK_COST_ON_HIT = 3
FIREBALL_DEFAULT_COST = 16

REST_DELAY_AFTER_ATTACK_TICKS = 8
REST_DELAY_AFTER_MOVE_TICKS = 3
IDLE_REGEN_PER_TICK = 0.9
GUARD_REGEN_PER_TICK = 0.5
RETREAT_REGEN_PER_TICK = 0.2


@dataclass(frozen=True, slots=True)
class StaminaChange:
    before: float
    after: float
    amount: float
    reason: str


def stamina_max(combatant: CombatantRuntime) -> float:
    return float(max(0, int(combatant.snapshot.stamina_base or combatant.snapshot.starting_stamina or 0)))


def stamina_ratio(combatant: CombatantRuntime) -> float:
    from app.services.combat_v2.rational_math import active, source, clamp
    if active(combatant):
        return clamp(source(combatant.stamina)/max(1,combatant.snapshot.stamina_base),0,1)
    maximum = max(1.0, stamina_max(combatant))
    return max(0.0, min(1.0, float(combatant.stamina) / maximum))


def movement_stamina_cost(actual_move_delta_cm: int) -> int:
    if int(actual_move_delta_cm) <= 0:
        return 0
    return int(ceil((float(actual_move_delta_cm) / 100.0) * MOVE_COST_PER_100CM))


def basic_attack_stamina_cost(attack_variant: str) -> int:
    variant = str(attack_variant or "").strip().lower()
    if variant == "jab":
        return JAB_COST
    if variant == "cross":
        return CROSS_COST
    if variant == "hook":
        return HOOK_COST
    if variant == "heavy":
        return HEAVY_COST
    if variant == "counter_punch":
        return COUNTER_PUNCH_COST
    if variant == "tired_light":
        return TIRED_LIGHT_COST
    return JAB_COST


def effective_skill_stamina_cost(skill) -> int:
    configured = int(getattr(skill, "stamina_cost", 0) or 0)
    if configured > 0:
        return configured
    code = str(getattr(skill, "skill_code", "") or "").strip().lower()
    name = str(getattr(skill, "name", "") or "").strip().lower()
    if "fireball" in code or "fireball" in name:
        return FIREBALL_DEFAULT_COST
    return 0


@causal_producer
def can_spend_stamina(combatant: CombatantRuntime, amount: int | float) -> bool:
    from app.services.combat_v2.rational_math import active, source
    if active(combatant): return source(combatant.stamina) >= max(0,source(amount))
    return float(combatant.stamina) >= float(max(0.0, amount))


@causal_producer
def can_spend_movement_stamina_with_attack_reserve(
    combatant: CombatantRuntime,
    amount: int | float,
) -> bool:
    from app.services.combat_v2.rational_math import active, source
    if active(combatant):
        cost=max(0,source(amount))
        return source(combatant.stamina)-cost >= min(BASIC_ATTACK_STAMINA_RESERVE,combatant.snapshot.stamina_base) if cost else True
    cost = float(max(0.0, amount))
    if cost <= 0.0:
        return True
    if not can_spend_stamina(combatant, cost):
        return False
    reserve = min(float(BASIC_ATTACK_STAMINA_RESERVE), stamina_max(combatant))
    return float(combatant.stamina) - cost >= reserve


@causal_producer
def spend_stamina(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    amount: int | float,
    reason: str,
    extra_payload: dict | None = None,
) -> StaminaChange | None:
    from app.services.combat_v2.rational_math import active, source
    rational=active(context)
    cost = max(0, source(amount)) if rational else max(0.0, float(amount))
    if cost <= 0.0:
        return None
    if rational:
        from app.services.combat_v2.rational_anatomy import stamina_step
        before,after=stamina_step(combatant,amount,reason,False)
    else:
        before = float(combatant.stamina)
        after = max(0.0, before - cost)
    combatant.stamina = after
    if rational and context.precision_evidence is not None:
        from app.services.combat_v2.precision_numeric import ratio
        context.precision_evidence.resources.append(dict(actor=combatant.snapshot.combatant_id,tick=context.current_tick,reason=reason,restore=False,before=ratio(before),after=ratio(after)))
    combatant.last_stamina_spend_tick = int(context.current_tick)
    if reason.startswith("move"):
        combatant.last_move_tick = int(context.current_tick)
        combatant.stamina_regen_blocked_until_tick = max(
            int(combatant.stamina_regen_blocked_until_tick),
            int(context.current_tick) + REST_DELAY_AFTER_MOVE_TICKS,
        )
    elif reason.startswith("basic_attack") or reason.startswith("skill") or reason.startswith("counter"):
        combatant.last_attack_tick = int(context.current_tick)
        combatant.stamina_regen_blocked_until_tick = max(
            int(combatant.stamina_regen_blocked_until_tick),
            int(context.current_tick) + REST_DELAY_AFTER_ATTACK_TICKS,
        )
    elif reason.startswith("guard") or reason.startswith("block"):
        combatant.last_guard_tick = int(context.current_tick)
    exhausted_now = after <= 0.0 and before > 0.0
    combatant.stamina_exhausted = bool(after <= 0.0)
    change = StaminaChange(before=before, after=after, amount=before - after, reason=reason)
    payload = {
        "before": _round_stamina(before),
        "after": _round_stamina(after),
        "amount": _round_stamina(before - after),
        "reason": reason,
        "remaining_stamina": _round_stamina(after),
    }
    payload.update(dict(extra_payload or {}))
    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.STAMINA_SPENT,
        actor=combatant,
        payload=payload,
        importance=8,
        cinematic_tags=["stamina"],
        presentation_hints={"replay_client_ignore": True},
    )
    if exhausted_now and hasattr(CombatV2EventType, "STAMINA_EXHAUSTED"):
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.STAMINA_EXHAUSTED,
            actor=combatant,
            payload={"before": _round_stamina(before), "after": _round_stamina(after), "reason": reason},
            importance=6,
            cinematic_tags=["stamina"],
            presentation_hints={"replay_client_ignore": True},
        )
    return change


@causal_producer
def restore_stamina(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    amount: int | float,
    reason: str,
) -> StaminaChange | None:
    from app.services.combat_v2.rational_math import active, source
    rational=active(context)
    maximum = combatant.snapshot.stamina_base if rational else stamina_max(combatant)
    if maximum <= 0.0:
        return None
    before = source(combatant.stamina) if rational else float(combatant.stamina)
    if before >= maximum:
        return None
    restore_amount = max(0, source(amount)) if rational else max(0.0, float(amount))
    if reason in {"idle", "guard", "retreat_distance_gain"}:
        from app.services.combat_v2.trauma_runtime import injury_penalty
        restore_amount *= 1 - injury_penalty(combatant, "TORSO")
    if restore_amount <= 0.0:
        return None
    if rational:
        from app.services.combat_v2.rational_anatomy import stamina_step
        before,after=stamina_step(combatant,amount,reason,True)
    else:
        after = min(maximum, before + restore_amount)
    if after <= before:
        return None
    combatant.stamina = after
    if rational and context.precision_evidence is not None:
        from app.services.combat_v2.precision_numeric import ratio
        context.precision_evidence.resources.append(dict(actor=combatant.snapshot.combatant_id,tick=context.current_tick,reason=reason,restore=True,before=ratio(before),after=ratio(after)))
    was_exhausted = bool(combatant.stamina_exhausted)
    combatant.stamina_exhausted = False
    change = StaminaChange(before=before, after=after, amount=after - before, reason=reason)
    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.STAMINA_RESTORED,
        actor=combatant,
        payload={
            "before": _round_stamina(before),
            "after": _round_stamina(after),
            "amount": _round_stamina(after - before),
            "reason": reason,
        },
        importance=5,
        cinematic_tags=["stamina"],
        presentation_hints={"replay_client_ignore": True},
    )
    if was_exhausted and hasattr(CombatV2EventType, "STAMINA_RECOVERED"):
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.STAMINA_RECOVERED,
            actor=combatant,
            payload={"before": _round_stamina(before), "after": _round_stamina(after), "reason": reason},
            importance=5,
            cinematic_tags=["stamina"],
            presentation_hints={"replay_client_ignore": True},
        )
    return change


@causal_producer
def apply_stamina_regen_for_tick(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
) -> StaminaChange | None:
    from app.services.combat_v2.rational_math import active
    from app.services.combat_v2.rational_registry import coefficient
    rational = active(context)
    if int(context.current_tick) < int(combatant.stamina_regen_blocked_until_tick):
        return None
    if combatant.state == "dead" or int(combatant.hp) <= 0:
        return None
    if bool(combatant.retreat_mode_active) and int(combatant.retreat_distance_gain_cm) > 0:
        return restore_stamina(
            context=context,
            combatant=combatant,
            amount=coefficient('stamina.retreat_distance_gain') if rational else RETREAT_REGEN_PER_TICK,
            reason="retreat_distance_gain",
        )
    if str(combatant.ai_state) in {"guarding", "blocking"}:
        return restore_stamina(context=context, combatant=combatant, amount=coefficient('stamina.guard') if rational else GUARD_REGEN_PER_TICK, reason="guard")
    if combatant.state == "active":
        return restore_stamina(context=context, combatant=combatant, amount=coefficient('stamina.idle') if rational else IDLE_REGEN_PER_TICK, reason="idle")
    return None


def _round_stamina(value: float) -> float:
    from fractions import Fraction
    if type(value) is Fraction: return float(round(value,3))
    return round(float(value), 3)


__all__ = [
    "BLOCK_COST_ON_HIT",
    "BASIC_ATTACK_STAMINA_RESERVE",
    "COUNTER_PUNCH_COST",
    "FIREBALL_DEFAULT_COST",
    "HEAVY_COST",
    "basic_attack_stamina_cost",
    "can_spend_movement_stamina_with_attack_reserve",
    "can_spend_stamina",
    "effective_skill_stamina_cost",
    "apply_stamina_regen_for_tick",
    "movement_stamina_cost",
    "spend_stamina",
    "stamina_max",
    "stamina_ratio",
    "restore_stamina",
]
