"""Developer-only Combat V2 decision trace helpers."""

from __future__ import annotations

import csv
import io
from dataclasses import asdict, dataclass, field
from typing import Any

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.services.combat_v2.runtime_models import CombatantRuntime


@dataclass(slots=True)
class CombatV2DecisionTraceRow:
    tick: int
    actor: str
    team_id: str | None = None
    ai_state: str | None = None
    hp: int | None = None
    max_hp: int | None = None
    stamina: int | None = None
    position: dict[str, int] | None = None
    visible_targets: list[str] = field(default_factory=list)
    known_targets: list[str] = field(default_factory=list)
    movement_intent: str | None = None
    intent_reason: str | None = None
    search_point: dict[str, int] | None = None
    search_point_id: str | None = None
    target: str | None = None
    event_type: str | None = None
    reason: str | None = None
    blocked_by: str | None = None
    los_clear: bool | None = None
    path_found: bool | None = None
    backpedal: bool | None = None
    backpedal_bonus_active: bool | None = None
    backpedal_ticks_remaining: int | None = None
    backpedal_cooldown_until_tick: int | None = None
    backpedal_forced_end_reason: str | None = None
    reengage_reason: str | None = None
    pressure_reason: str | None = None
    terrain_tags: list[str] = field(default_factory=list)
    distance_to_target: int | None = None
    melee_blocked: bool | None = None
    projectile_blocked: bool | None = None
    path_id: str | None = None
    actual_move_delta_cm: int | None = None
    basic_attack_range_cm: int | None = None
    melee_engage_distance_cm: int | None = None
    preferred_range_cm: int | None = None
    best_ready_skill_range_cm: int | None = None
    nearest_required_range_cm: int | None = None
    has_legal_basic_attack: bool | None = None
    has_legal_ranged_skill: bool | None = None
    has_legal_ranged_action: bool | None = None
    has_ready_skill: bool | None = None
    selected_engagement_action: str | None = None
    selected_combat_action: str | None = None
    selected_movement_action: str | None = None
    executed_actions: list[str] = field(default_factory=list)
    suppressed_actions: list[dict[str, Any]] = field(default_factory=list)
    distance_pre_tick_cm: int | None = None
    distance_post_move_cm: int | None = None
    distance_metric: str | None = None
    stamina_current: int | None = None
    stamina_max: int | None = None
    stamina_before_action: float | None = None
    stamina_after_action: float | None = None
    stamina_spent_this_tick: float | None = None
    stamina_restored_this_tick: float | None = None
    stamina_action_blocked_reason: str | None = None
    stamina_regen_reason: str | None = None
    combat_action_ready: bool | None = None
    movement_action_ready: bool | None = None
    basic_attack_cooldown_remaining_ticks: int | None = None
    skill_cooldown_remaining_ticks: int | None = None
    movement_committed_this_tick: bool | None = None
    combat_action_suppressed_reason: str | None = None
    retreat_mode_active: bool | None = None
    retreat_budget_ticks_remaining: int | None = None
    retreat_reason: str | None = None
    retreat_exit_reason: str | None = None
    retreat_distance_gain_cm: int | None = None
    retreat_stuck_counter: int | None = None
    retreat_cooldown_until_tick: int | None = None
    forced_reengage_until_tick: int | None = None
    hazard_oscillation_detected: bool | None = None
    counter_window_active: bool | None = None
    counter_window_expires_tick: int | None = None
    counter_available: bool | None = None
    counter_rejected_reason: str | None = None
    counter_trigger_reason: str | None = None
    counter_cooldown_remaining_ticks: int | None = None
    counter_reaction_to_seq: int | None = None
    decision_blocked_reason: str | None = None
    available_actions: list[str] = field(default_factory=list)
    chosen_action: str | None = None
    chosen_skill_id: int | None = None
    chosen_skill_name: str | None = None
    rejected_actions: list[dict[str, Any]] = field(default_factory=list)
    skill_candidates: list[dict[str, Any]] = field(default_factory=list)
    raw_payload: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CombatV2DecisionTrace:
    """Append-only deterministic trace for a single simulated battle."""

    def __init__(self) -> None:
        self.rows: list[CombatV2DecisionTraceRow] = []
        self.winner_team: str | None = None
        self._post_battle: dict[str, Any] | None = None

    def finalize_battle_summary(
        self,
        *,
        end_reason: str,
        final_hp_by_combatant: dict[str, int],
        final_position_by_combatant: dict[str, dict[str, int]],
        combatants_by_id: dict[str, CombatantRuntime],
        max_ticks: int,
        time_limit_reached: bool,
        total_damage_by_team: dict[str, int] | None = None,
        search_convergence_count: int = 0,
        fixture_name: str | None = None,
        trace_max_ticks: int | None = None,
        first_contact_tick: int | None = None,
        first_damage_tick: int | None = None,
        no_damage_time_limit: bool | None = None,
    ) -> None:
        bonus_ticks: dict[str, int] = {}
        for row in self.rows:
            if row.backpedal_bonus_active is True:
                aid = str(row.actor)
                bonus_ticks[aid] = bonus_ticks.get(aid, 0) + 1
        fd = first_damage_tick if first_damage_tick is not None else _first_tick(self.rows, {"DAMAGE"})
        fc_out = first_contact_tick if first_contact_tick is not None else _first_tick(self.rows, {"TARGET_SPOTTED", "TARGET_REVEALED"})
        ndtl = no_damage_time_limit
        if ndtl is None:
            ndtl = bool(time_limit_reached and str(end_reason) == "time_limit" and fd is None)
        self._post_battle = {
            "end_reason": str(end_reason),
            "final_hp_by_combatant": dict(final_hp_by_combatant),
            "final_position_by_combatant": dict(final_position_by_combatant),
            "backpedal_bonus_ticks_by_combatant": bonus_ticks,
            "backpedal_budget_exhausted_count": sum(int(c.backpedal_budget_exhausted_count) for c in combatants_by_id.values()),
            "reengage_count": sum(int(c.reengage_count) for c in combatants_by_id.values()),
            "pressure_count": sum(int(c.pressure_count) for c in combatants_by_id.values()),
            "time_limit_reached": bool(time_limit_reached),
            "trace_max_ticks": int(trace_max_ticks if trace_max_ticks is not None else max_ticks),
            "total_damage_by_team": dict(total_damage_by_team or {"a": 0, "b": 0}),
            "search_convergence_count": int(search_convergence_count),
            "fixture_name": fixture_name,
            "first_contact_tick": fc_out,
            "first_damage_tick": fd,
            "no_damage_time_limit": bool(ndtl),
        }

    def add_row(self, row: CombatV2DecisionTraceRow) -> None:
        self.rows.append(row)

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary(),
            "rows": [row.to_dict() for row in self.rows],
        }

    def to_markdown_table(self, max_rows: int = 300) -> str:
        return self.to_debug_table(max_rows=max_rows, compact=False)

    def to_debug_table(self, max_rows: int = 300, *, compact: bool = True) -> str:
        """Return the canonical developer debug table for Arena V2 decisions."""

        columns = list(DEBUG_TABLE_COLUMNS if compact else DEBUG_TABLE_COLUMNS_RICH)
        lines = [
            "| " + " | ".join(columns) + " |",
            "| " + " | ".join("---" for _ in columns) + " |",
        ]
        for row in self.rows[: max(0, int(max_rows))]:
            lines.append(
                "| "
                + " | ".join(
                    _row_values(row=row, columns=columns)
                )
                + " |"
            )
        return "\n".join(lines)

    def to_csv_text(self) -> str:
        output = io.StringIO()
        fieldnames = list(CombatV2DecisionTraceRow.__dataclass_fields__.keys())
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        for row in self.rows:
            writer.writerow(row.to_dict())
        return output.getvalue()

    def summary(self) -> dict[str, Any]:
        first_contact_tick = _first_tick(self.rows, {"TARGET_SPOTTED", "TARGET_REVEALED"})
        first_damage_tick = _first_tick(self.rows, {"DAMAGE"})
        base = {
            "total_rows": len(self.rows),
            "total_ticks": max((row.tick for row in self.rows), default=0),
            "first_contact_tick": first_contact_tick,
            "first_target_spotted_tick": first_contact_tick,
            "first_attack_tick": _first_tick(self.rows, {"ATTACK", "ATTACK_START", "BASIC_ATTACK_START"}),
            "first_damage_tick": first_damage_tick,
            "max_no_event_gap_after_contact": _max_no_event_gap_after_contact(self.rows),
            "engagement_stall_detected": _engagement_stall_detected(self.rows),
            "search_points_selected": _count(self.rows, {"SEARCH_POINT_SELECTED"}),
            "search_points_reached": _count(self.rows, {"SEARCH_POINT_REACHED"}),
            "attacks": _count(self.rows, {"ATTACK", "ATTACK_START", "BASIC_ATTACK_START"}),
            "attack_related_rows": _count(self.rows, {"ATTACK", "ATTACK_START", "BASIC_ATTACK_START"}),
            "attack_attempts": _count(self.rows, {"ATTACK"}),
            "max_no_damage_gap_ticks_after_contact": _max_no_resolution_gap_after_contact(self.rows, {"DAMAGE"}),
            "max_no_attack_resolution_gap_ticks_after_contact": _max_no_resolution_gap_after_contact(self.rows, {"ATTACK", "DAMAGE", "MISS", "DODGE"}),
            "movement_suppressed_attack_rows": sum(
                1
                for row in self.rows
                if any(
                    str(item.get("action", "")) == "basic_attack"
                    and str(item.get("reason", ""))
                    in {"movement_committed_this_tick", "retreat_mode_active", "hazard_escape", "forced_reengage_lockout"}
                    for item in row.suppressed_actions
                )
            ),
            "hazard_override_rows": sum(
                1
                for row in self.rows
                if row.movement_intent == "avoid_hazard"
                or row.selected_movement_action == "avoid_hazard"
                or row.combat_action_suppressed_reason in {"hazard_override", "hazard_escape"}
            ),
            "retreat_or_reposition_rows": sum(
                1
                for row in self.rows
                if row.retreat_mode_active is True
                or row.movement_intent in {"retreat", "reposition"}
                or row.selected_movement_action in {"retreat", "reposition"}
                or row.combat_action_suppressed_reason in {"retreat_or_reposition_active", "retreat_mode_active"}
            ),
            "blocked_attack": _count_reason(self.rows, {"melee_blocked_by_obstacle", "los_blocked", "projectile_line_blocked"}),
            "projectile_blocked": _count(self.rows, {"PROJECTILE_BLOCKED"}),
            "ambush": sum(1 for row in self.rows if bool((row.raw_payload or {}).get("ambush"))),
            "backpedal": sum(1 for row in self.rows if row.backpedal is True),
            "idle_or_hold": sum(1 for row in self.rows if row.movement_intent in {"hold", "idle"}),
            "winner_team": self.winner_team,
        }
        if self._post_battle:
            base.update(self._post_battle)
        return base


