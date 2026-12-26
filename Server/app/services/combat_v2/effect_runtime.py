"""Minimal Combat V2 timed-effect application and expiry helpers."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer
from app.services.combat_v2.tactical_contract import active as tactical
from app.services.combat_v2.rational_math import source as exact_source

from dataclasses import dataclass
from typing import Any, Literal, Mapping

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.runtime_models import (
    ActiveEffectRuntime,
    CombatantRuntime,
    CompiledEffect,
    CompiledSkill,
    RuntimeControlState,
    SupportedStatModifierKey,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stat_formulas import BASIC_MELEE_ATTACK_RANGE_CM


SupportedEffectKind = Literal["buff", "debuff", "control"]

_STAT_TARGET_ALIASES: dict[str, SupportedStatModifierKey] = {
    "attack": "attack_power",
    "attack_power": "attack_power",
    "speed": "move_speed_cm_per_tick",
    "move_speed": "move_speed_cm_per_tick",
    "move_speed_cm_per_tick": "move_speed_cm_per_tick",
    "range": "basic_attack_range_cm",
    "basic_range": "basic_attack_range_cm",
    "basic_attack_range": "basic_attack_range_cm",
    "basic_attack_range_cm": "basic_attack_range_cm",
}
_CONTROL_PRECEDENCE: tuple[RuntimeControlState, ...] = ("stun", "root", "silence")
_SUPPORTED_CONTROL_TYPES = frozenset(_CONTROL_PRECEDENCE)
_EFFECT_CONTEXT_PAYLOAD_KEYS = (
    "hit_zone", "localized_effect", "guard_posture_received_pct", "stagger_received_pct",
    "affected_index",
    "total_affected",
    "aoe_shape",
    "source_kind",
    "source_skill_id",
    "source_skill_code",
)


@dataclass(frozen=True, slots=True)
class SupportedEffectSpec:
    """Normalized supported effect metadata for the MVP timed-effect runtime."""

    kind: SupportedEffectKind
    stat_key: SupportedStatModifierKey | None = None
    control_state: RuntimeControlState | None = None


def classify_supported_effect(effect: CompiledEffect) -> SupportedEffectSpec | None:
    """Return the MVP timed-effect classification for a compiled effect."""

    effect_type = str(effect.effect_type).strip().lower()
    effect_target = str(effect.effect_target).strip().lower()

    if effect_type in {"buff", "debuff"}:
        stat_key = _STAT_TARGET_ALIASES.get(effect_target)
        if stat_key is None:
            return None
        return SupportedEffectSpec(kind=effect_type, stat_key=stat_key)

    control_state = _control_state_for_effect(effect)
    if control_state is not None:
        return SupportedEffectSpec(kind="control", control_state=control_state)
    return None


@causal_producer
def apply_supported_effects(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    target: CombatantRuntime,
    skill: CompiledSkill,
    payload_context: Mapping[str, Any] | None = None,
) -> list[ActiveEffectRuntime]:
    """Apply supported non-periodic timed effects from a committed skill."""

    if target.state == "dead" or int(target.hp) <= 0:
        return []

    updated_effects: list[ActiveEffectRuntime] = []
    for effect in skill.effects:
        spec = classify_supported_effect(effect)
        if spec is None:
            continue
        duration_ticks = max(0, int(effect.duration_ticks))
        if duration_ticks <= 0:
            continue

        runtime_magnitude = _runtime_magnitude(effect=effect, spec=spec)
        existing = _find_matching_effect(
            target=target,
            source_combatant_id=source.snapshot.combatant_id,
            source_skill_instance_id=int(skill.skill_instance_id),
            effect=effect,
            spec=spec,
        )
        if existing is None:
            active_effect = ActiveEffectRuntime(
                effect_instance_id=_effect_instance_id(
                    source_combatant_id=source.snapshot.combatant_id,
                    target_combatant_id=target.snapshot.combatant_id,
                    source_skill_instance_id=int(skill.skill_instance_id),
                    effect=effect,
                    spec=spec,
                ),
                source_combatant_id=source.snapshot.combatant_id,
                target_combatant_id=target.snapshot.combatant_id,
                source_skill_instance_id=int(skill.skill_instance_id),
                effect_type=effect.effect_type,
                effect_target=effect.effect_target,
                effect_category=spec.kind,
                magnitude=runtime_magnitude,
                stack_count=1,
                applied_at_tick=int(context.current_tick),
                expires_at_tick=int(context.current_tick) + duration_ticks,
                stack_policy=effect.stack_policy,
                stat_key=spec.stat_key,
                control_state=spec.control_state,
                payload=_merged_effect_payload(
                    effect.payload,
                    payload_context,
                ),
            )
            target.active_effects.append(active_effect)
            _sort_active_effects(target)
            _recompute_control_state(target)
            if target.control_state in ("stun", "root"):
                from app.services.combat_v2.traversal_runtime import interrupt_traversal
                interrupt_traversal(context, target, "control_or_hit")
            _emit_effect_event(
                context=context,
                event_type=_applied_event_type(spec.kind),
                actor=source,
                target=target,
                active_effect=active_effect,
                skill=skill,
            )
            updated_effects.append(active_effect)
            continue

        if _refresh_existing_effect(
            existing=existing,
            effect=effect,
            spec=spec,
            runtime_magnitude=runtime_magnitude,
            current_tick=int(context.current_tick),
            payload_context=payload_context,
        ):
            _sort_active_effects(target)
            _recompute_control_state(target)
            if target.control_state in ("stun", "root"):
                from app.services.combat_v2.traversal_runtime import interrupt_traversal
                interrupt_traversal(context, target, "control_or_hit")
            _emit_effect_event(
                context=context,
                event_type=_refreshed_event_type(spec.kind),
                actor=source,
                target=target,
                active_effect=existing,
                skill=skill,
            )
            updated_effects.append(existing)
    return updated_effects


@causal_producer
def expire_due_effects(context: SimulationContext) -> list[ActiveEffectRuntime]:
    """Expire due timed effects in deterministic combatant/effect order."""

    expired_effects: list[ActiveEffectRuntime] = []
    for combatant_id in context.ordered_combatant_ids:
        combatant = context.combatants_by_id[combatant_id]
        due_effects = sorted(
            [
                effect
                for effect in combatant.active_effects
                if int(context.current_tick) >= int(effect.expires_at_tick)
            ],
            key=lambda effect: (
                int(effect.expires_at_tick),
                effect.effect_instance_id,
            ),
        )
        if not due_effects:
            continue

        remaining = [
            effect
            for effect in combatant.active_effects
            if int(context.current_tick) < int(effect.expires_at_tick)
        ]
        combatant.active_effects = remaining
        _sort_active_effects(combatant)
        _recompute_control_state(combatant)
        for effect in due_effects:
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=_expired_event_type(effect.effect_category),
                actor=effect.source_combatant_id,
                targets=[combatant],
                payload=_effect_payload(active_effect=effect, skill=None),
                importance=12 if effect.effect_category != "control" else 20,
                cinematic_tags=["effect_expire"],
            )
            expired_effects.append(effect)
    return expired_effects


def current_attack_power(combatant: CombatantRuntime) -> int:
    """Return the combatant's effective attack power with active modifiers."""

    from app.services.combat_v2.precision_numeric import is_precision
    if is_precision(combatant.snapshot):
        from app.services.combat_v2.precision_runtime import attack_power
        return attack_power(combatant)
    base = int(combatant.snapshot.attack_power)
    delta = _sum_stat_delta(combatant, "attack_power")
    return max(1, base + delta)


