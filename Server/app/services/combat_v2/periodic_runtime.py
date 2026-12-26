"""Minimal Combat V2 periodic-effect application and tick helpers."""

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
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stat_coupling import mitigate_periodic_damage, periodic_true_damage_from_payload


SupportedPeriodicKind = Literal["damage_over_time", "heal_over_time"]
PeriodicEffectCategory = Literal["buff", "debuff"]

_SUPPORTED_HEALTH_TARGETS = frozenset({"health", "hp", "self", "self_health", "self_hp"})
_PERIODIC_CONTEXT_PAYLOAD_KEYS = (
    "affected_index",
    "total_affected",
    "aoe_shape",
)


@dataclass(frozen=True, slots=True)
class SupportedPeriodicEffectSpec:
    """Normalized supported periodic metadata for the MVP periodic runtime."""

    kind: SupportedPeriodicKind
    effect_category: PeriodicEffectCategory


@dataclass(frozen=True, slots=True)
class PeriodicTickResult:
    """Deterministic result of resolving one periodic effect tick."""

    effect_instance_id: str
    source_combatant_id: str
    target_combatant_id: str
    effect_type: Literal["damage", "heal"]
    applied_amount: int
    target_died: bool = False


def classify_periodic_effect(effect: CompiledEffect) -> SupportedPeriodicEffectSpec | None:
    """Return the MVP periodic classification for a compiled effect."""

    if int(effect.duration_ticks) <= 0:
        return None
    if int(effect.tick_interval_ticks or 0) <= 0:
        return None

    effect_type = str(effect.effect_type).strip().lower()
    effect_target = str(effect.effect_target).strip().lower()
    if effect_target not in _SUPPORTED_HEALTH_TARGETS:
        return None
    if effect_type == "damage":
        return SupportedPeriodicEffectSpec(kind="damage_over_time", effect_category="debuff")
    if effect_type == "heal":
        return SupportedPeriodicEffectSpec(kind="heal_over_time", effect_category="buff")
    return None


@causal_producer
def apply_periodic_effects(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    target: CombatantRuntime,
    skill: CompiledSkill,
    payload_context: Mapping[str, Any] | None = None,
) -> list[ActiveEffectRuntime]:
    """Apply supported periodic effects from a committed skill."""

    if target.state == "dead" or int(target.hp) <= 0:
        return []

    updated_effects: list[ActiveEffectRuntime] = []
    for effect in skill.effects:
        spec = classify_periodic_effect(effect)
        if spec is None:
            continue

        duration_ticks = max(0, int(effect.duration_ticks))
        tick_interval = max(0, int(effect.tick_interval_ticks or 0))
        if duration_ticks <= 0 or tick_interval <= 0:
            continue

        runtime_magnitude = _runtime_magnitude(effect=effect, skill=skill)
        existing = _find_matching_periodic_effect(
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
                ),
                source_combatant_id=source.snapshot.combatant_id,
                target_combatant_id=target.snapshot.combatant_id,
                source_skill_instance_id=int(skill.skill_instance_id),
                effect_type=str(effect.effect_type).strip().lower(),
                effect_target=str(effect.effect_target).strip().lower(),
                effect_category=spec.effect_category,
                magnitude=runtime_magnitude,
                stack_count=1,
                applied_at_tick=int(context.current_tick),
                expires_at_tick=int(context.current_tick) + duration_ticks,
                stack_policy=effect.stack_policy,
                next_tick_at=int(context.current_tick) + tick_interval,
                payload=_periodic_payload(
                    effect=effect,
                    skill=skill,
                    tick_interval=tick_interval,
                    payload_context=payload_context,
                ),
            )
            target.active_effects.append(active_effect)
            _sort_active_effects(target)
            _emit_periodic_apply_event(
                context=context,
                event_type=_applied_event_type(spec.effect_category),
                actor=source,
                target=target,
                active_effect=active_effect,
                skill=skill,
            )
            updated_effects.append(active_effect)
            continue

        if _refresh_existing_periodic_effect(
            existing=existing,
            effect=effect,
            skill=skill,
            runtime_magnitude=runtime_magnitude,
            current_tick=int(context.current_tick),
            payload_context=payload_context,
        ):
            _sort_active_effects(target)
            _emit_periodic_apply_event(
                context=context,
                event_type=_refreshed_event_type(spec.effect_category),
                actor=source,
                target=target,
                active_effect=existing,
                skill=skill,
            )
            updated_effects.append(existing)
    return updated_effects