DEBUG_TABLE_COLUMNS: tuple[str, ...] = (
    "tick",
    "actor",
    "ai_state",
    "visible_targets",
    "movement_intent",
    "search_point",
    "target",
    "event",
    "reason",
)


DEBUG_TABLE_COLUMNS_RICH: tuple[str, ...] = (
    "tick",
    "actor",
    "ai_state",
    "position",
    "hp",
    "max_hp",
    "visible_targets",
    "movement_intent",
    "intent_reason",
    "search_point",
    "target",
    "distance_to_target",
    "basic_attack_range_cm",
    "melee_engage_distance_cm",
    "preferred_range_cm",
    "best_ready_skill_range_cm",
    "nearest_required_range_cm",
    "has_legal_basic_attack",
    "has_legal_ranged_skill",
    "has_legal_ranged_action",
    "has_ready_skill",
    "selected_engagement_action",
    "selected_combat_action",
    "selected_movement_action",
    "executed_actions",
    "suppressed_actions",
    "combat_action_suppressed_reason",
    "retreat_mode_active",
    "retreat_budget_ticks_remaining",
    "retreat_reason",
    "retreat_exit_reason",
    "retreat_distance_gain_cm",
    "retreat_stuck_counter",
    "retreat_cooldown_until_tick",
    "forced_reengage_until_tick",
    "hazard_oscillation_detected",
    "counter_window_active",
    "counter_window_expires_tick",
    "counter_available",
    "counter_rejected_reason",
    "counter_trigger_reason",
    "counter_cooldown_remaining_ticks",
    "counter_reaction_to_seq",
    "decision_blocked_reason",
    "chosen_action",
    "chosen_skill_id",
    "chosen_skill_name",
    "event",
    "reason",
    "los_clear",
    "melee_blocked",
    "projectile_blocked",
    "path_found",
    "path_id",
    "actual_move_delta_cm",
    "blocked_by",
    "terrain_tags",
    "backpedal_bonus_active",
    "backpedal_ticks_remaining",
    "backpedal_forced_end_reason",
    "reengage_reason",
    "pressure_reason",
)


