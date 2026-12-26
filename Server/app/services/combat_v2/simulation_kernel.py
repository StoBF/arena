"""Minimal deterministic Combat V2 simulation kernel."""

from __future__ import annotations

import math
from typing import Any
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.decision_runtime import decide_combat_action
from app.services.combat_v2.damage_resolution import (
    emit_attack_start_events,
    emit_damage_resolution_event,
    resolve_direct_damage,
)
from app.services.combat_v2.effect_runtime import (
    can_basic_attack,
    can_move,
    current_attack_power,
    current_basic_attack_range_cm,
    current_move_speed_cm_per_tick,
    expire_due_effects,
    sync_runtime_control_state,
)
from app.services.combat_v2.hazard_runtime import (
    HazardDamageResult,
    initialize_hazard_schedules,
    resolve_hazard_ticks,
)
from app.services.combat_v2.interrupt_runtime import (
    interrupt_active_cast,
    interrupt_reason_for_cast,
)
from app.services.combat_v2.movement_runtime import (
    MovementDecision,
    decide_movement,
    in_basic_attack_window,
)
from app.services.combat_v2.periodic_runtime import resolve_due_periodic_ticks
from app.services.combat_v2.projectile_runtime import resolve_due_projectiles
from app.services.combat_v2.runtime_models import CombatantRuntime, ProjectileRuntime, TeamId
from app.services.combat_v2.skill_runtime import (
    lookup_cast_skill,
    resolve_skill_commit,
    start_skill_cast,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stat_coupling import distance_cm_runtime, effective_combat_stats_payload
from app.services.combat_v2.threat_runtime import record_damage_threat
from app.services.combat_v2.zone_membership_runtime import (
    initialize_zone_memberships,
    update_zone_memberships,
)


WinnerTeamValue = TeamId | Literal["draw"]
DEFAULT_ONE_V_ONE_MAX_TICKS = 1200
DEFAULT_FIVE_V_FIVE_MAX_TICKS = 1800


def default_max_ticks_for_initial_state(initial_state: InitialBattleState) -> int:
    """Return the safety time limit for a real Combat V2 battle snapshot."""

    mode = str(initial_state.mode).strip().lower()
    team_a_size = len(initial_state.team_a_user_ids)
    team_b_size = len(initial_state.team_b_user_ids)
    if mode in {"five_v_five", "5v5"} or max(team_a_size, team_b_size) >= 5:
        return DEFAULT_FIVE_V_FIVE_MAX_TICKS
    return DEFAULT_ONE_V_ONE_MAX_TICKS


class SimulationResult(BaseModel):
    """Immutable result produced by the Combat V2 MVP kernel."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    battle_uuid: str = Field(min_length=1)
    winner_team: WinnerTeamValue
    end_reason: str = Field(min_length=1)
    total_ticks: int = Field(ge=0)
    total_events: int = Field(ge=0)
    phase: str = Field(min_length=1)
    ordered_combatant_ids: list[str] = Field(default_factory=list)
    surviving_combatant_ids: dict[TeamId, list[str]] = Field(default_factory=dict)
    final_combatant_states: list[dict[str, Any]] = Field(default_factory=list)
    events: list[BattleEvent] = Field(default_factory=list)


class CombatV2SimulationKernel:
    """Run the Combat V2 MVP loop with movement, basic attacks, and simple skills."""

    def __init__(self, *, max_ticks: int = DEFAULT_ONE_V_ONE_MAX_TICKS) -> None:
        self.max_ticks = max(1, int(max_ticks))
        self._active_projectiles: list[ProjectileRuntime] = []

    def run_battle(self, initial_state: InitialBattleState) -> SimulationResult:
        """Run a deterministic battle from an initial snapshot."""

        self._active_projectiles = []
        context = SimulationContext.from_initial_state(initial_state)
        self._emit_battle_started(context, initial_state)
        self._emit_spawn_events(context)
        initialize_zone_memberships(context)
        initialize_hazard_schedules(context)
        self._emit_effective_combat_stats_if_requested(context, initial_state)

        if not context.check_terminal_state():
            while context.current_tick < self.max_ticks:
                self._process_tick(context)
                if context.check_terminal_state():
                    break
                context.current_tick += 1

        if not context.terminal:
            context.terminal = True
            context.end_reason = "time_limit"
            context.winner_team = self._winner_by_advantage(context)

        context.current_phase = "ENDED"
        self._emit_battle_ended(context)
        return self._build_result(context)

    def _emit_battle_started(
        self,
        context: SimulationContext,
        initial_state: InitialBattleState,
    ) -> None:
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.BATTLE_STARTED,
            payload={
                "mode": initial_state.mode,
                "arena_id": initial_state.arena_id,
                "arena_version": int(initial_state.arena_version),
                "arena_checksum": initial_state.arena_checksum,
                "tick_rate": initial_state.tick_rate,
            },
            importance=100,
            cinematic_tags=["battle_start"],
        )

    def _emit_spawn_events(self, context: SimulationContext) -> None:
        for combatant_id in context.ordered_combatant_ids:
            combatant = context.combatants_by_id[combatant_id]
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=CombatV2EventType.SPAWN,
                actor=combatant,
                payload={
                    "hero_id": combatant.snapshot.hero_id,
                    "team_id": combatant.snapshot.team_id,
                    "hp": combatant.hp,
                    "max_hp": combatant.snapshot.max_hp,
                    "stamina": combatant.stamina,
                },
                importance=60,
                cinematic_tags=["spawn"],
                presentation_hints={"animation_hint": "idle"},
            )

    def _emit_effective_combat_stats_if_requested(
        self,
        context: SimulationContext,
        initial_state: InitialBattleState,
    ) -> None:
        """Emit optional per-combatant stat mirrors for telemetry (off by default)."""

        if not bool(initial_state.emit_effective_combat_stats):
            return
        for combatant_id in context.ordered_combatant_ids:
            combatant = context.combatants_by_id[combatant_id]
            payload = dict(effective_combat_stats_payload(snapshot=combatant.snapshot))
            payload["optional_telemetry"] = True
            payload["schema"] = "effective_combat_stats_v1"
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=CombatV2EventType.EFFECTIVE_COMBAT_STATS,
                actor=combatant,
                payload=payload,
                importance=2,
                cinematic_tags=["optional_debug_stats", "replay_client_ignore"],
                presentation_hints={"replay_client_ignore": True},
            )

    def _process_tick(self, context: SimulationContext) -> None:
        expire_due_effects(context)
        periodic_results = resolve_due_periodic_ticks(context)
        for tick_result in periodic_results:
            periodic_source = context.combatants_by_id.get(tick_result.source_combatant_id)
            periodic_target = context.combatants_by_id.get(tick_result.target_combatant_id)
            if (
                periodic_source is not None
                and periodic_target is not None
                and tick_result.effect_type == "damage"
                and int(tick_result.applied_amount) > 0
            ):
                record_damage_threat(
                    source=periodic_source,
                    target=periodic_target,
                    amount=int(tick_result.applied_amount),
                )
            if not tick_result.target_died:
                continue
            killer = periodic_source
            target = periodic_target
            if killer is None or target is None:
                continue
            self._handle_death(context=context, killer=killer, target=target)
        projectile_results = resolve_due_projectiles(
            context=context,
            projectiles=self._active_projectiles,
        )
        for impact_result in projectile_results:
            source = context.combatants_by_id.get(impact_result.source_combatant_id)
            if source is None:
                continue
            self._handle_post_skill_commit(
                context=context,
                caster=source,
                killed_target_ids=list(impact_result.killed_target_ids),
                    )
        if context.check_terminal_state():
            return
        hazard_results = resolve_hazard_ticks(
            context=context,
            current_tick=context.current_tick,
        )
        for hazard_result in hazard_results:
            if hazard_result.killed:
                self._handle_environment_death(
                    context=context,
                    hazard_result=hazard_result,
                )
        if context.check_terminal_state():
            return
        if context.perception_runtime is not None:
            context.perception_runtime.update_all(context)

        for combatant_id in context.ordered_combatant_ids:
            combatant = context.combatants_by_id[combatant_id]
            if combatant.state == "dead" or combatant.hp <= 0:
                continue
            if context.terminal:
                return

            sync_runtime_control_state(combatant)
            if combatant.current_cast_skill_id is not None and combatant.state == "casting":
                interrupt_reason = interrupt_reason_for_cast(combatant)
                if interrupt_reason is not None:
                    interrupt_active_cast(
                        context=context,
                        caster=combatant,
                        reason=interrupt_reason,
                    )
                    continue
                if self._cast_commit_due(context, combatant):
                    commit_result = resolve_skill_commit(
                        context=context,
                        caster=combatant,
                    )
                    self._handle_post_skill_commit(
                        context=context,
                        caster=combatant,
                        killed_target_ids=list(commit_result.killed_target_ids),
                    )
                    if commit_result.spawned_projectile is not None:
                        self._active_projectiles.append(commit_result.spawned_projectile)
                    if context.check_terminal_state():
                        return
                else:
                    self._move_while_casting_if_needed(context=context, combatant=combatant)
                continue

            decision = decide_combat_action(
                context=context,
                caster=combatant,
            )
            target = self._resolve_target(
                context=context,
                combatant=combatant,
                desired_target_id=decision.enemy_target_id,
            )
            skill_action = decision.skill_action
            if skill_action is None and target is None:
                self._move_for_search_if_needed(context=context, combatant=combatant)
                continue

            if skill_action is not None:
                skill_target = context.combatants_by_id.get(skill_action.target_id)
                if (
                    skill_target is not None
                    and skill_target.snapshot.combatant_id != combatant.snapshot.combatant_id
                ):
                    self._update_facing_toward(combatant, skill_target)
                elif target is not None:
                    self._update_facing_toward(combatant, target)
                start_skill_cast(
                    context=context,
                    caster=combatant,
                    selection=skill_action,
                )
                if self._cast_commit_due(context, combatant):
                    commit_result = resolve_skill_commit(
                        context=context,
                        caster=combatant,
                    )
                    self._handle_post_skill_commit(
                        context=context,
                        caster=combatant,
                        killed_target_ids=list(commit_result.killed_target_ids),
                    )
                    if commit_result.spawned_projectile is not None:
                        self._active_projectiles.append(commit_result.spawned_projectile)
                else:
                    self._move_while_casting_if_needed(context=context, combatant=combatant)
                if context.check_terminal_state():
                    return
                continue

            if target is None:
                continue

            self._update_facing_toward(combatant, target)

            if self._should_prioritize_tactical_move(context=context, combatant=combatant, target=target):
                self._move_for_positioning(context=context, combatant=combatant, target=target)
            elif in_basic_attack_window(combatant=combatant, target=target) and self._basic_attack_line_clear(context, combatant, target):
                if can_basic_attack(combatant):
                    self._resolve_basic_attack(context, combatant, target)
                else:
                    sync_runtime_control_state(combatant)
            elif can_move(combatant):
                self._move_for_positioning(context=context, combatant=combatant, target=target)
            else:
                sync_runtime_control_state(combatant)

            if context.check_terminal_state():
                return

    def _should_prioritize_tactical_move(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
    ) -> bool:
        if not can_move(combatant):
            return False
        if context.arena_runtime is not None:
            passability = context.arena_runtime.is_passable(
                {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)}
            )
            if passability.hazard_risk > 0.0:
                return True
            if not context.arena_runtime.has_melee_line_or_contact(
                {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)},
                {"x": int(target.position_x_cm), "z": int(target.position_z_cm)},
            ):
                return True
        max_hp = max(1, int(combatant.snapshot.max_hp))
        hp_pct = float(combatant.hp) / float(max_hp)
        role = str(combatant.snapshot.primary_role or "").strip().lower()
        if role in {"controller", "support", "ranger", "ranged"} and hp_pct <= 0.35:
            return True
        return False

    def _resolve_target(
        self,
        context: SimulationContext,
        combatant: CombatantRuntime,
        desired_target_id: str | None,
    ) -> CombatantRuntime | None:
        target = context.combatants_by_id.get(desired_target_id) if desired_target_id is not None else None
        if target is not None and (
            target.state == "dead"
            or target.hp <= 0
            or target.snapshot.team_id == combatant.snapshot.team_id
        ):
            target = None
        if target is None:
            combatant.current_target_id = None
            return None

        if combatant.current_target_id != target.snapshot.combatant_id:
            previous_target_id = combatant.current_target_id
            combatant.current_target_id = target.snapshot.combatant_id
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=CombatV2EventType.TARGET_LOCKED,
                actor=combatant,
                targets=[target],
                payload={
                    "previous_target_id": previous_target_id,
                    "target_id": target.snapshot.combatant_id,
                },
                importance=10,
            )
        return target

    def _move_for_search_if_needed(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
    ) -> None:
        if not can_move(combatant):
            sync_runtime_control_state(combatant)
            return
        if context.perception_runtime is None:
            return
        destination = context.perception_runtime.search_waypoint_for(context, combatant)
        old_x = int(combatant.position_x_cm)
        old_z = int(combatant.position_z_cm)
        speed_cm = int(current_move_speed_cm_per_tick(combatant))
        if speed_cm <= 0:
            return

        next_x, next_z, path_payload = self._next_search_step(
            context=context,
            combatant=combatant,
            destination=destination,
            speed_cm=speed_cm,
        )
        if next_x == old_x and next_z == old_z:
            combatant.state = "active"
            return

        combatant.position_x_cm = int(next_x)
        combatant.position_z_cm = int(next_z)
        combatant.desired_x_cm = int(destination["x"])
        combatant.desired_z_cm = int(destination["z"])
        combatant.state = "moving"
        self._update_facing_toward_point(combatant, int(destination["x"]), int(destination["z"]))
        payload: dict[str, Any] = {
            "movement_reason": "search",
            "movement_state": "search",
            "movement_intent": "regroup",
            "intent_reason": "phase4_search_or_last_known",
            "desired_position": {"x": int(destination["x"]), "z": int(destination["z"])},
            "from": {"x": old_x, "z": old_z},
            "to": {"x": int(next_x), "z": int(next_z)},
            "step_cm": self._distance_between_points_cm(old_x, old_z, int(next_x), int(next_z)),
            "movement_duration_ms": self._tick_duration_ms(context),
        }
        payload.update(path_payload)
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.MOVE,
            actor=combatant,
            payload=payload,
            importance=4,
            cinematic_tags=["move", "search"],
            presentation_hints={
                "animation_hint": "run",
                "movement_reason": "search",
                "movement_duration_ms": self._tick_duration_ms(context),
            },
        )
        update_zone_memberships(
            context=context,
            combatant=combatant,
            current_tick=context.current_tick,
        )

    def _next_search_step(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        destination: dict[str, int],
        speed_cm: int,
    ) -> tuple[int, int, dict[str, Any]]:
        start = {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)}
        path_payload: dict[str, Any] = {}
        target_point = {"x": int(destination["x"]), "z": int(destination["z"])}
        if context.arena_runtime is not None:
            path = context.arena_runtime.find_path(start, target_point)
            if path.found and len(path.waypoints) > 1:
                waypoint = path.waypoints[1]
                target_point = dict(waypoint.position_cm)
                path_id = f"{combatant.snapshot.combatant_id}:search:{context.current_tick}:{path.goal_cell.x}:{path.goal_cell.z}"
                combatant.current_path_id = path_id
                combatant.current_path_waypoints = [dict(item.position_cm) for item in path.waypoints]
                combatant.current_path_index = 1
                combatant.path_goal_cm = dict(destination)
                path_payload = {
                    "path_id": path_id,
                    "path_waypoints": [dict(item.position_cm) for item in path.waypoints],
                    "path_next_waypoint_index": 1,
                    "path_fallback_used": bool(path.fallback_used),
                }
        return (
            *self._step_toward_point(
                start_x=int(combatant.position_x_cm),
                start_z=int(combatant.position_z_cm),
                target_x=int(target_point["x"]),
                target_z=int(target_point["z"]),
                step_cm=speed_cm,
            ),
            path_payload,
        )

    def _move_while_casting_if_needed(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
    ) -> None:
        if not can_move(combatant):
            sync_runtime_control_state(combatant)
            return
        target_id = combatant.cast_target_ids[0] if combatant.cast_target_ids else combatant.current_target_id
        target = context.combatants_by_id.get(target_id) if target_id is not None else None
        if target is None or target.state == "dead" or int(target.hp) <= 0:
            return
        casting_skill = lookup_cast_skill(combatant, combatant.current_cast_skill_id)
        if casting_skill is not None:
            distance_cm = distance_cm_runtime(
                ax_cm=int(combatant.position_x_cm),
                az_cm=int(combatant.position_z_cm),
                bx_cm=int(target.position_x_cm),
                bz_cm=int(target.position_z_cm),
            )
            if distance_cm <= max(0, int(casting_skill.range_cm)):
                # Keep a stable cast channel when target is already valid for commit range.
                combatant.state = "casting"
                return
        self._move_for_positioning(
            context=context,
            combatant=combatant,
            target=target,
            is_casting=True,
        )

    def _move_for_positioning(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        is_casting: bool = False,
    ) -> None:
        movement = decide_movement(
            context=context,
            combatant=combatant,
            target=target,
            move_speed_cm=int(current_move_speed_cm_per_tick(combatant)),
            is_casting=is_casting,
        )
        if movement is None or not movement.should_move:
            # Preserve casting state when no reposition occurs during a channel.
            combatant.state = "casting" if is_casting else "active"
            return
        self._apply_movement_decision(
            context=context,
            combatant=combatant,
            target=target,
            movement=movement,
            keep_casting_state=is_casting,
        )

    def _apply_movement_decision(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        movement: MovementDecision,
        keep_casting_state: bool = False,
    ) -> None:
        old_x = int(combatant.position_x_cm)
        old_z = int(combatant.position_z_cm)
        new_x = int(movement.next_x_cm)
        new_z = int(movement.next_z_cm)
        new_x, new_z, blocked_by = self._legalize_movement_segment(
            context=context,
            old_x=old_x,
            old_z=old_z,
            new_x=new_x,
            new_z=new_z,
        )
        if new_x == old_x and new_z == old_z:
            combatant.state = "casting" if keep_casting_state else "active"
            return

        combatant.position_x_cm = new_x
        combatant.position_z_cm = new_z
        combatant.desired_x_cm = int(movement.destination_x_cm)
        combatant.desired_z_cm = int(movement.destination_z_cm)
        combatant.state = "casting" if keep_casting_state else "moving"
        self._update_facing_toward(combatant, target)
        payload = movement.payload()
        payload.update(
            {
                "from": {"x": old_x, "z": old_z},
                "to": {"x": new_x, "z": new_z},
                "target_id": target.snapshot.combatant_id,
                "movement_duration_ms": self._tick_duration_ms(context),
            }
        )
        if blocked_by:
            payload["movement_reason"] = "blocked_by_obstacle_reposition"
            payload["movement_state"] = "reposition"
            payload["terrain_decision_reason"] = "movement_segment_blocked"
            payload["blocked_by_obstacle_id"] = blocked_by
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.MOVE,
            actor=combatant,
            targets=[target],
            payload=payload,
            importance=5,
            cinematic_tags=["move"],
            presentation_hints={
                "animation_hint": "run",
                "movement_reason": str(movement.movement_reason),
                "movement_duration_ms": self._tick_duration_ms(context),
            },
        )
        update_zone_memberships(
            context=context,
            combatant=combatant,
            current_tick=context.current_tick,
        )

    def _resolve_basic_attack(
        self,
        context: SimulationContext,
        attacker: CombatantRuntime,
        target: CombatantRuntime,
    ) -> None:
        attack_interval = max(1, int(attacker.snapshot.basic_attack_interval_ticks))
        if context.current_tick < int(attacker.next_basic_attack_tick):
            attacker.state = "active"
            return
        if not self._basic_attack_line_clear(context, attacker, target):
            attacker.state = "active"
            return

        attacker.state = "active"
        attacker.next_basic_attack_tick = context.current_tick + attack_interval
        attacker.last_target_id = target.snapshot.combatant_id
        self._update_facing_toward(attacker, target)
        emit_attack_start_events(
            context=context,
            source=attacker,
            target=target,
            attack_type="basic",
            emit_basic_attack_start=True,
            extra_payload={
                "attack_interval_ticks": attack_interval,
                "effective_attack_interval_ticks": attack_interval,
            },
        )
        resolution = resolve_direct_damage(
            context=context,
            source=attacker,
            target=target,
            raw_power=max(1, int(current_attack_power(attacker))),
            attack_type="basic",
        )

        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.ATTACK,
            actor=attacker,
            targets=[target],
            payload={
                "attack_type": "basic",
                "target_id": target.snapshot.combatant_id,
                "damage": resolution.final_damage,
                "effective_attack_interval_ticks": attack_interval,
                **resolution.payload(),
            },
            importance=20,
            cinematic_tags=["basic_attack"],
            presentation_hints={
                "animation_hint": "basic_attack",
                "effective_attack_interval_ticks": attack_interval,
                "is_crit": bool(resolution.is_critical),
                "was_missed": bool(resolution.missed),
                "was_dodged": bool(resolution.dodged),
            },
        )

        if not resolution.hit:
            emit_damage_resolution_event(
                context=context,
                source=attacker,
                target=target,
                resolution=resolution,
                attack_type="basic",
                extra_payload={"effective_attack_interval_ticks": attack_interval},
            )
            return

        damage = int(resolution.final_damage)
        target.hp = max(0, int(target.hp - damage))
        target.last_attacker_id = attacker.snapshot.combatant_id
        attacker.damage_dealt += damage
        target.damage_taken += damage
        record_damage_threat(
            source=attacker,
            target=target,
            amount=damage,
        )

        emit_damage_resolution_event(
            context=context,
            source=attacker,
            target=target,
            resolution=resolution,
            attack_type="basic",
            extra_payload={"effective_attack_interval_ticks": attack_interval},
            hit_cinematic_tags=["basic_hit"],
        )

        if target.hp > 0:
            return

        self._handle_death(context=context, killer=attacker, target=target)

    def _basic_attack_line_clear(
        self,
        context: SimulationContext,
        attacker: CombatantRuntime,
        target: CombatantRuntime,
    ) -> bool:
        if context.arena_runtime is None:
            return True
        return context.arena_runtime.has_melee_line_or_contact(
            {"x": int(attacker.position_x_cm), "z": int(attacker.position_z_cm)},
            {"x": int(target.position_x_cm), "z": int(target.position_z_cm)},
        )

    def _legalize_movement_segment(
        self,
        *,
        context: SimulationContext,
        old_x: int,
        old_z: int,
        new_x: int,
        new_z: int,
    ) -> tuple[int, int, str | None]:
        if context.arena_runtime is None:
            return new_x, new_z, None
        start = {"x": old_x, "z": old_z}
        end = {"x": new_x, "z": new_z}
        passability = context.arena_runtime.is_passable(end)
        blockers = context.arena_runtime.get_blockers_for_segment(start, end)
        if passability.passable and not blockers:
            return new_x, new_z, None
        blocked_by = passability.blocked_by or (blockers[0].blocker_id if blockers else None)
        dx = int(new_x) - int(old_x)
        dz = int(new_z) - int(old_z)
        steps = max(abs(dx), abs(dz), 1)
        last_x = old_x
        last_z = old_z
        for step in range(1, steps + 1):
            t = float(step) / float(steps)
            candidate_x = int(round(float(old_x) + float(dx) * t))
            candidate_z = int(round(float(old_z) + float(dz) * t))
            candidate = {"x": candidate_x, "z": candidate_z}
            if not context.arena_runtime.is_passable(candidate).passable:
                break
            if context.arena_runtime.get_blockers_for_segment(start, candidate):
                break
            last_x = candidate_x
            last_z = candidate_z
        return last_x, last_z, blocked_by

    def _build_result(self, context: SimulationContext) -> SimulationResult:
        return SimulationResult(
            battle_uuid=context.battle_uuid,
            winner_team=context.winner_team or "draw",
            end_reason=context.end_reason or "unknown",
            total_ticks=int(context.current_tick),
            total_events=len(context.events),
            phase=context.current_phase,
            ordered_combatant_ids=list(context.ordered_combatant_ids),
            surviving_combatant_ids={
                "a": [combatant.snapshot.combatant_id for combatant in context.alive_combatants("a")],
                "b": [combatant.snapshot.combatant_id for combatant in context.alive_combatants("b")],
            },
            final_combatant_states=[
                self._serialize_combatant_state(context.combatants_by_id[combatant_id])
                for combatant_id in context.ordered_combatant_ids
            ],
            events=list(context.events),
        )

    def _emit_battle_ended(self, context: SimulationContext) -> None:
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.BATTLE_ENDED,
            payload={
                "winner_team": context.winner_team or "draw",
                "end_reason": context.end_reason or "unknown",
                "max_ticks": self.max_ticks,
                "total_ticks": context.current_tick,
                "alive_count_by_team": {
                    "a": len(context.alive_combatants("a")),
                    "b": len(context.alive_combatants("b")),
                },
                "total_hp_by_team": {
                    "a": sum(int(combatant.hp) for combatant in context.alive_combatants("a")),
                    "b": sum(int(combatant.hp) for combatant in context.alive_combatants("b")),
                },
                "survivors": {
                    "a": [combatant.snapshot.combatant_id for combatant in context.alive_combatants("a")],
                    "b": [combatant.snapshot.combatant_id for combatant in context.alive_combatants("b")],
                },
            },
            importance=100,
            cinematic_tags=["battle_end"],
        )

    def _winner_by_advantage(self, context: SimulationContext) -> WinnerTeamValue:
        alive_a = context.alive_combatants("a")
        alive_b = context.alive_combatants("b")
        if len(alive_a) > len(alive_b):
            return "a"
        if len(alive_b) > len(alive_a):
            return "b"

        total_hp_a = sum(int(combatant.hp) for combatant in alive_a)
        total_hp_b = sum(int(combatant.hp) for combatant in alive_b)
        if total_hp_a > total_hp_b:
            return "a"
        if total_hp_b > total_hp_a:
            return "b"
        return "draw"

    def _distance_sq(self, source: CombatantRuntime, target: CombatantRuntime) -> int:
        dx = int(target.position_x_cm) - int(source.position_x_cm)
        dz = int(target.position_z_cm) - int(source.position_z_cm)
        return (dx * dx) + (dz * dz)

    def _distance_cm(self, source: CombatantRuntime, target: CombatantRuntime) -> int:
        return int(round(math.sqrt(self._distance_sq(source, target))))

    def _tick_duration_ms(self, context: SimulationContext) -> int:
        return max(1, 1000 // max(1, int(context.tick_rate)))

    def _step_toward_point(
        self,
        *,
        start_x: int,
        start_z: int,
        target_x: int,
        target_z: int,
        step_cm: int,
    ) -> tuple[int, int]:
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

    def _update_facing_toward(
        self,
        source: CombatantRuntime,
        target: CombatantRuntime,
    ) -> None:
        self._update_facing_toward_point(source, int(target.position_x_cm), int(target.position_z_cm))

    def _update_facing_toward_point(
        self,
        source: CombatantRuntime,
        target_x_cm: int,
        target_z_cm: int,
    ) -> None:
        dx = int(target_x_cm) - int(source.position_x_cm)
        dz = int(target_z_cm) - int(source.position_z_cm)
        if dx == 0 and dz == 0:
            return
        source.facing_deg = int(round((math.degrees(math.atan2(dz, dx)) + 360.0) % 360.0))

    def _distance_between_points_cm(self, ax: int, az: int, bx: int, bz: int) -> int:
        dx = int(bx) - int(ax)
        dz = int(bz) - int(az)
        return int(round(math.sqrt(float(dx * dx + dz * dz))))

    def _serialize_combatant_state(
        self,
        combatant: CombatantRuntime,
    ) -> dict[str, Any]:
        return {
            "combatant_id": combatant.snapshot.combatant_id,
            "hero_id": int(combatant.snapshot.hero_id),
            "team_id": combatant.snapshot.team_id,
            "hp": int(combatant.hp),
            "stamina": int(combatant.stamina),
            "state": combatant.state,
            "position_x_cm": int(combatant.position_x_cm),
            "position_z_cm": int(combatant.position_z_cm),
            "facing_deg": int(combatant.facing_deg),
            "current_target_id": combatant.current_target_id,
            "desired_x_cm": combatant.desired_x_cm,
            "desired_z_cm": combatant.desired_z_cm,
            "target_visible": bool(combatant.target_visible),
            "current_search_waypoint_cm": combatant.current_search_waypoint_cm,
            "last_known_target_position_cm": combatant.last_known_target_position_cm,
            "last_movement_intent": combatant.last_movement_intent,
            "movement_intent_lock_until_tick": int(combatant.movement_intent_lock_until_tick),
            "current_terrain_zone_ids": list(combatant.current_terrain_zone_ids),
            "current_water_zone_ids": list(combatant.current_water_zone_ids),
            "current_hazard_zone_ids": list(combatant.current_hazard_zone_ids),
            "current_elevation_zone_ids": list(combatant.current_elevation_zone_ids),
            "current_cover_zone_ids": list(combatant.current_cover_zone_ids),
            "hazard_next_tick_by_zone_id": dict(sorted(combatant.hazard_next_tick_by_zone_id.items())),
            "current_cast_skill_id": combatant.current_cast_skill_id,
            "cast_started_tick": combatant.cast_started_tick,
            "cast_commit_tick": combatant.cast_commit_tick,
            "cast_end_tick": combatant.cast_end_tick,
            "cast_target_ids": list(combatant.cast_target_ids),
            "cooldowns_until_tick": dict(sorted(combatant.cooldowns_until_tick.items())),
            "control_state": combatant.control_state,
            "control_ends_at_tick": combatant.control_ends_at_tick,
            "effective_attack_power": int(current_attack_power(combatant)),
            "effective_move_speed_cm_per_tick": int(current_move_speed_cm_per_tick(combatant)),
            "effective_basic_attack_range_cm": int(current_basic_attack_range_cm(combatant)),
            "active_effects": [
                self._serialize_active_effect(effect)
                for effect in sorted(
                    combatant.active_effects,
                    key=lambda effect: (
                        int(effect.expires_at_tick),
                        effect.effect_instance_id,
                    ),
                )
            ],
            "next_basic_attack_tick": int(combatant.next_basic_attack_tick),
            "damage_dealt": int(combatant.damage_dealt),
            "damage_taken": int(combatant.damage_taken),
            "healing_done": int(combatant.healing_done),
            "kills": int(combatant.kills),
            "deaths": int(combatant.deaths),
        }

    def _cast_commit_due(
        self,
        context: SimulationContext,
        combatant: CombatantRuntime,
    ) -> bool:
        if combatant.current_cast_skill_id is None:
            return False
        if combatant.cast_commit_tick is None:
            return False
        return int(context.current_tick) >= int(combatant.cast_commit_tick)

    def _handle_post_skill_commit(
        self,
        *,
        context: SimulationContext,
        caster: CombatantRuntime,
        killed_target_ids: list[str],
    ) -> None:
        if not killed_target_ids:
            return
        for target_id in killed_target_ids:
            target = context.combatants_by_id.get(target_id)
            if target is None:
                continue
            self._handle_death(context=context, killer=caster, target=target)

    def _handle_death(
        self,
        *,
        context: SimulationContext,
        killer: CombatantRuntime,
        target: CombatantRuntime,
    ) -> None:
        if target.state == "dead":
            return
        target.state = "dead"
        target.current_target_id = None
        target.desired_x_cm = None
        target.desired_z_cm = None
        target.current_cast_skill_id = None
        target.cast_started_tick = None
        target.cast_commit_tick = None
        target.cast_end_tick = None
        target.cast_target_ids = []
        target.active_effects = []
        target.control_state = "none"
        target.control_ends_at_tick = None
        target.deaths += 1
        killer.kills += 1
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.DEATH,
            actor=target,
            payload={
                "killer_id": killer.snapshot.combatant_id,
                "remaining_hp": 0,
            },
            importance=80,
            cinematic_tags=["death"],
            presentation_hints={"animation_hint": "death"},
        )
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.KILL,
            actor=killer,
            targets=[target],
            payload={"victim_id": target.snapshot.combatant_id},
            importance=85,
            cinematic_tags=["kill"],
        )

    def _handle_environment_death(
        self,
        *,
        context: SimulationContext,
        hazard_result: HazardDamageResult,
    ) -> None:
        target = context.combatants_by_id.get(hazard_result.combatant_id)
        if target is None or target.state == "dead":
            return
        target.state = "dead"
        target.current_target_id = None
        target.desired_x_cm = None
        target.desired_z_cm = None
        target.current_cast_skill_id = None
        target.cast_started_tick = None
        target.cast_commit_tick = None
        target.cast_end_tick = None
        target.cast_target_ids = []
        target.active_effects = []
        target.control_state = "none"
        target.control_ends_at_tick = None
        target.hazard_next_tick_by_zone_id.clear()
        target.deaths += 1
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.DEATH,
            actor=target,
            payload={
                "killer_id": None,
                "source_type": "hazard",
                "source_zone_id": hazard_result.zone_id,
                "remaining_hp": 0,
            },
            importance=80,
            cinematic_tags=["death", "hazard"],
            presentation_hints={"animation_hint": "death"},
        )

    def _serialize_active_effect(self, effect) -> dict[str, Any]:
        return {
            "effect_instance_id": effect.effect_instance_id,
            "source_combatant_id": effect.source_combatant_id,
            "target_combatant_id": effect.target_combatant_id,
            "source_skill_instance_id": effect.source_skill_instance_id,
            "effect_type": effect.effect_type,
            "effect_target": effect.effect_target,
            "effect_category": effect.effect_category,
            "magnitude": effect.magnitude,
            "stack_count": int(effect.stack_count),
            "applied_at_tick": int(effect.applied_at_tick),
            "expires_at_tick": int(effect.expires_at_tick),
            "stack_policy": effect.stack_policy,
            "stat_key": effect.stat_key,
            "control_state": effect.control_state,
            "next_tick_at": effect.next_tick_at,
            "payload": dict(effect.payload),
        }


def run_battle(
    initial_state: InitialBattleState,
    *,
    max_ticks: int = DEFAULT_ONE_V_ONE_MAX_TICKS,
) -> SimulationResult:
    """Run the Combat V2 MVP kernel using a convenience function."""

    return CombatV2SimulationKernel(max_ticks=max_ticks).run_battle(initial_state)


__all__ = [
    "CombatV2SimulationKernel",
    "DEFAULT_FIVE_V_FIVE_MAX_TICKS",
    "DEFAULT_ONE_V_ONE_MAX_TICKS",
    "SimulationResult",
    "default_max_ticks_for_initial_state",
    "run_battle",
]
