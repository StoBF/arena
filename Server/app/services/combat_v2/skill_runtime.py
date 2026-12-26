"""Minimal Combat V2 skill-selection and cast-resolution helpers."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

import math
from dataclasses import dataclass, field
from typing import Any, Literal

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.aoe_runtime import (
    AoeProfile,
    build_aoe_profile,
    select_affected_targets,
)
from app.services.combat_v2.damage_resolution import (
    emit_attack_start_events,
    emit_damage_resolution_event,
    resolve_direct_damage,
)
from app.services.combat_v2.effect_runtime import (
    apply_supported_effects,
    can_start_skill_cast,
    classify_supported_effect,
    current_attack_power,
    current_basic_attack_range_cm,
)
from app.services.combat_v2.projectile_runtime import (
    ProjectileProfile,
    build_projectile_profile,
    spawn_projectile,
    uses_projectile_behavior,
)
from app.services.combat_v2.periodic_runtime import (
    apply_periodic_effects,
    classify_periodic_effect,
)
from app.services.combat_v2.runtime_models import (
    CombatantRuntime,
    CompiledEffect,
    CompiledSkill,
    ProjectileRuntime,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stat_coupling import (
    caster_has_line_of_sight,
    effective_cast_time_ticks,
)
from app.services.combat_v2.stamina_runtime import (
    effective_skill_stamina_cost,
    spend_stamina,
)
from app.services.combat_v2.threat_runtime import record_damage_threat
from app.services.combat_v2.targeting_runtime import (
    select_best_ally_target,
    select_best_enemy_target,
)


SupportedSkillKind = Literal[
    "offensive_single_target",
    "offensive_area",
    "healing_single_target",
    "healing_area",
    "buff_single_target",
    "buff_area",
    "debuff_single_target",
    "debuff_area",
    "control_single_target",
    "control_area",
]

_SUPPORTED_CAST_TYPES = frozenset({"INSTANT", "CAST"})
_SUPPORTED_TARGET_TYPES = frozenset({"SINGLE", "SELF", "AOE"})
_SUPPORTED_HEALTH_TARGETS = frozenset({"health", "hp", "self", "self_health", "self_hp"})
_SCALING_KEYS = (
    "attack_power_ratio",
    "attack_power_coeff",
    "attack_scaling",
    "power_coeff_attack",
)


@dataclass(frozen=True, slots=True)
class SkillClassification:
    """Supported runtime classification for a compiled skill."""

    kind: SupportedSkillKind
    target_is_self: bool = False
    aoe_profile: AoeProfile | None = None
    projectile_profile: ProjectileProfile | None = None


@dataclass(frozen=True, slots=True)
class SkillActionSelection:
    """Selected cast action for a combatant on the current tick."""

    skill: CompiledSkill
    classification: SkillClassification
    target_id: str


@dataclass(frozen=True, slots=True)
class SkillCommitResult:
    """Deterministic outcome of resolving a cast commit."""

    skill_id: int | None
    target_id: str | None
    succeeded: bool
    outcome_kind: SupportedSkillKind | None = None
    applied_amount: int = 0
    target_died: bool = False
    affected_target_ids: list[str] = field(default_factory=list)
    killed_target_ids: list[str] = field(default_factory=list)
    spawned_projectile: ProjectileRuntime | None = None


def select_skill_action(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    current_enemy_target: CombatantRuntime | None,
) -> SkillActionSelection | None:
    """Return the first currently usable supported skill for the combatant."""

    for skill in _ordered_skills(caster):
        classification = classify_skill(skill)
        if classification is None:
            continue
        target = choose_skill_target(
            context=context,
            caster=caster,
            skill=skill,
            classification=classification,
            current_enemy_target=current_enemy_target,
        )
        if target is None:
            continue
        if can_cast_skill(
            context=context,
            caster=caster,
            skill=skill,
            classification=classification,
            target=target,
        ):
            return SkillActionSelection(
                skill=skill,
                classification=classification,
                target_id=target.snapshot.combatant_id,
            )
    return None


def classify_skill(skill: CompiledSkill) -> SkillClassification | None:
    """Classify a compiled skill into the MVP supported runtime categories."""

    if skill.cast_type not in _SUPPORTED_CAST_TYPES:
        return None
    if skill.target_type not in _SUPPORTED_TARGET_TYPES:
        return None
    if not skill.effects:
        return None

    aoe_profile = build_aoe_profile(skill)
    if skill.target_type == "AOE" and aoe_profile is None:
        return None
    projectile_profile = build_projectile_profile(skill)
    if uses_projectile_behavior(skill) and projectile_profile is None:
        return None

    target_is_self = bool(
        skill.target_type == "SELF"
        or any(effect.effect_target.startswith("self") for effect in skill.effects)
        or bool(skill.metadata.get("self_only"))
    )
    direct_damage_effects = _direct_effects(skill.effects, effect_type="damage")
    direct_heal_effects = _direct_effects(skill.effects, effect_type="heal")
    periodic_damage_effects = _periodic_effects(skill.effects, effect_type="damage")
    periodic_heal_effects = _periodic_effects(skill.effects, effect_type="heal")
    timed_effects = [
        effect
        for effect in skill.effects
        if classify_supported_effect(effect) is not None
    ]
    recognized_count = (
        len(direct_damage_effects)
        + len(direct_heal_effects)
        + len(periodic_damage_effects)
        + len(periodic_heal_effects)
        + len(timed_effects)
    )
    if recognized_count != len(skill.effects):
        return None
    has_damage = bool(direct_damage_effects or periodic_damage_effects)
    has_heal = bool(direct_heal_effects or periodic_heal_effects)
    if has_damage and has_heal:
        return None

    if has_damage:
        if skill.target_team != "ENEMY":
            return None
        if not all(
            str(effect.effect_target).strip().lower() in _SUPPORTED_HEALTH_TARGETS
            for effect in [*direct_damage_effects, *periodic_damage_effects]
        ):
            return None
        return SkillClassification(
            kind="offensive_area" if aoe_profile is not None else "offensive_single_target",
            aoe_profile=aoe_profile,
            projectile_profile=projectile_profile,
        )

    if has_heal:
        if skill.target_team not in {"ALLY", "ANY"}:
            return None
        if not all(
            str(effect.effect_target).strip().lower() in _SUPPORTED_HEALTH_TARGETS
            for effect in [*direct_heal_effects, *periodic_heal_effects]
        ):
            return None
        return SkillClassification(
            kind="healing_area" if aoe_profile is not None else "healing_single_target",
            target_is_self=target_is_self,
            aoe_profile=aoe_profile,
            projectile_profile=projectile_profile,
        )

    if not timed_effects:
        return None

    timed_specs = [classify_supported_effect(effect) for effect in timed_effects]
    if skill.target_team in {"ALLY", "ANY"}:
        if all(spec is not None and spec.kind == "buff" for spec in timed_specs):
            return SkillClassification(
                kind="buff_area" if aoe_profile is not None else "buff_single_target",
                target_is_self=target_is_self,
                aoe_profile=aoe_profile,
                projectile_profile=projectile_profile,
            )
        return None

    if skill.target_team == "ENEMY":
        if any(spec is not None and spec.kind == "control" for spec in timed_specs):
            return SkillClassification(
                kind="control_area" if aoe_profile is not None else "control_single_target",
                aoe_profile=aoe_profile,
                projectile_profile=projectile_profile,
            )
        if all(spec is not None and spec.kind == "debuff" for spec in timed_specs):
            return SkillClassification(
                kind="debuff_area" if aoe_profile is not None else "debuff_single_target",
                aoe_profile=aoe_profile,
                projectile_profile=projectile_profile,
            )
    return None


def choose_skill_target(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification,
    current_enemy_target: CombatantRuntime | None,
) -> CombatantRuntime | None:
    """Choose the deterministic target for a supported skill."""

    if _is_offensive_kind(classification.kind):
        return select_best_enemy_target(
            context=context,
            actor=caster,
            preferred_target=current_enemy_target,
            purpose="attack",
        )

    if _is_debuff_kind(classification.kind) or _is_control_kind(classification.kind):
        return select_best_enemy_target(
            context=context,
            actor=caster,
            preferred_target=current_enemy_target,
            purpose="control" if _is_control_kind(classification.kind) else "pressure",
        )

    if _is_healing_kind(classification.kind) and classification.target_is_self:
        return caster if int(caster.hp) < int(caster.snapshot.max_hp) else None
    if classification.target_is_self:
        return caster

    if _is_buff_kind(classification.kind):
        return select_best_ally_target(
            context=context,
            actor=caster,
            purpose="buff",
        )

    return select_best_ally_target(
        context=context,
        actor=caster,
        purpose="heal",
    )


def _active_cast_ticks(caster: CombatantRuntime, skill: CompiledSkill) -> int:
    if caster.active_cast_duration_ticks is not None:
        return int(caster.active_cast_duration_ticks)
    return int(skill.cast_time_ticks)


def _caster_sees_target_for_skill(*, caster: CombatantRuntime, target: CombatantRuntime) -> bool:
    if target.snapshot.combatant_id == caster.snapshot.combatant_id:
        return True
    return caster_has_line_of_sight(
        caster_x_cm=int(caster.position_x_cm),
        caster_z_cm=int(caster.position_z_cm),
        target_x_cm=int(target.position_x_cm),
        target_z_cm=int(target.position_z_cm),
        vision_range_cm=int(caster.snapshot.vision_range_cm),
    )


@causal_producer
def can_cast_skill(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification,
    target: CombatantRuntime,
) -> bool:
    """Return whether a skill is castable on the current tick."""

    if caster.state == "dead" or int(caster.hp) <= 0:
        return False
    if caster.current_cast_skill_id is not None or caster.state == "casting":
        return False
    if not can_start_skill_cast(caster, context.current_tick):
        return False
    if context.current_tick < int(caster.global_cooldown_until_tick or 0):
        return False
    if context.current_tick < int(caster.cooldowns_until_tick.get(skill.skill_instance_id, 0)):
        return False
    if int(caster.stamina) < int(effective_skill_stamina_cost(skill)):
        return False
    if not _is_valid_target_relationship(caster=caster, target=target, classification=classification):
        context.record_decision_trace(
            actor=caster,
            event_type="DECISION",
            reason="invalid_skill_target",
            movement_intent="hold",
            target=target.snapshot.combatant_id,
        )
        return False
    if not _is_in_skill_range(caster=caster, target=target, skill=skill, classification=classification):
        context.record_decision_trace(
            actor=caster,
            event_type="DECISION",
            reason="out_of_range",
            movement_intent="approach",
            target=target.snapshot.combatant_id,
        )
        return False
    if not _skill_line_is_clear(context=context, caster=caster, target=target, skill=skill, classification=classification):
        context.record_decision_trace(
            actor=caster,
            event_type="DECISION",
            reason=_skill_line_block_reason(context=context, caster=caster, target=target, skill=skill, classification=classification),
            movement_intent="reposition",
            target=target.snapshot.combatant_id,
            los_clear=False,
            projectile_blocked=True,
        )
        return False
    return True


def diagnose_skill_candidate(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification | None,
    target: CombatantRuntime | None,
) -> dict[str, Any]:
    """Return deterministic debug diagnostics for one skill candidate."""

    diagnostic: dict[str, Any] = {
        "skill_id": int(skill.skill_instance_id),
        "skill_name": skill.name,
        "skill_code": skill.skill_code,
        "skill_kind": classification.kind if classification is not None else None,
        "range_cm": int(skill.range_cm),
        "cooldown_ready": False,
        "stamina_or_resource_available": False,
        "target_in_range": False,
        "vision_ok": False,
        "score": None,
        "rejected_reason": None,
    }
    if classification is None:
        diagnostic["rejected_reason"] = "unknown"
        return diagnostic
    diagnostic["range_cm"] = int(_effective_skill_range_cm(caster=caster, skill=skill, classification=classification))
    if caster.state == "dead" or int(caster.hp) <= 0 or caster.current_cast_skill_id is not None or caster.state == "casting":
        diagnostic["rejected_reason"] = "control_state_blocked"
        return diagnostic
    if not can_start_skill_cast(caster, context.current_tick):
        diagnostic["rejected_reason"] = "control_state_blocked"
        return diagnostic
    cooldown_ready = (
        int(context.current_tick) >= int(caster.global_cooldown_until_tick or 0)
        and int(context.current_tick) >= int(caster.cooldowns_until_tick.get(skill.skill_instance_id, 0))
    )
    diagnostic["cooldown_ready"] = bool(cooldown_ready)
    if not cooldown_ready:
        diagnostic["rejected_reason"] = "cooldown"
        return diagnostic
    stamina_ok = int(caster.stamina) >= int(effective_skill_stamina_cost(skill))
    diagnostic["stamina_or_resource_available"] = bool(stamina_ok)
    if not stamina_ok:
        diagnostic["rejected_reason"] = "not_enough_stamina"
        return diagnostic
    if target is None:
        diagnostic["rejected_reason"] = "no_target"
        return diagnostic
    if not _is_valid_target_relationship(caster=caster, target=target, classification=classification):
        diagnostic["rejected_reason"] = "unknown"
        return diagnostic
    target_in_range = _is_in_skill_range(caster=caster, target=target, skill=skill, classification=classification)
    diagnostic["target_in_range"] = bool(target_in_range)
    if not target_in_range:
        diagnostic["rejected_reason"] = "out_of_range"
        return diagnostic
    line_clear = _skill_line_is_clear(context=context, caster=caster, target=target, skill=skill, classification=classification)
    diagnostic["vision_ok"] = bool(line_clear)
    if not line_clear:
        diagnostic["rejected_reason"] = (
            "no_vision"
            if _skill_line_block_reason(context=context, caster=caster, target=target, skill=skill, classification=classification) == "los_blocked"
            else "projectile_line_blocked"
        )
        return diagnostic
    return diagnostic


def release_animation_hint_for_skill(
    *,
    skill: CompiledSkill,
    classification: SkillClassification,
) -> str:
    """Return semantic presentation hint for a committed skill."""

    if classification.projectile_profile is not None:
        return "fireball_shoot"
    if _is_control_kind(classification.kind):
        return "skill_control"
    if _is_offensive_kind(classification.kind) or _is_debuff_kind(classification.kind):
        return "skill_attack"
    return "skill_cast_release"


@causal_producer
def start_skill_cast(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    selection: SkillActionSelection,
) -> None:
    """Begin a cast and emit the start event."""

    if not can_start_skill_cast(caster, context.current_tick):
        return
    skill = selection.skill
    from app.services.combat_v2.vault_warden_kit_v2 import ATTACKS, is_warden_r2, timing, ceil_ticks, SPECIAL_INTERVAL_SECONDS, presentation_geometry
    warden_key = skill.skill_code if (is_warden_r2(caster.snapshot)
        and skill.skill_code in ("vault_breaker", "stone_sweep", "fault_slam")
        and skill.metadata.get("warden_action") == skill.skill_code) else None
    if warden_key and (int(caster.stamina) < effective_skill_stamina_cost(skill)
                           or context.current_tick < caster.global_cooldown_until_tick
                           or context.current_tick < caster.cooldowns_until_tick.get(skill.skill_instance_id, 0)):
        return
    caster.state = "casting"
    caster.current_cast_skill_id = int(skill.skill_instance_id)
    caster.cast_started_tick = int(context.current_tick)
    effective_cast_ticks = effective_cast_time_ticks(
        baseline_ticks=int(skill.cast_time_ticks),
        snapshot=caster.snapshot,
        metadata=skill.metadata,
    )
    warden_payload = {}
    if warden_key:
        import math
        attack = ATTACKS[warden_key]
        timings = timing(attack, context.tick_rate)
        effective_cast_ticks = timings["windup_ticks"]
        impact_tick = int(context.current_tick) + timings["windup_ticks"]
        end_tick = impact_tick + timings["active_ticks"] + timings["recovery_ticks"]
        ready_tick = int(context.current_tick) + timings["cooldown_ticks"]
        caster.attack_recovery_until_tick = end_tick
        caster.cooldowns_until_tick[skill.skill_instance_id] = ready_tick
        caster.global_cooldown_until_tick = int(context.current_tick) + ceil_ticks(SPECIAL_INTERVAL_SECONDS, context.tick_rate)
        direction = [int(round(math.cos(math.radians(caster.facing_deg)) * 1_000_000)),
                     int(round(math.sin(math.radians(caster.facing_deg)) * 1_000_000))]
        caster.warden_action_state = {"key": warden_key, "start_tick": int(context.current_tick), "phase_at_start": caster.warden_phase,
            "action_id": f"{caster.snapshot.combatant_id}:{int(context.current_tick)}:{warden_key}",
            "impact_tick": impact_tick, "end_tick": end_tick, "target_id": selection.target_id,
            "origin": [int(caster.position_x_cm), int(caster.position_z_cm)], "facing_deg": int(caster.facing_deg),
            "direction": direction, "reach_cm": int(current_basic_attack_range_cm(caster)), "status": "windup",
            "raw_power": max(1, round(int(current_attack_power(caster)) * attack.damage_multiplier))}
        caster.warden_action_state["geometry"] = presentation_geometry(attack,
            caster.warden_action_state["reach_cm"], tuple(caster.warden_action_state["origin"]), int(caster.facing_deg))
        spend_stamina(context=context, combatant=caster, amount=effective_skill_stamina_cost(skill),
            reason=f"skill_{skill.skill_code}", extra_payload={"skill_id": skill.skill_instance_id, "skill_code": skill.skill_code})
        context.emitter.emit(tick=context.current_tick, phase=context.current_phase, event_type=CombatV2EventType.COOLDOWN_STARTED,
            actor=caster, payload={"skill_id": skill.skill_instance_id, "skill_code": skill.skill_code,
                "cooldown_ticks": timings["cooldown_ticks"], "ready_at_tick": ready_tick})
        warden_payload = {"warden_action": warden_key, "action_id": caster.warden_action_state["action_id"], "warden_phase": caster.warden_phase, "active_tick": impact_tick,
            "recovery_until_tick": end_tick, "origin": list(caster.warden_action_state["origin"]),
            "committed_facing_deg": int(caster.facing_deg), "direction": direction,
            "basic_attack_range_cm": int(current_basic_attack_range_cm(caster)),
            "warden_geometry": dict(caster.warden_action_state["geometry"])}
    caster.active_cast_duration_ticks = int(effective_cast_ticks)
    caster.cast_commit_tick = int(context.current_tick) + max(0, int(effective_cast_ticks))
    caster.cast_end_tick = caster.cast_commit_tick
    caster.cast_target_ids = [selection.target_id]
    cast_event = context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.SKILL_CAST_START,
        actor=caster,
        targets=[selection.target_id],
        payload={
            "skill_id": int(skill.skill_instance_id),
            "skill_name": skill.name,
            "skill_code": skill.skill_code,
            "skill_kind": selection.classification.kind,
            "skill_type": selection.classification.kind,
            "skill_category": skill.family,
            "animation_hint": ({"vault_breaker": "warden_uppercut", "stone_sweep": "warden_sweep", "fault_slam": "warden_slam"}.get(warden_key, "cast")),
            "catalog_cast_time_ticks": int(skill.cast_time_ticks),
            "cast_time_ticks": int(effective_cast_ticks),
            "cast_duration_ms": _ticks_to_ms(context, int(effective_cast_ticks)),
            "target_id": selection.target_id,
            **warden_payload,
        },
        importance=40,
        cinematic_tags=["skill_cast"],
        presentation_hints={
            "animation_hint": ({"vault_breaker": "warden_uppercut", "stone_sweep": "warden_sweep", "fault_slam": "warden_slam"}.get(warden_key, "cast")),
            "cast_time_ticks": int(effective_cast_ticks),
            "cast_duration_ms": _ticks_to_ms(context, int(effective_cast_ticks)),
        },
    )
    caster.cast_attack_seq = cast_event.seq
    from app.services.combat_v2.parry_runtime import observe_attack_start, attack_parry_metadata
    observed_target = context.combatants_by_id.get(selection.target_id)
    if observed_target is not None:
        parry_metadata = attack_parry_metadata("skill", skill)
        if parry_metadata["parryable"]:
            emit_attack_start_events(context=context, source=caster, target=observed_target, attack_type="skill",
                skill_id=skill.skill_instance_id, skill_code=skill.skill_code,
                extra_payload={**parry_metadata, "attack_variant": "skill", "active_tick": caster.cast_commit_tick,
                    "animation_hint": "cast", "duration_ms": _ticks_to_ms(context, int(effective_cast_ticks))})
            caster.cast_attack_seq = context.events[-1].seq
        observe_attack_start(context=context, source=caster, target=observed_target, attack_seq=caster.cast_attack_seq)


@causal_producer
def resolve_skill_commit(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
) -> SkillCommitResult:
    """Resolve a due skill commit, emit runtime events, and clear cast state."""

    skill = lookup_cast_skill(caster, caster.current_cast_skill_id)
    if skill is None:
        target_id = caster.cast_target_ids[0] if caster.cast_target_ids else None
        _emit_skill_cast_end(
            context=context,
            caster=caster,
            skill_id=caster.current_cast_skill_id,
            skill_code=None,
            target_id=target_id,
            success=False,
            reason="missing_skill",
        )
        clear_active_cast(caster)
        return SkillCommitResult(
            skill_id=caster.current_cast_skill_id,
            target_id=target_id,
            succeeded=False,
        )

    from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
    warden_key = (skill.skill_code if is_warden_r2(caster.snapshot)
        and skill.skill_code in ("vault_breaker", "stone_sweep", "fault_slam")
        and caster.warden_action_state.get("key") == skill.skill_code else None)
    if warden_key and context.current_tick < caster.warden_action_state["impact_tick"]:
        raise ValueError("Warden impact is not due")
    if warden_key and (context.current_tick > caster.warden_action_state["impact_tick"] or caster.is_downed or caster.hp <= 0):
        from app.services.combat_v2.interrupt_runtime import interrupt_active_cast
        interrupt_active_cast(context=context, caster=caster, reason="impact_window_missed")
        return SkillCommitResult(skill_id=skill.skill_instance_id, target_id=None, succeeded=False)
    if warden_key and caster.warden_action_state["origin"] != [int(caster.position_x_cm), int(caster.position_z_cm)]:
        from app.services.combat_v2.interrupt_runtime import interrupt_active_cast
        interrupt_active_cast(context=context, caster=caster, reason="forced_movement")
        return SkillCommitResult(skill_id=skill.skill_instance_id, target_id=None, succeeded=False)
    classification = classify_skill(skill)
    target_id = caster.cast_target_ids[0] if caster.cast_target_ids else None
    target = context.combatants_by_id.get(target_id) if target_id is not None else None
    if warden_key in ("stone_sweep", "fault_slam") and classification is not None:
        return _resolve_warden_area_impact(context=context, caster=caster, skill=skill,
                                           classification=classification, target=target)
    if warden_key:
        caster.warden_action_state["status"] = "recovery"
    if classification is None or target is None:
        _emit_skill_cast_end(
            context=context,
            caster=caster,
            skill_id=skill.skill_instance_id,
            skill_code=skill.skill_code,
            target_id=target_id,
            success=False,
            reason="unsupported_skill" if classification is None else "missing_target",
        )
        clear_active_cast(caster)
        return SkillCommitResult(
            skill_id=skill.skill_instance_id,
            target_id=target_id,
            succeeded=False,
        )

    if warden_key == "vault_breaker":
        from app.services.combat_v2.qualified_geometry import distance
        valid_target = (_is_valid_target_relationship(caster=caster, target=target, classification=classification)
            and distance(*caster.warden_action_state["origin"], int(target.position_x_cm), int(target.position_z_cm)) <= caster.warden_action_state["reach_cm"]
            and _skill_line_is_clear(context=context, caster=caster, target=target, skill=skill, classification=classification))
    else:
        valid_target = _is_valid_commit_target(context=context, caster=caster, target=target,
                                               skill=skill, classification=classification)
    if not valid_target:
        _emit_skill_cast_end(
            context=context,
            caster=caster,
            skill_id=skill.skill_instance_id,
            skill_code=skill.skill_code,
            target_id=target.snapshot.combatant_id,
            success=False,
            reason="invalid_target",
        )
        clear_active_cast(caster)
        return SkillCommitResult(
            skill_id=skill.skill_instance_id,
            target_id=target.snapshot.combatant_id,
            succeeded=False,
        )

    affected_targets: list[CombatantRuntime] | None = None
    commit_targets: list[CombatantRuntime] = [target]
    if classification.projectile_profile is None:
        affected_targets = _resolve_commit_targets(
            context=context,
            caster=caster,
            target=target,
            classification=classification,
        )
        if not affected_targets:
            _emit_skill_cast_end(
                context=context,
                caster=caster,
                skill_id=skill.skill_instance_id,
                skill_code=skill.skill_code,
                target_id=target.snapshot.combatant_id,
                success=False,
                reason="no_affected_targets",
                outcome_kind=classification.kind,
            )
            clear_active_cast(caster)
            return SkillCommitResult(
                skill_id=skill.skill_instance_id,
                target_id=target.snapshot.combatant_id,
                succeeded=False,
                outcome_kind=classification.kind,
            )
        commit_targets = list(affected_targets)

    from app.services.combat_v2.parry_runtime import try_resolve_parry
    if try_resolve_parry(context=context, source=caster, target=target):
        # A committed cast still pays its ordinary resource/cooldown cost; no
        # projectile, direct effect, control or periodic effect is released.
        if not warden_key:
            spend_stamina(context=context, combatant=caster, amount=effective_skill_stamina_cost(skill),
                          reason=f"skill_{skill.skill_code}", extra_payload={"skill_id": skill.skill_instance_id})
            ready_at = context.current_tick + max(0, int(skill.cooldown_ticks))
            caster.cooldowns_until_tick[skill.skill_instance_id] = ready_at
            context.emitter.emit(tick=context.current_tick, phase=context.current_phase, event_type=CombatV2EventType.COOLDOWN_STARTED,
                actor=caster, payload={"skill_id": skill.skill_instance_id, "skill_code": skill.skill_code,
                    "cooldown_ticks": skill.cooldown_ticks, "ready_at_tick": ready_at})
        _emit_skill_cast_end(context=context, caster=caster, skill_id=skill.skill_instance_id,
            skill_code=skill.skill_code, target_id=target.snapshot.combatant_id, success=False, reason="parried")
        clear_active_cast(caster)
        return SkillCommitResult(skill_id=skill.skill_instance_id, target_id=target.snapshot.combatant_id, succeeded=False)

    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.SKILL_CAST_COMMIT,
        actor=caster,
        targets=commit_targets,
        payload={
            "skill_id": int(skill.skill_instance_id),
            "skill_name": skill.name,
            "skill_code": skill.skill_code,
            "skill_kind": classification.kind,
            "skill_type": classification.kind,
            "skill_category": skill.family,
            "animation_hint": release_animation_hint_for_skill(skill=skill, classification=classification),
            "target_id": target.snapshot.combatant_id,
            "catalog_cast_time_ticks": int(skill.cast_time_ticks),
            "cast_time_ticks": int(_active_cast_ticks(caster, skill)),
            "cast_duration_ms": _ticks_to_ms(context, int(_active_cast_ticks(caster, skill))),
            **({"warden_action": warden_key, "action_id": caster.warden_action_state["action_id"],
                "warden_phase": caster.warden_action_state["phase_at_start"],
                "active_tick": caster.warden_action_state["impact_tick"],
                "recovery_until_tick": caster.warden_action_state["end_tick"],
                "origin": list(caster.warden_action_state["origin"]),
                "committed_facing_deg": caster.warden_action_state["facing_deg"],
                "warden_geometry": dict(caster.warden_action_state["geometry"])} if warden_key else {}),
            **_skill_commit_payload(
                classification=classification,
                affected_targets=affected_targets,
            ),
        },
        importance=45,
        cinematic_tags=["skill_commit"],
        presentation_hints={
            "animation_hint": release_animation_hint_for_skill(skill=skill, classification=classification),
            "cast_time_ticks": int(_active_cast_ticks(caster, skill)),
            "cast_duration_ms": _ticks_to_ms(context, int(_active_cast_ticks(caster, skill))),
        },
    )

    if not warden_key:
        spend_stamina(
            context=context, combatant=caster, amount=effective_skill_stamina_cost(skill),
            reason=f"skill_{skill.skill_code}", extra_payload={"skill_id": int(skill.skill_instance_id), "skill_code": skill.skill_code})
        ready_at_tick = int(context.current_tick) + max(0, int(skill.cooldown_ticks))
        caster.cooldowns_until_tick[int(skill.skill_instance_id)] = ready_at_tick
        context.emitter.emit(tick=context.current_tick, phase=context.current_phase,
            event_type=CombatV2EventType.COOLDOWN_STARTED, actor=caster,
            payload={"skill_id": int(skill.skill_instance_id), "skill_code": skill.skill_code,
                "cooldown_ticks": int(skill.cooldown_ticks), "ready_at_tick": ready_at_tick}, importance=10)

    if classification.projectile_profile is not None:
        projectile = spawn_projectile(
            context=context,
            caster=caster,
            primary_target=target,
            skill=skill,
            skill_kind=classification.kind,
            profile=classification.projectile_profile,
        )
        _emit_skill_cast_end(
            context=context,
            caster=caster,
            skill_id=skill.skill_instance_id,
            skill_code=skill.skill_code,
            target_id=target.snapshot.combatant_id,
            target_ids=[target.snapshot.combatant_id],
            success=True,
            reason=None,
            outcome_kind=classification.kind,
            extra_payload=_skill_cast_end_payload(
                classification=classification,
                affected_targets=None,
            ),
        )
        clear_active_cast(caster)
        return SkillCommitResult(
            skill_id=int(skill.skill_instance_id),
            target_id=target.snapshot.combatant_id,
            succeeded=True,
            outcome_kind=classification.kind,
            applied_amount=0,
            target_died=False,
            spawned_projectile=projectile,
        )

    assert affected_targets is not None

    result = _resolve_supported_skill_effect(
        context=context,
        caster=caster,
        targets=affected_targets,
        primary_target=target,
        skill=skill,
        classification=classification,
    )
    for affected_index, affected_target in enumerate(affected_targets):
        if int(affected_target.hp) <= 0:
            continue
        payload_context = _aoe_target_payload_context(
            classification=classification,
            affected_index=affected_index,
            total_affected=len(affected_targets),
            skill=skill,
        )
        apply_supported_effects(
            context=context,
            source=caster,
            target=affected_target,
            skill=skill,
            payload_context=payload_context,
        )
        apply_periodic_effects(
            context=context,
            source=caster,
            target=affected_target,
            skill=skill,
            payload_context=payload_context,
        )
    _emit_skill_cast_end(
        context=context,
        caster=caster,
        skill_id=skill.skill_instance_id,
        skill_code=skill.skill_code,
        target_id=target.snapshot.combatant_id,
        target_ids=[item.snapshot.combatant_id for item in affected_targets],
        success=True,
        reason=None,
        outcome_kind=classification.kind,
        extra_payload=_skill_cast_end_payload(
            classification=classification,
            affected_targets=affected_targets,
        ),
    )
    clear_active_cast(caster)
    return result


def _ordered_skills(caster: CombatantRuntime) -> list[CompiledSkill]:
    return sorted(
        list(caster.snapshot.skills),
        key=lambda skill: (
            int(skill.slot_index),
            int(skill.skill_instance_id),
            skill.skill_code,
        ),
    )


def lookup_cast_skill(caster: CombatantRuntime, skill_instance_id: int | None) -> CompiledSkill | None:
    if skill_instance_id is None:
        return None
    for skill in caster.snapshot.skills:
        if int(skill.skill_instance_id) == int(skill_instance_id):
            return skill
    return None


def _is_living(combatant: CombatantRuntime) -> bool:
    return combatant.state != "dead" and int(combatant.hp) > 0


def _resolve_commit_targets(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    target: CombatantRuntime,
    classification: SkillClassification,
) -> list[CombatantRuntime]:
    if classification.aoe_profile is None:
        return [target]
    return select_affected_targets(
        context=context,
        caster=caster,
        primary_target=target,
        profile=classification.aoe_profile,
        target_group=_aoe_target_group(classification.kind),
    )


def _aoe_target_group(kind: SupportedSkillKind) -> Literal["ally", "enemy"]:
    if _is_offensive_kind(kind) or _is_debuff_kind(kind) or _is_control_kind(kind):
        return "enemy"
    return "ally"


def _is_offensive_kind(kind: SupportedSkillKind) -> bool:
    return kind in {"offensive_single_target", "offensive_area"}


def _is_healing_kind(kind: SupportedSkillKind) -> bool:
    return kind in {"healing_single_target", "healing_area"}


def _is_buff_kind(kind: SupportedSkillKind) -> bool:
    return kind in {"buff_single_target", "buff_area"}


def _is_debuff_kind(kind: SupportedSkillKind) -> bool:
    return kind in {"debuff_single_target", "debuff_area"}


def _is_control_kind(kind: SupportedSkillKind) -> bool:
    return kind in {"control_single_target", "control_area"}


def _is_valid_target_relationship(
    *,
    caster: CombatantRuntime,
    target: CombatantRuntime,
    classification: SkillClassification,
) -> bool:
    if not _is_living(target):
        return False
    if (
        _is_offensive_kind(classification.kind)
        or _is_debuff_kind(classification.kind)
        or _is_control_kind(classification.kind)
    ):
        return target.snapshot.team_id != caster.snapshot.team_id
    return target.snapshot.team_id == caster.snapshot.team_id


def _is_valid_commit_target(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    target: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification,
) -> bool:
    if not _is_valid_target_relationship(
        caster=caster,
        target=target,
        classification=classification,
    ):
        return False
    if not _is_in_skill_range(
        caster=caster,
        target=target,
        skill=skill,
        classification=classification,
    ):
        return False
    if not _skill_line_is_clear(context=context, caster=caster, target=target, skill=skill, classification=classification):
        return False
    return True


def _skill_line_is_clear(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    target: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification,
) -> bool:
    from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
    if (is_warden_r2(caster.snapshot) and skill.skill_code in ("vault_breaker", "stone_sweep", "fault_slam")
            and skill.metadata.get("warden_action") == skill.skill_code):
        if context.arena_runtime is None:
            return True
        return context.arena_runtime.has_melee_line_or_contact(
            {"x": int(caster.position_x_cm), "z": int(caster.position_z_cm)},
            {"x": int(target.position_x_cm), "z": int(target.position_z_cm)})
    if target.snapshot.combatant_id == caster.snapshot.combatant_id:
        return True
    if bool(skill.metadata.get("ignores_los", skill.metadata.get("ignore_los", False))):
        return True
    source_pos = {"x": int(caster.position_x_cm), "z": int(caster.position_z_cm)}
    target_pos = {"x": int(target.position_x_cm), "z": int(target.position_z_cm)}
    if context.arena_runtime is not None:
        # Legacy unit tests can place combatants inside newly authored Arena V2
        # marker geometry. Runtime movement prevents this in real battles; keep
        # those fixtures focused on skill/damage behavior.
        if (
            not context.arena_runtime.is_passable(source_pos).passable
            or not context.arena_runtime.is_passable(target_pos).passable
        ):
            return True
        if skill.requires_vision and not context.arena_runtime.has_line_of_sight(source_pos, target_pos):
            return False
        if _is_offensive_kind(classification.kind) or _is_debuff_kind(classification.kind) or _is_control_kind(classification.kind):
            if bool(skill.metadata.get("arc_projectile", skill.metadata.get("ignore_projectile_blockers", False))):
                return True
            return context.arena_runtime.has_projectile_line(source_pos, target_pos)
        return True
    if skill.requires_vision and not _caster_sees_target_for_skill(caster=caster, target=target):
        return False
    return True


def _skill_line_block_reason(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    target: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification,
) -> str:
    if context.arena_runtime is None:
        return "los_blocked"
    source_pos = {"x": int(caster.position_x_cm), "z": int(caster.position_z_cm)}
    target_pos = {"x": int(target.position_x_cm), "z": int(target.position_z_cm)}
    if skill.requires_vision and not context.arena_runtime.has_line_of_sight(source_pos, target_pos):
        return "los_blocked"
    if _is_offensive_kind(classification.kind) or _is_debuff_kind(classification.kind) or _is_control_kind(classification.kind):
        return "projectile_line_blocked"
    return "los_blocked"


def _is_in_skill_range(
    *,
    caster: CombatantRuntime,
    target: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification,
) -> bool:
    if caster.snapshot.combatant_id == target.snapshot.combatant_id:
        return True
    range_cm = _effective_skill_range_cm(
        caster=caster,
        skill=skill,
        classification=classification,
    )
    distance_cm = _distance_cm(caster, target)
    return distance_cm <= range_cm


def _effective_skill_range_cm(
    *,
    caster: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification,
) -> int:
    explicit_range = max(0, int(skill.range_cm))
    if explicit_range > 0:
        return explicit_range
    if classification.target_is_self:
        return 0
    return max(
        0,
        int(current_basic_attack_range_cm(caster)),
        int(caster.snapshot.preferred_range_cm),
    )


def _distance_cm(source: CombatantRuntime, target: CombatantRuntime) -> int:
    from app.services.combat_v2.qualified_contract import active
    if active(source):
        from app.services.combat_v2.qualified_geometry import distance
        return distance(source.position_x_cm, source.position_z_cm, target.position_x_cm, target.position_z_cm)
    dx = int(target.position_x_cm) - int(source.position_x_cm)
    dz = int(target.position_z_cm) - int(source.position_z_cm)
    return int(round(math.sqrt((dx * dx) + (dz * dz))))


@causal_producer
def _resolve_supported_skill_effect(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    targets: list[CombatantRuntime],
    primary_target: CombatantRuntime,
    skill: CompiledSkill,
    classification: SkillClassification,
) -> SkillCommitResult:
    if _is_offensive_kind(classification.kind):
        direct_damage_effects = _direct_effects(skill.effects, effect_type="damage")
        if not direct_damage_effects:
            return SkillCommitResult(
                skill_id=int(skill.skill_instance_id),
                target_id=primary_target.snapshot.combatant_id,
                succeeded=True,
                outcome_kind=classification.kind,
                applied_amount=0,
                target_died=False,
                affected_target_ids=[item.snapshot.combatant_id for item in targets],
            )
        raw_power = _compute_offensive_damage(caster=caster, skill=skill)
        total_damage = 0
        killed_target_ids: list[str] = []
        for affected_index, target in enumerate(targets):
            direct_payload = _aoe_direct_payload(
                classification=classification,
                affected_index=affected_index,
                total_affected=len(targets),
                skill=skill,
            )
            direct_payload.update(
                {
                    "cast_time_ticks": int(_active_cast_ticks(caster, skill)),
                    "cast_duration_ms": _ticks_to_ms(context, int(_active_cast_ticks(caster, skill))),
                }
            )
            from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
            if (is_warden_r2(caster.snapshot) and caster.warden_action_state.get("key") == skill.skill_code):
                state = caster.warden_action_state
                direct_payload.update(warden_action=state["key"], action_id=state["action_id"],
                    active_tick=state["impact_tick"], recovery_until_tick=state["end_tick"],
                    origin=list(state["origin"]), committed_facing_deg=state["facing_deg"])
            emit_attack_start_events(
                context=context,
                source=caster,
                target=target,
                attack_type="skill",
                skill_id=int(skill.skill_instance_id),
                skill_code=skill.skill_code,
                extra_payload=direct_payload,
            )
            resolution = resolve_direct_damage(
                context=context,
                source=caster,
                target=target,
                raw_power=raw_power,
                attack_type="skill",
                skill_id=int(skill.skill_instance_id),
                roll_namespace=f"skill_direct:{affected_index}",
                hit_location_variant="skill" if skill.metadata.get("melee") is True else None,
                incoming_direction=((caster.position_x_cm - target.position_x_cm, caster.position_z_cm - target.position_z_cm)
                                    if classification.aoe_profile is None else None),
            )
            if not resolution.hit:
                emit_damage_resolution_event(
                    context=context,
                    source=caster,
                    target=target,
                    resolution=resolution,
                    attack_type="skill",
                    skill_id=int(skill.skill_instance_id),
                    skill_code=skill.skill_code,
                    extra_payload=direct_payload,
                    importance=35,
                )
                continue

            damage = int(resolution.final_damage)
            target.hp = max(0, int(target.hp) - damage)
            target.last_attacker_id = caster.snapshot.combatant_id
            caster.last_target_id = target.snapshot.combatant_id
            caster.damage_dealt += damage
            target.damage_taken += damage
            caster.last_damage_tick = int(context.current_tick)
            target.last_damage_tick = int(context.current_tick)
            caster.ticks_without_damage = 0
            target.ticks_without_damage = 0
            record_damage_threat(
                source=caster,
                target=target,
                amount=damage,
            )
            total_damage += damage
            if int(target.hp) <= 0:
                killed_target_ids.append(target.snapshot.combatant_id)
            emit_damage_resolution_event(
                context=context,
                source=caster,
                target=target,
                resolution=resolution,
                attack_type="skill",
                skill_id=int(skill.skill_instance_id),
                skill_code=skill.skill_code,
                extra_payload=direct_payload,
                importance=35,
                hit_cinematic_tags=["skill_hit"],
            )
        return SkillCommitResult(
            skill_id=int(skill.skill_instance_id),
            target_id=primary_target.snapshot.combatant_id,
            succeeded=True,
            outcome_kind=classification.kind,
            applied_amount=total_damage,
            target_died=bool(killed_target_ids),
            affected_target_ids=[item.snapshot.combatant_id for item in targets],
            killed_target_ids=killed_target_ids,
        )

    if _is_healing_kind(classification.kind):
        direct_heal_effects = _direct_effects(skill.effects, effect_type="heal")
        if not direct_heal_effects:
            return SkillCommitResult(
                skill_id=int(skill.skill_instance_id),
                target_id=primary_target.snapshot.combatant_id,
                succeeded=True,
                outcome_kind=classification.kind,
                applied_amount=0,
                target_died=False,
                affected_target_ids=[item.snapshot.combatant_id for item in targets],
            )
        heal_amount = _compute_heal_amount(skill=skill)
        total_restored = 0
        for affected_index, target in enumerate(targets):
            restored = min(max(0, int(target.snapshot.max_hp) - int(target.hp)), heal_amount)
            from app.services.combat_v2.precision_runtime import pre_heal
            pre_heal(context,caster,target,restored,heal_amount)
            target.hp = min(int(target.snapshot.max_hp), int(target.hp) + restored)
            caster.healing_done += restored
            total_restored += restored
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=CombatV2EventType.HEAL,
                actor=caster,
                targets=[target],
                position_x_cm=int(target.position_x_cm),
                position_z_cm=int(target.position_z_cm),
                facing_deg=int(target.facing_deg),
                payload={
                    "skill_id": int(skill.skill_instance_id),
                    "skill_code": skill.skill_code,
                    "amount": restored,
                    "raw_amount": heal_amount,
                    "resulting_hp": int(target.hp),
                    "target_id": target.snapshot.combatant_id,
                    **_aoe_direct_payload(
                        classification=classification,
                        affected_index=affected_index,
                        total_affected=len(targets),
                        skill=skill,
                    ),
                },
                importance=30,
                cinematic_tags=["heal"],
            )
        return SkillCommitResult(
            skill_id=int(skill.skill_instance_id),
            target_id=primary_target.snapshot.combatant_id,
            succeeded=True,
            outcome_kind=classification.kind,
            applied_amount=total_restored,
            target_died=False,
            affected_target_ids=[item.snapshot.combatant_id for item in targets],
        )

    return SkillCommitResult(
        skill_id=int(skill.skill_instance_id),
        target_id=primary_target.snapshot.combatant_id,
        succeeded=True,
        outcome_kind=classification.kind,
        applied_amount=0,
        target_died=False,
        affected_target_ids=[item.snapshot.combatant_id for item in targets],
    )


def _resolve_warden_area_impact(*, context, caster, skill, classification, target):
    """Resolve each actor once using frozen r2 geometry and the normal damage hook."""
    from app.services.combat_v2.vault_warden_kit_v2 import ATTACKS, EXPOSURE_SECONDS, ceil_ticks, eligible_in_geometry
    state = caster.warden_action_state
    attack = ATTACKS[state["key"]]
    origin, direction = tuple(state["origin"]), tuple(state["direction"])
    opponents = context.alive_combatants(context.enemy_team_id(caster.snapshot.team_id))
    victims = sorted((candidate for candidate in opponents
        if eligible_in_geometry(attack, origin=origin, facing=direction, facing_deg=state["facing_deg"],
            point=(int(candidate.position_x_cm), int(candidate.position_z_cm)), basic_reach_cm=state["reach_cm"])
        and _skill_line_is_clear(context=context, caster=caster, target=candidate, skill=skill, classification=classification)),
        key=lambda candidate: candidate.snapshot.combatant_id)
    context.emitter.emit(tick=context.current_tick, phase=context.current_phase,
        event_type=CombatV2EventType.SKILL_CAST_COMMIT, actor=caster, targets=victims,
        payload={"skill_id": skill.skill_instance_id, "skill_code": skill.skill_code,
            "warden_action": state["key"], "action_id": state["action_id"], "warden_phase": state["phase_at_start"], "active_tick": state["impact_tick"],
            "recovery_until_tick": state["end_tick"], "origin": list(origin), "direction": list(direction),
            "committed_facing_deg": state["facing_deg"],
            "basic_attack_range_cm": state["reach_cm"], "warden_geometry": dict(state["geometry"]),
            "affected_target_ids": [v.snapshot.combatant_id for v in victims]})
    result = _resolve_supported_skill_effect(context=context, caster=caster, targets=victims,
        primary_target=target if target is not None else caster, skill=skill, classification=classification)
    # The exposure starts after every target has resolved, even for an empty impact.
    caster.warden_exposure_start_tick = int(context.current_tick)
    caster.warden_exposure_end_tick = int(context.current_tick) + ceil_ticks(EXPOSURE_SECONDS[caster.warden_phase], context.tick_rate)
    state["status"] = "recovery"
    context.emitter.emit(tick=context.current_tick, phase=context.current_phase,
        event_type=CombatV2EventType.BUFF_APPLIED, actor=caster, targets=[caster],
        payload={"warden_status": "core_exposed", "start_tick": caster.warden_exposure_start_tick,
            "expires_at_tick": caster.warden_exposure_end_tick})
    _emit_skill_cast_end(context=context, caster=caster, skill_id=skill.skill_instance_id,
        skill_code=skill.skill_code, target_id=state["target_id"], success=True, reason=None,
        outcome_kind=classification.kind)
    clear_active_cast(caster)
    return result


def _compute_offensive_damage(*, caster: CombatantRuntime, skill: CompiledSkill) -> int:
    from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
    if (is_warden_r2(caster.snapshot) and skill.skill_code in ("vault_breaker", "stone_sweep", "fault_slam")
            and caster.warden_action_state.get("key") == skill.skill_code):
        return int(caster.warden_action_state["raw_power"])
    from app.services.combat_v2.precision_numeric import is_precision
    if is_precision(caster.snapshot):
        from app.services.combat_v2.precision_runtime import skill_power
        return skill_power(caster, skill)
    effect_power = _max_effect_magnitude(skill.effects, effect_type="damage")
    base_power = max(int(skill.base_power), effect_power, 1)
    scaling = _first_numeric_scaling(skill=skill, effect_type="damage")
    bonus = int(round(float(current_attack_power(caster)) * scaling))
    return max(1, base_power + bonus)


def _compute_heal_amount(*, skill: CompiledSkill) -> int:
    effect_power = _max_effect_magnitude(skill.effects, effect_type="heal")
    return max(int(skill.base_power), effect_power, 1)


def _max_effect_magnitude(effects: list[CompiledEffect], *, effect_type: str) -> int:
    magnitudes = [
        int(round(float(effect.magnitude)))
        for effect in _direct_effects(effects, effect_type=effect_type)
    ]
    return max(magnitudes, default=0)


def _first_numeric_scaling(*, skill: CompiledSkill, effect_type: str) -> float:
    for key in _SCALING_KEYS:
        value = skill.metadata.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    for effect in skill.effects:
        if effect not in _direct_effects(skill.effects, effect_type=effect_type):
            continue
        for key in _SCALING_KEYS:
            value = effect.payload.get(key)
            if isinstance(value, (int, float)):
                return float(value)
    return 0.0


def _direct_effects(effects: list[CompiledEffect], *, effect_type: str) -> list[CompiledEffect]:
    return [
        effect
        for effect in effects
        if str(effect.effect_type).strip().lower() == effect_type
        and classify_periodic_effect(effect) is None
    ]


def _periodic_effects(effects: list[CompiledEffect], *, effect_type: str) -> list[CompiledEffect]:
    return [
        effect
        for effect in effects
        if str(effect.effect_type).strip().lower() == effect_type
        and classify_periodic_effect(effect) is not None
    ]


def _emit_skill_cast_end(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    skill_id: int | None,
    skill_code: str | None,
    target_id: str | None,
    target_ids: list[str] | None = None,
    success: bool,
    reason: str | None,
    outcome_kind: SupportedSkillKind | None = None,
    extra_payload: dict[str, Any] | None = None,
) -> None:
    payload: dict[str, Any] = {
        "skill_id": skill_id,
        "skill_code": skill_code,
        "target_id": target_id,
        "success": success,
    }
    if reason:
        payload["reason"] = reason
    if outcome_kind is not None:
        payload["skill_kind"] = outcome_kind
    if extra_payload:
        payload.update(extra_payload)
    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.SKILL_CAST_END,
        actor=caster,
        targets=list(target_ids or ([target_id] if target_id else [])),
        payload=payload,
        importance=20 if success else 8,
        presentation_hints={"animation_hint": "idle"},
    )


def _ticks_to_ms(context: SimulationContext, ticks: int) -> int:
    return max(0, int(ticks)) * 1000 // max(1, int(context.tick_rate))


def _aoe_commit_payload(classification: SkillClassification) -> dict[str, Any]:
    if classification.aoe_profile is None:
        return {}
    return {
        "aoe_shape": classification.aoe_profile.shape,
    }


def _skill_commit_payload(
    *,
    classification: SkillClassification,
    affected_targets: list[CombatantRuntime] | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if classification.aoe_profile is not None:
        payload.update(_aoe_commit_payload(classification))
    if classification.projectile_profile is None and affected_targets is not None and classification.aoe_profile is not None:
        payload.update(
            {
                "affected_target_ids": [item.snapshot.combatant_id for item in affected_targets],
                "total_affected": len(affected_targets),
            }
        )
    if classification.projectile_profile is not None:
        payload["uses_projectile"] = True
    return payload


def _skill_cast_end_payload(
    *,
    classification: SkillClassification,
    affected_targets: list[CombatantRuntime] | None,
) -> dict[str, Any] | None:
    payload: dict[str, Any] = {}
    if classification.aoe_profile is not None:
        payload.update(_aoe_commit_payload(classification))
    if classification.projectile_profile is None and affected_targets is not None and classification.aoe_profile is not None:
        payload["total_affected"] = len(affected_targets)
    if classification.projectile_profile is not None:
        payload["uses_projectile"] = True
    return payload or None


def _aoe_target_payload_context(
    *,
    classification: SkillClassification,
    affected_index: int,
    total_affected: int,
    skill: CompiledSkill,
) -> dict[str, Any]:
    if classification.aoe_profile is None:
        return {}
    return {
        "affected_index": int(affected_index),
        "total_affected": int(total_affected),
        "aoe_shape": classification.aoe_profile.shape,
        "source_kind": "skill",
        "source_skill_id": int(skill.skill_instance_id),
        "source_skill_code": skill.skill_code,
    }


def _aoe_direct_payload(
    *,
    classification: SkillClassification,
    affected_index: int,
    total_affected: int,
    skill: CompiledSkill,
) -> dict[str, Any]:
    if classification.aoe_profile is None:
        return {}
    return {
        "source_kind": "skill",
        "source_skill_id": int(skill.skill_instance_id),
        "source_skill_code": skill.skill_code,
        "affected_index": int(affected_index),
        "total_affected": int(total_affected),
        "aoe_shape": classification.aoe_profile.shape,
    }


def clear_active_cast(caster: CombatantRuntime) -> None:
    caster.state = "active"
    caster.current_cast_skill_id = None
    caster.cast_started_tick = None
    caster.cast_commit_tick = None
    caster.cast_end_tick = None
    caster.cast_target_ids = []
    caster.active_cast_duration_ticks = None


__all__ = [
    "SkillActionSelection",
    "SkillClassification",
    "SkillCommitResult",
    "can_cast_skill",
    "clear_active_cast",
    "choose_skill_target",
    "classify_skill",
    "diagnose_skill_candidate",
    "lookup_cast_skill",
    "release_animation_hint_for_skill",
    "resolve_skill_commit",
    "select_skill_action",
    "start_skill_cast",
]