class DecisionTraceRecorder:
    """Records event and manual decision rows without affecting simulation behavior."""

    def __init__(self) -> None:
        self.trace = CombatV2DecisionTrace()

    def record_event(
        self,
        *,
        event: BattleEvent,
        combatants_by_id: dict[str, CombatantRuntime],
    ) -> None:
        actor = combatants_by_id.get(str(event.actor_combatant_id or ""))
        payload = dict(event.payload or {})
        self.trace.add_row(
            _row_from_state(
                tick=int(event.tick),
                actor=actor,
                actor_id=event.actor_combatant_id,
                event_type=str(event.event_type.value if hasattr(event.event_type, "value") else event.event_type),
                target=_first_target(event=event, payload=payload),
                reason=_payload_reason(payload),
                movement_intent=_payload_movement_intent(payload),
                intent_reason=_optional_str(payload.get("intent_reason")),
                search_point=_as_point(payload.get("search_point")),
                search_point_id=_optional_str(payload.get("search_point_id")),
                blocked_by=_optional_str(payload.get("blocked_by_obstacle_id") or payload.get("blocked_by_obstacle")),
                los_clear=_optional_bool(payload.get("los_clear")),
                path_found=_optional_bool(payload.get("path_found")),
                backpedal=_optional_bool(payload.get("backpedal")),
                backpedal_bonus_active=_optional_bool(payload.get("backpedal_bonus_active")),
                backpedal_ticks_remaining=_optional_int(payload.get("backpedal_ticks_remaining")),
                backpedal_cooldown_until_tick=_optional_int(payload.get("backpedal_cooldown_until_tick")),
                backpedal_forced_end_reason=_optional_str(payload.get("backpedal_forced_end_reason")),
                reengage_reason=_optional_str(payload.get("reengage_reason")),
                pressure_reason=_optional_str(payload.get("pressure_reason")),
                melee_blocked=_payload_melee_blocked(payload),
                projectile_blocked=_payload_projectile_blocked(event=event, payload=payload),
                path_id=_optional_str(payload.get("path_id")),
                actual_move_delta_cm=_movement_delta(payload),
                basic_attack_range_cm=_optional_int(payload.get("basic_attack_range_cm")),
                melee_engage_distance_cm=_optional_int(payload.get("melee_engage_distance_cm")),
                preferred_range_cm=_optional_int(payload.get("preferred_range_cm")),
                best_ready_skill_range_cm=_optional_int(payload.get("best_ready_skill_range_cm")),
                nearest_required_range_cm=_optional_int(payload.get("nearest_required_range_cm")),
                has_legal_basic_attack=_optional_bool(payload.get("has_legal_basic_attack")),
                has_legal_ranged_skill=_optional_bool(payload.get("has_legal_ranged_skill")),
                has_legal_ranged_action=_optional_bool(payload.get("has_legal_ranged_action")),
                has_ready_skill=_optional_bool(payload.get("has_ready_skill")),
                selected_engagement_action=_optional_str(payload.get("selected_engagement_action")),
                selected_combat_action=_optional_str(payload.get("selected_combat_action")),
                selected_movement_action=_optional_str(payload.get("selected_movement_action")),
                executed_actions=_optional_str_list(payload.get("executed_actions")),
                suppressed_actions=_optional_dict_list(payload.get("suppressed_actions")),
                distance_pre_tick_cm=_optional_int(payload.get("distance_pre_tick_cm")),
                distance_post_move_cm=_optional_int(payload.get("distance_post_move_cm")),
                distance_metric=_optional_str(payload.get("distance_metric")),
                stamina_current=_optional_int(payload.get("stamina_current")),
                stamina_max=_optional_int(payload.get("stamina_max")),
                stamina_before_action=_optional_float(payload.get("stamina_before_action")),
                stamina_after_action=_optional_float(payload.get("stamina_after_action")),
                stamina_spent_this_tick=_optional_float(payload.get("stamina_spent_this_tick")),
                stamina_restored_this_tick=_optional_float(payload.get("stamina_restored_this_tick")),
                stamina_action_blocked_reason=_optional_str(payload.get("stamina_action_blocked_reason")),
                stamina_regen_reason=_optional_str(payload.get("stamina_regen_reason")),
                combat_action_ready=_optional_bool(payload.get("combat_action_ready")),
                movement_action_ready=_optional_bool(payload.get("movement_action_ready")),
                basic_attack_cooldown_remaining_ticks=_optional_int(payload.get("basic_attack_cooldown_remaining_ticks")),
                skill_cooldown_remaining_ticks=_optional_int(payload.get("skill_cooldown_remaining_ticks")),
                movement_committed_this_tick=_optional_bool(payload.get("movement_committed_this_tick")),
                combat_action_suppressed_reason=_optional_str(payload.get("combat_action_suppressed_reason")),
                retreat_mode_active=_optional_bool(payload.get("retreat_mode_active")),
                retreat_budget_ticks_remaining=_optional_int(payload.get("retreat_budget_ticks_remaining")),
                retreat_reason=_optional_str(payload.get("retreat_reason")),
                retreat_exit_reason=_optional_str(payload.get("retreat_exit_reason") or payload.get("exit_reason")),
                retreat_distance_gain_cm=_optional_int(payload.get("retreat_distance_gain_cm")),
                retreat_stuck_counter=_optional_int(payload.get("retreat_stuck_counter")),
                retreat_cooldown_until_tick=_optional_int(payload.get("retreat_cooldown_until_tick") or payload.get("cooldown_until_tick")),
                forced_reengage_until_tick=_optional_int(payload.get("forced_reengage_until_tick")),
                hazard_oscillation_detected=_optional_bool(payload.get("hazard_oscillation_detected")),
                counter_window_active=_optional_bool(payload.get("counter_window_active")),
                counter_window_expires_tick=_optional_int(payload.get("counter_window_expires_tick") or payload.get("expires_tick")),
                counter_available=_optional_bool(payload.get("counter_available")),
                counter_rejected_reason=_optional_str(payload.get("counter_rejected_reason")),
                counter_trigger_reason=_optional_str(payload.get("counter_trigger_reason") or payload.get("reason")),
                counter_cooldown_remaining_ticks=_optional_int(payload.get("counter_cooldown_remaining_ticks")),
                counter_reaction_to_seq=_optional_int(payload.get("counter_reaction_to_seq") or payload.get("reaction_to_seq")),
                decision_blocked_reason=_optional_str(payload.get("decision_blocked_reason")),
                raw_payload=_small_payload(payload),
            )
        )

    def record_manual(
        self,
        *,
        tick: int,
        actor: CombatantRuntime | None,
        actor_id: str | None = None,
        event_type: str | None = None,
        reason: str | None = None,
        movement_intent: str | None = None,
        intent_reason: str | None = None,
        search_point: dict[str, int] | None = None,
        search_point_id: str | None = None,
        target: str | None = None,
        blocked_by: str | None = None,
        los_clear: bool | None = None,
        path_found: bool | None = None,
        backpedal: bool | None = None,
        backpedal_bonus_active: bool | None = None,
        backpedal_ticks_remaining: int | None = None,
        backpedal_cooldown_until_tick: int | None = None,
        backpedal_forced_end_reason: str | None = None,
        reengage_reason: str | None = None,
        pressure_reason: str | None = None,
        melee_blocked: bool | None = None,
        projectile_blocked: bool | None = None,
        path_id: str | None = None,
        actual_move_delta_cm: int | None = None,
        basic_attack_range_cm: int | None = None,
        melee_engage_distance_cm: int | None = None,
        preferred_range_cm: int | None = None,
        best_ready_skill_range_cm: int | None = None,
        nearest_required_range_cm: int | None = None,
        has_legal_basic_attack: bool | None = None,
        has_legal_ranged_skill: bool | None = None,
        has_legal_ranged_action: bool | None = None,
        has_ready_skill: bool | None = None,
        selected_engagement_action: str | None = None,
        selected_combat_action: str | None = None,
        selected_movement_action: str | None = None,
        executed_actions: list[str] | None = None,
        suppressed_actions: list[dict[str, Any]] | None = None,
        distance_pre_tick_cm: int | None = None,
        distance_post_move_cm: int | None = None,
        distance_metric: str | None = None,
        stamina_current: int | None = None,
        stamina_max: int | None = None,
        stamina_before_action: float | None = None,
        stamina_after_action: float | None = None,
        stamina_spent_this_tick: float | None = None,
        stamina_restored_this_tick: float | None = None,
        stamina_action_blocked_reason: str | None = None,
        stamina_regen_reason: str | None = None,
        combat_action_ready: bool | None = None,
        movement_action_ready: bool | None = None,
        basic_attack_cooldown_remaining_ticks: int | None = None,
        skill_cooldown_remaining_ticks: int | None = None,
        movement_committed_this_tick: bool | None = None,
        combat_action_suppressed_reason: str | None = None,
        retreat_mode_active: bool | None = None,
        retreat_budget_ticks_remaining: int | None = None,
        retreat_reason: str | None = None,
        retreat_exit_reason: str | None = None,
        retreat_distance_gain_cm: int | None = None,
        retreat_stuck_counter: int | None = None,
        retreat_cooldown_until_tick: int | None = None,
        forced_reengage_until_tick: int | None = None,
        hazard_oscillation_detected: bool | None = None,
        counter_window_active: bool | None = None,
        counter_window_expires_tick: int | None = None,
        counter_available: bool | None = None,
        counter_rejected_reason: str | None = None,
        counter_trigger_reason: str | None = None,
        counter_cooldown_remaining_ticks: int | None = None,
        counter_reaction_to_seq: int | None = None,
        decision_blocked_reason: str | None = None,
        available_actions: list[str] | None = None,
        chosen_action: str | None = None,
        chosen_skill_id: int | None = None,
        chosen_skill_name: str | None = None,
        rejected_actions: list[dict[str, Any]] | None = None,
        skill_candidates: list[dict[str, Any]] | None = None,
        raw_payload: dict[str, Any] | None = None,
    ) -> None:
        self.trace.add_row(
            _row_from_state(
                tick=int(tick),
                actor=actor,
                actor_id=actor_id,
                event_type=event_type,
                reason=reason,
                movement_intent=movement_intent,
                intent_reason=intent_reason,
                search_point=search_point,
                search_point_id=search_point_id,
                target=target,
                blocked_by=blocked_by,
                los_clear=los_clear,
                path_found=path_found,
                backpedal=backpedal,
                backpedal_bonus_active=backpedal_bonus_active,
                backpedal_ticks_remaining=backpedal_ticks_remaining,
                backpedal_cooldown_until_tick=backpedal_cooldown_until_tick,
                backpedal_forced_end_reason=backpedal_forced_end_reason,
                reengage_reason=reengage_reason,
                pressure_reason=pressure_reason,
                melee_blocked=melee_blocked,
                projectile_blocked=projectile_blocked,
                path_id=path_id,
                actual_move_delta_cm=actual_move_delta_cm,
                basic_attack_range_cm=basic_attack_range_cm,
                melee_engage_distance_cm=melee_engage_distance_cm,
                preferred_range_cm=preferred_range_cm,
                best_ready_skill_range_cm=best_ready_skill_range_cm,
                nearest_required_range_cm=nearest_required_range_cm,
                has_legal_basic_attack=has_legal_basic_attack,
                has_legal_ranged_skill=has_legal_ranged_skill,
                has_legal_ranged_action=has_legal_ranged_action,
                has_ready_skill=has_ready_skill,
                selected_engagement_action=selected_engagement_action,
                selected_combat_action=selected_combat_action,
                selected_movement_action=selected_movement_action,
                executed_actions=list(executed_actions or []),
                suppressed_actions=list(suppressed_actions or []),
                distance_pre_tick_cm=distance_pre_tick_cm,
                distance_post_move_cm=distance_post_move_cm,
                distance_metric=distance_metric,
                stamina_current=stamina_current,
                stamina_max=stamina_max,
                stamina_before_action=stamina_before_action,
                stamina_after_action=stamina_after_action,
                stamina_spent_this_tick=stamina_spent_this_tick,
                stamina_restored_this_tick=stamina_restored_this_tick,
                stamina_action_blocked_reason=stamina_action_blocked_reason,
                stamina_regen_reason=stamina_regen_reason,
                combat_action_ready=combat_action_ready,
                movement_action_ready=movement_action_ready,
                basic_attack_cooldown_remaining_ticks=basic_attack_cooldown_remaining_ticks,
                skill_cooldown_remaining_ticks=skill_cooldown_remaining_ticks,
                movement_committed_this_tick=movement_committed_this_tick,
                combat_action_suppressed_reason=combat_action_suppressed_reason,
                retreat_mode_active=retreat_mode_active,
                retreat_budget_ticks_remaining=retreat_budget_ticks_remaining,
                retreat_reason=retreat_reason,
                retreat_exit_reason=retreat_exit_reason,
                retreat_distance_gain_cm=retreat_distance_gain_cm,
                retreat_stuck_counter=retreat_stuck_counter,
                retreat_cooldown_until_tick=retreat_cooldown_until_tick,
                forced_reengage_until_tick=forced_reengage_until_tick,
                hazard_oscillation_detected=hazard_oscillation_detected,
                counter_window_active=counter_window_active,
                counter_window_expires_tick=counter_window_expires_tick,
                counter_available=counter_available,
                counter_rejected_reason=counter_rejected_reason,
                counter_trigger_reason=counter_trigger_reason,
                counter_cooldown_remaining_ticks=counter_cooldown_remaining_ticks,
                counter_reaction_to_seq=counter_reaction_to_seq,
                decision_blocked_reason=decision_blocked_reason,
                available_actions=list(available_actions or []),
                chosen_action=chosen_action,
                chosen_skill_id=chosen_skill_id,
                chosen_skill_name=chosen_skill_name,
                rejected_actions=list(rejected_actions or []),
                skill_candidates=list(skill_candidates or []),
                raw_payload=_small_payload(raw_payload or {}),
            )
        )