def current_move_speed_cm_per_tick(combatant: CombatantRuntime) -> int:
    """Return the combatant's effective move speed with active modifiers."""
    from app.services.combat_v2.qualified_contract import active
    if active(combatant):
        from app.services.combat_v2.qualified_runtime import move_speed
        return move_speed(combatant)

    base = int(combatant.snapshot.move_speed_cm_per_tick)
    delta = _sum_stat_delta(combatant, "move_speed_cm_per_tick")
    from app.services.combat_v2.defense_config import GUARD_MOVE_MULTIPLIER
    from app.services.combat_v2.hit_location_config import LOCALIZED_EFFECTS
    guard_factor = GUARD_MOVE_MULTIPLIER if combatant.guard_active else 1.0
    speed = max(0, int((base + delta) * guard_factor))
    leg_delta = sum(int(round(float(effect.magnitude))) for effect in combatant.active_effects
                    if effect.stat_key == "move_speed_cm_per_tick"
                    and effect.payload.get("localized_effect") == LOCALIZED_EFFECTS["LEGS"])
    # Re-evaluate after all modifiers, including guard rounding and buff expiry.
    # A localized soft penalty may not remove otherwise-positive mobility.
    # Existing zero-speed effects and explicit root/stun keep their semantics.
    without_leg = max(0, int((base + delta - leg_delta) * guard_factor))
    speed = max(1, speed) if leg_delta < 0 and without_leg > 0 else speed
    from app.services.combat_v2.trauma_runtime import injury_penalty
    penalty = injury_penalty(combatant, "LEGS")
    return max(1, int(speed * (1 - penalty))) if speed > 0 and penalty else speed