@causal_producer
def resolve_due_periodic_ticks(context: SimulationContext) -> list[PeriodicTickResult]:
    """Resolve due periodic damage/heal ticks in deterministic order."""

    results: list[PeriodicTickResult] = []
    for combatant_id in context.ordered_combatant_ids:
        target = context.combatants_by_id[combatant_id]
        if target.state == "dead" or int(target.hp) <= 0:
            continue

        due_effects = [
            effect
            for effect in sorted(
                target.active_effects,
                key=lambda active_effect: (
                    int(active_effect.next_tick_at or 0),
                    active_effect.effect_instance_id,
                ),
            )
            if (
                effect.next_tick_at is not None
                and int(context.current_tick) >= int(effect.next_tick_at)
                and int(context.current_tick) < int(effect.expires_at_tick)
            )
        ]
        if not due_effects:
            continue

        for effect in due_effects:
            if target.state == "dead" or int(target.hp) <= 0:
                break

            tick_interval = max(1, int(effect.payload.get("tick_interval_ticks", 1)))
            effect.next_tick_at = int(effect.next_tick_at or int(context.current_tick)) + tick_interval

            source_runtime = context.combatants_by_id.get(effect.source_combatant_id)
            source_actor: CombatantRuntime | str = (
                source_runtime if source_runtime is not None else effect.source_combatant_id
            )
            raw_periodic = max(1, int(round(abs(float(effect.magnitude)))))
            from app.services.combat_v2.rational_math import active as rational, source as exact
            if rational(context):
                raw_periodic = max(1, round(abs(exact(effect.magnitude,'periodic.magnitude'))))
            true_damage = periodic_true_damage_from_payload(effect.payload)
            amount = raw_periodic if effect.effect_type == "heal" and target.snapshot.hero_stat_contract is not None else mitigate_periodic_damage(
                raw_periodic,
                target=target.snapshot,
                true_damage=true_damage,
            )

            if effect.effect_type == "damage":
                from app.services.combat_v2 import precision_runtime as precision
                if precision.active(context):
                    amount = precision.periodic_amount(context,target,raw_periodic,true_damage,amount)
                    precision.pre_contact(context,source_runtime,target,amount,raw=raw_periodic,
                        ability=effect.source_skill_instance_id,kind='periodic',effect=effect.effect_instance_id)
                target.hp = max(0, int(target.hp) - amount)
                target.last_attacker_id = effect.source_combatant_id
                target.damage_taken += amount
                if source_runtime is not None:
                    source_runtime.damage_dealt += amount
                    source_runtime.last_target_id = target.snapshot.combatant_id
                context.emitter.emit(
                    tick=context.current_tick,
                    phase=context.current_phase,
                    event_type=CombatV2EventType.DAMAGE,
                    actor=source_actor,
                    targets=[target],
                    position_x_cm=int(target.position_x_cm),
                    position_z_cm=int(target.position_z_cm),
                    facing_deg=int(target.facing_deg),
                    payload={
                        "source_kind": "periodic",
                        "source_skill_id": int(effect.source_skill_instance_id or 0) or None,
                        "source_skill_code": effect.payload.get("source_skill_code"),
                        "effect_instance_id": effect.effect_instance_id,
                        "amount": amount,
                        "raw_periodic_amount": int(raw_periodic),
                        "mitigation_model": "true_damage" if true_damage else "periodic_capped",
                        "true_damage": bool(true_damage),
                        "remaining_hp": int(target.hp),
                        "target_id": target.snapshot.combatant_id,
                        **_periodic_event_context(effect.payload),
                    },
                    importance=24,
                    cinematic_tags=["periodic_tick"],
                )
                from app.services.combat_v2.vault_warden_defense_v2 import sync_after_damage
                sync_after_damage(context, target)
                tick_result = PeriodicTickResult(
                    effect_instance_id=effect.effect_instance_id,
                    source_combatant_id=effect.source_combatant_id,
                    target_combatant_id=target.snapshot.combatant_id,
                    effect_type="damage",
                    applied_amount=amount,
                    target_died=int(target.hp) <= 0,
                )
                results.append(tick_result)
                if tick_result.target_died:
                    break
                continue

            restored = min(max(0, int(target.snapshot.max_hp) - int(target.hp)), amount)
            from app.services.combat_v2.precision_runtime import pre_heal
            pre_heal(context,source_runtime,target,restored,amount)
            target.hp = min(int(target.snapshot.max_hp), int(target.hp) + restored)
            if source_runtime is not None:
                source_runtime.healing_done += restored
                source_runtime.last_target_id = target.snapshot.combatant_id
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=CombatV2EventType.HEAL,
                actor=source_actor,
                targets=[target],
                position_x_cm=int(target.position_x_cm),
                position_z_cm=int(target.position_z_cm),
                facing_deg=int(target.facing_deg),
                payload={
                    "source_kind": "periodic",
                    "source_skill_id": int(effect.source_skill_instance_id or 0) or None,
                    "source_skill_code": effect.payload.get("source_skill_code"),
                    "effect_instance_id": effect.effect_instance_id,
                    "amount": restored,
                    "raw_amount": amount,
                    "resulting_hp": int(target.hp),
                    "target_id": target.snapshot.combatant_id,
                    **_periodic_event_context(effect.payload),
                },
                importance=20,
                cinematic_tags=["periodic_tick"],
            )
            results.append(
                PeriodicTickResult(
                    effect_instance_id=effect.effect_instance_id,
                    source_combatant_id=effect.source_combatant_id,
                    target_combatant_id=target.snapshot.combatant_id,
                    effect_type="heal",
                    applied_amount=restored,
                    target_died=False,
                )
            )
    return results


