"""Deterministic Combat V2 projectile spawn and impact helpers."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from app.services.combat_v2.qualified_contract import active as qualified
from app.services.combat_v2 import qualified_geometry as qg
from app.services.combat_v2 import qualified_ai as qa

import math
from dataclasses import dataclass
from typing import Any, Literal

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.aoe_runtime import AoeProfile, build_aoe_profile
from app.services.combat_v2.damage_resolution import (
    emit_attack_start_events,
    emit_damage_resolution_event,
    resolve_direct_damage,
)
from app.services.combat_v2.effect_runtime import (
    apply_supported_effects,
    classify_supported_effect,
    current_attack_power,
)
from app.services.combat_v2.periodic_runtime import (
    apply_periodic_effects,
    classify_periodic_effect,
)
from app.services.combat_v2.runtime_models import (
    CombatantRuntime,
    CompiledEffect,
    CompiledSkill,
    ProjectileImpactAnchor,
    ProjectileRuntime,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stat_coupling import effective_projectile_speed_cm_per_tick
from app.services.combat_v2.threat_runtime import record_damage_threat


ProjectileTargetGroup = Literal["ally", "enemy"]
ProjectileSkillKind = Literal[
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

_SCALING_KEYS = (
    "attack_power_ratio",
    "attack_power_coeff",
    "attack_scaling",
    "power_coeff_attack",
)
_EFFECT_SOURCE_PAYLOAD_KEYS = (
    "source_kind",
    "source_skill_id",
    "source_skill_code",
)


@dataclass(frozen=True, slots=True)
class ProjectileProfile:
    """Normalized supported projectile metadata for Combat V2."""

    speed_cm_per_tick: int
    spawn_offset_cm: int = 0
    impact_anchor: ProjectileImpactAnchor = "target_position"


@dataclass(frozen=True, slots=True)
class ProjectileImpactResult:
    """Deterministic outcome of resolving one projectile impact."""

    projectile_id: str
    source_combatant_id: str
    source_skill_instance_id: int
    target_combatant_id: str
    impact_tick: int
    impact_x_cm: int
    impact_z_cm: int
    affected_target_ids: list[str]
    killed_target_ids: list[str]
    applied_amount: int = 0


def build_projectile_profile(skill: CompiledSkill) -> ProjectileProfile | None:
    """Return normalized projectile metadata or ``None`` when projectile behavior is disabled."""

    if not uses_projectile_behavior(skill):
        return None

    speed_cm_per_tick = _positive_int(skill.metadata.get("projectile_speed_cm_per_tick"))
    if speed_cm_per_tick is None or speed_cm_per_tick <= 0:
        return None

    spawn_offset_cm = _non_negative_int(skill.metadata.get("projectile_spawn_offset_cm")) or 0
    # Phase 8 contract: projectiles are authored against a captured target point.
    # They do not magically track moving targets after launch.
    impact_anchor = "target_position"
    return ProjectileProfile(
        speed_cm_per_tick=speed_cm_per_tick,
        spawn_offset_cm=spawn_offset_cm,
        impact_anchor=impact_anchor,
    )


def uses_projectile_behavior(skill: CompiledSkill) -> bool:
    """Return whether the skill explicitly opts into projectile runtime behavior."""

    return bool(skill.metadata.get("uses_projectile"))


@causal_producer
def spawn_projectile(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    primary_target: CombatantRuntime,
    skill: CompiledSkill,
    skill_kind: ProjectileSkillKind,
    profile: ProjectileProfile,
) -> ProjectileRuntime:
    """Create a deterministic projectile runtime instance and emit the spawn event."""

    spawn_x_cm, spawn_z_cm = _spawn_position(
        caster=caster,
        primary_target=primary_target,
        spawn_offset_cm=profile.spawn_offset_cm,
    )
    target_x_cm = int(primary_target.position_x_cm)
    target_z_cm = int(primary_target.position_z_cm)
    impact_x_cm = target_x_cm
    impact_z_cm = target_z_cm
    distance_cm = _distance_cm(
        origin_x_cm=spawn_x_cm,
        origin_z_cm=spawn_z_cm,
        target_x_cm=target_x_cm,
        target_z_cm=target_z_cm,
    )
    effective_speed = int(
        effective_projectile_speed_cm_per_tick(
            baseline_speed=int(profile.speed_cm_per_tick),
            snapshot=caster.snapshot,
            metadata=skill.metadata,
        )
    )
    impact_delay_ticks = max(
        1,
        ((distance_cm+effective_speed-1)//effective_speed if qualified(context) else int(math.ceil(float(distance_cm) / float(effective_speed)))),
    )
    blocked_by_obstacle_id: str | None = None
    if context.arena_runtime is not None and not bool(skill.metadata.get("arc_projectile", skill.metadata.get("ignore_projectile_blockers", False))):
        source_passable = context.arena_runtime.is_passable({"x": spawn_x_cm, "z": spawn_z_cm}).passable
        target_passable = context.arena_runtime.is_passable({"x": impact_x_cm, "z": impact_z_cm}).passable
        blockers = context.arena_runtime.get_projectile_blockers_for_segment(
            {"x": spawn_x_cm, "z": spawn_z_cm},
            {"x": target_x_cm, "z": target_z_cm},
        ) if source_passable and target_passable else []
        if blockers:
            blocked_by_obstacle_id = blockers[0].blocker_id
            impact_x_cm, impact_z_cm = _first_clear_projectile_point(
                context=context,
                spawn_x_cm=spawn_x_cm,
                spawn_z_cm=spawn_z_cm,
                target_x_cm=target_x_cm,
                target_z_cm=target_z_cm,
            )
            distance_cm = _distance_cm(
                origin_x_cm=spawn_x_cm,
                origin_z_cm=spawn_z_cm,
                target_x_cm=impact_x_cm,
                target_z_cm=impact_z_cm,
            )
            impact_delay_ticks = max(
                1,
                ((distance_cm+effective_speed-1)//effective_speed if qualified(context) else int(math.ceil(float(distance_cm) / float(effective_speed)))),
            )
    projectile = ProjectileRuntime(
        projectile_id=_projectile_id(
            source_combatant_id=caster.snapshot.combatant_id,
            source_skill_instance_id=int(skill.skill_instance_id),
            target_combatant_id=primary_target.snapshot.combatant_id,
            spawned_at_tick=int(context.current_tick),
            impact_tick=int(context.current_tick) + impact_delay_ticks,
        ),
        source_combatant_id=caster.snapshot.combatant_id,
        source_skill_instance_id=int(skill.skill_instance_id),
        source_skill_code=skill.skill_code,
        target_combatant_id=primary_target.snapshot.combatant_id,
        skill_kind=skill_kind,
        spawned_at_tick=int(context.current_tick),
        impact_tick=int(context.current_tick) + impact_delay_ticks,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        impact_x_cm=impact_x_cm,
        impact_z_cm=impact_z_cm,
        speed_cm_per_tick=int(effective_speed),
        impact_anchor=profile.impact_anchor,
        blocked_by_obstacle_id=blocked_by_obstacle_id,
        target_x_cm=target_x_cm,
        target_z_cm=target_z_cm,
    )
    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.PROJECTILE_SPAWNED,
        actor=caster,
        targets=[primary_target],
        position_x_cm=spawn_x_cm,
        position_z_cm=spawn_z_cm,
        facing_deg=int(caster.facing_deg),
        payload={
            "projectile_id": projectile.projectile_id,
            "source_kind": "projectile",
            "source_skill_id": int(skill.skill_instance_id),
            "source_skill_code": skill.skill_code,
            "skill_id": int(skill.skill_instance_id),
            "skill_name": skill.name,
            "skill_code": skill.skill_code,
            "skill_kind": skill_kind,
            "skill_type": skill_kind,
            "skill_category": skill.family,
            "animation_hint": "fireball_shoot",
            "source_combatant_id": caster.snapshot.combatant_id,
            "target_id": primary_target.snapshot.combatant_id,
            "spawn_position": {"x": spawn_x_cm, "z": spawn_z_cm},
            "impact_position": {"x": impact_x_cm, "z": impact_z_cm},
            "target_point": {"x": target_x_cm, "z": target_z_cm},
            "impact_tick": int(projectile.impact_tick),
            "impact_time_ms": _tick_to_ms(context, int(projectile.impact_tick)),
            "projectile_travel_ticks": int(impact_delay_ticks),
            "projectile_travel_ms": _ticks_to_ms(context, int(impact_delay_ticks)),
            "metadata_projectile_speed_cm_per_tick": int(profile.speed_cm_per_tick),
            "projectile_speed_cm_per_tick": int(effective_speed),
            "impact_anchor": profile.impact_anchor,
            "blocked_by_obstacle_id": blocked_by_obstacle_id,
        },
        importance=22,
        cinematic_tags=["projectile_spawn"],
        presentation_hints={
            "animation_hint": "fireball_shoot",
            "projectile_speed_cm_per_tick": int(effective_speed),
            "projectile_travel_ticks": int(impact_delay_ticks),
            "projectile_travel_ms": _ticks_to_ms(context, int(impact_delay_ticks)),
            "impact_time_ms": _tick_to_ms(context, int(projectile.impact_tick)),
        },
    )
    return projectile


@causal_producer
def resolve_due_projectiles(
    *,
    context: SimulationContext,
    projectiles: list[ProjectileRuntime],
) -> list[ProjectileImpactResult]:
    """Resolve due projectile impacts in deterministic order and mutate the active list."""

    if not projectiles:
        return []

    due_projectiles = [
        projectile
        for projectile in sorted(projectiles, key=_projectile_sort_key)
        if int(projectile.impact_tick) <= int(context.current_tick)
    ]
    if not due_projectiles:
        return []

    due_ids = {projectile.projectile_id for projectile in due_projectiles}
    projectiles[:] = [
        projectile
        for projectile in projectiles
        if projectile.projectile_id not in due_ids
    ]

    results: list[ProjectileImpactResult] = []
    for projectile in due_projectiles:
        results.append(
            _resolve_projectile_impact(
                context=context,
                projectile=projectile,
            )
        )
    return results


@causal_producer
def _resolve_projectile_impact(
    *,
    context: SimulationContext,
    projectile: ProjectileRuntime,
) -> ProjectileImpactResult:
    source = context.combatants_by_id.get(projectile.source_combatant_id)
    target = context.combatants_by_id.get(projectile.target_combatant_id)
    skill = _lookup_skill(source=source, skill_instance_id=projectile.source_skill_instance_id)

    impact_x_cm, impact_z_cm = _impact_position(
        projectile=projectile,
        live_target=target,
    )
    if projectile.blocked_by_obstacle_id:
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.PROJECTILE_BLOCKED,
            actor=source if source is not None else projectile.source_combatant_id,
            targets=[projectile.target_combatant_id],
            position_x_cm=impact_x_cm,
            position_z_cm=impact_z_cm,
            facing_deg=int(source.facing_deg) if source is not None else None,
            payload={
                "projectile_id": projectile.projectile_id,
                "source_kind": "projectile",
                "source_skill_id": int(projectile.source_skill_instance_id),
                "source_skill_code": projectile.source_skill_code,
                "source_combatant_id": projectile.source_combatant_id,
                "target_id": projectile.target_combatant_id,
                "spawn_position": {"x": int(projectile.spawn_x_cm), "z": int(projectile.spawn_z_cm)},
                "target_point": _projectile_target_point(projectile),
                "impact_position": {"x": impact_x_cm, "z": impact_z_cm},
                "blocked_by_obstacle": True,
                "blocked_by_obstacle_id": projectile.blocked_by_obstacle_id,
                "impact_tick": int(projectile.impact_tick),
                "impact_time_ms": _tick_to_ms(context, int(context.current_tick)),
            },
            importance=24,
            cinematic_tags=["projectile_blocked"],
            presentation_hints={
                "animation_hint": "hit_react",
                "projectile_speed_cm_per_tick": int(projectile.speed_cm_per_tick),
                "impact_time_ms": _tick_to_ms(context, int(context.current_tick)),
            },
        )
        return ProjectileImpactResult(
            projectile_id=projectile.projectile_id,
            source_combatant_id=projectile.source_combatant_id,
            source_skill_instance_id=int(projectile.source_skill_instance_id),
            target_combatant_id=projectile.target_combatant_id,
            impact_tick=int(projectile.impact_tick),
            impact_x_cm=impact_x_cm,
            impact_z_cm=impact_z_cm,
            affected_target_ids=[],
            killed_target_ids=[],
            applied_amount=0,
        )
    context.emitter.emit(
        tick=context.current_tick,
        phase=context.current_phase,
        event_type=CombatV2EventType.PROJECTILE_IMPACT,
        actor=source if source is not None else projectile.source_combatant_id,
        targets=[projectile.target_combatant_id],
        position_x_cm=impact_x_cm,
        position_z_cm=impact_z_cm,
        facing_deg=int(source.facing_deg) if source is not None else None,
        payload={
            "projectile_id": projectile.projectile_id,
            "source_kind": "projectile",
            "source_skill_id": int(projectile.source_skill_instance_id),
            "source_skill_code": projectile.source_skill_code,
            "source_combatant_id": projectile.source_combatant_id,
            "target_id": projectile.target_combatant_id,
            "spawn_position": {
                "x": int(projectile.spawn_x_cm),
                "z": int(projectile.spawn_z_cm),
            },
            "impact_position": {"x": impact_x_cm, "z": impact_z_cm},
            "target_point": _projectile_target_point(projectile),
            "impact_tick": int(projectile.impact_tick),
            "impact_time_ms": _tick_to_ms(context, int(context.current_tick)),
            "projectile_speed_cm_per_tick": int(projectile.speed_cm_per_tick),
            "target_alive": bool(target is not None and _is_living(target)),
        },
        importance=24,
        cinematic_tags=["projectile_impact"],
        presentation_hints={
            "animation_hint": "hit_react",
            "projectile_speed_cm_per_tick": int(projectile.speed_cm_per_tick),
            "impact_time_ms": _tick_to_ms(context, int(context.current_tick)),
        },
    )

    if source is None or skill is None:
        return ProjectileImpactResult(
            projectile_id=projectile.projectile_id,
            source_combatant_id=projectile.source_combatant_id,
            source_skill_instance_id=int(projectile.source_skill_instance_id),
            target_combatant_id=projectile.target_combatant_id,
            impact_tick=int(projectile.impact_tick),
            impact_x_cm=impact_x_cm,
            impact_z_cm=impact_z_cm,
            affected_target_ids=[],
            killed_target_ids=[],
            applied_amount=0,
        )

    aoe_profile = build_aoe_profile(skill)
    affected_targets = _resolve_impact_targets(
        context=context,
        source=source,
        primary_target=target,
        skill=skill,
        projectile=projectile,
        aoe_profile=aoe_profile,
        impact_x_cm=impact_x_cm,
        impact_z_cm=impact_z_cm,
    )
    if not affected_targets:
        return ProjectileImpactResult(
            projectile_id=projectile.projectile_id,
            source_combatant_id=projectile.source_combatant_id,
            source_skill_instance_id=int(projectile.source_skill_instance_id),
            target_combatant_id=projectile.target_combatant_id,
            impact_tick=int(projectile.impact_tick),
            impact_x_cm=impact_x_cm,
            impact_z_cm=impact_z_cm,
            affected_target_ids=[],
            killed_target_ids=[],
            applied_amount=0,
        )

    return _apply_projectile_skill_effect(
        context=context,
        source=source,
        skill=skill,
        skill_kind=projectile.skill_kind,
        projectile=projectile,
        targets=affected_targets,
    )


@causal_producer
def _apply_projectile_skill_effect(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    skill: CompiledSkill,
    skill_kind: str,
    projectile: ProjectileRuntime,
    targets: list[CombatantRuntime],
) -> ProjectileImpactResult:
    total_applied = 0
    killed_target_ids: list[str] = []
    affected_target_ids = [target.snapshot.combatant_id for target in targets]
    if _is_offensive_kind(skill_kind):
        direct_damage_effects = _direct_effects(skill.effects, effect_type="damage")
        raw_power = _compute_offensive_damage(caster=source, skill=skill)
        if direct_damage_effects:
            for affected_index, target in enumerate(targets):
                direct_payload = _projectile_direct_payload(
                    projectile=projectile,
                    target_index=affected_index,
                    total_affected=len(targets),
                    aoe_profile=build_aoe_profile(skill),
                )
                emit_attack_start_events(
                    context=context,
                    source=source,
                    target=target,
                    attack_type="skill",
                    skill_id=int(skill.skill_instance_id),
                    skill_code=skill.skill_code,
                    source_kind="projectile",
                    extra_payload=direct_payload,
                )
                resolution = resolve_direct_damage(
                    context=context,
                    source=source,
                    target=target,
                    raw_power=raw_power,
                    attack_type="skill",
                    skill_id=int(skill.skill_instance_id),
                    roll_namespace=f"projectile:{projectile.projectile_id}:{affected_index}",
                    # A direct projectile has an established travel direction;
                    # an area impact must not invent an incoming vector.
                    incoming_direction=((projectile.spawn_x_cm - _impact_position(projectile=projectile, live_target=target)[0],
                                         projectile.spawn_z_cm - _impact_position(projectile=projectile, live_target=target)[1])
                                        if build_aoe_profile(skill) is None else None),
                )
                if not resolution.hit:
                    emit_damage_resolution_event(
                        context=context,
                        source=source,
                        target=target,
                        resolution=resolution,
                        attack_type="skill",
                        skill_id=int(skill.skill_instance_id),
                        skill_code=skill.skill_code,
                        source_kind="projectile",
                        extra_payload=direct_payload,
                        importance=35,
                    )
                    continue

                damage = int(resolution.final_damage)
                target.hp = max(0, int(target.hp) - damage)
                target.last_attacker_id = source.snapshot.combatant_id
                source.last_target_id = target.snapshot.combatant_id
                source.damage_dealt += damage
                target.damage_taken += damage
                source.last_damage_tick = int(context.current_tick)
                target.last_damage_tick = int(context.current_tick)
                source.ticks_without_damage = 0
                target.ticks_without_damage = 0
                record_damage_threat(
                    source=source,
                    target=target,
                    amount=damage,
                )
                total_applied += damage
                if int(target.hp) <= 0:
                    killed_target_ids.append(target.snapshot.combatant_id)
                emit_damage_resolution_event(
                    context=context,
                    source=source,
                    target=target,
                    resolution=resolution,
                    attack_type="skill",
                    skill_id=int(skill.skill_instance_id),
                    skill_code=skill.skill_code,
                    source_kind="projectile",
                    extra_payload=direct_payload,
                    importance=35,
                    hit_cinematic_tags=["projectile_hit"],
                )

    elif _is_healing_kind(skill_kind):
        direct_heal_effects = _direct_effects(skill.effects, effect_type="heal")
        heal_amount = _compute_heal_amount(skill=skill)
        if direct_heal_effects:
            for affected_index, target in enumerate(targets):
                restored = min(max(0, int(target.snapshot.max_hp) - int(target.hp)), heal_amount)
                target.hp = min(int(target.snapshot.max_hp), int(target.hp) + restored)
                source.healing_done += restored
                source.last_target_id = target.snapshot.combatant_id
                total_applied += restored
                context.emitter.emit(
                    tick=context.current_tick,
                    phase=context.current_phase,
                    event_type=CombatV2EventType.HEAL,
                    actor=source,
                    targets=[target],
                    position_x_cm=int(target.position_x_cm),
                    position_z_cm=int(target.position_z_cm),
                    facing_deg=int(target.facing_deg),
                    payload={
                        "amount": restored,
                        "raw_amount": heal_amount,
                        "resulting_hp": int(target.hp),
                        "target_id": target.snapshot.combatant_id,
                        **_projectile_direct_payload(
                            projectile=projectile,
                            target_index=affected_index,
                            total_affected=len(targets),
                            aoe_profile=build_aoe_profile(skill),
                        ),
                    },
                    importance=30,
                    cinematic_tags=["projectile_hit"],
                )

    aoe_profile = build_aoe_profile(skill)
    for affected_index, target in enumerate(targets):
        if int(target.hp) <= 0:
            continue
        payload_context = _projectile_effect_payload_context(
            projectile=projectile,
            target_index=affected_index,
            total_affected=len(targets),
            aoe_profile=aoe_profile,
        )
        apply_supported_effects(
            context=context,
            source=source,
            target=target,
            skill=skill,
            payload_context=payload_context,
        )
        apply_periodic_effects(
            context=context,
            source=source,
            target=target,
            skill=skill,
            payload_context=payload_context,
        )

    return ProjectileImpactResult(
        projectile_id=projectile.projectile_id,
        source_combatant_id=projectile.source_combatant_id,
        source_skill_instance_id=int(projectile.source_skill_instance_id),
        target_combatant_id=projectile.target_combatant_id,
        impact_tick=int(projectile.impact_tick),
        impact_x_cm=int(projectile.impact_x_cm),
        impact_z_cm=int(projectile.impact_z_cm),
        affected_target_ids=affected_target_ids,
        killed_target_ids=killed_target_ids,
        applied_amount=total_applied,
    )


@causal_producer
def _resolve_impact_targets(
    *,
    context: SimulationContext,
    source: CombatantRuntime,
    primary_target: CombatantRuntime | None,
    skill: CompiledSkill | None,
    projectile: ProjectileRuntime,
    aoe_profile: AoeProfile | None,
    impact_x_cm: int,
    impact_z_cm: int,
) -> list[CombatantRuntime]:
    if aoe_profile is None:
        if primary_target is None or not _is_living(primary_target):
            return []
        hit_radius_cm = _projectile_hit_radius_cm(skill=skill, primary_target=primary_target)
        if _distance_sq(
            impact_x_cm,
            impact_z_cm,
            int(primary_target.position_x_cm),
            int(primary_target.position_z_cm),
        ) > (hit_radius_cm * hit_radius_cm):
            return []
        return [primary_target]

    candidate_team = (
        source.snapshot.team_id
        if _is_ally_kind(projectile.skill_kind)
        else context.enemy_team_id(source.snapshot.team_id)
    )
    candidates = context.alive_combatants(candidate_team)
    included = [
        candidate
        for candidate in candidates
        if _candidate_in_projectile_shape(
            candidate=candidate,
            projectile=projectile,
            aoe_profile=aoe_profile,
            impact_x_cm=impact_x_cm,
            impact_z_cm=impact_z_cm,
        )
    ]
    if not included:
        return []

    ordered_candidates = sorted(
        included,
        key=lambda candidate: (
            _distance_sq(
                impact_x_cm,
                impact_z_cm,
                int(candidate.position_x_cm),
                int(candidate.position_z_cm),
            ),
            candidate.snapshot.combatant_id,
        ),
    )
    ordered: list[CombatantRuntime] = []
    if primary_target is not None and primary_target in ordered_candidates:
        ordered.append(primary_target)
    ordered.extend(
        candidate
        for candidate in ordered_candidates
        if primary_target is None or candidate.snapshot.combatant_id != primary_target.snapshot.combatant_id
    )
    if aoe_profile.max_targets is None:
        return ordered
    return ordered[: int(aoe_profile.max_targets)]


def _candidate_in_projectile_shape(
    *,
    candidate: CombatantRuntime,
    projectile: ProjectileRuntime,
    aoe_profile: AoeProfile,
    impact_x_cm: int,
    impact_z_cm: int,
) -> bool:
    if aoe_profile.shape == "circle":
        radius_cm = int(aoe_profile.radius_cm or 0)
        return _distance_sq(
            impact_x_cm,
            impact_z_cm,
            int(candidate.position_x_cm),
            int(candidate.position_z_cm),
        ) <= (radius_cm * radius_cm)

    if qualified(candidate):
        dx,dz=impact_x_cm-projectile.spawn_x_cm,impact_z_cm-projectile.spawn_z_cm
        vx,vz=candidate.position_x_cm-projectile.spawn_x_cm,candidate.position_z_cm-projectile.spawn_z_cm
        if aoe_profile.shape=="line":return qg.line_contains(dx,dz,vx,vz,aoe_profile.length_cm or 0,aoe_profile.radius_cm or 0)
        if aoe_profile.shape=="cone":return qg.cone_contains(dx,dz,vx,vz,aoe_profile.length_cm or 0,aoe_profile.angle_deg or 0)
        raise qa.PrecisionError("UNSUPPORTED_GEOMETRY_SHAPE",aoe_profile.shape)
    origin_x_cm = int(projectile.spawn_x_cm)
    origin_z_cm = int(projectile.spawn_z_cm)
    target_dx = int(impact_x_cm) - origin_x_cm
    target_dz = int(impact_z_cm) - origin_z_cm
    direction_length = math.sqrt((target_dx * target_dx) + (target_dz * target_dz))
    if direction_length <= 0.0:
        return False

    candidate_dx = int(candidate.position_x_cm) - origin_x_cm
    candidate_dz = int(candidate.position_z_cm) - origin_z_cm

    if aoe_profile.shape == "line":
        projection = ((candidate_dx * target_dx) + (candidate_dz * target_dz)) / direction_length
        if projection < 0.0 or projection > float(aoe_profile.length_cm or 0):
            return False
        perpendicular = abs((candidate_dx * (target_dz / direction_length)) - (candidate_dz * (target_dx / direction_length)))
        return perpendicular <= float(aoe_profile.radius_cm or 0)

    candidate_distance = math.sqrt((candidate_dx * candidate_dx) + (candidate_dz * candidate_dz))
    if candidate_distance > float(aoe_profile.length_cm or 0):
        return False
    if candidate_distance <= 0.0:
        return True
    dot = (candidate_dx * target_dx) + (candidate_dz * target_dz)
    cos_theta = dot / (candidate_distance * direction_length)
    half_angle_rad = math.radians(float(aoe_profile.angle_deg or 0.0) / 2.0)
    return cos_theta >= math.cos(half_angle_rad)


def _projectile_effect_payload_context(
    *,
    projectile: ProjectileRuntime,
    target_index: int,
    total_affected: int,
    aoe_profile: AoeProfile | None,
) -> dict[str, Any]:
    payload = {
        "source_kind": "projectile",
        "source_skill_id": int(projectile.source_skill_instance_id),
        "source_skill_code": projectile.source_skill_code,
    }
    if aoe_profile is not None:
        payload.update(
            {
                "affected_index": int(target_index),
                "total_affected": int(total_affected),
                "aoe_shape": aoe_profile.shape,
            }
        )
    return payload


def _projectile_direct_payload(
    *,
    projectile: ProjectileRuntime,
    target_index: int,
    total_affected: int,
    aoe_profile: AoeProfile | None,
) -> dict[str, Any]:
    payload = {
        "skill_id": int(projectile.source_skill_instance_id),
        "skill_code": projectile.source_skill_code,
        "source_kind": "projectile",
        "source_skill_id": int(projectile.source_skill_instance_id),
        "source_skill_code": projectile.source_skill_code,
        "projectile_id": projectile.projectile_id,
        "projectile_speed_cm_per_tick": int(projectile.speed_cm_per_tick),
        "impact_tick": int(projectile.impact_tick),
        "target_point": _projectile_target_point(projectile),
        "impact_position": {"x": int(projectile.impact_x_cm), "z": int(projectile.impact_z_cm)},
        "blocked_by_obstacle": bool(projectile.blocked_by_obstacle_id),
        "blocked_by_obstacle_id": projectile.blocked_by_obstacle_id,
    }
    if aoe_profile is not None:
        payload.update(
            {
                "affected_index": int(target_index),
                "total_affected": int(total_affected),
                "aoe_shape": aoe_profile.shape,
            }
        )
    return payload


def _tick_to_ms(context: SimulationContext, tick: int) -> int:
    return max(0, int(tick)) * 1000 // max(1, int(context.tick_rate))


def _ticks_to_ms(context: SimulationContext, ticks: int) -> int:
    return max(0, int(ticks)) * 1000 // max(1, int(context.tick_rate))


def _compute_offensive_damage(*, caster: CombatantRuntime, skill: CompiledSkill) -> int:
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


def _first_numeric_scaling(*, skill: CompiledSkill, effect_type: str) -> float:
    direct_effects = _direct_effects(skill.effects, effect_type=effect_type)
    for key in _SCALING_KEYS:
        value = skill.metadata.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    for effect in direct_effects:
        for key in _SCALING_KEYS:
            value = effect.payload.get(key)
            if isinstance(value, (int, float)):
                return float(value)
    return 0.0


def _max_effect_magnitude(effects: list[CompiledEffect], *, effect_type: str) -> int:
    return max(
        [
            int(round(float(effect.magnitude)))
            for effect in _direct_effects(effects, effect_type=effect_type)
        ],
        default=0,
    )


def _direct_effects(effects: list[CompiledEffect], *, effect_type: str) -> list[CompiledEffect]:
    return [
        effect
        for effect in effects
        if str(effect.effect_type).strip().lower() == effect_type
        and classify_periodic_effect(effect) is None
    ]


def _lookup_skill(*, source: CombatantRuntime | None, skill_instance_id: int) -> CompiledSkill | None:
    if source is None:
        return None
    for skill in source.snapshot.skills:
        if int(skill.skill_instance_id) == int(skill_instance_id):
            return skill
    return None


def _spawn_position(
    *,
    caster: CombatantRuntime,
    primary_target: CombatantRuntime,
    spawn_offset_cm: int,
) -> tuple[int, int]:
    origin_x_cm = int(caster.position_x_cm)
    origin_z_cm = int(caster.position_z_cm)
    if spawn_offset_cm <= 0:
        return origin_x_cm, origin_z_cm

    dx = int(primary_target.position_x_cm) - origin_x_cm
    dz = int(primary_target.position_z_cm) - origin_z_cm
    if qualified(caster):return qg.step(origin_x_cm,origin_z_cm,primary_target.position_x_cm,primary_target.position_z_cm,spawn_offset_cm)
    distance_cm = math.sqrt((dx * dx) + (dz * dz))
    if distance_cm <= 0.0:
        return origin_x_cm, origin_z_cm

    ratio = min(1.0, float(spawn_offset_cm) / distance_cm)
    return (
        origin_x_cm + int(round(dx * ratio)),
        origin_z_cm + int(round(dz * ratio)),
    )


def _first_clear_projectile_point(
    *,
    context: SimulationContext,
    spawn_x_cm: int,
    spawn_z_cm: int,
    target_x_cm: int,
    target_z_cm: int,
) -> tuple[int, int]:
    """Return the last clear point before a projectile blocker on the frozen target line."""

    if context.arena_runtime is None:
        return target_x_cm, target_z_cm

    dx = int(target_x_cm) - int(spawn_x_cm)
    dz = int(target_z_cm) - int(spawn_z_cm)
    steps = max(1,qg.ceil_sqrt_ratio(qg.norm2(dx,dz),25)) if qualified(context) else max(1, int(math.ceil(math.sqrt(float((dx * dx) + (dz * dz))) / 25.0)))
    if qualified(context) and steps>100000:raise qa.PrecisionError("UNSUPPORTED_GEOMETRY_DOMAIN","projectile sampling")
    last_clear_x = int(spawn_x_cm)
    last_clear_z = int(spawn_z_cm)
    for step in range(1, steps + 1):
        if qualified(context):candidate_x,candidate_z=qg.interpolate(spawn_x_cm,spawn_z_cm,target_x_cm,target_z_cm,step,steps)
        else:
            ratio = float(step) / float(steps)
            candidate_x = int(round(float(spawn_x_cm) + float(dx) * ratio))
            candidate_z = int(round(float(spawn_z_cm) + float(dz) * ratio))
        blockers = context.arena_runtime.get_projectile_blockers_for_segment(
            {"x": int(spawn_x_cm), "z": int(spawn_z_cm)},
            {"x": candidate_x, "z": candidate_z},
        )
        if blockers:
            return last_clear_x, last_clear_z
        last_clear_x = candidate_x
        last_clear_z = candidate_z
    return last_clear_x, last_clear_z


def _impact_position(
    *,
    projectile: ProjectileRuntime,
    live_target: CombatantRuntime | None,
) -> tuple[int, int]:
    del live_target
    return int(projectile.impact_x_cm), int(projectile.impact_z_cm)


def _projectile_target_point(projectile: ProjectileRuntime) -> dict[str, int]:
    return {
        "x": int(projectile.target_x_cm if projectile.target_x_cm is not None else projectile.impact_x_cm),
        "z": int(projectile.target_z_cm if projectile.target_z_cm is not None else projectile.impact_z_cm),
    }


def _projectile_hit_radius_cm(*, skill: CompiledSkill | None, primary_target: CombatantRuntime) -> int:
    metadata = dict(skill.metadata if skill is not None else {})
    explicit = _non_negative_int(
        metadata.get("projectile_hit_radius_cm", metadata.get("hit_radius_cm"))
    )
    if explicit is not None and explicit > 0:
        return int(explicit)
    return max(40, int(primary_target.snapshot.occupancy_radius_cm) + 25)


def _projectile_id(
    *,
    source_combatant_id: str,
    source_skill_instance_id: int,
    target_combatant_id: str,
    spawned_at_tick: int,
    impact_tick: int,
) -> str:
    return (
        f"{source_combatant_id}:{int(source_skill_instance_id)}:{target_combatant_id}:"
        f"{int(spawned_at_tick)}:{int(impact_tick)}"
    )


def _projectile_sort_key(projectile: ProjectileRuntime) -> tuple[int, int, str, int, str]:
    return (
        int(projectile.spawned_at_tick),
        int(projectile.impact_tick),
        projectile.source_combatant_id,
        int(projectile.source_skill_instance_id),
        projectile.projectile_id,
    )


def _distance_cm(
    *,
    origin_x_cm: int,
    origin_z_cm: int,
    target_x_cm: int,
    target_z_cm: int,
) -> int:
    if qualified():return qg.distance(origin_x_cm,origin_z_cm,target_x_cm,target_z_cm)
    return int(
        round(
            math.sqrt(
                ((int(target_x_cm) - int(origin_x_cm)) ** 2)
                + ((int(target_z_cm) - int(origin_z_cm)) ** 2)
            )
        )
    )


def _distance_sq(
    origin_x_cm: int,
    origin_z_cm: int,
    target_x_cm: int,
    target_z_cm: int,
) -> int:
    dx = int(target_x_cm) - int(origin_x_cm)
    dz = int(target_z_cm) - int(origin_z_cm)
    return (dx * dx) + (dz * dz)


def _positive_int(raw: object) -> int | None:
    value = _non_negative_int(raw)
    if value is None or value <= 0:
        return None
    return value


def _non_negative_int(raw: object) -> int | None:
    if raw in (None, ""):
        return None
    try:
        value = int(round(float(raw)))
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return value


def _impact_anchor(raw: object) -> ProjectileImpactAnchor | None:
    if raw in (None, ""):
        return None
    value = str(raw).strip().lower()
    if value in {"target", "target_position"}:
        return value  # type: ignore[return-value]
    return None


def _is_living(combatant: CombatantRuntime) -> bool:
    return combatant.state != "dead" and int(combatant.hp) > 0


def _is_offensive_kind(kind: str) -> bool:
    return kind in {"offensive_single_target", "offensive_area"}


def _is_healing_kind(kind: str) -> bool:
    return kind in {"healing_single_target", "healing_area"}


def _is_ally_kind(kind: str) -> bool:
    return kind in {
        "healing_single_target",
        "healing_area",
        "buff_single_target",
        "buff_area",
    }


__all__ = [
    "ProjectileImpactResult",
    "ProjectileProfile",
    "build_projectile_profile",
    "resolve_due_projectiles",
    "spawn_projectile",
    "uses_projectile_behavior",
]