def current_basic_attack_range_cm(combatant: CombatantRuntime) -> int:
    """Return the combatant's effective basic-attack range with active modifiers."""

    base = int(combatant.snapshot.basic_attack_range_cm)
    delta = _sum_stat_delta(combatant, "basic_attack_range_cm")
    return max(0, min(BASIC_MELEE_ATTACK_RANGE_CM, base + delta))


def is_reaction_locked(combatant: CombatantRuntime, current_tick: int) -> bool:
    return combatant.is_downed or current_tick < combatant.knockdown_recovery_until_tick or current_tick < combatant.hit_stagger_until_tick


@causal_producer
def can_start_skill_cast(combatant: CombatantRuntime, current_tick: int = 0) -> bool:
    """Return whether the combatant may start a new skill cast.

    Silence prevents beginning a new cast; it does **not** cancel an active cast mid-channel
    (only ``interrupt_runtime.interrupt_reason_for_cast`` stun does). See runtime contract appendix.
    """

    return (not combatant.guard_active and combatant.pending_basic_attack is None
            and combatant.parry_target_id is None and current_tick >= combatant.parry_recovery_until_tick
            and current_tick >= combatant.attack_recovery_until_tick
            and not is_reaction_locked(combatant, current_tick) and combatant.control_state not in {"stun", "silence"})


@causal_producer
def can_basic_attack(combatant: CombatantRuntime, current_tick: int = 0) -> bool:
    """Return whether the combatant may perform a basic attack."""

    return (not combatant.guard_active and combatant.pending_basic_attack is None
            and combatant.parry_target_id is None and current_tick >= combatant.parry_recovery_until_tick
            and current_tick >= combatant.attack_recovery_until_tick
            and not is_reaction_locked(combatant, current_tick) and combatant.control_state != "stun")


@causal_producer
def can_move(combatant: CombatantRuntime, current_tick: int = 0) -> bool:
    """Return whether the combatant may move on this tick."""

    return not is_reaction_locked(combatant, current_tick) and combatant.control_state not in {"stun", "root"}


@causal_producer
def sync_runtime_control_state(combatant: CombatantRuntime) -> None:
    """Keep the coarse runtime state aligned with the current hard-control state."""

    if combatant.state == "dead":
        return
    if combatant.current_cast_skill_id is not None and combatant.state == "casting":
        return
    if combatant.control_state == "stun":
        combatant.state = "controlled"
    elif combatant.state == "controlled":
        combatant.state = "active"


def _control_state_for_effect(effect: CompiledEffect) -> RuntimeControlState | None:
    effect_type = str(effect.effect_type).strip().lower()
    if effect_type in _SUPPORTED_CONTROL_TYPES:
        return effect_type  # type: ignore[return-value]
    if effect_type != "control":
        return None
    for key in ("control_type", "sub_type", "subtype", "effect_subtype", "status"):
        raw_value = effect.payload.get(key)
        value = str(raw_value).strip().lower() if raw_value is not None else ""
        if value in _SUPPORTED_CONTROL_TYPES:
            return value  # type: ignore[return-value]
    return None


def _runtime_magnitude(*, effect: CompiledEffect, spec: SupportedEffectSpec) -> float:
    if tactical():
        magnitude=round(exact_source(effect.magnitude,'effect.runtime_magnitude'))
        return abs(magnitude) if spec.kind=='buff' else -abs(magnitude) if spec.kind=='debuff' else magnitude
    magnitude = int(round(float(effect.magnitude)))
    if spec.kind == "buff":
        return float(abs(magnitude))
    if spec.kind == "debuff":
        return float(-abs(magnitude))
    return 0.0