def _row_from_state(
    *,
    tick: int,
    actor: CombatantRuntime | None,
    actor_id: str | None,
    event_type: str | None,
    reason: str | None,
    movement_intent: str | None,
    intent_reason: str | None = None,
    search_point: dict[str, int] | None = None,
    search_point_id: str | None = None,
    target: str | None = None,
    blocked_by: str | None = None,
    los_clear: bool | None = None,
    path_found: bool | None = None,
    backpedal: bool | None = None,
    backpedal_bonus_active: bool | None = None,
    backpedal_ticks_remaining: int | None = None,
    backpedal_cooldown_until_tick: int | None = None,
    backpedal_forced_end_reason: str | None = None,
    reengage_reason: str | None = None,
    pressure_reason: str | None = None,
    melee_blocked: bool | None = None,
    projectile_blocked: bool | None = None,
    path_id: str | None = None,
    actual_move_delta_cm: int | None = None,
    basic_attack_range_cm: int | None = None,
    melee_engage_distance_cm: int | None = None,
    preferred_range_cm: int | None = None,
    best_ready_skill_range_cm: int | None = None,
    nearest_required_range_cm: int | None = None,
    has_legal_basic_attack: bool | None = None,
    has_legal_ranged_skill: bool | None = None,
    has_legal_ranged_action: bool | None = None,
    has_ready_skill: bool | None = None,
    selected_engagement_action: str | None = None,
    selected_combat_action: str | None = None,
    selected_movement_action: str | None = None,
    executed_actions: list[str] | None = None,
    suppressed_actions: list[dict[str, Any]] | None = None,
    distance_pre_tick_cm: int | None = None,
    distance_post_move_cm: int | None = None,
    distance_metric: str | None = None,
    stamina_current: int | None = None,
    stamina_max: int | None = None,
    stamina_before_action: float | None = None,
    stamina_after_action: float | None = None,
    stamina_spent_this_tick: float | None = None,
    stamina_restored_this_tick: float | None = None,
    stamina_action_blocked_reason: str | None = None,
    stamina_regen_reason: str | None = None,
    combat_action_ready: bool | None = None,
    movement_action_ready: bool | None = None,
    basic_attack_cooldown_remaining_ticks: int | None = None,
    skill_cooldown_remaining_ticks: int | None = None,
    movement_committed_this_tick: bool | None = None,
    combat_action_suppressed_reason: str | None = None,
    retreat_mode_active: bool | None = None,
    retreat_budget_ticks_remaining: int | None = None,
    retreat_reason: str | None = None,
    retreat_exit_reason: str | None = None,
    retreat_distance_gain_cm: int | None = None,
    retreat_stuck_counter: int | None = None,
    retreat_cooldown_until_tick: int | None = None,
    forced_reengage_until_tick: int | None = None,
    hazard_oscillation_detected: bool | None = None,
    counter_window_active: bool | None = None,
    counter_window_expires_tick: int | None = None,
    counter_available: bool | None = None,
    counter_rejected_reason: str | None = None,
    counter_trigger_reason: str | None = None,
    counter_cooldown_remaining_ticks: int | None = None,
    counter_reaction_to_seq: int | None = None,
    decision_blocked_reason: str | None = None,
    available_actions: list[str] | None = None,
    chosen_action: str | None = None,
    chosen_skill_id: int | None = None,
    chosen_skill_name: str | None = None,
    rejected_actions: list[dict[str, Any]] | None = None,
    skill_candidates: list[dict[str, Any]] | None = None,
    raw_payload: dict[str, Any] | None = None,
) -> CombatV2DecisionTraceRow:
    if actor is None:
        return CombatV2DecisionTraceRow(
            tick=int(tick),
            actor=str(actor_id or ""),
            event_type=event_type,
            reason=reason,
            movement_intent=movement_intent,
            intent_reason=intent_reason,
            search_point=search_point,
            search_point_id=search_point_id,
            target=target,
            blocked_by=blocked_by,
            los_clear=los_clear,
            path_found=path_found,
            backpedal=backpedal,
            backpedal_bonus_active=backpedal_bonus_active,
            backpedal_ticks_remaining=backpedal_ticks_remaining,
            backpedal_cooldown_until_tick=backpedal_cooldown_until_tick,
            backpedal_forced_end_reason=backpedal_forced_end_reason,
            reengage_reason=reengage_reason,
            pressure_reason=pressure_reason,
            melee_blocked=melee_blocked,
            projectile_blocked=projectile_blocked,
            path_id=path_id,
            actual_move_delta_cm=actual_move_delta_cm,
            basic_attack_range_cm=basic_attack_range_cm,
            melee_engage_distance_cm=melee_engage_distance_cm,
            preferred_range_cm=preferred_range_cm,
            best_ready_skill_range_cm=best_ready_skill_range_cm,
            nearest_required_range_cm=nearest_required_range_cm,
            has_legal_basic_attack=has_legal_basic_attack,
            has_legal_ranged_skill=has_legal_ranged_skill,
            has_legal_ranged_action=has_legal_ranged_action,
            has_ready_skill=has_ready_skill,
            selected_engagement_action=selected_engagement_action,
            selected_combat_action=selected_combat_action,
            selected_movement_action=selected_movement_action,
            executed_actions=list(executed_actions or []),
            suppressed_actions=list(suppressed_actions or []),
            distance_pre_tick_cm=distance_pre_tick_cm,
            distance_post_move_cm=distance_post_move_cm,
            distance_metric=distance_metric,
            stamina_current=stamina_current,
            stamina_max=stamina_max,
            stamina_before_action=stamina_before_action,
            stamina_after_action=stamina_after_action,
            stamina_spent_this_tick=stamina_spent_this_tick,
            stamina_restored_this_tick=stamina_restored_this_tick,
            stamina_action_blocked_reason=stamina_action_blocked_reason,
            stamina_regen_reason=stamina_regen_reason,
            combat_action_ready=combat_action_ready,
            movement_action_ready=movement_action_ready,
            basic_attack_cooldown_remaining_ticks=basic_attack_cooldown_remaining_ticks,
            skill_cooldown_remaining_ticks=skill_cooldown_remaining_ticks,
            movement_committed_this_tick=movement_committed_this_tick,
            combat_action_suppressed_reason=combat_action_suppressed_reason,
            retreat_mode_active=retreat_mode_active,
            retreat_budget_ticks_remaining=retreat_budget_ticks_remaining,
            retreat_reason=retreat_reason,
            retreat_exit_reason=retreat_exit_reason,
            retreat_distance_gain_cm=retreat_distance_gain_cm,
            retreat_stuck_counter=retreat_stuck_counter,
            retreat_cooldown_until_tick=retreat_cooldown_until_tick,
            forced_reengage_until_tick=forced_reengage_until_tick,
            hazard_oscillation_detected=hazard_oscillation_detected,
            counter_window_active=counter_window_active,
            counter_window_expires_tick=counter_window_expires_tick,
            counter_available=counter_available,
            counter_rejected_reason=counter_rejected_reason,
            counter_trigger_reason=counter_trigger_reason,
            counter_cooldown_remaining_ticks=counter_cooldown_remaining_ticks,
            counter_reaction_to_seq=counter_reaction_to_seq,
            decision_blocked_reason=decision_blocked_reason,
            available_actions=list(available_actions or []),
            chosen_action=chosen_action,
            chosen_skill_id=chosen_skill_id,
            chosen_skill_name=chosen_skill_name,
            rejected_actions=list(rejected_actions or []),
            skill_candidates=list(skill_candidates or []),
            raw_payload=raw_payload,
        )
    resolved_target = target or actor.current_target_id or actor.primary_target_id
    return CombatV2DecisionTraceRow(
        tick=int(tick),
        actor=actor.snapshot.combatant_id,
        team_id=actor.snapshot.team_id,
        ai_state=actor.ai_state,
        hp=int(actor.hp),
        max_hp=int(actor.snapshot.max_hp),
        stamina=int(actor.stamina),
        position={"x": int(actor.position_x_cm), "z": int(actor.position_z_cm)},
        visible_targets=list(actor.visible_target_ids),
        known_targets=sorted((actor.perception_state or {}).get("last_known_enemy_positions", {}).keys()),
        movement_intent=movement_intent or actor.last_movement_intent,
        intent_reason=intent_reason,
        search_point=search_point if search_point is not None else _as_point(actor.current_search_point_cm),
        search_point_id=search_point_id if search_point_id is not None else actor.search_point_id,
        target=resolved_target,
        event_type=event_type,
        reason=reason,
        blocked_by=blocked_by,
        los_clear=los_clear,
        path_found=path_found,
        backpedal=backpedal if backpedal is not None else bool(actor.is_backpedaling),
        backpedal_bonus_active=(
            backpedal_bonus_active if backpedal_bonus_active is not None else bool(actor.backpedal_bonus_active)
        ),
        backpedal_ticks_remaining=backpedal_ticks_remaining,
        backpedal_cooldown_until_tick=backpedal_cooldown_until_tick,
        backpedal_forced_end_reason=backpedal_forced_end_reason,
        reengage_reason=reengage_reason,
        pressure_reason=pressure_reason,
        terrain_tags=_terrain_tags(actor),
        distance_to_target=_distance_to_target(actor=actor, target_id=resolved_target),
        melee_blocked=melee_blocked,
        projectile_blocked=projectile_blocked,
        path_id=path_id,
        actual_move_delta_cm=actual_move_delta_cm,
        basic_attack_range_cm=basic_attack_range_cm,
        melee_engage_distance_cm=melee_engage_distance_cm,
        preferred_range_cm=preferred_range_cm,
        best_ready_skill_range_cm=best_ready_skill_range_cm,
        nearest_required_range_cm=nearest_required_range_cm,
        has_legal_basic_attack=has_legal_basic_attack,
        has_legal_ranged_skill=has_legal_ranged_skill,
        has_legal_ranged_action=has_legal_ranged_action,
        has_ready_skill=has_ready_skill,
        selected_engagement_action=selected_engagement_action,
        selected_combat_action=selected_combat_action,
        selected_movement_action=selected_movement_action,
        executed_actions=list(executed_actions or []),
        suppressed_actions=list(suppressed_actions or []),
        distance_pre_tick_cm=distance_pre_tick_cm,
        distance_post_move_cm=distance_post_move_cm,
        distance_metric=distance_metric,
        stamina_current=stamina_current if stamina_current is not None else int(actor.stamina),
        stamina_max=stamina_max if stamina_max is not None else int(actor.snapshot.starting_stamina),
        stamina_before_action=stamina_before_action,
        stamina_after_action=stamina_after_action,
        stamina_spent_this_tick=stamina_spent_this_tick,
        stamina_restored_this_tick=stamina_restored_this_tick,
        stamina_action_blocked_reason=stamina_action_blocked_reason,
        stamina_regen_reason=stamina_regen_reason,
        combat_action_ready=combat_action_ready,
        movement_action_ready=movement_action_ready,
        basic_attack_cooldown_remaining_ticks=basic_attack_cooldown_remaining_ticks,
        skill_cooldown_remaining_ticks=skill_cooldown_remaining_ticks,
        movement_committed_this_tick=movement_committed_this_tick,
        combat_action_suppressed_reason=combat_action_suppressed_reason,
        retreat_mode_active=retreat_mode_active if retreat_mode_active is not None else bool(actor.retreat_mode_active),
        retreat_budget_ticks_remaining=(
            retreat_budget_ticks_remaining
            if retreat_budget_ticks_remaining is not None
            else int(actor.retreat_budget_ticks_remaining)
        ),
        retreat_reason=retreat_reason if retreat_reason is not None else actor.retreat_reason,
        retreat_exit_reason=retreat_exit_reason if retreat_exit_reason is not None else actor.retreat_exit_reason,
        retreat_distance_gain_cm=(
            retreat_distance_gain_cm if retreat_distance_gain_cm is not None else int(actor.retreat_distance_gain_cm)
        ),
        retreat_stuck_counter=retreat_stuck_counter if retreat_stuck_counter is not None else int(actor.retreat_stuck_counter),
        retreat_cooldown_until_tick=(
            retreat_cooldown_until_tick if retreat_cooldown_until_tick is not None else int(actor.retreat_cooldown_until_tick)
        ),
        forced_reengage_until_tick=(
            forced_reengage_until_tick if forced_reengage_until_tick is not None else int(actor.forced_reengage_until_tick)
        ),
        hazard_oscillation_detected=(
            hazard_oscillation_detected
            if hazard_oscillation_detected is not None
            else bool(actor.hazard_oscillation_detected)
        ),
        counter_window_active=counter_window_active if counter_window_active is not None else bool(actor.counter_window_active),
        counter_window_expires_tick=(
            counter_window_expires_tick if counter_window_expires_tick is not None else int(actor.counter_window_expires_tick)
        ),
        counter_available=counter_available,
        counter_rejected_reason=counter_rejected_reason if counter_rejected_reason is not None else actor.counter_last_rejected_reason,
        counter_trigger_reason=counter_trigger_reason if counter_trigger_reason is not None else actor.counter_trigger_reason,
        counter_cooldown_remaining_ticks=(
            counter_cooldown_remaining_ticks
            if counter_cooldown_remaining_ticks is not None
            else max(0, int(actor.counter_cooldown_until_tick) - int(tick))
        ),
        counter_reaction_to_seq=(
            counter_reaction_to_seq if counter_reaction_to_seq is not None else actor.counter_reaction_to_seq
        ),
        decision_blocked_reason=decision_blocked_reason,
        available_actions=list(available_actions or []),
        chosen_action=chosen_action,
        chosen_skill_id=chosen_skill_id,
        chosen_skill_name=chosen_skill_name,
        rejected_actions=list(rejected_actions or []),
        skill_candidates=list(skill_candidates or []),
        raw_payload=raw_payload,
    )