def _runtime_magnitude(*, effect: CompiledEffect, skill: CompiledSkill) -> float:
    if tactical():return max(abs(round(exact_source(effect.magnitude))),skill.base_power,1)
    return float(max(abs(int(round(float(effect.magnitude)))), int(skill.base_power), 1))


def _find_matching_periodic_effect(
    *,
    target: CombatantRuntime,
    source_combatant_id: str,
    source_skill_instance_id: int,
    effect: CompiledEffect,
    spec: SupportedPeriodicEffectSpec,
) -> ActiveEffectRuntime | None:
    for active_effect in target.active_effects:
        if active_effect.next_tick_at is None:
            continue
        if active_effect.source_combatant_id != source_combatant_id:
            continue
        if int(active_effect.source_skill_instance_id or 0) != int(source_skill_instance_id):
            continue
        if active_effect.effect_type != str(effect.effect_type).strip().lower():
            continue
        if active_effect.effect_target != str(effect.effect_target).strip().lower():
            continue
        if active_effect.effect_category != spec.effect_category:
            continue
        return active_effect
    return None


def _effect_instance_id(
    *,
    source_combatant_id: str,
    target_combatant_id: str,
    source_skill_instance_id: int,
    effect: CompiledEffect,
) -> str:
    row_part = int(effect.effect_row_id) if effect.effect_row_id is not None else 0
    return (
        f"{source_combatant_id}:{target_combatant_id}:{int(source_skill_instance_id)}:"
        f"{row_part}:{effect.effect_type}:periodic"
    )