def _find_matching_effect(
    *,
    target: CombatantRuntime,
    source_combatant_id: str,
    source_skill_instance_id: int,
    effect: CompiledEffect,
    spec: SupportedEffectSpec,
) -> ActiveEffectRuntime | None:
    for active_effect in target.active_effects:
        if active_effect.source_combatant_id != source_combatant_id:
            continue
        if int(active_effect.source_skill_instance_id or 0) != int(source_skill_instance_id):
            continue
        if active_effect.effect_type != effect.effect_type:
            continue
        if active_effect.effect_target != effect.effect_target:
            continue
        if active_effect.effect_category != spec.kind:
            continue
        if active_effect.stat_key != spec.stat_key:
            continue
        if active_effect.control_state != spec.control_state:
            continue
        return active_effect
    return None


def _effect_instance_id(
    *,
    source_combatant_id: str,
    target_combatant_id: str,
    source_skill_instance_id: int,
    effect: CompiledEffect,
    spec: SupportedEffectSpec,
) -> str:
    row_part = int(effect.effect_row_id) if effect.effect_row_id is not None else 0
    detail = spec.control_state or spec.stat_key or effect.effect_target
    return (
        f"{source_combatant_id}:{target_combatant_id}:{int(source_skill_instance_id)}:"
        f"{row_part}:{effect.effect_type}:{detail}"
    )


@causal_producer
def _refresh_existing_effect(
    *,
    existing: ActiveEffectRuntime,
    effect: CompiledEffect,
    spec: SupportedEffectSpec,
    runtime_magnitude: float,
    current_tick: int,
    payload_context: Mapping[str, Any] | None,
) -> bool:
    duration_ticks = max(0, int(effect.duration_ticks))
    if duration_ticks <= 0:
        return False

    if effect.stack_policy == "replace_stronger":
        existing_strength = _effect_strength(existing)
        incoming_strength = _incoming_effect_strength(effect=effect, spec=spec)
        incoming_expiry = current_tick + duration_ticks
        if incoming_strength < existing_strength:
            return False
        if incoming_strength == existing_strength and incoming_expiry <= int(existing.expires_at_tick):
            return False

    existing.magnitude = runtime_magnitude
    existing.applied_at_tick = current_tick
    existing.expires_at_tick = current_tick + duration_ticks
    existing.stack_count = 1
    existing.stack_policy = effect.stack_policy
    existing.stat_key = spec.stat_key
    existing.control_state = spec.control_state
    existing.payload = _merged_effect_payload(effect.payload, payload_context)
    return True


def _effect_strength(active_effect: ActiveEffectRuntime) -> tuple[int, int]:
    if active_effect.effect_category == "control":
        return (1, int(active_effect.expires_at_tick))
    return (abs(round(exact_source(active_effect.magnitude))) if tactical() else abs(int(round(float(active_effect.magnitude)))), int(active_effect.expires_at_tick))


def _incoming_effect_strength(
    *,
    effect: CompiledEffect,
    spec: SupportedEffectSpec,
) -> tuple[int, int]:
    if spec.kind == "control":
        return (1, max(0, int(effect.duration_ticks)))
    return (abs(round(exact_source(effect.magnitude))) if tactical() else abs(int(round(float(effect.magnitude)))), max(0, int(effect.duration_ticks)))


def _sort_active_effects(combatant: CombatantRuntime) -> None:
    combatant.active_effects.sort(
        key=lambda effect: (
            int(effect.expires_at_tick),
            effect.effect_instance_id,
        )
    )


def _recompute_control_state(combatant: CombatantRuntime) -> None:
    active_controls = [
        effect
        for effect in combatant.active_effects
        if effect.effect_category == "control" and effect.control_state is not None
    ]
    chosen_control: RuntimeControlState = "none"
    chosen_end_tick: int | None = None
    for control_state in _CONTROL_PRECEDENCE:
        matching = [
            effect
            for effect in active_controls
            if effect.control_state == control_state
        ]
        if not matching:
            continue
        chosen_control = control_state
        chosen_end_tick = max(int(effect.expires_at_tick) for effect in matching)
        break
    combatant.control_state = chosen_control
    combatant.control_ends_at_tick = chosen_end_tick
    sync_runtime_control_state(combatant)