def _terrain_tags(actor: CombatantRuntime) -> list[str]:
    tags: list[str] = []
    if actor.current_hazard_zone_ids:
        tags.append("hazard")
    if actor.current_water_zone_ids:
        tags.append("water")
    if actor.current_cover_zone_ids:
        tags.append("cover")
    if actor.current_elevation_zone_ids:
        tags.append("elevation")
    return tags


def _small_payload(payload: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {
        "self_injuries", "injury_tactical_modifiers", "head_injury_weight", "torso_injury_weight",
        "arm_injury_weight", "leg_injury_weight", "injury_affected_chain_willingness",
        "injury_affected_parry_willingness", "injury_affected_guard_willingness",
        "injury_affected_punish_willingness", "injury_affected_movement_choice", "injury_aware_decision",
        "injury_changed_decision", "injury_decision_category", "injury_shadow_action", "injury_actual_action",
        "injury_reason", "injury_baseline_willingness", "injury_actual_willingness",
        "trauma_before", "trauma_added", "trauma_after", "trauma_damage_component",
        "trauma_impact_component", "trauma_zone_multiplier", "trauma_armor_modifier",
        "trauma_defense_modifier", "trauma_perk_modifier", "injury_previous_severity",
        "injury_new_severity", "injury_threshold_crossed", "injury_effect_applied",
        "injury_penalty", "severity", "previous_severity", "new_severity", "threshold",
        "armor_protection", "blocked", "critical",
        "hit_zone", "hit_zone_roll", "hit_zone_weights", "zone_damage_multiplier", "zone_impact_multiplier",
        "zone_posture_multiplier", "zone_knockdown_modifier", "zone_armor_applied", "zone_armor_multiplier",
        "zone_armor_impact_resistance_multiplier", "zone_armor_source", "zone_protection", "zone_armor_mitigated_damage",
        "localized_effect_candidate", "localized_effect_applied", "localized_effect_rejected_reason", "localized_effect", "attack_variant",
        "chain_depth", "chain_window_available", "chain_window_until_tick", "chain_previous_variant",
        "chain_previous_outcome", "chain_candidates", "chain_selected_variant", "chain_willingness",
        "chain_roll", "chain_rejected_reason", "initiative_owner", "initiative_until_tick", "initiative_reason",
        "parry_candidate", "parry_available", "parry_window_ticks_remaining", "parry_willingness",
        "parry_roll", "parry_rejected_reason", "observed_attack_variant", "observed_attack_active_tick", "attack_seq",
        "parry_timing_bias_ticks", "parry_timing_roll", "parry_timing_error_chance",
        "attack_phase", "recovery_until_tick", "recovery_ticks_remaining", "target_attack_phase",
        "target_recovery_ticks_remaining", "target_recovery_until_tick", "target_attack_variant",
        "target_attack_outcome", "punish_window_available", "punish_candidate", "punish_rejected_reason",
        "observed_since_tick", "reaction_delay_ticks", "incoming_variant", "incoming_active_tick",
        "posture", "stamina", "low_hp", "recent_pressure", "role", "punish_roll", "punish_willingness",
        "aggression", "recent_defense_outcome", "attack_risk", "punish_started_tick", "punish_outcome",
        "punish_damage", "punish_success",
        "reason",
        "search_trace_reason",
        "target_id",
        "movement_reason",
        "movement_intent",
        "movement_state",
        "search_point_id",
        "path_found",
        "blocked_by_obstacle_id",
        "los_clear",
        "ambush",
        "ambush_multiplier",
        "backpedal",
        "backpedal_bonus_active",
        "backpedal_blocked",
        "backpedal_ticks_remaining",
        "backpedal_cooldown_until_tick",
        "backpedal_forced_end_reason",
        "reengage_reason",
        "pressure_reason",
        "backpedal_fatigue_status",
        "projectile_id",
        "source_skill_code",
        "path_id",
        "step_cm",
        "actual_move_delta_cm",
        "distance_to_target",
        "basic_attack_range_cm",
        "melee_engage_distance_cm",
        "preferred_range_cm",
        "best_ready_skill_range_cm",
        "nearest_required_range_cm",
        "has_legal_basic_attack",
        "has_legal_ranged_skill",
        "has_legal_ranged_action",
        "has_ready_skill",
        "selected_engagement_action",
        "selected_combat_action",
        "selected_movement_action",
        "executed_actions",
        "suppressed_actions",
        "distance_pre_tick_cm",
        "distance_post_move_cm",
        "distance_metric",
        "stamina_current",
        "stamina_max",
        "stamina_before_action",
        "stamina_after_action",
        "stamina_spent_this_tick",
        "stamina_restored_this_tick",
        "stamina_action_blocked_reason",
        "stamina_reserved_for_attack",
        "attack_stamina_reserve",
        "movement_stamina_cost",
        "stamina_regen_reason",
        "combat_action_ready",
        "movement_action_ready",
        "basic_attack_cooldown_remaining_ticks",
        "skill_cooldown_remaining_ticks",
        "movement_committed_this_tick",
        "combat_action_suppressed_reason",
        "retreat_mode_active",
        "retreat_budget_ticks_remaining",
        "retreat_reason",
        "retreat_exit_reason",
        "retreat_distance_gain_cm",
        "retreat_stuck_counter",
        "retreat_cooldown_until_tick",
        "forced_reengage_until_tick",
        "hazard_oscillation_detected",
        "counter_window_active",
        "counter_window_expires_tick",
        "counter_available",
        "counter_rejected_reason",
        "counter_trigger_reason",
        "counter_cooldown_remaining_ticks",
        "counter_reaction_to_seq",
        "decision_blocked_reason",
        "available_actions",
        "chosen_action",
        "chosen_skill_id",
        "chosen_skill_name",
        "rejected_actions",
        "skill_candidates",
        "attack_variant",
        "animation_hint",
        "skill_id",
        "skill_name",
        "skill_kind",
        "skill_type",
        "skill_category",
    }
    filtered = {key: payload[key] for key in sorted(payload) if key in allowed}
    return filtered or None


def _payload_reason(payload: dict[str, Any]) -> str | None:
    return _optional_str(
        payload.get("search_trace_reason")
        or payload.get("reason")
        or payload.get("terrain_decision_reason")
        or payload.get("movement_reason")
    )


def _payload_movement_intent(payload: dict[str, Any]) -> str | None:
    return _optional_str(payload.get("movement_intent") or payload.get("movement_reason") or payload.get("movement_state"))


def _movement_delta(payload: dict[str, Any]) -> int | None:
    if payload.get("actual_move_delta_cm") is not None:
        try:
            return int(payload["actual_move_delta_cm"])
        except (TypeError, ValueError):
            return None
    if payload.get("step_cm") is not None:
        try:
            return int(payload["step_cm"])
        except (TypeError, ValueError):
            return None
    from_point = _as_point(payload.get("from"))
    to_point = _as_point(payload.get("to"))
    if from_point is None or to_point is None:
        return None
    dx = int(to_point["x"]) - int(from_point["x"])
    dz = int(to_point["z"]) - int(from_point["z"])
    return int(round((float((dx * dx) + (dz * dz))) ** 0.5))


def _payload_melee_blocked(payload: dict[str, Any]) -> bool | None:
    reason = _payload_reason(payload)
    if reason is None:
        return None
    return bool(reason == "melee_blocked_by_obstacle")


def _payload_projectile_blocked(*, event: BattleEvent, payload: dict[str, Any]) -> bool | None:
    event_type = str(event.event_type.value if hasattr(event.event_type, "value") else event.event_type)
    if event_type == "PROJECTILE_BLOCKED":
        return True
    if payload.get("projectile_blocked") is not None:
        return bool(payload["projectile_blocked"])
    reason = _payload_reason(payload)
    if reason is None:
        return None
    return bool(reason == "projectile_line_blocked")


def _first_target(*, event: BattleEvent, payload: dict[str, Any]) -> str | None:
    if payload.get("target_id") is not None:
        return str(payload["target_id"])
    if event.target_ids:
        return str(event.target_ids[0])
    return None


def _as_point(value: Any) -> dict[str, int] | None:
    if not isinstance(value, dict):
        return None
    if "x" not in value or "z" not in value:
        return None
    try:
        return {"x": int(value["x"]), "z": int(value["z"])}
    except (TypeError, ValueError):
        return None


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if item is not None and str(item).strip()]