@causal_producer
def _refresh_existing_periodic_effect(
    *,
    existing: ActiveEffectRuntime,
    effect: CompiledEffect,
    skill: CompiledSkill,
    runtime_magnitude: float,
    current_tick: int,
    payload_context: Mapping[str, Any] | None,
) -> bool:
    duration_ticks = max(0, int(effect.duration_ticks))
    tick_interval = max(0, int(effect.tick_interval_ticks or 0))
    if duration_ticks <= 0 or tick_interval <= 0:
        return False

    if effect.stack_policy == "replace_stronger":
        existing_strength = _effect_strength(existing)
        incoming_strength = (abs(int(round(float(runtime_magnitude)))), duration_ticks)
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
    existing.next_tick_at = current_tick + tick_interval
    existing.payload = _periodic_payload(
        effect=effect,
        skill=skill,
        tick_interval=tick_interval,
        payload_context=payload_context,
    )
    return True


def _effect_strength(active_effect: ActiveEffectRuntime) -> tuple[int, int]:
    return (abs(int(round(float(active_effect.magnitude)))), int(active_effect.expires_at_tick))


def _periodic_payload(
    *,
    effect: CompiledEffect,
    skill: CompiledSkill,
    tick_interval: int,
    payload_context: Mapping[str, Any] | None,
) -> dict[str, object]:
    payload = dict(effect.payload)
    payload["source_kind"] = "periodic"
    payload["source_skill_code"] = skill.skill_code
    payload["tick_interval_ticks"] = tick_interval
    for key, value in _periodic_event_context(payload_context or {}).items():
        payload[key] = value
    return payload


def _sort_active_effects(combatant: CombatantRuntime) -> None:
    combatant.active_effects.sort(
        key=lambda effect: (
            int(effect.expires_at_tick),
            int(effect.next_tick_at or 0),
            effect.effect_instance_id,
        )
    )


def _emit_periodic_apply_event(
    *,
    context: SimulationContext,
    event_type: CombatV2EventType,
    actor: CombatantRuntime,
    target: CombatantRuntime,
    active_effect: ActiveEffectRuntime,
    skill: CompiledSkill,
) -> None:
    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=event_type,
        actor=actor,
        targets=[target],
        payload={
            "effect_instance_id": active_effect.effect_instance_id,
            "skill_id": int(active_effect.source_skill_instance_id or 0) or None,
            "skill_code": skill.skill_code,
            "target_id": target.snapshot.combatant_id,
            "source_id": active_effect.source_combatant_id,
            "effect_type": active_effect.effect_type,
            "effect_target": active_effect.effect_target,
            "effect_category": active_effect.effect_category,
            "duration_ticks": max(
                0,
                int(active_effect.expires_at_tick) - int(active_effect.applied_at_tick),
            ),
            "expires_at_tick": int(active_effect.expires_at_tick),
            "next_tick_at": int(active_effect.next_tick_at or 0),
            "magnitude": int(round(float(active_effect.magnitude))),
            "source_kind": "periodic",
            **_periodic_event_context(active_effect.payload),
        },
        importance=20,
        cinematic_tags=["effect_apply"],
    )


def _applied_event_type(kind: PeriodicEffectCategory) -> CombatV2EventType:
    if kind == "buff":
        return CombatV2EventType.BUFF_APPLIED
    return CombatV2EventType.DEBUFF_APPLIED


def _refreshed_event_type(kind: PeriodicEffectCategory) -> CombatV2EventType:
    if kind == "buff":
        return CombatV2EventType.BUFF_REFRESHED
    return CombatV2EventType.DEBUFF_REFRESHED


def _periodic_event_context(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: payload[key]
        for key in _PERIODIC_CONTEXT_PAYLOAD_KEYS
        if payload.get(key) not in (None, "")
    }


__all__ = [
    "PeriodicTickResult",
    "SupportedPeriodicEffectSpec",
    "apply_periodic_effects",
    "classify_periodic_effect",
    "resolve_due_periodic_ticks",
]
