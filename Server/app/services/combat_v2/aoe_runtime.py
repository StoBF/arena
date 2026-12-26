"""Deterministic Combat V2 AoE geometry and target-selection helpers."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer
from app.services.combat_v2.tactical_contract import active as tactical
from app.services.combat_v2 import qualified_geometry as qg

import math
from dataclasses import dataclass
from typing import Literal

from app.services.combat_v2.runtime_models import CombatantRuntime, CompiledSkill
from app.services.combat_v2.simulation_context import SimulationContext


AoeShape = Literal["circle", "line", "cone"]
AoeTargetAnchor = Literal["caster", "primary_target", "target_point"]
AoeTargetGroup = Literal["ally", "enemy"]


@dataclass(frozen=True, slots=True)
class AoeProfile:
    """Normalized supported AoE profile derived from skill metadata."""

    shape: AoeShape
    target_anchor: AoeTargetAnchor
    radius_cm: int | None = None
    length_cm: int | None = None
    angle_deg: float | None = None
    max_targets: int | None = None


def build_aoe_profile(skill: CompiledSkill) -> AoeProfile | None:
    """Return a normalized AoE profile or ``None`` when the skill is not supported AoE."""

    shape = _normalized_text(skill.metadata.get("aoe_shape"))
    if not shape:
        return None
    if shape not in {"circle", "line", "cone"}:
        return None

    target_anchor = _normalized_text(skill.metadata.get("target_anchor"))
    if shape == "circle":
        if target_anchor not in {"caster", "primary_target"}:
            return None
        radius_cm = _positive_or_zero_int(skill.metadata.get("aoe_radius_cm"))
        if radius_cm is None or radius_cm <= 0:
            return None
        max_targets = _positive_int(skill.metadata.get("max_targets"))
        return AoeProfile(
            shape="circle",
            target_anchor=target_anchor,
            radius_cm=radius_cm,
            max_targets=max_targets,
        )

    if target_anchor != "primary_target":
        return None

    length_cm = _positive_or_zero_int(skill.metadata.get("aoe_length_cm"))
    if length_cm is None or length_cm <= 0:
        return None
    max_targets = _positive_int(skill.metadata.get("max_targets"))

    if shape == "line":
        radius_cm = _positive_or_zero_int(skill.metadata.get("aoe_radius_cm"))
        if radius_cm is None or radius_cm < 0:
            return None
        return AoeProfile(
            shape="line",
            target_anchor="primary_target",
            radius_cm=radius_cm,
            length_cm=length_cm,
            max_targets=max_targets,
        )

    angle_deg = _positive_angle(skill.metadata.get("aoe_angle_deg"))
    if angle_deg is None:
        return None
    return AoeProfile(
        shape="cone",
        target_anchor="primary_target",
        length_cm=length_cm,
        angle_deg=angle_deg,
        max_targets=max_targets,
    )


@causal_producer
def select_affected_targets(
    *,
    context: SimulationContext,
    caster: CombatantRuntime,
    primary_target: CombatantRuntime,
    profile: AoeProfile,
    target_group: AoeTargetGroup,
) -> list[CombatantRuntime]:
    """Return deterministically ordered AoE targets for the supported shape."""

    if target_group == "ally":
        candidate_team = caster.snapshot.team_id
    else:
        candidate_team = context.enemy_team_id(caster.snapshot.team_id)

    candidates = context.alive_combatants(candidate_team)
    included = [
        candidate
        for candidate in candidates
        if _candidate_in_shape(
            caster=caster,
            primary_target=primary_target,
            candidate=candidate,
            profile=profile,
        )
    ]
    if not included:
        return []

    anchor_x_cm, anchor_z_cm = _ordering_anchor_point(
        caster=caster,
        primary_target=primary_target,
        profile=profile,
    )
    ordered_candidates = sorted(
        included,
        key=lambda candidate: (
            _distance_sq(
                anchor_x_cm,
                anchor_z_cm,
                int(candidate.position_x_cm),
                int(candidate.position_z_cm),
            ),
            candidate.snapshot.combatant_id,
        ),
    )
    ordered: list[CombatantRuntime] = []
    if primary_target in ordered_candidates:
        ordered.append(primary_target)
    ordered.extend(
        candidate
        for candidate in ordered_candidates
        if candidate.snapshot.combatant_id != primary_target.snapshot.combatant_id
    )
    if profile.max_targets is None:
        return ordered
    return ordered[: int(profile.max_targets)]


@causal_producer
def _candidate_in_shape(
    *,
    caster: CombatantRuntime,
    primary_target: CombatantRuntime,
    candidate: CombatantRuntime,
    profile: AoeProfile,
) -> bool:
    if profile.shape == "circle":
        return _in_circle(
            caster=caster,
            primary_target=primary_target,
            candidate=candidate,
            profile=profile,
        )
    if profile.shape == "line":
        return _in_line(
            caster=caster,
            primary_target=primary_target,
            candidate=candidate,
            profile=profile,
        )
    if profile.shape == "cone":
        return _in_cone(
            caster=caster,
            primary_target=primary_target,
            candidate=candidate,
            profile=profile,
        )
    return False


def _ordering_anchor_point(
    *,
    caster: CombatantRuntime,
    primary_target: CombatantRuntime,
    profile: AoeProfile,
) -> tuple[int, int]:
    if profile.shape == "circle" and profile.target_anchor == "primary_target":
        return int(primary_target.position_x_cm), int(primary_target.position_z_cm)
    return int(caster.position_x_cm), int(caster.position_z_cm)


def _in_circle(
    *,
    caster: CombatantRuntime,
    primary_target: CombatantRuntime,
    candidate: CombatantRuntime,
    profile: AoeProfile,
) -> bool:
    center_x_cm, center_z_cm = _circle_center(
        primary_target=primary_target,
        profile=profile,
        caster=caster,
    )
    radius_cm = int(profile.radius_cm or 0)
    return _distance_sq(
        center_x_cm,
        center_z_cm,
        int(candidate.position_x_cm),
        int(candidate.position_z_cm),
    ) <= radius_cm * radius_cm


def _circle_center(
    *,
    primary_target: CombatantRuntime,
    profile: AoeProfile,
    caster: CombatantRuntime,
) -> tuple[int, int]:
    if profile.target_anchor == "primary_target":
        return int(primary_target.position_x_cm), int(primary_target.position_z_cm)
    return int(caster.position_x_cm), int(caster.position_z_cm)


def _in_line(
    *,
    caster: CombatantRuntime,
    primary_target: CombatantRuntime,
    candidate: CombatantRuntime,
    profile: AoeProfile,
) -> bool:
    if tactical():
        qg.point(caster.position_x_cm,caster.position_z_cm)
        qg.point(primary_target.position_x_cm,primary_target.position_z_cm)
        qg.point(candidate.position_x_cm,candidate.position_z_cm)
        dx,dz=primary_target.position_x_cm-caster.position_x_cm,primary_target.position_z_cm-caster.position_z_cm
        if dx==dz==0:return False
        return qg.line_contains(dx,dz,candidate.position_x_cm-caster.position_x_cm,candidate.position_z_cm-caster.position_z_cm,profile.length_cm or 0,profile.radius_cm or 0)
    origin_x_cm = int(caster.position_x_cm)
    origin_z_cm = int(caster.position_z_cm)
    target_dx = int(primary_target.position_x_cm) - origin_x_cm
    target_dz = int(primary_target.position_z_cm) - origin_z_cm
    direction_length = math.sqrt((target_dx * target_dx) + (target_dz * target_dz))
    if direction_length <= 0.0:
        return False

    unit_x = target_dx / direction_length
    unit_z = target_dz / direction_length
    candidate_dx = int(candidate.position_x_cm) - origin_x_cm
    candidate_dz = int(candidate.position_z_cm) - origin_z_cm
    projection = (candidate_dx * unit_x) + (candidate_dz * unit_z)
    if projection < 0.0 or projection > float(profile.length_cm or 0):
        return False

    perpendicular = abs((candidate_dx * unit_z) - (candidate_dz * unit_x))
    return perpendicular <= float(profile.radius_cm or 0)


def _in_cone(
    *,
    caster: CombatantRuntime,
    primary_target: CombatantRuntime,
    candidate: CombatantRuntime,
    profile: AoeProfile,
) -> bool:
    if tactical():
        qg.point(caster.position_x_cm,caster.position_z_cm)
        qg.point(primary_target.position_x_cm,primary_target.position_z_cm)
        qg.point(candidate.position_x_cm,candidate.position_z_cm)
        dx,dz=primary_target.position_x_cm-caster.position_x_cm,primary_target.position_z_cm-caster.position_z_cm
        if dx==dz==0:return False
        return qg.cone_contains(dx,dz,candidate.position_x_cm-caster.position_x_cm,candidate.position_z_cm-caster.position_z_cm,profile.length_cm or 0,profile.angle_deg or 0)
    origin_x_cm = int(caster.position_x_cm)
    origin_z_cm = int(caster.position_z_cm)
    target_dx = int(primary_target.position_x_cm) - origin_x_cm
    target_dz = int(primary_target.position_z_cm) - origin_z_cm
    direction_length = math.sqrt((target_dx * target_dx) + (target_dz * target_dz))
    if direction_length <= 0.0:
        return False

    candidate_dx = int(candidate.position_x_cm) - origin_x_cm
    candidate_dz = int(candidate.position_z_cm) - origin_z_cm
    candidate_distance = math.sqrt((candidate_dx * candidate_dx) + (candidate_dz * candidate_dz))
    if candidate_distance > float(profile.length_cm or 0):
        return False
    if candidate_distance <= 0.0:
        return True

    dot = (candidate_dx * target_dx) + (candidate_dz * target_dz)
    cos_theta = dot / (candidate_distance * direction_length)
    half_angle_rad = math.radians(float(profile.angle_deg or 0.0) / 2.0)
    return cos_theta >= math.cos(half_angle_rad)


def _distance_sq(
    origin_x_cm: int,
    origin_z_cm: int,
    target_x_cm: int,
    target_z_cm: int,
) -> int:
    dx = int(target_x_cm) - int(origin_x_cm)
    dz = int(target_z_cm) - int(origin_z_cm)
    return (dx * dx) + (dz * dz)


def _normalized_text(raw: object) -> str:
    return str(raw).strip().lower() if raw not in (None, "") else ""


def _positive_or_zero_int(raw: object) -> int | None:
    if raw in (None, ""):
        return None
    try:
        value = int(round(float(raw)))
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return value


def _positive_int(raw: object) -> int | None:
    value = _positive_or_zero_int(raw)
    if value is None or value <= 0:
        return None
    return value


def _positive_angle(raw: object) -> float | None:
    if raw in (None, ""):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value <= 0.0 or value > 360.0:
        return None
    return value


__all__ = [
    "AoeProfile",
    "AoeShape",
    "AoeTargetAnchor",
    "AoeTargetGroup",
    "build_aoe_profile",
    "select_affected_targets",
]