def _optional_dict_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    items: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, dict):
            items.append(dict(item))
    return items


def _format_point(point: dict[str, int] | None, point_id: str | None) -> str:
    if point is None:
        return point_id or ""
    coords = f"({int(point['x'])},{int(point['z'])})"
    return f"{point_id}{coords}" if point_id else coords


def _format_position(point: dict[str, int] | None) -> str:
    if point is None:
        return ""
    return f"({int(point['x'])},{int(point['z'])})"


def _row_values(*, row: CombatV2DecisionTraceRow, columns: list[str]) -> list[str]:
    values: dict[str, Any] = {
        "tick": row.tick,
        "actor": row.actor,
        "ai_state": row.ai_state,
        "position": _format_position(row.position),
        "hp": row.hp,
        "max_hp": row.max_hp,
        "visible_targets": ",".join(row.visible_targets),
        "movement_intent": row.movement_intent,
        "search_point": _format_point(row.search_point, row.search_point_id),
        "target": row.target,
        "distance_to_target": row.distance_to_target,
        "basic_attack_range_cm": row.basic_attack_range_cm,
        "melee_engage_distance_cm": row.melee_engage_distance_cm,
        "preferred_range_cm": row.preferred_range_cm,
        "best_ready_skill_range_cm": row.best_ready_skill_range_cm,
        "nearest_required_range_cm": row.nearest_required_range_cm,
        "has_legal_basic_attack": row.has_legal_basic_attack,
        "has_legal_ranged_skill": row.has_legal_ranged_skill,
        "has_legal_ranged_action": row.has_legal_ranged_action,
        "has_ready_skill": row.has_ready_skill,
        "selected_engagement_action": row.selected_engagement_action,
        "selected_combat_action": row.selected_combat_action,
        "selected_movement_action": row.selected_movement_action,
        "executed_actions": ",".join(row.executed_actions),
        "suppressed_actions": _format_dict_list(row.suppressed_actions),
        "distance_pre_tick_cm": row.distance_pre_tick_cm,
        "distance_post_move_cm": row.distance_post_move_cm,
        "distance_metric": row.distance_metric,
        "stamina_current": row.stamina_current,
        "stamina_max": row.stamina_max,
        "stamina_before_action": row.stamina_before_action,
        "stamina_after_action": row.stamina_after_action,
        "stamina_spent_this_tick": row.stamina_spent_this_tick,
        "stamina_restored_this_tick": row.stamina_restored_this_tick,
        "stamina_action_blocked_reason": row.stamina_action_blocked_reason,
        "stamina_regen_reason": row.stamina_regen_reason,
        "combat_action_ready": row.combat_action_ready,
        "movement_action_ready": row.movement_action_ready,
        "basic_attack_cooldown_remaining_ticks": row.basic_attack_cooldown_remaining_ticks,
        "skill_cooldown_remaining_ticks": row.skill_cooldown_remaining_ticks,
        "movement_committed_this_tick": row.movement_committed_this_tick,
        "combat_action_suppressed_reason": row.combat_action_suppressed_reason,
        "retreat_mode_active": row.retreat_mode_active,
        "retreat_budget_ticks_remaining": row.retreat_budget_ticks_remaining,
        "retreat_reason": row.retreat_reason,
        "retreat_exit_reason": row.retreat_exit_reason,
        "retreat_distance_gain_cm": row.retreat_distance_gain_cm,
        "retreat_stuck_counter": row.retreat_stuck_counter,
        "retreat_cooldown_until_tick": row.retreat_cooldown_until_tick,
        "forced_reengage_until_tick": row.forced_reengage_until_tick,
        "hazard_oscillation_detected": row.hazard_oscillation_detected,
        "counter_window_active": row.counter_window_active,
        "counter_window_expires_tick": row.counter_window_expires_tick,
        "counter_available": row.counter_available,
        "counter_rejected_reason": row.counter_rejected_reason,
        "counter_trigger_reason": row.counter_trigger_reason,
        "counter_cooldown_remaining_ticks": row.counter_cooldown_remaining_ticks,
        "counter_reaction_to_seq": row.counter_reaction_to_seq,
        "decision_blocked_reason": row.decision_blocked_reason,
        "chosen_action": row.chosen_action,
        "chosen_skill_id": row.chosen_skill_id,
        "chosen_skill_name": row.chosen_skill_name,
        "event": row.event_type,
        "reason": row.reason,
        "los_clear": row.los_clear,
        "melee_blocked": row.melee_blocked,
        "projectile_blocked": row.projectile_blocked,
        "path_found": row.path_found,
        "path_id": row.path_id,
        "actual_move_delta_cm": row.actual_move_delta_cm,
        "blocked_by": row.blocked_by,
        "terrain_tags": ",".join(row.terrain_tags),
        "backpedal_bonus_active": row.backpedal_bonus_active,
        "backpedal_ticks_remaining": row.backpedal_ticks_remaining,
        "backpedal_forced_end_reason": row.backpedal_forced_end_reason,
        "reengage_reason": row.reengage_reason,
        "pressure_reason": row.pressure_reason,
        "intent_reason": row.intent_reason,
    }
    return [_cell(values.get(column)) for column in columns]


