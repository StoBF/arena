"""Deterministic positioning helpers for canonical Combat V2 movement."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer
from fractions import Fraction as F
from app.services.combat_v2.tactical_contract import active as tactical
from app.services.combat_v2 import tactical_navigation as tn

from app.services.combat_v2.qualified_contract import active as qualified
from app.services.combat_v2 import qualified_geometry as qg
from app.services.combat_v2 import qualified_ai as qa

import hashlib
import math
from dataclasses import dataclass
from typing import Literal

from app.services.combat_v2.effect_runtime import can_move, current_basic_attack_range_cm
from app.services.combat_v2.movement_legalize import legalize_movement_segment
from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.tactical_movement import TacticalMovementRuntime
from app.services.combat_v2.threat_runtime import threat_against_combatant
from app.services.combat_v2.terrain_utility import evaluate_position_terrain_utility


MovementReason = Literal["engage", "hold_range", "kite", "retreat", "reposition", "avoid_hazard"]

_ARENA_HALF_X_CM = 2500
_ARENA_HALF_Z_CM = 2500
_TEAM_A_SAFE_Z_CM = -1600
_TEAM_B_SAFE_Z_CM = 1600
_JITTER_RADIUS_CM = 20
_CAST_SLOW_MOVE_RATIO = 0.45
_PROTECT_ALLY_GUARD_DISTANCE_CM = 220
_RECENT_DAMAGE_REPOSITION_THREAT_MIN = 8
_HOLD_BAND_HALF_WIDTH_BY_ROLE: dict[str, int] = {
    "vanguard": 35,
    "striker": 30,
    "controller": 45,
    "support": 45,
    "other": 30,
}


@dataclass(frozen=True, slots=True)
class MovementDecision:
    """One deterministic movement decision for a Combat V2 combatant."""

    should_move: bool
    movement_reason: MovementReason
    destination_x_cm: int
    destination_z_cm: int
    next_x_cm: int
    next_z_cm: int
    step_cm: int
    preferred_range_cm: int
    hold_min_cm: int
    hold_max_cm: int
    distance_cm: int
    basic_attack_range_cm: int
    current_move_speed_cm_per_tick: int
    safe_point_x_cm: int | None = None
    safe_point_z_cm: int | None = None
    protected_ally_id: str | None = None
    recent_damage_source_id: str | None = None
    path_id: str | None = None
    path_waypoints: tuple[dict[str, int], ...] = ()
    path_next_waypoint_index: int | None = None
    path_fallback_used: bool = False
    movement_intent: str | None = None
    intent_reason: str | None = None
    terrain_utility_score: float | None = None
    avoided_zone_ids: tuple[str, ...] = ()
    preferred_zone_ids: tuple[str, ...] = ()
    terrain_decision_reason: str | None = None
    backpedal: bool = False
    backpedal_bonus_active: bool = False
    backpedal_blocked: bool = False
    facing_target_id: str | None = None

    def payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "movement_reason": self.movement_reason,
            "movement_state": self.movement_reason,
            "movement_intent": self.movement_intent or self.movement_reason,
            "desired_position": {"x": int(self.destination_x_cm), "z": int(self.destination_z_cm)},
            "step_cm": int(self.step_cm),
            "preferred_range_cm": int(self.preferred_range_cm),
            "basic_attack_range_cm": int(self.basic_attack_range_cm),
            "current_move_speed_cm_per_tick": int(self.current_move_speed_cm_per_tick),
            "hold_min_cm": int(self.hold_min_cm),
            "hold_max_cm": int(self.hold_max_cm),
            "distance_cm": int(self.distance_cm),
            "distance_to_target_cm": int(self.distance_cm),
            "safe_point": (
                {"x": int(self.safe_point_x_cm), "z": int(self.safe_point_z_cm)}
                if self.safe_point_x_cm is not None and self.safe_point_z_cm is not None
                else None
            ),
            "protected_ally_id": self.protected_ally_id,
            "recent_damage_source_id": self.recent_damage_source_id,
        }
        if self.intent_reason:
            payload["intent_reason"] = self.intent_reason
        if self.terrain_utility_score is not None:
            payload["terrain_utility_score"] = self.terrain_utility_score
            payload["avoided_zone_ids"] = list(self.avoided_zone_ids)
            payload["preferred_zone_ids"] = list(self.preferred_zone_ids)
            payload["terrain_decision_reason"] = self.terrain_decision_reason or "neutral"
        if self.path_id is not None:
            payload["path_id"] = self.path_id
            payload["path_waypoints"] = list(self.path_waypoints)
            payload["path_next_waypoint_index"] = self.path_next_waypoint_index
            payload["path_fallback_used"] = self.path_fallback_used
        if self.backpedal:
            payload["backpedal"] = True
            payload["backpedal_bonus_active"] = bool(self.backpedal_bonus_active)
            payload["backpedal_blocked"] = bool(self.backpedal_blocked)
            payload["facing_target_id"] = self.facing_target_id
        return payload


@dataclass(frozen=True, slots=True)
class _NavigationResult:
    next_x_cm: int
    next_z_cm: int
    path_id: str | None = None
    path_waypoints: tuple[dict[str, int], ...] = ()
    path_next_waypoint_index: int | None = None
    path_fallback_used: bool = False


@causal_producer
def _legalized_fallback_first_step(
    *,
    context: SimulationContext,
    origin_x: int,
    origin_z: int,
    dest_x: int,
    dest_z: int,
    speed_cm: int,
    radius_cm: int = 0,
    actor_id: str | None = None,
    min_progress_cm: int = 1,
) -> tuple[int, int] | None:
    """When the primary navigation step is fully blocked, try nearby headings (deterministic)."""

    if tactical():
        return tn.fallback_first_step(context=context,origin_x=origin_x,origin_z=origin_z,dest_x=dest_x,dest_z=dest_z,speed_cm=speed_cm,radius_cm=radius_cm,actor_id=actor_id,min_progress_cm=min_progress_cm)

    if context.arena_runtime is None:
        return None
    step = max(1, int(speed_cm))
    vx = float(dest_x - origin_x)
    vz = float(dest_z - origin_z)
    vlen = math.sqrt(max(1e-9, vx * vx + vz * vz))
    vx /= vlen
    vz /= vlen
    candidates: list[tuple[tuple[float, int, int, int], tuple[int, int]]] = []
    for ix in range(-3, 4):
        for iz in range(-3, 4):
            if ix == 0 and iz == 0:
                continue
            nlen = math.sqrt(float(ix * ix + iz * iz))
            fx = float(ix) / nlen
            fz = float(iz) / nlen
            dot = fx * vx + fz * vz
            cand_x = origin_x + int(round(fx * float(step)))
            cand_z = origin_z + int(round(fz * float(step)))
            lx, lz, _bb = legalize_movement_segment(
                context=context,
                old_x=origin_x,
                old_z=origin_z,
                new_x=cand_x,
                new_z=cand_z,
                radius_cm=radius_cm,
                actor_id=actor_id,
            )
            if (lx - origin_x) ** 2 + (lz - origin_z) ** 2 < min_progress_cm ** 2:
                continue
            key = (-dot, abs(ix) + abs(iz), int(iz), int(ix))
            candidates.append((key, (lx, lz)))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


@causal_producer
def decide_movement(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
    move_speed_cm: int,
    is_casting: bool = False,
) -> MovementDecision | None:
    """Return a deterministic positioning decision or ``None`` when holding still."""

    if not can_move(combatant, context.current_tick):
        return None

    speed_cm = max(0, int(move_speed_cm))
    if speed_cm <= 0:
        return None
    if is_casting:
        speed_cm = max(1,round(speed_cm*qa.K("movement.casting"))) if qualified(context) else max(1, int(round(float(speed_cm) * _CAST_SLOW_MOVE_RATIO)))

    distance_cm = _distance_cm(combatant, target)
    attack_range_cm = max(0, int(current_basic_attack_range_cm(combatant)))
    tactical = TacticalMovementRuntime().select_intent(
        context=context,
        combatant=combatant,
        target=target,
    )
    intent = tactical.intent
    preferred_range_cm = int(tactical.profile.preferred_range_cm)
    hold_min_cm, hold_max_cm = _hold_band_cm(
        combatant=combatant,
        preferred_range_cm=preferred_range_cm,
        attack_range_cm=attack_range_cm,
    )
    if intent.intent_type == "hold" or intent.desired_position_cm is None:
        return None
    reason = _legacy_reason_for_intent(intent.intent_type)
    backpedal = intent.intent_type in {"kite", "retreat"}
    if backpedal:
        speed_cm = max(1,round(speed_cm*qa.K("movement.backpedal"))) if qualified(context) else max(1, int(round(float(speed_cm) * 0.65)))
    destination_x = int(intent.desired_position_cm["x"])
    destination_z = int(intent.desired_position_cm["z"])
    debug_score = dict(intent.debug_score or {})
    raw_safe_point = debug_score.get("safe_point") if isinstance(debug_score.get("safe_point"), dict) else None
    safe_x = int(raw_safe_point["x"]) if raw_safe_point is not None else (destination_x if intent.intent_type in {"retreat", "avoid_hazard"} else None)
    safe_z = int(raw_safe_point["z"]) if raw_safe_point is not None else (destination_z if intent.intent_type in {"retreat", "avoid_hazard"} else None)
    protected_ally_id = debug_score.get("protected_ally_id") if isinstance(debug_score.get("protected_ally_id"), str) else None
    recent_damage_source_id = (
        debug_score.get("recent_damage_source_id")
        if isinstance(debug_score.get("recent_damage_source_id"), str)
        else (_recent_damage_source_id(context=context, combatant=combatant) if intent.intent_type == "retreat" else None)
    )
    navigation = _navigate(
        context=context,
        combatant=combatant,
        start_x=int(combatant.position_x_cm),
        start_z=int(combatant.position_z_cm),
        destination_x=destination_x,
        destination_z=destination_z,
        step_cm=speed_cm,
        path_options=intent.path_options,
    )
    ox, oz = int(combatant.position_x_cm), int(combatant.position_z_cm)
    next_x, next_z = navigation.next_x_cm, navigation.next_z_cm
    next_x, next_z, _blocked_by = legalize_movement_segment(
        context=context,
        old_x=ox,
        old_z=oz,
        new_x=int(next_x),
        new_z=int(next_z),
        radius_cm=int(combatant.snapshot.occupancy_radius_cm),
        actor_id=combatant.snapshot.combatant_id,
    )
    path_fallback_used = bool(navigation.path_fallback_used)
    if next_x == ox and next_z == oz:
        fb = _legalized_fallback_first_step(
            context=context,
            origin_x=ox,
            origin_z=oz,
            dest_x=destination_x,
            dest_z=destination_z,
            speed_cm=speed_cm,
            radius_cm=int(combatant.snapshot.occupancy_radius_cm),
            actor_id=combatant.snapshot.combatant_id,
        )
        if fb is not None:
            next_x, next_z = fb
            path_fallback_used = True
    terrain_score = None
    if context.arena_runtime is not None:
        terrain_score = evaluate_position_terrain_utility(combatant, {"x": next_x, "z": next_z}, context.arena_runtime)
    if next_x == ox and next_z == oz:
        return None

    actual_step = _distance_between_points_cm(
        ox,
        oz,
        next_x,
        next_z,
    )
    return MovementDecision(
        should_move=True,
        movement_reason=reason,
        destination_x_cm=destination_x,
        destination_z_cm=destination_z,
        next_x_cm=next_x,
        next_z_cm=next_z,
        step_cm=actual_step,
        preferred_range_cm=preferred_range_cm,
        hold_min_cm=hold_min_cm,
        hold_max_cm=hold_max_cm,
        distance_cm=distance_cm,
        basic_attack_range_cm=attack_range_cm,
        current_move_speed_cm_per_tick=speed_cm,
        safe_point_x_cm=safe_x,
        safe_point_z_cm=safe_z,
        protected_ally_id=protected_ally_id,
        recent_damage_source_id=recent_damage_source_id,
        path_id=navigation.path_id,
        path_waypoints=navigation.path_waypoints,
        path_next_waypoint_index=navigation.path_next_waypoint_index,
        path_fallback_used=path_fallback_used,
        movement_intent=intent.intent_type,
        intent_reason=intent.reason,
        terrain_utility_score=terrain_score.score if terrain_score is not None else None,
        avoided_zone_ids=terrain_score.avoided_zone_ids if terrain_score is not None else (),
        preferred_zone_ids=terrain_score.preferred_zone_ids if terrain_score is not None else (),
        terrain_decision_reason=terrain_score.reason if terrain_score is not None else None,
        backpedal=backpedal,
        backpedal_bonus_active=backpedal,
        backpedal_blocked=False,
        facing_target_id=target.snapshot.combatant_id if backpedal else None,
    )


def in_basic_attack_window(
    *,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
) -> bool:
    """Return whether the combatant should attack instead of repositioning."""

    distance_cm = _distance_cm(combatant, target)
    attack_range_cm = max(0, int(current_basic_attack_range_cm(combatant)))
    if distance_cm > attack_range_cm:
        return False
    profile = TacticalMovementRuntime().profile_for(combatant)
    hp_pct = qa.hp_ratio(combatant) if tactical() else float(combatant.hp) / float(max(1, int(combatant.snapshot.max_hp)))
    if hp_pct <= (tn.threshold(profile.retreat_hp_pct) if tactical() else profile.retreat_hp_pct):
        return False
    if profile.kite_enabled and distance_cm < profile.min_comfort_range_cm:
        return False
    if _should_hold_range(combatant):
        preferred_range_cm = _preferred_range_cm(combatant=combatant, target=target)
        hold_min_cm, _ = _hold_band_cm(
            combatant=combatant,
            preferred_range_cm=preferred_range_cm,
            attack_range_cm=attack_range_cm,
        )
        return distance_cm >= hold_min_cm
    return True


def _movement_reason(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
    distance_cm: int,
    attack_range_cm: int,
    preferred_range_cm: int,
    hold_min_cm: int,
    hold_max_cm: int,
    is_casting: bool,
) -> MovementReason:
    if _should_retreat(context=context, combatant=combatant, target=target):
        return "retreat"

    if _should_protect_ally(context=context, combatant=combatant, target=target):
        return "reposition"

    if _should_reposition_from_recent_damage(context=context, combatant=combatant):
        return "reposition"

    engage_threshold_cm = max(0, max(int(preferred_range_cm), int(attack_range_cm)))
    # Targets outside effective engagement distance should never jitter in place.
    if distance_cm > engage_threshold_cm:
        return "engage"

    hold_profile = _should_hold_range(combatant)
    if hold_profile:
        if distance_cm > hold_max_cm:
            return "engage"
        if distance_cm < hold_min_cm and _role_family(combatant) != "vanguard":
            return "kite"
        if hold_min_cm <= distance_cm <= hold_max_cm:
            return "reposition" if is_casting else "hold_range"
    # Non-hold profiles still need to close before they can apply basic pressure.
    if distance_cm > max(0, int(attack_range_cm)):
        return "engage"
    elif distance_cm < hold_min_cm and _role_family(combatant) != "vanguard":
        return "kite"
    return "hold_range"


def _destination_for_reason(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
    reason: MovementReason,
    preferred_range_cm: int,
    distance_cm: int,
) -> tuple[int, int, int | None, int | None, str | None, str | None]:
    if reason == "retreat":
        safe_x, safe_z = _retreat_safe_point(combatant)
        return safe_x, safe_z, safe_x, safe_z, None, _recent_damage_source_id(context=context, combatant=combatant)
    if reason == "kite":
        x, z = _kite_position(combatant=combatant, target=target)
        return x, z, None, None, None, None
    if reason == "hold_range" or reason == "reposition":
        guard = _protect_ally_guard_position(context=context, combatant=combatant, threat=target)
        if guard is not None:
            x, z, protected_ally_id = guard
            return x, z, None, None, protected_ally_id, None
        recent = _recent_damage_reposition(context=context, combatant=combatant)
        if recent is not None:
            x, z, recent_damage_source_id = recent
            return x, z, None, None, None, recent_damage_source_id
        x, z = _jitter_position(context=context, combatant=combatant)
        return x, z, None, None, None, None
    x, z = _desired_engagement_position(
        combatant=combatant,
        target=target,
        preferred_range_cm=preferred_range_cm,
        distance_cm=distance_cm,
    )
    return x, z, None, None, None, None


def _preferred_range_cm(*, combatant: CombatantRuntime, target: CombatantRuntime) -> int:
    explicit = max(0, int(combatant.snapshot.preferred_range_cm))
    if explicit > 0:
        return explicit
    role_default = _role_default_preferred_range_cm(combatant)
    if role_default > 0:
        return role_default
    return max(0, int(current_basic_attack_range_cm(combatant)))


def _hold_band_cm(
    *,
    combatant: CombatantRuntime,
    preferred_range_cm: int,
    attack_range_cm: int,
) -> tuple[int, int]:
    preferred = max(0, int(preferred_range_cm))
    role = _role_family(combatant)
    if _should_hold_range(combatant):
        reachable_anchor_cm = preferred
    else:
        reachable_anchor_cm = min(preferred, max(0, int(attack_range_cm)))
    half_width = _HOLD_BAND_HALF_WIDTH_BY_ROLE.get(role, _HOLD_BAND_HALF_WIDTH_BY_ROLE["other"])
    hold_min = max(0, reachable_anchor_cm - half_width)
    hold_max = reachable_anchor_cm + half_width
    if not _should_hold_range(combatant):
        hold_max = min(max(0, int(attack_range_cm)), hold_max)
    return hold_min, hold_max


def _should_hold_range(combatant: CombatantRuntime) -> bool:
    role = _role_family(combatant)
    best_skill_range_cm = _best_offensive_skill_range_cm(combatant)
    basic_range_cm = int(combatant.snapshot.basic_attack_range_cm)
    has_real_ranged_action = best_skill_range_cm > max(basic_range_cm, int(combatant.snapshot.occupancy_radius_cm) * 3) + 50
    if role in {"controller", "support"}:
        return has_real_ranged_action
    raw_role = str(combatant.snapshot.primary_role or "").strip().lower()
    if raw_role in {"ranger", "ranged"}:
        return has_real_ranged_action
    preferred_range_cm = int(combatant.snapshot.preferred_range_cm)
    if preferred_range_cm <= 0 or basic_range_cm <= 0:
        return False
    return has_real_ranged_action and preferred_range_cm > max(basic_range_cm, int(combatant.snapshot.occupancy_radius_cm) * 3) + 50


def _best_offensive_skill_range_cm(combatant: CombatantRuntime) -> int:
    ranges = [
        int(skill.range_cm)
        for skill in combatant.snapshot.skills
        if str(skill.target_team).strip().upper() == "ENEMY" and int(skill.range_cm) > 0
    ]
    return max(ranges, default=0)


def _should_retreat(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
) -> bool:
    max_hp = max(1, int(combatant.snapshot.max_hp))
    hp_pct = qa.hp_ratio(combatant) if tactical() else float(combatant.hp) / float(max_hp)
    role = _role_family(combatant)
    incoming_threat = threat_against_combatant(
        target=combatant,
        source_combatant_id=target.snapshot.combatant_id,
    )
    if role == "vanguard":
        return hp_pct < (F('.12') if tactical() else 0.12) and incoming_threat >= max(1, max_hp // 8)
    if hp_pct < (F('.22') if tactical() else 0.22):
        return True
    if hp_pct < (F('.45') if tactical() else 0.45) and incoming_threat >= max(10, max_hp // 4):
        return True
    return False


def _should_protect_ally(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
) -> bool:
    protected = _protected_ally(context=context, combatant=combatant)
    if protected is None:
        return False
    if protected.snapshot.combatant_id == combatant.snapshot.combatant_id:
        return False
    distance_to_ally = _distance_cm(combatant, protected)
    if distance_to_ally > _PROTECT_ALLY_GUARD_DISTANCE_CM:
        return True
    distance_threat_to_ally = _distance_cm(target, protected)
    return distance_threat_to_ally < _PROTECT_ALLY_GUARD_DISTANCE_CM


def _should_reposition_from_recent_damage(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
) -> bool:
    source = _recent_damage_source(context=context, combatant=combatant)
    if source is None:
        return False
    threat = threat_against_combatant(
        target=combatant,
        source_combatant_id=source.snapshot.combatant_id,
    )
    if threat < _RECENT_DAMAGE_REPOSITION_THREAT_MIN:
        return False
    return _distance_cm(combatant, source) < max(
        int(combatant.snapshot.preferred_range_cm),
        int(current_basic_attack_range_cm(combatant)),
        int(combatant.snapshot.occupancy_radius_cm) * 4,
    )


def _desired_engagement_position(
    *,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
    preferred_range_cm: int,
    distance_cm: int,
) -> tuple[int, int]:
    if distance_cm <= 0:
        return _clamp_to_arena(int(combatant.position_x_cm) + 10, int(combatant.position_z_cm))
    dx = int(target.position_x_cm) - int(combatant.position_x_cm)
    dz = int(target.position_z_cm) - int(combatant.position_z_cm)
    if tactical():
        point=tn.offset(target.position_x_cm,target.position_z_cm,-dx,-dz,max(1,distance_cm),preferred_range_cm)
        return _clamp_to_arena(point['x'],point['z'])
    ratio = float(preferred_range_cm) / float(max(1, distance_cm))
    desired_x = int(round(float(target.position_x_cm) - (float(dx) * ratio)))
    desired_z = int(round(float(target.position_z_cm) - (float(dz) * ratio)))
    return _clamp_to_arena(desired_x, desired_z)


def _kite_position(*, combatant: CombatantRuntime, target: CombatantRuntime) -> tuple[int, int]:
    distance_cm = max(1, _distance_cm(combatant, target))
    dx = int(combatant.position_x_cm) - int(target.position_x_cm)
    dz = int(combatant.position_z_cm) - int(target.position_z_cm)
    kite_distance_cm = max(120, int(combatant.snapshot.preferred_range_cm) // 2)
    if tactical():
        point=tn.offset(combatant.position_x_cm,combatant.position_z_cm,dx,dz,distance_cm,kite_distance_cm)
        return _clamp_to_arena(point['x'],point['z'])
    x = int(round(float(combatant.position_x_cm) + (float(dx) / float(distance_cm)) * float(kite_distance_cm)))
    z = int(round(float(combatant.position_z_cm) + (float(dz) / float(distance_cm)) * float(kite_distance_cm)))
    return _clamp_to_arena(x, z)


def _retreat_safe_point(combatant: CombatantRuntime) -> tuple[int, int]:
    safe_z = _TEAM_A_SAFE_Z_CM if combatant.snapshot.team_id == "a" else _TEAM_B_SAFE_Z_CM
    safe_x = round(F(combatant.position_x_cm,2)) if tactical() else int(round(float(combatant.position_x_cm) * 0.5))
    return _clamp_to_arena(safe_x, safe_z)


def _protect_ally_guard_position(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    threat: CombatantRuntime,
) -> tuple[int, int, str] | None:
    protected = _protected_ally(context=context, combatant=combatant)
    if protected is None or protected.snapshot.combatant_id == combatant.snapshot.combatant_id:
        return None
    distance_cm = max(1, _distance_cm(protected, threat))
    dx = int(threat.position_x_cm) - int(protected.position_x_cm)
    dz = int(threat.position_z_cm) - int(protected.position_z_cm)
    guard_distance = max(
        int(protected.snapshot.occupancy_radius_cm) + int(combatant.snapshot.occupancy_radius_cm) + 20,
        min(_PROTECT_ALLY_GUARD_DISTANCE_CM, int(combatant.snapshot.basic_attack_range_cm)),
    )
    if tactical():
        point=tn.offset(protected.position_x_cm,protected.position_z_cm,dx,dz,distance_cm,guard_distance)
        x,z=_clamp_to_arena(point['x'],point['z'])
        return x,z,protected.snapshot.combatant_id
    x = int(round(float(protected.position_x_cm) + (float(dx) / float(distance_cm)) * float(guard_distance)))
    z = int(round(float(protected.position_z_cm) + (float(dz) / float(distance_cm)) * float(guard_distance)))
    clamped_x, clamped_z = _clamp_to_arena(x, z)
    return clamped_x, clamped_z, protected.snapshot.combatant_id


def _recent_damage_reposition(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
) -> tuple[int, int, str] | None:
    source = _recent_damage_source(context=context, combatant=combatant)
    if source is None:
        return None
    distance_cm = max(1, _distance_cm(combatant, source))
    dx = int(combatant.position_x_cm) - int(source.position_x_cm)
    dz = int(combatant.position_z_cm) - int(source.position_z_cm)
    reposition_distance_cm = max(120, int(combatant.snapshot.occupancy_radius_cm) * 3)
    if tactical():
        point=tn.offset(combatant.position_x_cm,combatant.position_z_cm,dx,dz,distance_cm,reposition_distance_cm)
        x,z=_clamp_to_arena(point['x'],point['z'])
        return x,z,source.snapshot.combatant_id
    x = int(round(float(combatant.position_x_cm) + (float(dx) / float(distance_cm)) * float(reposition_distance_cm)))
    z = int(round(float(combatant.position_z_cm) + (float(dz) / float(distance_cm)) * float(reposition_distance_cm)))
    clamped_x, clamped_z = _clamp_to_arena(x, z)
    return clamped_x, clamped_z, source.snapshot.combatant_id


def _recent_damage_source(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
) -> CombatantRuntime | None:
    source_id = _recent_damage_source_id(context=context, combatant=combatant)
    if source_id is None:
        return None
    source = context.combatants_by_id.get(source_id)
    if source is None or source.state == "dead" or int(source.hp) <= 0:
        return None
    if source.snapshot.team_id == combatant.snapshot.team_id:
        return None
    return source


def _recent_damage_source_id(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
) -> str | None:
    if combatant.last_attacker_id not in (None, ""):
        return combatant.last_attacker_id
    if not combatant.threat_from_combatant_id:
        return None
    return sorted(
        combatant.threat_from_combatant_id,
        key=lambda source_id: (
            -int(combatant.threat_from_combatant_id.get(source_id, 0)),
            str(source_id),
        ),
    )[0]


def _protected_ally(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
) -> CombatantRuntime | None:
    hero_id = _directive_hero_id(
        combatant=combatant,
        key="protected_ally",
        board_marker_key="protect_hero_id",
    )
    protected = context.combatant_for_hero_id(hero_id)
    if protected is None or protected.snapshot.team_id != combatant.snapshot.team_id:
        return None
    if protected.state == "dead" or int(protected.hp) <= 0:
        return None
    return protected


def _directive_hero_id(
    *,
    combatant: CombatantRuntime,
    key: str,
    board_marker_key: str,
) -> int | str | None:
    team_directive = dict(combatant.snapshot.team_directive or {})
    board_markers = dict(team_directive.get("board_markers") or {})
    return team_directive.get(key) or board_markers.get(board_marker_key)


@causal_producer
def _jitter_position(*, context: SimulationContext, combatant: CombatantRuntime) -> tuple[int, int]:
    angle_roll = _deterministic_roll(
        context=context,
        combatant=combatant,
        key="jitter_angle",
    )
    radius_roll = _deterministic_roll(
        context=context,
        combatant=combatant,
        key="jitter_radius",
    )
    if tactical():
        x,z=tn.jitter(combatant.position_x_cm,combatant.position_z_cm,angle_roll,round(radius_roll*_JITTER_RADIUS_CM))
        return _clamp_to_arena(x,z)
    angle = angle_roll * math.tau
    radius = int(round(radius_roll * float(_JITTER_RADIUS_CM)))
    x = int(round(float(combatant.position_x_cm) + math.cos(angle) * float(radius)))
    z = int(round(float(combatant.position_z_cm) + math.sin(angle) * float(radius)))
    return _clamp_to_arena(x, z)


@causal_producer
def _navigate(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    start_x: int,
    start_z: int,
    destination_x: int,
    destination_z: int,
    step_cm: int,
    path_options=None,
) -> _NavigationResult:
    path_navigation = _path_navigation_if_needed(
        context=context,
        combatant=combatant,
        start_x=start_x,
        start_z=start_z,
        destination_x=destination_x,
        destination_z=destination_z,
        step_cm=step_cm,
        path_options=path_options,
    )
    if path_navigation is not None:
        return path_navigation

    from app.services.combat_v2.footprint_navigation import active as footprint_active
    if footprint_active(context.arena_runtime):
        # The canonical layout owns geometry; legacy fabricated obstacles must
        # never influence these maps. The segment is legalized by the caller.
        next_x, next_z = _step_toward_point(start_x=start_x, start_z=start_z,
            target_x=destination_x, target_z=destination_z, step_cm=max(0, int(step_cm)))
        return _NavigationResult(next_x_cm=next_x, next_z_cm=next_z)

    next_x, next_z = _step_toward_point(
        start_x=start_x,
        start_z=start_z,
        target_x=destination_x,
        target_z=destination_z,
        step_cm=max(0, int(step_cm)),
    )
    for obstacle in _arena_obstacles():
        if not _point_inside_obstacle(next_x, next_z, obstacle):
            continue
        closest_x = max(obstacle[0] - obstacle[2], min(start_x, obstacle[0] + obstacle[2]))
        closest_z = max(obstacle[1] - obstacle[3], min(start_z, obstacle[1] + obstacle[3]))
        dx = start_x - closest_x
        dz = start_z - closest_z
        if tactical():
            side_x,side_z=tn.normalized_point(start_x,start_z,dz,-dx,step_cm)
            clamped_x,clamped_z=_clamp_to_arena(side_x,side_z)
            return _NavigationResult(next_x_cm=clamped_x,next_z_cm=clamped_z)
        norm = math.sqrt(float(dx * dx) + float(dz * dz)) or 1.0
        side_x = int(round(float(start_x) + (float(dz) / norm) * float(step_cm)))
        side_z = int(round(float(start_z) - (float(dx) / norm) * float(step_cm)))
        clamped_x, clamped_z = _clamp_to_arena(side_x, side_z)
        return _NavigationResult(next_x_cm=clamped_x, next_z_cm=clamped_z)
    clamped_x, clamped_z = _clamp_to_arena(next_x, next_z)
    return _NavigationResult(next_x_cm=clamped_x, next_z_cm=clamped_z)


@causal_producer
def _path_navigation_if_needed(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    start_x: int,
    start_z: int,
    destination_x: int,
    destination_z: int,
    step_cm: int,
    path_options=None,
) -> _NavigationResult | None:
    arena_runtime = getattr(context, "arena_runtime", None)
    if arena_runtime is None:
        return None
    start = {"x": start_x, "z": start_z}
    goal = {"x": destination_x, "z": destination_z}
    from app.services.combat_v2.footprint_navigation import active as footprint_active, blocked
    movement_profile = {"tags": list(combatant.snapshot.tag_codes)}
    if footprint_active(arena_runtime):
        movement_profile["occupancy_radius_cm"] = int(combatant.snapshot.occupancy_radius_cm)
        if blocked(arena_runtime, start, goal, movement_profile["occupancy_radius_cm"]) is None:
            return None
    else:
        if not arena_runtime.is_passable(start).passable:
            return None
        if not arena_runtime.segment_intersects_blocker(start, goal):
            return None
    path = arena_runtime.find_path(start, goal, movement_profile=movement_profile, path_options=path_options)
    if not path.found or len(path.waypoints) <= 1:
        return None

    waypoint_index = 1
    next_waypoint = path.waypoints[waypoint_index]
    next_x, next_z = _step_toward_point(
        start_x=start_x,
        start_z=start_z,
        target_x=int(next_waypoint.position_cm["x"]),
        target_z=int(next_waypoint.position_cm["z"]),
        step_cm=max(0, int(step_cm)),
    )
    path_id = f"{combatant.snapshot.combatant_id}:{context.current_tick}:{path.goal_cell.x}:{path.goal_cell.z}"
    combatant.current_path_id = path_id
    combatant.current_path_waypoints = [dict(waypoint.position_cm) for waypoint in path.waypoints]
    combatant.current_path_index = waypoint_index
    combatant.path_goal_cm = {"x": int(destination_x), "z": int(destination_z)}
    return _NavigationResult(
        next_x_cm=next_x,
        next_z_cm=next_z,
        path_id=path_id,
        path_waypoints=tuple(dict(waypoint.position_cm) for waypoint in path.waypoints),
        path_next_waypoint_index=waypoint_index,
        path_fallback_used=bool(path.fallback_used),
    )


def _legacy_reason_for_intent(intent_type: str) -> MovementReason:
    if intent_type == "approach" or intent_type == "pressure":
        return "engage"
    if intent_type == "maintain_range":
        return "hold_range"
    if intent_type == "regroup":
        return "reposition"
    if intent_type == "avoid_hazard":
        return "avoid_hazard"
    if intent_type == "kite":
        return "kite"
    if intent_type == "retreat":
        return "retreat"
    return "hold_range"


def _step_toward_point(
    *,
    start_x: int,
    start_z: int,
    target_x: int,
    target_z: int,
    step_cm: int,
) -> tuple[int, int]:
    if qualified():
        return qg.step(start_x,start_z,target_x,target_z,max(0,step_cm))
    dx = int(target_x - start_x)
    dz = int(target_z - start_z)
    distance_sq = (dx * dx) + (dz * dz)
    if distance_sq <= 0 or step_cm <= 0:
        return start_x, start_z

    distance_cm = math.sqrt(distance_sq)
    ratio = min(1.0, float(step_cm) / distance_cm)
    new_x = start_x + int(round(dx * ratio))
    new_z = start_z + int(round(dz * ratio))
    if new_x != start_x or new_z != start_z:
        return new_x, new_z

    if abs(dx) >= abs(dz) and dx != 0:
        return start_x + (1 if dx > 0 else -1), start_z
    if dz != 0:
        return start_x, start_z + (1 if dz > 0 else -1)
    return start_x, start_z


def _arena_obstacles() -> tuple[tuple[int, int, int, int], ...]:
    return (
        (1000, 1000, 250, 250),
        (-1000, 1000, 250, 250),
        (1000, -1000, 250, 250),
        (-1000, -1000, 250, 250),
    )


def _point_inside_obstacle(x: int, z: int, obstacle: tuple[int, int, int, int]) -> bool:
    return abs(int(x) - obstacle[0]) < obstacle[2] and abs(int(z) - obstacle[1]) < obstacle[3]


def _role_default_preferred_range_cm(combatant: CombatantRuntime) -> int:
    role = _role_family(combatant)
    if role == "vanguard":
        return 150
    if role == "controller":
        return 800
    if role == "support":
        return 1000
    if role == "striker":
        return max(200, int(combatant.snapshot.basic_attack_range_cm))
    return max(100, int(combatant.snapshot.basic_attack_range_cm))


def _role_family(combatant: CombatantRuntime) -> str:
    role = str(combatant.snapshot.primary_role or "").strip().lower()
    if role in {"vanguard", "tank"}:
        return "vanguard"
    if role in {"controller", "control"}:
        return "controller"
    if role in {"support", "healer"}:
        return "support"
    if role in {"striker", "assassin", "ranger", "ranged"}:
        return "striker"
    return "other"


def _distance_cm(source: CombatantRuntime, target: CombatantRuntime) -> int:
    return _distance_between_points_cm(
        int(source.position_x_cm),
        int(source.position_z_cm),
        int(target.position_x_cm),
        int(target.position_z_cm),
    )


def _distance_between_points_cm(origin_x: int, origin_z: int, target_x: int, target_z: int) -> int:
    dx = int(target_x) - int(origin_x)
    dz = int(target_z) - int(origin_z)
    return qg.round_sqrt(qg.norm2(dx,dz)) if qualified() else int(round(math.sqrt(float((dx * dx) + (dz * dz)))))


def _clamp_to_arena(x: int, z: int) -> tuple[int, int]:
    return (
        max(-_ARENA_HALF_X_CM, min(int(x), _ARENA_HALF_X_CM)),
        max(-_ARENA_HALF_Z_CM, min(int(z), _ARENA_HALF_Z_CM)),
    )


@causal_producer
def _deterministic_roll(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    key: str,
) -> float:
    parts = (
        str(context.seed_fingerprint),
        str(context.battle_uuid),
        str(int(context.current_tick)),
        combatant.snapshot.combatant_id,
        key,
    )
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).digest()
    value = int.from_bytes(digest[:8], byteorder="big", signed=False)
    if tactical():
        return F(value,1<<64)
    return float(value) / float(1 << 64)


__all__ = [
    "MovementDecision",
    "MovementReason",
    "decide_movement",
    "in_basic_attack_window",
]
