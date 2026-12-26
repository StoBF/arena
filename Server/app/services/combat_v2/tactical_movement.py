"""Deterministic tactical movement intent selection for Combat V2 Arena V2."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from app.services.combat_v2.qualified_contract import active as qualified
from app.services.combat_v2 import qualified_geometry as qg
from app.services.combat_v2 import qualified_ai as qa

import math
from fractions import Fraction as F
from app.services.combat_v2.tactical_contract import active as tactical
from app.services.combat_v2 import tactical_navigation as tn
from dataclasses import dataclass, field
from typing import Any, Literal, Mapping

from app.services.combat_v2.arena.pathfinding_runtime import PathfindingOptions
from app.services.combat_v2.backpedal_engagement import (
    should_force_reengage_approach,
    should_pressure_chase_target,
)
from app.services.combat_v2.effect_runtime import current_basic_attack_range_cm
from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.terrain_utility import evaluate_position_terrain_utility
from app.services.combat_v2.threat_runtime import threat_against_combatant


RETREAT_ENTRY_HP_PCT = 0.35
RETREAT_BURST_THREAT_FLOOR = 12

MovementIntentType = Literal[
    "approach",
    "pressure",
    "maintain_range",
    "retreat",
    "kite",
    "regroup",
    "avoid_hazard",
    "hold",
]


@dataclass(frozen=True, slots=True)
class MovementIntent:
    intent_type: MovementIntentType
    target_combatant_id: str | None = None
    desired_position_cm: dict[str, int] | None = None
    desired_range_cm: int | None = None
    reason: str = ""
    priority: int = 0
    path_options: PathfindingOptions = field(default_factory=PathfindingOptions)
    debug_score: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class TacticalMovementProfile:
    combatant_id: str
    role: str
    preferred_range_cm: int
    min_comfort_range_cm: int
    max_comfort_range_cm: int
    retreat_hp_pct: float
    kite_enabled: bool
    regroup_enabled: bool
    avoid_hazards: bool
    role_weighting: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TacticalMovementDecision:
    intent: MovementIntent
    profile: TacticalMovementProfile
    distance_cm: int | None = None


class TacticalMovementRuntime:
    """Select one explainable movement intent per combatant."""

    intent_lock_ticks = 5

    def profile_for(self, combatant: CombatantRuntime) -> TacticalMovementProfile:
        role = _role_family(combatant)
        basic_range = max(0, int(current_basic_attack_range_cm(combatant)))
        best_skill_range = _best_offensive_skill_range(combatant)

        if role == "vanguard":
            preferred = basic_range or 180
            return TacticalMovementProfile(
                combatant_id=combatant.snapshot.combatant_id,
                role=role,
                preferred_range_cm=max(120, min(260, preferred)),
                min_comfort_range_cm=80,
                max_comfort_range_cm=260,
                retreat_hp_pct=0.18,
                kite_enabled=False,
                regroup_enabled=False,
                avoid_hazards=True,
            )
        if role == "controller":
            if best_skill_range <= max(basic_range + 80, 0):
                preferred = min(250, max(120, basic_range or int(combatant.snapshot.preferred_range_cm) or 180))
                return TacticalMovementProfile(
                    combatant_id=combatant.snapshot.combatant_id,
                    role=role,
                    preferred_range_cm=preferred,
                    min_comfort_range_cm=80,
                    max_comfort_range_cm=max(basic_range, preferred) + 30,
                    retreat_hp_pct=0.24,
                    kite_enabled=False,
                    regroup_enabled=False,
                    avoid_hazards=True,
                )
            preferred = max(best_skill_range, basic_range, int(combatant.snapshot.preferred_range_cm), 550)
            return TacticalMovementProfile(
                combatant_id=combatant.snapshot.combatant_id,
                role=role,
                preferred_range_cm=preferred,
                min_comfort_range_cm=max(350, preferred - 180),
                max_comfort_range_cm=preferred + 180,
                retreat_hp_pct=0.30,
                kite_enabled=True,
                regroup_enabled=False,
                avoid_hazards=True,
            )
        if role == "support":
            if best_skill_range <= max(basic_range + 80, 0):
                preferred = min(250, max(120, basic_range or int(combatant.snapshot.preferred_range_cm) or 180))
                return TacticalMovementProfile(
                    combatant_id=combatant.snapshot.combatant_id,
                    role=role,
                    preferred_range_cm=preferred,
                    min_comfort_range_cm=80,
                    max_comfort_range_cm=max(basic_range, preferred) + 30,
                    retreat_hp_pct=0.28,
                    kite_enabled=False,
                    regroup_enabled=True,
                    avoid_hazards=True,
                )
            preferred = max(best_skill_range, basic_range, int(combatant.snapshot.preferred_range_cm), 650)
            return TacticalMovementProfile(
                combatant_id=combatant.snapshot.combatant_id,
                role=role,
                preferred_range_cm=min(750, preferred),
                min_comfort_range_cm=max(360, min(750, preferred) - 180),
                max_comfort_range_cm=min(930, preferred + 180),
                retreat_hp_pct=0.35,
                kite_enabled=True,
                regroup_enabled=True,
                avoid_hazards=True,
            )
        if role == "striker" and max(best_skill_range, basic_range) >= 450:
            preferred = max(best_skill_range, basic_range, int(combatant.snapshot.preferred_range_cm), 550)
            return TacticalMovementProfile(
                combatant_id=combatant.snapshot.combatant_id,
                role=role,
                preferred_range_cm=preferred,
                min_comfort_range_cm=max(320, preferred - 180),
                max_comfort_range_cm=preferred + 150,
                retreat_hp_pct=0.24,
                kite_enabled=True,
                regroup_enabled=False,
                avoid_hazards=True,
            )

        preferred = max(80, int(combatant.snapshot.preferred_range_cm) or basic_range or 220)
        preferred = min(250, preferred)
        return TacticalMovementProfile(
            combatant_id=combatant.snapshot.combatant_id,
            role=role,
            preferred_range_cm=preferred,
            min_comfort_range_cm=90,
            max_comfort_range_cm=max(basic_range, preferred) + 30,
            retreat_hp_pct=0.22,
            kite_enabled=False,
            regroup_enabled=False,
            avoid_hazards=True,
        )

    @causal_producer
    def select_intent(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime | None,
    ) -> TacticalMovementDecision:
        from app.services.combat_v2.qualified_evidence import note
        note(context,combatant,'tactical_movement.select_intent','Retreat thresholds, position preferences and terrain utility composition remain partially qualified')
        profile = self.profile_for(combatant)
        distance = _distance_cm(combatant, target) if target is not None else None

        hazard_intent = self._avoid_hazard_intent(context=context, combatant=combatant, profile=profile)
        if hazard_intent is not None:
            return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=hazard_intent, distance=distance)

        if target is not None:
            protect_intent = self._protect_ally_intent(context=context, combatant=combatant, target=target, profile=profile)
            if protect_intent is not None:
                return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=protect_intent, distance=distance)

            if int(combatant.forced_reengage_until_tick) > int(context.current_tick):
                assert distance is not None
                attack_range = max(0, int(current_basic_attack_range_cm(combatant)))
                if distance <= attack_range:
                    return self._apply_hysteresis(
                        context=context,
                        combatant=combatant,
                        profile=profile,
                        intent=MovementIntent(
                            intent_type="hold",
                            target_combatant_id=target.snapshot.combatant_id,
                            desired_range_cm=profile.preferred_range_cm,
                            reason="forced_reengage_lockout",
                            priority=0,
                            debug_score={"forced_reengage_until_tick": int(combatant.forced_reengage_until_tick)},
                        ),
                        distance=distance,
                    )
                point = _position_at_range(
                    combatant=combatant,
                    target=target,
                    desired_range_cm=min(profile.preferred_range_cm, attack_range),
                    context=context,
                )
                return self._apply_hysteresis(
                    context=context,
                    combatant=combatant,
                    profile=profile,
                    intent=MovementIntent(
                        intent_type="approach",
                        target_combatant_id=target.snapshot.combatant_id,
                        desired_position_cm=point,
                        desired_range_cm=profile.preferred_range_cm,
                        reason="forced_reengage_lockout",
                        priority=96,
                        path_options=PathfindingOptions(avoid_hazards=True),
                        debug_score={"forced_reengage_until_tick": int(combatant.forced_reengage_until_tick)},
                    ),
                    distance=distance,
                )

            recent_damage_intent = self._recent_damage_reposition_intent(
                context=context,
                combatant=combatant,
                target=target,
                profile=profile,
            )
            if recent_damage_intent is not None:
                return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=recent_damage_intent, distance=distance)

            forced, freason = should_force_reengage_approach(combatant=combatant, target=target)
            if forced and distance is not None:
                point = _position_at_range(
                    combatant=combatant,
                    target=target,
                    desired_range_cm=min(
                        profile.preferred_range_cm,
                        max(0, int(current_basic_attack_range_cm(combatant))),
                    ),
                    context=context,
                )
                intent = MovementIntent(
                    intent_type="approach",
                    target_combatant_id=target.snapshot.combatant_id,
                    desired_position_cm=point,
                    desired_range_cm=profile.preferred_range_cm,
                    reason=str(freason or "reengage_after_retreat_budget"),
                    priority=95,
                    path_options=PathfindingOptions(avoid_hazards=True),
                    debug_score={"distance_cm": distance, "reengage": True},
                )
                return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=intent, distance=distance)

            retreat_intent = self._retreat_intent(context=context, combatant=combatant, target=target, profile=profile)
            if retreat_intent is not None:
                return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=retreat_intent, distance=distance)

            kite_intent = self._kite_intent(context=context, combatant=combatant, target=target, profile=profile)
            if kite_intent is not None:
                return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=kite_intent, distance=distance)

            assert distance is not None
            if distance > max(0, int(current_basic_attack_range_cm(combatant))) and not profile.kite_enabled:
                use_pressure = should_pressure_chase_target(combatant=combatant, target=target)
                intent_type: MovementIntentType = "pressure" if use_pressure else "approach"
                pressure_stall = bool(use_pressure and not bool(target.is_backpedaling))
                intent = MovementIntent(
                    intent_type=intent_type,
                    target_combatant_id=target.snapshot.combatant_id,
                    desired_position_cm=_position_at_range(
                        combatant=combatant,
                        target=target,
                        desired_range_cm=min(
                            profile.preferred_range_cm,
                            max(0, int(current_basic_attack_range_cm(combatant))),
                        ),
                        context=context,
                    ),
                    desired_range_cm=profile.preferred_range_cm,
                    reason=(
                        "pressure_anti_stall_no_damage"
                        if pressure_stall
                        else ("pressure_backpedaling_target" if use_pressure else "outside_attack_range")
                    ),
                    priority=58 if use_pressure else 55,
                    path_options=PathfindingOptions(avoid_hazards=True),
                    debug_score={"distance_cm": distance, "pressure": use_pressure},
                )
                return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=intent, distance=distance)
            if distance < profile.min_comfort_range_cm:
                intent = self._maintain_or_kite_intent(context=context, combatant=combatant, target=target, profile=profile)
                return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=intent, distance=distance)
            if distance > profile.max_comfort_range_cm:
                use_pressure = should_pressure_chase_target(combatant=combatant, target=target)
                intent_type = "pressure" if use_pressure else "approach"
                pressure_stall = bool(use_pressure and not bool(target.is_backpedaling))
                intent = MovementIntent(
                    intent_type=intent_type,
                    target_combatant_id=target.snapshot.combatant_id,
                    desired_position_cm=_position_at_range(
                        combatant=combatant,
                        target=target,
                        desired_range_cm=profile.preferred_range_cm,
                        context=context,
                    ),
                    desired_range_cm=profile.preferred_range_cm,
                    reason=(
                        "pressure_anti_stall_no_damage"
                        if pressure_stall
                        else ("pressure_backpedaling_target" if use_pressure else "target_outside_comfort_range")
                    ),
                    priority=53 if use_pressure else 50,
                    path_options=PathfindingOptions(avoid_hazards=True),
                    debug_score={"distance_cm": distance, "pressure": use_pressure},
                )
                return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=intent, distance=distance)
            return self._apply_hysteresis(
                context=context,
                combatant=combatant,
                profile=profile,
                intent=MovementIntent(
                    intent_type="hold",
                    target_combatant_id=target.snapshot.combatant_id,
                    desired_range_cm=profile.preferred_range_cm,
                    reason="inside_comfort_range",
                    priority=0,
                ),
                distance=distance,
            )

        regroup = self._regroup_intent(context=context, combatant=combatant, profile=profile)
        return self._apply_hysteresis(context=context, combatant=combatant, profile=profile, intent=regroup, distance=None)

    def _avoid_hazard_intent(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        profile: TacticalMovementProfile,
    ) -> MovementIntent | None:
        if not profile.avoid_hazards or context.arena_runtime is None:
            return None
        point = _position(combatant)
        passability = context.arena_runtime.is_passable(point)
        utility = evaluate_position_terrain_utility(combatant, point, context.arena_runtime)
        if passability.hazard_risk <= 0.0 or utility.score >= 0.0:
            return None
        if _has_hazard_immunity(combatant, passability.terrain_tags):
            return None
        safe_point = nearest_safe_passable_point(context=context, combatant=combatant, start=point)
        if safe_point is None:
            return None
        return MovementIntent(
            intent_type="avoid_hazard",
            desired_position_cm=safe_point,
            reason="standing_in_hazard",
            priority=100,
            path_options=PathfindingOptions(avoid_hazards=True, hazard_cost_weight=300),
            debug_score={
                "hazard_risk": passability.hazard_risk,
                "terrain_utility_score": utility.score,
                "avoided_zone_ids": list(utility.avoided_zone_ids),
                "terrain_decision_reason": utility.reason,
            },
        )

    def _retreat_intent(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        profile: TacticalMovementProfile,
    ) -> MovementIntent | None:
        max_hp = max(1, int(combatant.snapshot.max_hp))
        hp_pct = qa.hp_ratio(combatant) if qualified(combatant) else float(combatant.hp) / float(max_hp)
        distance = _distance_cm(combatant, target)
        immediate_melee_threat = distance <= max(220, int(target.snapshot.basic_attack_range_cm) + 80)
        incoming_threat = threat_against_combatant(target=combatant, source_combatant_id=target.snapshot.combatant_id)
        if profile.role == "vanguard":
            return None
        if int(combatant.forced_reengage_until_tick) > int(context.current_tick):
            return None
        if not bool(combatant.retreat_mode_active) and int(combatant.retreat_cooldown_until_tick) > int(context.current_tick):
            return None
        hp_trigger = hp_pct <= (min(F('.35'),max(tn.threshold(profile.retreat_hp_pct),F('.22'))) if tactical() else min(RETREAT_ENTRY_HP_PCT, max(float(profile.retreat_hp_pct), 0.22)))
        burst_trigger = hp_pct <= (F('.35') if tactical() else RETREAT_ENTRY_HP_PCT) and immediate_melee_threat and incoming_threat >= max(RETREAT_BURST_THREAT_FLOOR, max_hp // 10)
        if not bool(combatant.retreat_mode_active) and not (hp_trigger or burst_trigger):
            return None
        point = _retreat_point(context=context, combatant=combatant, threat=target, profile=profile)
        raw_safe_z = -1600 if combatant.snapshot.team_id == "a" else 1600
        return MovementIntent(
            intent_type="retreat",
            target_combatant_id=target.snapshot.combatant_id,
            desired_position_cm=point,
            desired_range_cm=profile.max_comfort_range_cm,
            reason="low_hp_or_melee_threat",
            priority=90,
            path_options=PathfindingOptions(avoid_hazards=True, hazard_cost_weight=250),
            debug_score={
                "hp_pct": round(hp_pct, 4),
                "incoming_threat": incoming_threat,
                "safe_point": {"x": round(F(combatant.position_x_cm,2)) if tactical() else int(round(float(combatant.position_x_cm) * 0.5)), "z": raw_safe_z},
            },
        )

    def _kite_intent(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        profile: TacticalMovementProfile,
    ) -> MovementIntent | None:
        if not profile.kite_enabled:
            return None
        distance = _distance_cm(combatant, target)
        if distance >= profile.min_comfort_range_cm:
            return None
        point = _away_point(context=context, combatant=combatant, threat=target, distance_cm=max(180, profile.preferred_range_cm - distance))
        return MovementIntent(
            intent_type="kite",
            target_combatant_id=target.snapshot.combatant_id,
            desired_position_cm=point,
            desired_range_cm=profile.preferred_range_cm,
            reason="enemy_inside_min_comfort_range",
            priority=80,
            path_options=PathfindingOptions(avoid_hazards=True, hazard_cost_weight=220),
            debug_score={"distance_cm": distance},
        )

    def _protect_ally_intent(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        profile: TacticalMovementProfile,
    ) -> MovementIntent | None:
        protected_id = _protected_ally_id(context=context, combatant=combatant)
        protected = context.combatants_by_id.get(protected_id) if protected_id else None
        if protected is None or protected.snapshot.combatant_id == combatant.snapshot.combatant_id:
            return None
        if protected.state == "dead" or int(protected.hp) <= 0:
            return None
        distance_to_ally = _distance_cm(combatant, protected)
        distance_threat_to_ally = _distance_cm(target, protected)
        if distance_to_ally <= 220 and distance_threat_to_ally >= 220:
            return None
        point = _guard_position(context=context, protected=protected, threat=target, guard_distance=max(100, min(220, int(combatant.snapshot.basic_attack_range_cm))))
        return MovementIntent(
            intent_type="regroup",
            target_combatant_id=target.snapshot.combatant_id,
            desired_position_cm=point,
            desired_range_cm=profile.preferred_range_cm,
            reason="protect_ally",
            priority=65,
            path_options=PathfindingOptions(avoid_hazards=True),
            debug_score={"protected_ally_id": protected.snapshot.combatant_id},
        )

    def _recent_damage_reposition_intent(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        profile: TacticalMovementProfile,
    ) -> MovementIntent | None:
        source_id = _recent_damage_source_id(combatant)
        if profile.role == "vanguard":
            return None
        if not source_id:
            return None
        if bool(combatant.retreat_mode_active):
            return None
        if int(combatant.retreat_cooldown_until_tick) > int(context.current_tick):
            return None
        if int(combatant.forced_reengage_until_tick) > int(context.current_tick):
            return None
        threat = threat_against_combatant(target=combatant, source_combatant_id=source_id)
        if threat < 8:
            return None
        max_hp = max(1, int(combatant.snapshot.max_hp))
        hp_pct = qa.hp_ratio(combatant) if qualified(combatant) else float(combatant.hp) / float(max_hp)
        if hp_pct > (F('.35') if tactical() else RETREAT_ENTRY_HP_PCT) and threat < max(RETREAT_BURST_THREAT_FLOOR, max_hp // 10):
            return None
        source = context.combatants_by_id.get(source_id)
        if source is None or source.snapshot.team_id == combatant.snapshot.team_id:
            return None
        if _distance_cm(combatant, source) > max(profile.preferred_range_cm, int(combatant.snapshot.occupancy_radius_cm) * 4):
            return None
        point = _away_point(context=context, combatant=combatant, threat=source, distance_cm=max(120, int(combatant.snapshot.occupancy_radius_cm) * 3))
        return MovementIntent(
            intent_type="regroup",
            target_combatant_id=target.snapshot.combatant_id,
            desired_position_cm=point,
            desired_range_cm=profile.preferred_range_cm,
            reason="recent_damage_reposition",
            priority=60,
            path_options=PathfindingOptions(avoid_hazards=True),
            debug_score={"recent_damage_source_id": source.snapshot.combatant_id},
        )

    def _maintain_or_kite_intent(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        profile: TacticalMovementProfile,
    ) -> MovementIntent:
        point = _away_point(context=context, combatant=combatant, threat=target, distance_cm=max(120, profile.preferred_range_cm // 2))
        return MovementIntent(
            intent_type="kite" if profile.kite_enabled else "maintain_range",
            target_combatant_id=target.snapshot.combatant_id,
            desired_position_cm=point,
            desired_range_cm=profile.preferred_range_cm,
            reason="too_close_to_target",
            priority=70,
            path_options=PathfindingOptions(avoid_hazards=True, hazard_cost_weight=200),
        )

    def _regroup_intent(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        profile: TacticalMovementProfile,
    ) -> MovementIntent:
        if profile.regroup_enabled:
            allies = [
                ally
                for ally in context.alive_combatants(combatant.snapshot.team_id)
                if ally.snapshot.combatant_id != combatant.snapshot.combatant_id
            ]
            if allies:
                x = int(round(sum(int(ally.position_x_cm) for ally in allies) / float(len(allies))))
                z = int(round(sum(int(ally.position_z_cm) for ally in allies) / float(len(allies))))
                if tactical():
                    x=round(F(sum(ally.position_x_cm for ally in allies),len(allies)))
                    z=round(F(sum(ally.position_z_cm for ally in allies),len(allies)))
                point = _safe_or_clamped(context, {"x": x, "z": z})
                return MovementIntent(
                    intent_type="regroup",
                    desired_position_cm=point,
                    reason="support_regroup_to_ally_centroid",
                    priority=25,
                    path_options=PathfindingOptions(avoid_hazards=True),
                )
        return MovementIntent(intent_type="hold", reason="no_visible_target", priority=0)

    def _apply_hysteresis(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        profile: TacticalMovementProfile,
        intent: MovementIntent,
        distance: int | None,
    ) -> TacticalMovementDecision:
        locked_type = combatant.last_movement_intent
        lock_until = int(combatant.movement_intent_lock_until_tick or 0)
        if (
            locked_type in {"approach", "pressure", "maintain_range", "kite", "retreat"}
            and intent.intent_type in {"approach", "maintain_range", "kite", "hold", "pressure"}
            and int(context.current_tick) < lock_until
            and _locked_intent_still_reasonable(locked_type, intent.intent_type, profile, distance)
        ):
            locked_intent = _intent_from_locked_type(
                locked_type=locked_type,
                current=intent,
                context=context,
                combatant=combatant,
                profile=profile,
            )
            if locked_intent is not None:
                intent = locked_intent

        if combatant.injuries:
            from app.services.combat_v2.injury_ai_runtime import prefer_movement_hold, comparison
            target=context.combatants_by_id.get(intent.target_combatant_id)
            clear=target is not None and (context.arena_runtime is None or context.arena_runtime.has_melee_line_or_contact(_position(combatant),_position(target)))
            baseline=intent.intent_type
            held=prefer_movement_hold(context,combatant,intent=intent,distance=distance,
                reach=current_basic_attack_range_cm(combatant),line_clear=clear)
            if held:
                combatant.injury_movement_hold_tick=context.current_tick
                intent=MovementIntent(intent_type="hold",target_combatant_id=intent.target_combatant_id,
                    desired_range_cm=intent.desired_range_cm,reason="injury_avoid_extended_chase",priority=0)
            diagnostic=comparison(combatant,"movement",baseline,intent.intent_type,"injury_avoid_extended_chase")
            context.record_decision_trace(actor=combatant,target=intent.target_combatant_id,
                reason="injury_ai_decision",raw_payload=diagnostic)
        if intent.intent_type != "hold" and intent.intent_type != combatant.last_movement_intent:
            combatant.last_movement_intent = intent.intent_type
            combatant.movement_intent_lock_until_tick = int(context.current_tick) + self.intent_lock_ticks
        elif intent.intent_type == "hold":
            combatant.last_movement_intent = intent.intent_type
            combatant.movement_intent_lock_until_tick = int(context.current_tick) + 1
        return TacticalMovementDecision(intent=intent, profile=profile, distance_cm=distance)


def nearest_safe_passable_point(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    start: Mapping[str, int] | None = None,
    max_radius_cm: int = 700,
    step_cm: int = 100,
) -> dict[str, int] | None:
    if context.arena_runtime is None:
        return None
    origin = dict(start or _position(combatant))
    for radius in range(step_cm, max_radius_cm + step_cm, step_cm):
        candidates: list[dict[str, int]] = []
        for dz in range(-radius, radius + 1, step_cm):
            for dx in range(-radius, radius + 1, step_cm):
                if max(abs(dx), abs(dz)) != radius:
                    continue
                candidate = context.arena_runtime.clamp_to_bounds(
                    {"x": int(origin["x"]) + dx, "z": int(origin["z"]) + dz}
                )
                result = context.arena_runtime.is_passable(candidate, {"tags": list(combatant.snapshot.tag_codes)})
                utility = evaluate_position_terrain_utility(combatant, candidate, context.arena_runtime)
                if result.passable and utility.score >= 0.0:
                    candidates.append(candidate)
        if candidates:
            return sorted(
                candidates,
                key=lambda item: (
                    _distance_points(origin, item),
                    int(item["z"]),
                    int(item["x"]),
                ),
            )[0]
    return None


def _role_family(combatant: CombatantRuntime) -> str:
    role = str(combatant.snapshot.primary_role or "").strip().lower()
    if role in {"vanguard", "tank", "guardian"}:
        return "vanguard"
    if role in {"controller", "control", "mage", "caster"}:
        return "controller"
    if role in {"support", "healer", "transfer"}:
        return "support"
    if role in {"striker", "assassin", "ranger", "ranged"}:
        return "striker"
    return "other"


def _best_offensive_skill_range(combatant: CombatantRuntime) -> int:
    ranges = [
        int(skill.range_cm)
        for skill in combatant.snapshot.skills
        if str(skill.target_team).strip().upper() == "ENEMY" and int(skill.range_cm) > 0
    ]
    return max(ranges, default=0)


def _has_hazard_immunity(combatant: CombatantRuntime, terrain_tags: tuple[str, ...]) -> bool:
    tags = {str(tag).strip().lower() for tag in combatant.snapshot.tag_codes}
    env_tags = {str(tag).strip().lower() for tag in terrain_tags}
    if "hazard.fire" in env_tags or "fire" in env_tags:
        return bool(tags.intersection({"fire_immune", "fire.immunity", "immune.fire"}))
    return bool(tags.intersection({"hazard_immune", "environment_immune"}))


def _retreat_point(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    threat: CombatantRuntime,
    profile: TacticalMovementProfile,
) -> dict[str, int]:
    if profile.regroup_enabled:
        allies = [
            ally
            for ally in context.alive_combatants(combatant.snapshot.team_id)
            if ally.snapshot.combatant_id != combatant.snapshot.combatant_id
        ]
        if allies:
            allies.sort(key=lambda ally: (_distance_cm(combatant, ally), ally.snapshot.combatant_id))
            ally = allies[0]
            midpoint = {
                "x": round(F(ally.position_x_cm+combatant.position_x_cm,2)) if tactical() else int(round((int(ally.position_x_cm) + int(combatant.position_x_cm)) / 2.0)),
                "z": round(F(ally.position_z_cm+combatant.position_z_cm,2)) if tactical() else int(round((int(ally.position_z_cm) + int(combatant.position_z_cm)) / 2.0)),
            }
            return _safe_or_clamped(context, midpoint)
    safe_z = -1600 if combatant.snapshot.team_id == "a" else 1600
    safe_anchor = {"x": round(F(combatant.position_x_cm,2)) if tactical() else int(round(float(combatant.position_x_cm) * 0.5)), "z": safe_z}
    if context.arena_runtime is None:
        return safe_anchor
    return _safe_or_clamped(context, safe_anchor)


def _away_point(
    *,
    context: SimulationContext,
    combatant: CombatantRuntime,
    threat: CombatantRuntime,
    distance_cm: int,
) -> dict[str, int]:
    dist = max(1, _distance_cm(combatant, threat))
    dx = int(combatant.position_x_cm) - int(threat.position_x_cm)
    dz = int(combatant.position_z_cm) - int(threat.position_z_cm)
    if dx == 0 and dz == 0:
        dz = -1 if combatant.snapshot.team_id == "a" else 1
    if tactical():
        return _safe_or_clamped(context,tn.offset(combatant.position_x_cm,combatant.position_z_cm,dx,dz,dist,distance_cm))
    point = {
        "x": int(round(float(combatant.position_x_cm) + (float(dx) / float(dist)) * float(distance_cm))),
        "z": int(round(float(combatant.position_z_cm) + (float(dz) / float(dist)) * float(distance_cm))),
    }
    return _safe_or_clamped(context, point)


def _position_at_range(
    *,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
    desired_range_cm: int,
    context: SimulationContext,
) -> dict[str, int]:
    distance = max(1, _distance_cm(combatant, target))
    dx = int(target.position_x_cm) - int(combatant.position_x_cm)
    dz = int(target.position_z_cm) - int(combatant.position_z_cm)
    if tactical():
        return _safe_or_clamped(context,tn.offset(target.position_x_cm,target.position_z_cm,-dx,-dz,distance,desired_range_cm))
    point = {
        "x": int(round(float(target.position_x_cm) - (float(dx) / float(distance)) * float(desired_range_cm))),
        "z": int(round(float(target.position_z_cm) - (float(dz) / float(distance)) * float(desired_range_cm))),
    }
    return _safe_or_clamped(context, point)


def _safe_or_clamped(context: SimulationContext, point: Mapping[str, int]) -> dict[str, int]:
    if context.arena_runtime is None:
        return {"x": int(point["x"]), "z": int(point["z"])}
    clamped = context.arena_runtime.clamp_to_bounds(point)
    result = context.arena_runtime.is_passable(clamped)
    if result.passable and result.hazard_risk <= 0.0:
        return clamped
    # Reuse deterministic safe search with a lightweight pseudo-combatant origin when possible.
    for radius in range(100, 701, 100):
        candidates: list[dict[str, int]] = []
        for dz in range(-radius, radius + 1, 100):
            for dx in range(-radius, radius + 1, 100):
                if max(abs(dx), abs(dz)) != radius:
                    continue
                candidate = context.arena_runtime.clamp_to_bounds({"x": clamped["x"] + dx, "z": clamped["z"] + dz})
                candidate_result = context.arena_runtime.is_passable(candidate)
                if candidate_result.passable and candidate_result.hazard_risk <= 0.0:
                    candidates.append(candidate)
        if candidates:
            return sorted(candidates, key=lambda item: (_distance_points(clamped, item), int(item["z"]), int(item["x"])))[0]
    return clamped


def _protected_ally_id(*, context: SimulationContext, combatant: CombatantRuntime) -> str | None:
    team_directive = dict(combatant.snapshot.team_directive or {})
    raw = team_directive.get("protected_ally")
    if raw in (None, ""):
        raw = dict(team_directive.get("board_markers") or {}).get("protect_hero_id")
    protected = context.combatant_for_hero_id(raw)
    return protected.snapshot.combatant_id if protected is not None else None


def _guard_position(
    *,
    context: SimulationContext,
    protected: CombatantRuntime,
    threat: CombatantRuntime,
    guard_distance: int,
) -> dict[str, int]:
    distance = max(1, _distance_cm(protected, threat))
    dx = int(threat.position_x_cm) - int(protected.position_x_cm)
    dz = int(threat.position_z_cm) - int(protected.position_z_cm)
    if tactical():
        return _safe_or_clamped(context,tn.offset(protected.position_x_cm,protected.position_z_cm,dx,dz,distance,guard_distance))
    return _safe_or_clamped(
        context,
        {
            "x": int(round(float(protected.position_x_cm) + (float(dx) / float(distance)) * float(guard_distance))),
            "z": int(round(float(protected.position_z_cm) + (float(dz) / float(distance)) * float(guard_distance))),
        },
    )


def _recent_damage_source_id(combatant: CombatantRuntime) -> str | None:
    if combatant.last_attacker_id not in (None, ""):
        return combatant.last_attacker_id
    if not combatant.threat_from_combatant_id:
        return None
    return sorted(
        combatant.threat_from_combatant_id,
        key=lambda source_id: (-int(combatant.threat_from_combatant_id[source_id]), str(source_id)),
    )[0]


def _locked_intent_still_reasonable(
    locked_type: str,
    current_type: str,
    profile: TacticalMovementProfile,
    distance: int | None,
) -> bool:
    if distance is None:
        return False
    if locked_type == "approach" or locked_type == "pressure":
        return distance > profile.preferred_range_cm
    if locked_type in {"kite", "maintain_range"}:
        return distance < profile.preferred_range_cm
    if locked_type == "retreat":
        return current_type in {"retreat", "kite", "maintain_range", "hold"}
    return False


def _intent_from_locked_type(
    *,
    locked_type: str,
    current: MovementIntent,
    context: SimulationContext,
    combatant: CombatantRuntime,
    profile: TacticalMovementProfile,
) -> MovementIntent | None:
    target_id = current.target_combatant_id
    target = context.combatants_by_id.get(target_id) if target_id else None
    if target is None:
        return None
    if locked_type == "approach" or locked_type == "pressure":
        point = _position_at_range(combatant=combatant, target=target, desired_range_cm=profile.preferred_range_cm, context=context)
    else:
        point = _away_point(context=context, combatant=combatant, threat=target, distance_cm=max(120, profile.preferred_range_cm // 2))
    return MovementIntent(
        intent_type=locked_type,  # type: ignore[arg-type]
        target_combatant_id=target.snapshot.combatant_id,
        desired_position_cm=point,
        desired_range_cm=profile.preferred_range_cm,
        reason=f"hysteresis_{locked_type}",
        priority=current.priority,
        path_options=current.path_options,
        debug_score=current.debug_score,
    )


def _position(combatant: CombatantRuntime) -> dict[str, int]:
    return {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)}


def _distance_cm(source: CombatantRuntime, target: CombatantRuntime | None) -> int:
    if target is None:
        return 0
    return _distance_points(_position(source), _position(target))


def _distance_points(a: Mapping[str, int], b: Mapping[str, int]) -> int:
    dx = int(b["x"]) - int(a["x"])
    dz = int(b["z"]) - int(a["z"])
    return qg.round_sqrt(qg.norm2(dx,dz)) if qualified() else int(round(math.sqrt(float(dx * dx + dz * dz))))


__all__ = [
    "MovementIntent",
    "MovementIntentType",
    "TacticalMovementDecision",
    "TacticalMovementProfile",
    "TacticalMovementRuntime",
    "nearest_safe_passable_point",
]