def _format_dict_list(items: list[dict[str, Any]]) -> str:
    if not items:
        return ""
    return ";".join(
        "%s:%s" % (str(item.get("action", "")), str(item.get("reason", "")))
        for item in items
    )


def _distance_to_target(*, actor: CombatantRuntime, target_id: str | None) -> int | None:
    if target_id is None:
        return None
    last_known = dict(actor.perception_state or {}).get("last_known_enemy_positions", {}).get(target_id)
    target_point = _as_point(last_known)
    if target_point is None:
        return None
    dx = int(target_point["x"]) - int(actor.position_x_cm)
    dz = int(target_point["z"]) - int(actor.position_z_cm)
    return int(round((float((dx * dx) + (dz * dz))) ** 0.5))


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def _first_tick(rows: list[CombatV2DecisionTraceRow], event_types: set[str]) -> int | None:
    for row in rows:
        if row.event_type in event_types:
            return int(row.tick)
    return None


def _count(rows: list[CombatV2DecisionTraceRow], event_types: set[str]) -> int:
    return sum(1 for row in rows if row.event_type in event_types)


def _count_reason(rows: list[CombatV2DecisionTraceRow], reasons: set[str]) -> int:
    return sum(1 for row in rows if row.reason in reasons)


def _max_no_event_gap_after_contact(rows: list[CombatV2DecisionTraceRow]) -> int:
    event_ticks = sorted({int(row.tick) for row in rows})
    contact_tick = _first_tick(rows, {"TARGET_SPOTTED", "TARGET_REVEALED"})
    if contact_tick is None:
        return 0
    relevant = [tick for tick in event_ticks if tick >= contact_tick]
    if len(relevant) < 2:
        return 0
    return max(max(0, int(b) - int(a) - 1) for a, b in zip(relevant, relevant[1:]))


