"""Deterministic Arena V2 search point selection for Combat V2."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any

from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.terrain_utility import evaluate_position_terrain_utility


MIN_SEARCH_DISTANCE_CM = 350
SEARCH_ANCHOR_RADIUS_CM = 450
DEFAULT_SEARCH_CLEARANCE_CM = 140
SEARCH_CANDIDATE_COUNT = 12
MAX_CANDIDATE_ATTEMPTS = 32
SEARCH_HISTORY_SIZE = 3
MAX_SEARCH_IDLE_TICKS_WITHOUT_REASON = 10

# Phase 8D: search convergence when no visual contact (global clock, not omniscient).
_URGENCY_TIER_NORMAL_MAX = 149
_URGENCY_TIER_BROADEN_MAX = 349


def _global_no_contact_ticks(context: SimulationContext) -> int:
    return max(0, int(getattr(context, "global_ticks_without_visual_contact", 0)))


def _urgency_tier(context: SimulationContext) -> int:
    ticks = _global_no_contact_ticks(context)
    if ticks <= _URGENCY_TIER_NORMAL_MAX:
        return 0
    if ticks <= _URGENCY_TIER_BROADEN_MAX:
        return 1
    return 2


def _effective_min_search_distance_cm(tier: int) -> int:
    if tier >= 2:
        return 240
    if tier >= 1:
        return 290
    return MIN_SEARCH_DISTANCE_CM


def _radial_distance_scale(tier: int) -> float:
    if tier >= 2:
        return 1.45
    if tier >= 1:
        return 1.2
    return 1.0


def _anchor_repeat_penalty(anchor_id: str, tier: int) -> float:
    aid = anchor_id.lower()
    if tier >= 2 and "center" in aid:
        return 45.0
    if tier >= 2:
        return 115.0
    if tier >= 1 and "center" in aid:
        return 85.0
    if tier >= 1:
        return 175.0
    return 260.0


def _convergence_anchor_score_bonus(anchor_id: str, tier: int) -> float:
    aid = anchor_id.lower()
    bonus = 0.0
    if "center" in aid:
        bonus += 10.0 + (95.0 if tier >= 1 else 0.0) + (130.0 if tier >= 2 else 0.0)
    if tier >= 1 and "highground" in aid:
        bonus += 55.0
    if tier >= 1 and "water" in aid:
        bonus += 40.0
    return bonus


def _flank_intersection_bonus(anchor_id: str, combatant: CombatantRuntime, context: SimulationContext, tier: int) -> float:
    """Bias opposite teams toward alternating flanks so patrol routes intersect near mid-map."""

    if tier < 1:
        return 0.0
    aid = anchor_id.lower()
    team = str(combatant.snapshot.team_id).lower()
    phase = (int(context.current_tick) // 65 + (0 if team == "a" else 1) + len(context.battle_uuid)) % 2
    prefer_north = phase == 0
    if prefer_north and "north_flank" in aid:
        return 88.0
    if not prefer_north and "south_flank" in aid:
        return 88.0
    return 0.0


def _search_trace_reason_for_pick(*, tier: int, point_id: str) -> str:
    pid = str(point_id).lower()
    if tier <= 0:
        return "search_normal_patrol"
    if tier >= 2:
        return "search_convergence_anchor"
    if "north_flank" in pid or "south_flank" in pid:
        return "search_alternate_flank"
    if "center" in pid:
        return "search_no_contact_urgency"
    return "search_broaden_radius"


@dataclass(frozen=True, slots=True)
class SearchPointSelection:
    point_cm: dict[str, int]
    point_id: str
    reason: str
    candidate_count: int
    path_found: bool
    radius_cm: int = 90
    terrain_utility_score: float | None = None
    search_trace_reason: str = "search_normal_patrol"


def should_select_new_search_point(*, context: SimulationContext, combatant: CombatantRuntime) -> bool:
    """Return whether this combatant needs a new authoritative search point."""

    if combatant.current_search_point_cm is None:
        return True
    tier = _urgency_tier(context)
    idle_limit = MAX_SEARCH_IDLE_TICKS_WITHOUT_REASON
    if tier >= 2:
        idle_limit = 6
    elif tier >= 1:
        idle_limit = 8
    if int(combatant.idle_ticks_without_reason) > idle_limit:
        return True
    point = dict(combatant.current_search_point_cm)
    if context.arena_runtime is not None:
        passability = context.arena_runtime.is_passable(point, _search_movement_profile(context.arena_runtime, combatant))
        if not passability.passable:
            return True
    distance = _distance_points(_position(combatant), point)
    return distance <= max(40, int(combatant.current_search_point_radius_cm))


def _search_movement_profile(arena, combatant):
    """Keep legacy tag semantics; authored maps also enforce actor clearance."""
    profile = {"tags": list(combatant.snapshot.tag_codes)}
    from app.services.combat_v2.footprint_navigation import active
    if active(arena):
        profile["occupancy_radius_cm"] = int(combatant.snapshot.occupancy_radius_cm)
    return profile


def select_search_point(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    reason: str = "no_visible_target",
) -> SearchPointSelection:
    """Select one deterministic, passable search point for a combatant."""

    arena = context.arena_runtime
    if arena is None:
        fallback = {"x": int(combatant.position_x_cm) + (450 if combatant.snapshot.team_id == "a" else -450), "z": int(combatant.position_z_cm)}
        return SearchPointSelection(
            point_cm=fallback,
            point_id=f"fallback:{context.current_tick}",
            reason=reason,
            candidate_count=1,
            path_found=True,
            radius_cm=90,
            search_trace_reason="search_normal_patrol",
        )

    profile = _search_movement_profile(arena, combatant)
    from app.services.combat_v2.footprint_navigation import active as authored_arena
    visible_ids = {
        str(item)
        for item in dict(combatant.perception_state or {}).get("visible_enemy_ids", [])
    }
    known_positions = dict(dict(combatant.perception_state or {}).get("last_known_enemy_positions", {}) or {})
    for target_id in sorted(known_positions):
        if target_id in visible_ids:
            continue
        raw_point = known_positions[target_id]
        if not isinstance(raw_point, dict):
            continue
        point = arena.clamp_to_bounds({"x": int(raw_point.get("x", 0)), "z": int(raw_point.get("z", 0))})
        if arena.is_passable(point, profile).passable:
            if authored_arena(arena) and not arena.find_path(_position(combatant), point, movement_profile=profile).found:
                continue
            return SearchPointSelection(
                point_cm={"x": int(point["x"]), "z": int(point["z"])},
                point_id=f"last_known:{target_id}",
                reason="investigate_last_known_target",
                candidate_count=1,
                path_found=True,
                radius_cm=120,
                search_trace_reason="investigate_last_known_target",
            )

    tier = _urgency_tier(context)
    min_search_distance = _effective_min_search_distance_cm(tier)
    radial_scale = _radial_distance_scale(tier)

    origin = _position(combatant)
    bounds = arena.get_bounds()
    candidates = _explicit_waypoint_candidates(context=context, combatant=combatant, tier=tier)
    candidates.extend(_radial_candidates(context=context, combatant=combatant, min_radius_cm=min_search_distance, distance_scale=radial_scale))
    candidates.extend(_fallback_candidates(bounds=bounds, combatant=combatant))

    scored: list[tuple[float, int, int, int, SearchPointSelection]] = []
    clearance = max(DEFAULT_SEARCH_CLEARANCE_CM, int(combatant.snapshot.occupancy_radius_cm) + 80)
    for candidate in candidates:
        point = arena.clamp_to_bounds(candidate["point"])
        point_id = str(candidate["id"])
        radius_cm = max(40, int(candidate.get("radius_cm", 90)))
        passability = arena.is_passable(point, profile)
        if not passability.passable:
            continue
        if arena.distance_to_nearest_blocker(point) < float(clearance):
            continue
        distance = _distance_points(origin, point)
        if distance < min_search_distance and combatant.last_search_point_cm is not None:
            combatant.search_candidate_rejected += 1
            continue
        if any(_distance_points(recent_point, point) < min_search_distance for recent_point in combatant.recent_search_points_cm[-SEARCH_HISTORY_SIZE:]):
            combatant.search_candidate_rejected += 1
            continue
        path = arena.find_path(origin, point, movement_profile=profile)
        if not path.found:
            combatant.search_path_failed += 1
            continue
        utility = evaluate_position_terrain_utility(combatant, point, arena)
        if utility.score < -150.0:
            continue
        priority = float(candidate.get("priority", 0))
        anchor_id = str(candidate.get("anchor_id", point_id))
        ideal_distance = _ideal_search_distance(combatant)
        distance_score = max(0.0, 300.0 - abs(float(distance - ideal_distance)) * 0.2)
        utility_score = max(-120.0, min(120.0, float(utility.score) * 3.0))
        score = priority + distance_score + utility_score
        score += _team_anchor_bias(combatant=combatant, point=point, anchor_id=anchor_id)
        if anchor_id in combatant.recent_search_point_ids[-SEARCH_HISTORY_SIZE:]:
            score -= _anchor_repeat_penalty(anchor_id, tier)
        score += _convergence_anchor_score_bonus(anchor_id, tier)
        score += _flank_intersection_bonus(anchor_id, combatant, context, tier)
        trace_reason = _search_trace_reason_for_pick(tier=tier, point_id=point_id)
        selection = SearchPointSelection(
            point_cm={"x": int(point["x"]), "z": int(point["z"])},
            point_id=point_id,
            reason=str(candidate.get("reason", reason)),
            candidate_count=len(candidates),
            path_found=True,
            radius_cm=radius_cm,
            terrain_utility_score=round(float(utility.score), 4),
            search_trace_reason=trace_reason,
        )
        scored.append((score, distance, int(point["z"]), int(point["x"]), selection))

    if scored:
        scored.sort(key=lambda item: (-item[0], item[1], -item[2], item[3], item[4].point_id))
        best = scored[0][4]
        tr = _search_trace_reason_for_pick(tier=tier, point_id=best.point_id)
        return SearchPointSelection(
            point_cm=best.point_cm,
            point_id=best.point_id,
            reason=best.reason,
            candidate_count=best.candidate_count,
            path_found=best.path_found,
            radius_cm=best.radius_cm,
            terrain_utility_score=best.terrain_utility_score,
            search_trace_reason=tr,
        )

    safe = arena.clamp_to_bounds(_fallback_candidates(bounds=bounds, combatant=combatant)[0]["point"])
    if authored_arena(arena):
        # Do not propose a fictitious point outside the actor's footprint or
        # across an unreachable solid. Standing still is the legal fallback.
        if not arena.is_passable(safe, profile).passable or not arena.find_path(origin, safe, movement_profile=profile).found:
            safe = origin
    return SearchPointSelection(
        point_cm={"x": int(safe["x"]), "z": int(safe["z"])},
        point_id="fallback:center",
        reason=f"{reason}:fallback",
        candidate_count=len(candidates),
        path_found=False,
        radius_cm=120,
        search_trace_reason=_search_trace_reason_for_pick(tier=tier, point_id="fallback:center"),
    )


def _explicit_waypoint_candidates(
    *, context: SimulationContext, combatant: CombatantRuntime, tier: int
) -> list[dict[str, Any]]:
    arena = context.arena_runtime
    if arena is None:
        return []
    waypoints = list(arena.get_search_waypoints(combatant.snapshot.team_id))
    waypoints.sort(
        key=lambda item: (
            -_team_anchor_bias(
                combatant=combatant,
                point={"x": int(item["x"]), "z": int(item["z"])},
                anchor_id=str(item["id"]),
            ),
            _deterministic_unit(context=context, combatant=combatant, key=f"waypoint:{item['id']}"),
            str(item["id"]),
        )
    )
    rows: list[dict[str, Any]] = []
    for waypoint in waypoints:
        if len(rows) >= MAX_CANDIDATE_ATTEMPTS:
            break
        anchor_id = str(waypoint["id"])
        anchor = {"x": int(waypoint["x"]), "z": int(waypoint["z"])}
        base_radius = max(120, int(waypoint.get("radius_cm", SEARCH_ANCHOR_RADIUS_CM) or SEARCH_ANCHOR_RADIUS_CM))
        anchor_radius = int(round(float(base_radius) * (1.0 + 0.22 * float(tier))))
        for index in range(5):
            if len(rows) >= MAX_CANDIDATE_ATTEMPTS:
                break
            generated = _point_around_anchor(
                context=context,
                combatant=combatant,
                anchor=anchor,
                anchor_id=anchor_id,
                radius_cm=anchor_radius,
                index=index,
            )
            rows.append(
                {
                    "id": f"{anchor_id}:{index}",
                    "anchor_id": anchor_id,
                    "point": generated,
                    "priority": int(waypoint.get("priority", 0)) + 200,
                    "radius_cm": 90,
                    "reason": "anchor_patrol",
                }
            )
        rows.append(
            {
                "id": f"{anchor_id}:fallback_center",
                "anchor_id": anchor_id,
                "point": anchor,
                "priority": int(waypoint.get("priority", 0)) - 20,
                "radius_cm": int(waypoint.get("radius_cm", 90)),
                "reason": "anchor_center_fallback",
            }
        )
    return rows


def _radial_candidates(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    min_radius_cm: int,
    distance_scale: float = 1.0,
) -> list[dict[str, Any]]:
    origin = _position(combatant)
    max_distance = int(round(float(_ideal_search_distance(combatant)) * float(distance_scale)))
    rows: list[dict[str, Any]] = []
    for index in range(SEARCH_CANDIDATE_COUNT):
        angle = _deterministic_unit(context=context, combatant=combatant, key=f"search_angle:{index}") * math.tau
        radius_roll = _deterministic_unit(context=context, combatant=combatant, key=f"search_radius:{index}")
        floor = max(120, int(min_radius_cm))
        span = max(1, int(max_distance) - floor)
        radius = floor + int(round(radius_roll * float(span)))
        rows.append(
            {
                "id": f"radial:{index}",
                "anchor_id": f"radial:{index}",
                "point": {
                    "x": int(round(float(origin["x"]) + math.cos(angle) * float(radius))),
                    "z": int(round(float(origin["z"]) + math.sin(angle) * float(radius))),
                },
                "priority": 0,
                "radius_cm": 90,
            }
        )
    return rows


def _fallback_candidates(*, bounds: Any, combatant: CombatantRuntime) -> list[dict[str, Any]]:
    center_x = int(round((int(bounds.min_x) + int(bounds.max_x)) / 2.0))
    center_z = int(round((int(bounds.min_z) + int(bounds.max_z)) / 2.0))
    forward_x = center_x + (350 if combatant.snapshot.team_id == "a" else -350)
    return [
        {"id": "fallback:center", "anchor_id": "fallback:center", "point": {"x": forward_x, "z": center_z}, "priority": -50, "radius_cm": 120},
        {"id": "fallback:north", "anchor_id": "fallback:north", "point": {"x": center_x, "z": max(int(bounds.min_z), center_z - 650)}, "priority": -60, "radius_cm": 120},
        {"id": "fallback:south", "anchor_id": "fallback:south", "point": {"x": center_x, "z": min(int(bounds.max_z), center_z + 650)}, "priority": -60, "radius_cm": 120},
    ]


def _ideal_search_distance(combatant: CombatantRuntime) -> int:
    vision = max(400, int(combatant.snapshot.vision_range_cm or 0))
    return max(MIN_SEARCH_DISTANCE_CM, min(900, int(round(float(vision) * 0.75))))


def _deterministic_unit(*, context: SimulationContext, combatant: CombatantRuntime, key: str) -> float:
    parts = (
        str(context.seed_fingerprint),
        str(context.battle_uuid),
        str(int(context.current_tick)),
        str(combatant.snapshot.combatant_id),
        str(combatant.search_sequence_index),
        str(combatant.snapshot.slot_index),
        key,
    )
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).digest()
    value = int.from_bytes(digest[:8], byteorder="big", signed=False)
    return float(value) / float(1 << 64)


def remember_selected_search_point(combatant: CombatantRuntime, selection: SearchPointSelection) -> None:
    combatant.search_sequence_index += 1
    combatant.recent_search_point_ids.append(str(selection.point_id).split(":", 1)[0])
    combatant.recent_search_points_cm.append(dict(selection.point_cm))
    del combatant.recent_search_point_ids[:-SEARCH_HISTORY_SIZE]
    del combatant.recent_search_points_cm[:-SEARCH_HISTORY_SIZE]


def _point_around_anchor(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    anchor: dict[str, int],
    anchor_id: str,
    radius_cm: int,
    index: int,
) -> dict[str, int]:
    angle = _deterministic_unit(context=context, combatant=combatant, key=f"anchor:{anchor_id}:angle:{index}") * math.tau
    radius_roll = _deterministic_unit(context=context, combatant=combatant, key=f"anchor:{anchor_id}:radius:{index}")
    radius = int(round(float(radius_cm) * math.sqrt(radius_roll)))
    return {
        "x": int(round(float(anchor["x"]) + math.cos(angle) * float(radius))),
        "z": int(round(float(anchor["z"]) + math.sin(angle) * float(radius))),
    }


def _team_anchor_bias(*, combatant: CombatantRuntime, point: dict[str, int], anchor_id: str) -> float:
    team_id = str(combatant.snapshot.team_id).lower()
    x = int(point["x"])
    score = 0.0
    if team_id == "a":
        score += 80.0 if x <= 250 else -40.0
        if "west" in anchor_id or "water" in anchor_id:
            score += 60.0
    elif team_id == "b":
        score += 80.0 if x >= -250 else -40.0
        if "east" in anchor_id or "highground" in anchor_id:
            score += 60.0
    slot_index = int(combatant.snapshot.slot_index)
    if slot_index % 2 == 0 and int(point["z"]) >= 0:
        score += 20.0
    if slot_index % 2 == 1 and int(point["z"]) <= 0:
        score += 20.0
    return score


def _position(combatant: CombatantRuntime) -> dict[str, int]:
    return {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)}


def _distance_points(a: dict[str, int], b: dict[str, int]) -> int:
    dx = int(b["x"]) - int(a["x"])
    dz = int(b["z"]) - int(a["z"])
    return int(round(math.sqrt(float((dx * dx) + (dz * dz)))))


__all__ = [
    "MIN_SEARCH_DISTANCE_CM",
    "SEARCH_ANCHOR_RADIUS_CM",
    "DEFAULT_SEARCH_CLEARANCE_CM",
    "MAX_CANDIDATE_ATTEMPTS",
    "SearchPointSelection",
    "remember_selected_search_point",
    "select_search_point",
    "should_select_new_search_point",
]