def _sum_stat_delta(
    combatant: CombatantRuntime,
    stat_key: SupportedStatModifierKey,
) -> int:
    from app.services.combat_v2.qualified_contract import active
    if active(combatant):
        from app.services.combat_v2.qualified_runtime import stat_delta
        return stat_delta(combatant,stat_key)
    return sum(
        int(round(float(effect.magnitude)))
        for effect in combatant.active_effects
        if effect.stat_key == stat_key
    )


def _emit_effect_event(
    *,
    context: SimulationContext,
    event_type: CombatV2EventType,
    actor: CombatantRuntime,
    target: CombatantRuntime,
    active_effect: ActiveEffectRuntime,
    skill: CompiledSkill | None,
) -> None:
    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=event_type,
        actor=actor,
        targets=[target],
        payload=_effect_payload(active_effect=active_effect, skill=skill),
        importance=20 if active_effect.effect_category != "control" else 32,
        cinematic_tags=["effect_apply"],
    )


def _effect_payload(
    *,
    active_effect: ActiveEffectRuntime,
    skill: CompiledSkill | None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "effect_instance_id": active_effect.effect_instance_id,
        "skill_id": int(active_effect.source_skill_instance_id or 0) or None,
        "target_id": active_effect.target_combatant_id,
        "source_id": active_effect.source_combatant_id,
        "effect_type": active_effect.effect_type,
        "effect_target": active_effect.effect_target,
        "effect_category": active_effect.effect_category,
        "duration_ticks": max(0, int(active_effect.expires_at_tick) - int(active_effect.applied_at_tick)),
        "expires_at_tick": int(active_effect.expires_at_tick),
    }
    if skill is not None:
        payload["skill_code"] = skill.skill_code
    if active_effect.stat_key is not None:
        payload["stat_key"] = active_effect.stat_key
        payload["magnitude"] = round(exact_source(active_effect.magnitude)) if tactical() else int(round(float(active_effect.magnitude)))
    if active_effect.control_state is not None:
        payload["control_state"] = active_effect.control_state
    for key in _EFFECT_CONTEXT_PAYLOAD_KEYS:
        value = active_effect.payload.get(key)
        if value not in (None, ""):
            payload[key] = value
    return payload


def _merged_effect_payload(
    base_payload: Mapping[str, Any],
    payload_context: Mapping[str, Any] | None,
) -> dict[str, Any]:
    merged = dict(base_payload)
    for key in _EFFECT_CONTEXT_PAYLOAD_KEYS:
        value = (payload_context or {}).get(key)
        if value not in (None, ""):
            merged[key] = value
    return dict(sorted(merged.items()))


def _applied_event_type(kind: SupportedEffectKind) -> CombatV2EventType:
    if kind == "buff":
        return CombatV2EventType.BUFF_APPLIED
    if kind == "debuff":
        return CombatV2EventType.DEBUFF_APPLIED
    return CombatV2EventType.CONTROL_APPLIED


def _refreshed_event_type(kind: SupportedEffectKind) -> CombatV2EventType:
    if kind == "buff":
        return CombatV2EventType.BUFF_REFRESHED
    if kind == "debuff":
        return CombatV2EventType.DEBUFF_REFRESHED
    return CombatV2EventType.CONTROL_REFRESHED


def _expired_event_type(kind: SupportedEffectKind) -> CombatV2EventType:
    if kind == "buff":
        return CombatV2EventType.BUFF_EXPIRED
    if kind == "debuff":
        return CombatV2EventType.DEBUFF_EXPIRED
    return CombatV2EventType.CONTROL_EXPIRED


__all__ = [
    "SupportedEffectSpec",
    "apply_supported_effects",
    "can_basic_attack",
    "can_move",
    "can_start_skill_cast",
    "classify_supported_effect",
    "current_attack_power",
    "current_basic_attack_range_cm",
    "current_move_speed_cm_per_tick",
    "expire_due_effects",
    "sync_runtime_control_state",
]