def _max_no_resolution_gap_after_contact(
    rows: list[CombatV2DecisionTraceRow],
    resolution_event_types: set[str],
) -> int:
    contact_tick = _first_tick(rows, {"TARGET_SPOTTED", "TARGET_REVEALED"})
    if contact_tick is None:
        return 0
    end_tick = max((int(row.tick) for row in rows), default=contact_tick)
    resolution_ticks = sorted(
        {
            int(row.tick)
            for row in rows
            if row.event_type in resolution_event_types and int(row.tick) >= contact_tick
        }
    )
    if not resolution_ticks:
        return max(0, end_tick - contact_tick)
    ticks = [contact_tick, *resolution_ticks, end_tick]
    return max(max(0, int(b) - int(a) - 1) for a, b in zip(ticks, ticks[1:]))


def _engagement_stall_detected(rows: list[CombatV2DecisionTraceRow]) -> bool:
    if _first_tick(rows, {"TARGET_SPOTTED", "TARGET_REVEALED"}) is None:
        return False
    if _first_tick(rows, {"ATTACK", "DAMAGE", "MISS", "DODGE"}) is not None:
        return False
    if _max_no_event_gap_after_contact(rows) > 50:
        return True
    return any(
        row.event_type == "DECISION_BLOCKED"
        and row.reason in {"no_path_to_target", "target_outside_melee_range_no_ranged_action"}
        for row in rows
    )


__all__ = [
    "CombatV2DecisionTrace",
    "CombatV2DecisionTraceRow",
    "DecisionTraceRecorder",
    "DEBUG_TABLE_COLUMNS",
    "DEBUG_TABLE_COLUMNS_RICH",
]
