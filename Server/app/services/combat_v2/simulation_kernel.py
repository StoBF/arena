"""Minimal deterministic Combat V2 simulation kernel."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from app.services.combat_v2.qualified_contract import active as qualified
from app.services.combat_v2 import qualified_geometry as qg
from app.services.combat_v2 import qualified_ai as qa

import logging
import math
from typing import Any
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.attack_variant_runtime import select_basic_attack_variant
from app.services.combat_v2 import defense_config as defense_tuning
from app.services.combat_v2.guard_runtime import advance_defense, choose_active_defense, exit_guard
from app.services.combat_v2 import chain_config as chain_tuning
from app.services.combat_v2.chain_runtime import advance_momentum, choose_chain, clear_chain, preview_chain, record_outcome
from app.services.combat_v2.attack_variant_runtime import BasicAttackVariant
from app.services.combat_v2.recovery_runtime import observe_recoveries, evaluate_punish, recovery_ticks_remaining
from app.services.combat_v2.parry_runtime import advance_parry, choose_parry, parry_locked, try_resolve_parry, attack_parry_metadata, observe_attack_start
from app.services.combat_v2.backpedal_engagement import (
    backpedal_ticks_remaining_in_window,
    evaluate_backpedal_bonus,
    note_backpedal_bonus_tick,
    sync_backpedal_window,
)
from app.services.combat_v2.decision_runtime import decide_combat_action
from app.services.combat_v2.decision_trace import CombatV2DecisionTrace
from app.services.combat_v2.combat_trace_export import (
    combat_v2_trace_export_enabled,
    write_combat_v2_battle_trace,
)
from app.services.combat_v2.counter_runtime import (
    COUNTER_ANIMATION_HINT,
    COUNTER_ATTACK_VARIANT,
    COUNTER_CONSUMES_BASIC_COOLDOWN,
    COUNTER_COOLDOWN_TICKS,
    COUNTER_COST,
    COUNTER_RANGE_MARGIN_CM,
    COUNTER_WINDOW_TICKS,
    RETREAT_LOCKOUT_AFTER_COUNTER_TICKS,
)
from app.services.combat_v2.damage_resolution import (
    emit_attack_start_events,
    emit_damage_resolution_event,
    resolve_direct_damage,
)
from app.services.combat_v2.effect_runtime import (
    is_reaction_locked,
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
from app.services.combat_v2.movement_legalize import legalize_movement_segment
from app.services.combat_v2.movement_runtime import (
    MovementDecision,
    decide_movement,
)
from app.services.combat_v2.offensive_options import OffensiveOptions
from app.services.combat_v2.offensive_options import resolve_available_offensive_options
from app.services.combat_v2.periodic_runtime import resolve_due_periodic_ticks
from app.services.combat_v2.projectile_runtime import resolve_due_projectiles
from app.services.combat_v2.runtime_models import CombatantRuntime, ProjectileRuntime, TeamId
from app.services.combat_v2.search_runtime import (
    remember_selected_search_point,
    select_search_point,
    should_select_new_search_point,
)
from app.services.combat_v2.skill_runtime import (
    lookup_cast_skill,
    resolve_skill_commit,
    start_skill_cast,
)
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.hp_link_runtime import (
    HP_LINK_FIXTURE_MARKER, HpLinkFixture, install_fixture, process_hp_links,
)
from app.services.combat_v2.hp_link_events import HpLinkEventCollector
from app.services.combat_v2.stat_coupling import distance_cm_runtime, effective_combat_stats_payload
from app.services.combat_v2.stat_formulas import MELEE_ENGAGE_DISTANCE_CM
from app.services.combat_v2.stamina_runtime import (
    apply_stamina_regen_for_tick,
    basic_attack_stamina_cost,
    can_spend_movement_stamina_with_attack_reserve,
    can_spend_stamina,
    movement_stamina_cost,
    spend_stamina,
    stamina_max,
)
from app.services.combat_v2.threat_runtime import record_damage_threat
from app.services.combat_v2.zone_membership_runtime import (
    initialize_zone_memberships,
    update_zone_memberships,
)


WinnerTeamValue = TeamId | Literal["draw"]
DEFAULT_ONE_V_ONE_MAX_TICKS = 1200
DEFAULT_FIVE_V_FIVE_MAX_TICKS = 1800
logger = logging.getLogger(__name__)
RETREAT_MODE_BUDGET_TICKS = 10
RETREAT_MODE_COOLDOWN_TICKS = 35
RETREAT_MODE_FORCED_REENGAGE_TICKS = 8
RETREAT_MODE_STUCK_LIMIT = 3
RETREAT_MODE_CELL_CM = 80
RETREAT_FINISH_TARGET_HP_PCT = 0.18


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

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    battle_uuid: str = Field(min_length=1)
    winner_team: WinnerTeamValue | None
    end_reason: str = Field(min_length=1)
    total_ticks: int = Field(ge=0)
    total_events: int = Field(ge=0)
    phase: str = Field(min_length=1)
    ordered_combatant_ids: list[str] = Field(default_factory=list)
    surviving_combatant_ids: dict[TeamId, list[str]] = Field(default_factory=dict)
    final_combatant_states: list[dict[str, Any]] = Field(default_factory=list)
    events: list[BattleEvent] = Field(default_factory=list)
    decision_trace: CombatV2DecisionTrace | None = None
    terminal_recovery: dict[str, Any] | None = None
    traversal_checkpoints: list[dict[str, Any]] | None = None
    # Internal diagnostic results are not negotiated replay packages.
    fixture_experiment: Literal["hm_synergy_a1_1_hp_link_fixture_v1"] | None = None
    hp_link_diagnostics: list[dict[str, Any]] | None = None
    hp_link_state: dict[str, Any] | None = None

    @model_serializer(mode="wrap")
    def _serialize_recovery(self, handler):
        result = handler(self)
        for optional in ("terminal_recovery", "traversal_checkpoints", "fixture_experiment", "hp_link_diagnostics", "hp_link_state"):
            if getattr(self, optional) is None:
                result.pop(optional, None)
        return result


class CombatV2SimulationKernel:
    """Run the Combat V2 MVP loop with movement, basic attacks, and simple skills."""

    def __init__(self, *, max_ticks: int = DEFAULT_ONE_V_ONE_MAX_TICKS) -> None:
        self.max_ticks = max(1, int(max_ticks))
        self._active_projectiles: list[ProjectileRuntime] = []
        self._traversal_checkpoints: list[dict[str, Any]] = []
        self.last_precision_evidence = None
        self.last_numeric_failure = None
        self.observation = None
        self.dodge_policies = {}
        self.dodge_support = {}
        self.dodge_counters = {}
        self.drill_arm = None
        self.arena_policy = None

    from app.services.combat_v2.qualified_contract import scoped_battle

    @scoped_battle
    def run_battle(
        self,
        initial_state: InitialBattleState,
        *,
        enable_decision_trace: bool = False,
        hp_link_fixture: HpLinkFixture | None = None,
        hp_link_event_capture: HpLinkEventCollector | None = None,
    ) -> SimulationResult:
        """Run a deterministic battle from an initial snapshot."""

        if self.observation is not None:
            self.observation.reset(initial_state.battle_uuid)
        self.dodge_counters = {}
        self.last_causal_graph = None
        self.last_causal_receipt = None
        self._traversal_checkpoints = []
        from app.services.combat_v2.tactical_contract import active as tactical
        if self.arena_policy is not None:
            from app.services.arena_policy import validate_binding
            validate_binding(self.arena_policy, initial_state, initial_state.mode)
            if initial_state.combat_profile is not None or tactical(initial_state) or hp_link_fixture is not None:
                raise ValueError("Arena policy cannot replace an experimental or Raid execution profile")
        if hp_link_event_capture is not None:
            if type(hp_link_event_capture) is not HpLinkEventCollector:
                raise TypeError("hp_link_event_capture requires a typed experimental collector")
            if hp_link_fixture is None:
                raise ValueError("HP-link event capture requires an explicit typed HP-link fixture")
        if hp_link_fixture is not None:
            if type(hp_link_fixture) is not HpLinkFixture:
                raise TypeError("hp_link_fixture requires a typed internal HpLinkFixture")
            if tactical(initial_state) or initial_state.combat_profile is not None:
                raise ValueError("HP-link fixture supports only the plain legacy kernel fixture path")
        if tactical(initial_state):
            from app.services.combat_v2.tactical_execution import run
            return run(self, initial_state, enable_decision_trace)

        self._active_projectiles = []
        self.last_precision_evidence = None
        self.last_numeric_failure = None
        trace_export_enabled = combat_v2_trace_export_enabled()
        if hp_link_fixture is not None and trace_export_enabled:
            raise ValueError("Experimental HP-link results require the local diagnostic fixture runner")
        context = SimulationContext.from_initial_state(
            initial_state,
            enable_decision_trace=bool(enable_decision_trace or trace_export_enabled),
        )
        if self.arena_policy is not None:
            from app.services.combat_v2.arena_tactics import ArenaTactics
            from app.services.arena_policy import DIGEST
            context.arena_tactics = ArenaTactics(context, route_memory=self.arena_policy["digest"] == DIGEST)
        if (initial_state.mode == "one_v_one" and initial_state.combat_profile is None
                and len(initial_state.participants)==2 and self.dodge_policies):
            from app.services.combat_v2.dodge_policy import DodgeLedger, validate_policy
            training = (initial_state.room_id is None and initial_state.sim_version == "dodge-drill-v1"
                        and self.drill_arm in ("baseline","explore","rule","candidate","rule_hook","rule_contact"))
            players = {p.hero_id for p in initial_state.participants
                       if p.snapshot_diagnostics.get("actor_type") != "raid_boss"}
            policies = {hid:p for hid,p in self.dodge_policies.items()
                        if hid in players and (validate_policy(p,hid) or training and p is None)}
            if policies and len(players)==2:
                context.dodge_ledger = DodgeLedger(policies,practice=self.drill_arm if training else None,
                                                   support=self.dodge_support)
        if hp_link_fixture is not None:
            install_fixture(context, hp_link_fixture)
            if hp_link_event_capture is not None:
                hp_link_event_capture.attach(context)
            if context.decision_trace is not None:
                context.decision_trace.fixture_experiment = HP_LINK_FIXTURE_MARKER
        self._emit_battle_started(context, initial_state)
        self._emit_spawn_events(context)
        initialize_zone_memberships(context)
        initialize_hazard_schedules(context)
        self._emit_effective_combat_stats_if_requested(context, initial_state)

        if not context.check_terminal_state():
            while context.current_tick < self.max_ticks:
                try:
                    if context.combat_profile in ('raid_full_hero_v2_precision_v1', 'raid_full_hero_v2_precision_v2'):
                        from app.services.combat_v2.precision_runtime import validate_dynamic
                        validate_dynamic(context)
                    self._process_tick(context)
                except Exception as exc:
                    if context.combat_profile not in ("raid_full_hero_v2", "raid_full_hero_v2_precision_v1", "raid_full_hero_v2_precision_v2"):
                        raise
                    if context.combat_profile in ('raid_full_hero_v2_precision_v1', 'raid_full_hero_v2_precision_v2'):
                        self.last_numeric_failure = {'code':getattr(exc,'code','NUMERIC_RUNTIME_FAILURE'),'detail':str(exc)}
                    logger.exception("New Raid simulation failed; no combat victory")
                    context.terminal = True
                    context.end_reason = "technical_failure"
                    context.winner_team = None
                    break
                if context.check_terminal_state():
                    break
                context.current_tick += 1
                # Capture one actual in-flight state at a tick boundary. This
                # is an applied-event count, matching replay seek semantics.
                # Legacy battles incur no extra result field or checkpoints.
                if ("arena_traversal_v1" in context.required_capabilities
                        and not self._traversal_checkpoints
                        and context.current_tick < self.max_ticks
                        and any(c.active_traversal is not None for c in context.combatants_by_id.values())):
                    self._traversal_checkpoints.append({
                        "schema_version": initial_state.checkpoint_schema_version,
                        "checkpoint_schema_version": initial_state.checkpoint_schema_version,
                        "battle_uuid": context.battle_uuid,
                        "tick": int(context.current_tick), "seq_after": len(context.events),
                        "combatant_states": [self._serialize_combatant_state(context.combatants_by_id[i])
                                             for i in context.ordered_combatant_ids],
                        "arena_state": {"arena_id": initial_state.arena_id,
                                        "arena_version": initial_state.arena_version,
                                        "arena_checksum": initial_state.arena_checksum,
                                        "mode": initial_state.mode, "phase": context.current_phase,
                                        "tick_rate": initial_state.tick_rate},
                        "metadata": {"checkpoint_kind": "traversal_in_flight"},
                    })

        if not context.terminal:
            context.terminal = True
            context.end_reason = "time_limit"
            if context.combat_profile in ("raid_full_hero_v2", "raid_full_hero_v2_precision_v1", "raid_full_hero_v2_precision_v2"):
                from app.services.combat_v2.raid_outcome import resolve_outcome
                context.winner_team = resolve_outcome(boss_alive=bool(context.alive_combatants('b')),
                    raiders_alive=bool(context.alive_combatants('a')),timed_out=True)
            else:
                context.winner_team = self._winner_by_advantage(context)

        context.current_phase = "ENDED"
        # A timeout or the opponent's defeat may terminate the battle while a
        # survivor is airborne. Preserve the actual XZ/height; never teleport to
        # a future landing that the simulation has not reached.
        from app.services.combat_v2.traversal_runtime import terminal_airborne
        for combatant_id in context.ordered_combatant_ids:
            actor=context.combatants_by_id[combatant_id]
            if actor.active_traversal is not None:
                actor.terminal_airborne=terminal_airborne(context,actor,reason="battle_ended")
        self._emit_battle_ended(context)
        if context.decision_trace is not None:
            context.decision_trace.winner_team = context.winner_team or "draw"
        result = self._build_result(context)
        if context.dodge_ledger is not None:
            self.dodge_counters = context.dodge_ledger.finish()
        self.last_precision_evidence = context.precision_evidence
        if trace_export_enabled:
            self._export_trace_best_effort(initial_state=initial_state, simulation_result=result)
        return result

    def _export_trace_best_effort(
        self,
        *,
        initial_state: InitialBattleState,
        simulation_result: SimulationResult,
    ) -> None:
        try:
            path = write_combat_v2_battle_trace(
                initial_state=initial_state,
                simulation_result=simulation_result,
            )
            logger.info(
                "combat_v2.trace_export_written battle_uuid=%s path_json=%s",
                initial_state.battle_uuid,
                path,
            )
        except Exception as exc:
            logger.warning(
                "combat_v2.trace_export_failed battle_uuid=%s error=%s",
                initial_state.battle_uuid,
                exc,
                exc_info=True,
            )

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
                **({"fixture_experiment": HP_LINK_FIXTURE_MARKER}
                   if context.hp_link_state is not None else {}),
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

    @causal_producer
    def _process_tick(self, context: SimulationContext) -> None:
        context.observation = self.observation
        from app.services.combat_v2.traversal_runtime import land_if_due
        for combatant_id in context.ordered_combatant_ids:
            land_if_due(context,context.combatants_by_id[combatant_id])
        from app.services.combat_v2.knockdown_runtime import advance_knockdown
        for combatant_id in context.ordered_combatant_ids:
            advance_knockdown(context=context, target=context.combatants_by_id[combatant_id])
            advance_defense(context=context, actor=context.combatants_by_id[combatant_id])
            advance_parry(context=context, actor=context.combatants_by_id[combatant_id])
            advance_momentum(context, context.combatants_by_id[combatant_id])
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
                st = str(periodic_source.snapshot.team_id).strip().lower()
                if st in ("a", "b"):
                    prev = int(context.team_damage_total.get(st, 0))
                    context.team_damage_total[st] = prev + int(tick_result.applied_amount)
                if context.first_damage_tick_recorded is None:
                    context.first_damage_tick_recorded = int(context.current_tick)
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
        # A1.1 fixture boundary: legacy expiry/periodic deaths are already resolved.
        # Future projectile/hazard/attack deaths and actor stamina regeneration are not.
        if context.hp_link_state is not None:
            process_hp_links(context)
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
        if context.arena_tactics is not None:
            context.arena_tactics.observe(context)
        # All defenders perceive startup before any due basic active frame resolves.
        for combatant_id in context.ordered_combatant_ids:
            choose_active_defense(context=context, actor=context.combatants_by_id[combatant_id])
            choose_parry(context=context, actor=context.combatants_by_id[combatant_id])
        for combatant_id in context.ordered_combatant_ids:
            self._advance_basic_attack(context=context, attacker=context.combatants_by_id[combatant_id])
            if context.check_terminal_state():
                return
        self._bump_global_no_contact_clock(context)

        # Resolve explicit continuation authority before anyone observes recovery.
        for combatant_id in context.ordered_combatant_ids:
            actor = context.combatants_by_id[combatant_id]
            if actor.chain_window_until_tick:
                decision = choose_chain(context, actor)
                if decision is not None:
                    target = context.combatants_by_id.get(actor.chain_target_id)
                    context.record_decision_trace(actor=actor, target=actor.chain_target_id,
                        reason="chain_decision", selected_combat_action=decision["chosen_action"], raw_payload=decision)
                    if decision["chain_selected_variant"] and target is not None:
                        self._resolve_basic_attack(context, actor, target, schedule_startup=True,
                            chain_variant=decision["chain_selected_variant"])
                    else:
                        clear_chain(actor, decision["chain_rejected_reason"])

        # Observe committed results for everybody before actor-order decisions.
        for combatant_id in context.ordered_combatant_ids:
            observe_recoveries(context=context, actor=context.combatants_by_id[combatant_id])

        for combatant_id in context.ordered_combatant_ids:
            combatant = context.combatants_by_id[combatant_id]
            if combatant.state == "dead" or combatant.hp <= 0:
                continue
            if context.terminal:
                return

            sync_runtime_control_state(combatant)
            self._update_idle_damage_telemetry(context, combatant)
            regen_change = apply_stamina_regen_for_tick(context=context, combatant=combatant)
            if regen_change is not None:
                context.record_decision_trace(
                    actor=combatant,
                    event_type="DECISION",
                    reason="stamina_regen",
                    movement_intent="hold",
                    stamina_current=int(combatant.stamina),
                    stamina_max=int(stamina_max(combatant)),
                    stamina_before_action=regen_change.before,
                    stamina_after_action=regen_change.after,
                    stamina_restored_this_tick=regen_change.amount,
                    stamina_regen_reason=regen_change.reason,
                )
            if combatant.active_traversal is not None:
                from app.services.combat_v2.traversal_runtime import advance
                advance(context,combatant)
                continue
            if context.current_tick < combatant.traversal_recovery_until_tick:
                continue
            if combatant.is_downed:
                from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
                if (is_warden_r2(combatant.snapshot) and combatant.current_cast_skill_id is not None
                        and combatant.warden_action_state.get("status") == "windup"):
                    interrupt_active_cast(context=context, caster=combatant, reason="knockdown")
                continue
            if parry_locked(combatant, context.current_tick):
                continue
            if context.arena_tactics is not None and context.current_tick < combatant.dodge_until_tick:
                continue
            from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
            if (is_warden_r2(combatant.snapshot)
                    and combatant.warden_action_state.get("status") in ("recovery", "interrupted")
                    and context.current_tick < combatant.warden_action_state.get("end_tick", 0)):
                # The committed stationary special owns its full recovery, even
                # if its target moved away or the cast was interrupted.
                continue
            if self._try_execute_counter(context=context, attacker=combatant):
                if context.check_terminal_state():
                    return
                continue
            if self._try_recovery_response(context=context, actor=combatant):
                continue
            if combatant.guard_active or combatant.attack_phase in {"startup", "active", "recovery"}:
                continue
            if combatant.current_cast_skill_id is not None and combatant.state == "casting":
                combatant.ai_state = "casting"
                from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
                if (is_warden_r2(combatant.snapshot) and combatant.warden_action_state.get("status") == "windup"
                        and combatant.warden_action_state.get("origin") != [int(combatant.position_x_cm), int(combatant.position_z_cm)]):
                    interrupt_active_cast(context=context, caster=combatant, reason="forced_movement")
                    continue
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

            if is_reaction_locked(combatant, context.current_tick):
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
            from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2, select_experimental_special
            if is_warden_r2(combatant.snapshot) and any(
                    skill.metadata.get("warden_action") in ("vault_breaker", "stone_sweep", "fault_slam")
                    for skill in combatant.snapshot.skills):
                skill_action = select_experimental_special(context, combatant, target)
            if skill_action is None and target is None:
                self._move_for_search_if_needed(context=context, combatant=combatant)
                continue

            if skill_action is not None:
                combatant.ai_state = "casting"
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

            combatant.ai_state = "engaging"
            self._update_facing_toward(combatant, target)
            offensive_options = resolve_available_offensive_options(
                combatant=combatant,
                target=target,
                context=context,
            )

            if self._should_prioritize_tactical_move(context=context, combatant=combatant, target=target):
                self._move_for_positioning(
                    context=context,
                    combatant=combatant,
                    target=target,
                    selected_combat_action="basic_attack",
                    combat_action_ready=self._basic_attack_ready_in_hard_range(
                        context=context,
                        attacker=combatant,
                        target=target,
                    ),
                )
            elif (
                skill_action is None
                and not offensive_options.has_legal_attack
                and offensive_options.reason_if_no_legal_action
                in {"target_outside_melee_range_no_ranged_action", "melee_blocked_by_obstacle"}
            ):
                if can_move(combatant, context.current_tick):
                    self._force_engagement_approach(
                        context=context,
                        combatant=combatant,
                        target=target,
                        options=offensive_options,
                    )
                else:
                    self._emit_decision_blocked(
                        context=context,
                        combatant=combatant,
                        target=target,
                        options=offensive_options,
                        reason="rooted_cannot_move" if combatant.control_state == "rooted" else "target_outside_melee_range_no_ranged_action",
                    )
                if context.check_terminal_state():
                    return
                continue

            elif int(self._distance_cm(combatant, target)) <= int(current_basic_attack_range_cm(combatant)) and self._basic_attack_line_clear(context, combatant, target):
                if int(context.current_tick) >= int(combatant.next_basic_attack_tick) and can_basic_attack(combatant, context.current_tick):
                    self._resolve_basic_attack(context, combatant, target, schedule_startup=True)
                else:
                    sync_runtime_control_state(combatant)
            elif can_move(combatant, context.current_tick):
                selected_combat_action = (
                    "basic_attack"
                    if int(self._distance_cm(combatant, target)) <= int(current_basic_attack_range_cm(combatant))
                    else None
                )
                combat_action_ready = bool(
                    selected_combat_action == "basic_attack"
                    and self._basic_attack_line_clear(context, combatant, target)
                    and int(context.current_tick) >= int(combatant.next_basic_attack_tick)
                    and can_basic_attack(combatant, context.current_tick)
                )
                if selected_combat_action == "basic_attack":
                    combatant.blocked_attack_attempts += 1
                    combatant.ai_state = "repositioning"
                self._move_for_positioning(
                    context=context,
                    combatant=combatant,
                    target=target,
                    selected_combat_action=selected_combat_action,
                    combat_action_ready=combat_action_ready,
                )
            else:
                sync_runtime_control_state(combatant)
                if not offensive_options.has_legal_attack:
                    self._emit_decision_blocked(
                        context=context,
                        combatant=combatant,
                        target=target,
                        options=offensive_options,
                        reason="stunned_cannot_act" if combatant.control_state == "stun" else "rooted_cannot_move",
                    )

        if context.check_terminal_state():
            return

    def _bump_global_no_contact_clock(self, context: SimulationContext) -> None:
        """Increment when no alive combatant currently sees an enemy (team vision); resets on any sighting."""

        pr = context.perception_runtime
        if pr is None:
            return
        any_visible = False
        for combatant in context.combatants_by_id.values():
            if combatant.state == "dead" or int(combatant.hp) <= 0:
                continue
            if pr.visible_enemy_ids_for(combatant):
                any_visible = True
                break
        if any_visible:
            context.global_ticks_without_visual_contact = 0
        else:
            context.global_ticks_without_visual_contact += 1

    def _should_prioritize_tactical_move(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
    ) -> bool:
        if not can_move(combatant, context.current_tick):
            return False
        if int(combatant.forced_reengage_until_tick) > int(context.current_tick):
            return False
        if (
            bool(combatant.retreat_mode_active)
            and self._basic_attack_ready_in_hard_range(context=context, attacker=combatant, target=target)
            and self._retreat_should_exit_for_ready_attack(combatant=combatant, target=target)
        ):
            self._exit_retreat_mode(context=context, combatant=combatant, reason="ready_basic_attack")
            return False
        if context.arena_runtime is not None:
            passability = context.arena_runtime.is_passable(
                {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)}
            )
            if passability.hazard_risk > 0.0:
                return True
            if context.arena_tactics is not None and not combatant.retreat_mode_active:
                # A pressure order chases the legal engagement point, not the
                # preferred ranged band of an unarmed support with no cast.
                if combatant.snapshot.order_stance == "attack" and not combatant.snapshot.skills:
                    return False
            if not context.arena_runtime.has_melee_line_or_contact(
                {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)},
                {"x": int(target.position_x_cm), "z": int(target.position_z_cm)},
            ):
                return True
        if self._basic_attack_ready_in_hard_range(context=context, attacker=combatant, target=target):
            return False
        max_hp = max(1, int(combatant.snapshot.max_hp))
        hp_pct = float(combatant.hp) / float(max_hp)
        role = str(combatant.snapshot.primary_role or "").strip().lower()
        if role in {"controller", "support", "ranger", "ranged"} and hp_pct <= 0.35:
            return True
        if role not in {"vanguard", "tank", "guardian"} and hp_pct <= 0.22:
            return True
        return False

    def _retreat_should_exit_for_ready_attack(
        self,
        *,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
    ) -> bool:
        if int(combatant.retreat_budget_ticks_remaining) <= 0:
            return True
        if int(combatant.retreat_stuck_counter) >= RETREAT_MODE_STUCK_LIMIT:
            return True
        target_max_hp = max(1, int(target.snapshot.max_hp))
        target_hp_pct = float(target.hp) / float(target_max_hp)
        return target_hp_pct <= RETREAT_FINISH_TARGET_HP_PCT

    @causal_producer
    def _can_enter_retreat_mode(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        movement: MovementDecision,
    ) -> bool:
        if is_reaction_locked(combatant, context.current_tick):
            return False
        if bool(combatant.retreat_mode_active):
            return True
        if int(combatant.forced_reengage_until_tick) > int(context.current_tick):
            return False
        if int(combatant.retreat_cooldown_until_tick) > int(context.current_tick):
            return False
        if (
            (movement.safe_point_x_cm is None or movement.safe_point_z_cm is None)
            and not self._movement_requires_retreat_budget(movement)
        ):
            return False
        if self._point_hazard_risk(context=context, x=int(movement.next_x_cm), z=int(movement.next_z_cm)) > 0.0:
            return False
        next_cell = self._position_cell(int(movement.next_x_cm), int(movement.next_z_cm))
        recent_cells = [self._cell_key(cell) for cell in combatant.retreat_recent_cells[-4:]]
        if recent_cells and self._cell_key(next_cell) in recent_cells:
            combatant.hazard_oscillation_detected = True
            return False
        current_distance = int(self._distance_cm(combatant, target))
        next_distance = self._distance_between_points_cm(
            int(movement.next_x_cm),
            int(movement.next_z_cm),
            int(target.position_x_cm),
            int(target.position_z_cm),
        )
        has_ranged_skill = any(
            int(skill.range_cm) > int(current_basic_attack_range_cm(combatant)) + 50
            for skill in combatant.snapshot.skills
        )
        if not has_ranged_skill and next_distance <= current_distance:
            return False
        target_max_hp = max(1, int(target.snapshot.max_hp))
        if float(target.hp) / float(target_max_hp) <= RETREAT_FINISH_TARGET_HP_PCT:
            return False
        role = str(combatant.snapshot.primary_role or "").strip().lower()
        if role in {"vanguard", "tank", "guardian"}:
            return False
        max_hp = max(1, int(combatant.snapshot.max_hp))
        hp_pct = float(combatant.hp) / float(max_hp)
        if hp_pct <= 0.35:
            return True
        incoming = int(combatant.threat_from_combatant_id.get(target.snapshot.combatant_id, 0))
        return incoming >= max(12, max_hp // 10)

    @causal_producer
    def _enter_retreat_mode(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        movement: MovementDecision,
    ) -> None:
        if bool(combatant.retreat_mode_active):
            return
        combatant.retreat_mode_active = True
        combatant.retreat_entered_tick = int(context.current_tick)
        combatant.retreat_budget_ticks_total = RETREAT_MODE_BUDGET_TICKS
        combatant.retreat_budget_ticks_remaining = RETREAT_MODE_BUDGET_TICKS
        combatant.retreat_reason = str(movement.intent_reason or movement.movement_reason or "retreat")
        combatant.retreat_exit_reason = None
        combatant.retreat_safe_anchor = (
            {"x": int(movement.safe_point_x_cm), "z": int(movement.safe_point_z_cm)}
            if movement.safe_point_x_cm is not None and movement.safe_point_z_cm is not None
            else {"x": int(movement.destination_x_cm), "z": int(movement.destination_z_cm)}
        )
        distance = int(self._distance_cm(combatant, target))
        combatant.retreat_entry_distance_cm = distance
        combatant.retreat_last_distance_cm = distance
        combatant.retreat_distance_gain_cm = 0
        combatant.retreat_stuck_counter = 0
        combatant.retreat_recent_cells = [self._position_cell(int(combatant.position_x_cm), int(combatant.position_z_cm))]
        combatant.retreat_recent_hazard_zone_ids = self._point_hazard_zone_ids(
            context=context,
            x=int(combatant.position_x_cm),
            z=int(combatant.position_z_cm),
        )
        combatant.hazard_oscillation_detected = False
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.RETREAT_ENTER,
            actor=combatant,
            targets=[target],
            payload={
                "reason": combatant.retreat_reason,
                "entered_tick": int(combatant.retreat_entered_tick),
                "budget_ticks_total": int(combatant.retreat_budget_ticks_total),
                "budget_ticks_remaining": int(combatant.retreat_budget_ticks_remaining),
                "cooldown_until_tick": int(combatant.retreat_cooldown_until_tick),
                "safe_anchor": dict(combatant.retreat_safe_anchor or {}),
                "retreat_mode_active": True,
                "retreat_reason": combatant.retreat_reason,
            },
            importance=2,
            cinematic_tags=["debug", "retreat"],
            presentation_hints={"replay_client_ignore": True},
        )

    @causal_producer
    def _exit_retreat_mode(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        reason: str,
        target: CombatantRuntime | None = None,
    ) -> None:
        if not bool(combatant.retreat_mode_active):
            combatant.retreat_exit_reason = str(reason)
            return
        entered_tick = combatant.retreat_entered_tick
        remaining = int(combatant.retreat_budget_ticks_remaining)
        combatant.retreat_mode_active = False
        combatant.retreat_exit_reason = str(reason)
        combatant.retreat_budget_ticks_remaining = 0
        combatant.retreat_cooldown_until_tick = int(context.current_tick) + RETREAT_MODE_COOLDOWN_TICKS
        combatant.forced_reengage_until_tick = int(context.current_tick) + RETREAT_MODE_FORCED_REENGAGE_TICKS
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.RETREAT_EXIT,
            actor=combatant,
            targets=[target] if target is not None else [],
            payload={
                "reason": str(combatant.retreat_reason or "retreat"),
                "entered_tick": int(entered_tick if entered_tick is not None else context.current_tick),
                "budget_ticks_total": int(combatant.retreat_budget_ticks_total),
                "budget_ticks_remaining": remaining,
                "cooldown_until_tick": int(combatant.retreat_cooldown_until_tick),
                "forced_reengage_until_tick": int(combatant.forced_reengage_until_tick),
                "safe_anchor": dict(combatant.retreat_safe_anchor or {}),
                "exit_reason": str(reason),
                "retreat_exit_reason": str(reason),
                "retreat_mode_active": False,
                "retreat_distance_gain_cm": int(combatant.retreat_distance_gain_cm),
                "retreat_stuck_counter": int(combatant.retreat_stuck_counter),
                "hazard_oscillation_detected": bool(combatant.hazard_oscillation_detected),
            },
            importance=2,
            cinematic_tags=["debug", "retreat"],
            presentation_hints={"replay_client_ignore": True},
        )

    def _position_cell(self, x: int, z: int) -> dict[str, int]:
        return {
            "x": int(round(float(x) / float(RETREAT_MODE_CELL_CM))),
            "z": int(round(float(z) / float(RETREAT_MODE_CELL_CM))),
        }

    def _cell_key(self, cell: dict[str, int]) -> tuple[int, int]:
        return (int(cell["x"]), int(cell["z"]))

    def _position_loop_detected(self, cells: list[dict[str, int]]) -> bool:
        if len(cells) < 4:
            return False
        keys = [self._cell_key(cell) for cell in cells[-4:]]
        if keys[-1] in keys[:-1]:
            return True
        return keys[0] == keys[2] and keys[1] == keys[3]

    def _point_hazard_risk(self, *, context: SimulationContext, x: int, z: int) -> float:
        if context.arena_runtime is None:
            return 0.0
        return float(context.arena_runtime.is_passable({"x": int(x), "z": int(z)}).hazard_risk)

    def _point_hazard_zone_ids(self, *, context: SimulationContext, x: int, z: int) -> list[str]:
        if context.arena_runtime is None:
            return []
        passability = context.arena_runtime.is_passable({"x": int(x), "z": int(z)})
        return list(getattr(passability, "hazard_zone_ids", ()) or ())

    def _update_retreat_after_move(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        distance_post_move: int,
        movement: MovementDecision,
    ) -> str | None:
        if not bool(combatant.retreat_mode_active):
            return None
        combatant.retreat_budget_ticks_remaining = max(0, int(combatant.retreat_budget_ticks_remaining) - 1)
        entry_distance = int(combatant.retreat_entry_distance_cm or distance_post_move)
        combatant.retreat_distance_gain_cm = max(0, int(distance_post_move) - entry_distance)
        previous_distance = int(combatant.retreat_last_distance_cm or distance_post_move)
        if int(distance_post_move) <= previous_distance + 5:
            combatant.retreat_stuck_counter += 1
        else:
            combatant.retreat_stuck_counter = 0
        combatant.retreat_last_distance_cm = int(distance_post_move)
        cell = self._position_cell(int(combatant.position_x_cm), int(combatant.position_z_cm))
        combatant.retreat_recent_cells.append(cell)
        combatant.retreat_recent_cells = combatant.retreat_recent_cells[-6:]
        if self._position_loop_detected(combatant.retreat_recent_cells):
            combatant.hazard_oscillation_detected = True
            return "position_loop_detected"
        current_hazard_zone_ids = self._point_hazard_zone_ids(
            context=context,
            x=int(combatant.position_x_cm),
            z=int(combatant.position_z_cm),
        )
        if self._point_hazard_risk(context=context, x=int(combatant.position_x_cm), z=int(combatant.position_z_cm)) > 0.0:
            combatant.retreat_recent_hazard_zone_ids.extend(current_hazard_zone_ids)
            combatant.retreat_recent_hazard_zone_ids = combatant.retreat_recent_hazard_zone_ids[-6:]
            return "entered_hazard"
        if int(combatant.retreat_stuck_counter) >= RETREAT_MODE_STUCK_LIMIT:
            return "no_distance_gain"
        if int(combatant.retreat_budget_ticks_remaining) <= 0:
            return "budget_expired"
        if movement.movement_reason == "avoid_hazard":
            zones = current_hazard_zone_ids
            if zones and zones == combatant.retreat_recent_hazard_zone_ids[-len(zones) :]:
                combatant.hazard_oscillation_detected = True
                return "hazard_oscillation"
            combatant.retreat_recent_hazard_zone_ids.extend(zones)
            combatant.retreat_recent_hazard_zone_ids = combatant.retreat_recent_hazard_zone_ids[-6:]
        if (
            self._basic_attack_ready_in_hard_range(context=context, attacker=combatant, target=target)
            and self._retreat_should_exit_for_ready_attack(combatant=combatant, target=target)
        ):
            return "ready_basic_attack"
        return None

    def _movement_suppression_reason(
        self,
        *,
        combatant: CombatantRuntime,
        movement: MovementDecision,
    ) -> str:
        if int(combatant.forced_reengage_until_tick) > 0 and movement.intent_reason == "forced_reengage_lockout":
            return "forced_reengage_lockout"
        if movement.movement_reason == "avoid_hazard":
            return "hazard_escape"
        if bool(combatant.retreat_mode_active):
            return "retreat_mode_active"
        return "movement_committed_this_tick"

    def _movement_requires_retreat_budget(self, movement: MovementDecision) -> bool:
        if movement.movement_reason == "retreat":
            return True
        if movement.movement_reason != "reposition":
            return False
        return str(movement.intent_reason or "") in {
            "low_hp_or_melee_threat",
            "recent_damage_reposition",
        } or movement.recent_damage_source_id not in (None, "")

    def _retreat_budget_blocked_reason(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
    ) -> str:
        if int(combatant.forced_reengage_until_tick) > int(context.current_tick):
            return "forced_reengage_lockout"
        if int(combatant.retreat_cooldown_until_tick) > int(context.current_tick):
            return "retreat_cooldown"
        return "retreat_budget_blocked"

    def _counter_range_cm(self, combatant: CombatantRuntime) -> int:
        return int(current_basic_attack_range_cm(combatant)) + int(COUNTER_RANGE_MARGIN_CM)

    def _basic_attack_ready_in_hard_range(
        self,
        *,
        context: SimulationContext,
        attacker: CombatantRuntime,
        target: CombatantRuntime,
    ) -> bool:
        if int(context.current_tick) < int(attacker.next_basic_attack_tick):
            return False
        if not can_basic_attack(attacker, context.current_tick):
            return False
        if int(self._distance_cm(attacker, target)) > int(current_basic_attack_range_cm(attacker)):
            return False
        return self._basic_attack_line_clear(context, attacker, target)

    def _counter_state_can_react(self, combatant: CombatantRuntime, *, current_tick: int) -> bool:
        from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
        if is_warden_r2(combatant.snapshot):
            return False
        if parry_locked(combatant, current_tick):
            return False
        if combatant.pending_basic_attack is not None or current_tick < combatant.attack_recovery_until_tick:
            return False
        if is_reaction_locked(combatant, current_tick):
            return False
        if bool(combatant.retreat_mode_active):
            return True
        if str(combatant.ai_state) in {"guarding", "blocking"}:
            return True
        return (
            int(combatant.forced_reengage_until_tick) >= int(current_tick)
            and str(combatant.retreat_exit_reason or "")
            in {
                "no_distance_gain",
                "position_loop_detected",
                "hazard_oscillation",
                "entered_hazard",
                "budget_expired",
                "ready_basic_attack",
            }
        )

    @causal_producer
    def _counter_rejection_reason(
        self,
        *,
        context: SimulationContext,
        defender: CombatantRuntime,
        pursuer: CombatantRuntime | None,
        distance_post_move: int | None = None,
    ) -> str | None:
        if defender.state == "dead" or defender.hp <= 0:
            return "actor_dead"
        if pursuer is None or pursuer.state == "dead" or pursuer.hp <= 0:
            return "target_invalid"
        if context.arena_tactics is not None and pursuer.snapshot.combatant_id not in defender.visible_target_ids:
            return "no_los"
        if is_reaction_locked(defender, context.current_tick) or defender.control_state == "stun":
            return "invalid_state"
        if self._point_hazard_risk(
            context=context,
            x=int(defender.position_x_cm),
            z=int(defender.position_z_cm),
        ) > 0.0:
            return "in_hazard"
        if int(defender.counter_cooldown_until_tick) > int(context.current_tick):
            return "cooldown"
        if not can_spend_stamina(defender, COUNTER_COST):
            return "not_enough_stamina"
        distance = int(distance_post_move if distance_post_move is not None else self._distance_cm(defender, pursuer))
        if distance > self._counter_range_cm(defender):
            return "out_of_range"
        if not self._basic_attack_line_clear(context, defender, pursuer):
            return "no_los"
        if not self._counter_state_can_react(defender, current_tick=int(context.current_tick)):
            return "invalid_state"
        return None

    def _counter_trigger_reason(
        self,
        *,
        defender: CombatantRuntime,
        current_tick: int,
        distance_pre_tick: int,
        distance_post_move: int,
        movement_reason: str,
        intent_reason: str,
    ) -> str | None:
        if not self._counter_state_can_react(defender, current_tick=current_tick):
            return None
        moved_closer = int(distance_post_move) < int(distance_pre_tick)
        closed_into_range = moved_closer and int(distance_post_move) <= self._counter_range_cm(defender)
        failed_retreat = bool(defender.retreat_stuck_counter > 0) or str(defender.retreat_exit_reason or "") in {
            "no_distance_gain",
            "position_loop_detected",
            "hazard_oscillation",
            "entered_hazard",
            "budget_expired",
        }
        aggressive_move = str(movement_reason) in {"engage", "approach", "pressure"} or str(intent_reason).startswith("reengage_")
        if closed_into_range and (failed_retreat or aggressive_move or bool(defender.retreat_mode_active)):
            return "pursuer_closed_distance_after_retreat"
        return None

    def _maybe_open_counter_window(
        self,
        *,
        context: SimulationContext,
        defender: CombatantRuntime,
        pursuer: CombatantRuntime,
        distance_pre_tick: int,
        distance_post_move: int,
        reaction_to_seq: int | None,
        movement_reason: str,
        intent_reason: str,
    ) -> None:
        if bool(defender.counter_window_active):
            return
        trigger_reason = self._counter_trigger_reason(
            defender=defender,
            current_tick=int(context.current_tick),
            distance_pre_tick=distance_pre_tick,
            distance_post_move=distance_post_move,
            movement_reason=movement_reason,
            intent_reason=intent_reason,
        )
        if trigger_reason is None:
            return
        rejected_reason = self._counter_rejection_reason(
            context=context,
            defender=defender,
            pursuer=pursuer,
            distance_post_move=distance_post_move,
        )
        cooldown_remaining = max(0, int(defender.counter_cooldown_until_tick) - int(context.current_tick))
        if rejected_reason is not None:
            defender.counter_last_rejected_reason = rejected_reason
            context.record_decision_trace(
                actor=defender,
                event_type="DECISION",
                reason="counter_window_rejected",
                movement_intent="hold",
                target=pursuer.snapshot.combatant_id,
                selected_combat_action="counter_attack",
                executed_actions=[],
                suppressed_actions=[{"action": "counter_attack", "reason": rejected_reason}],
                distance_pre_tick_cm=distance_pre_tick,
                distance_post_move_cm=distance_post_move,
                distance_metric="center_to_center",
                stamina_current=int(defender.stamina),
                stamina_max=int(stamina_max(defender)),
                combat_action_ready=False,
                movement_action_ready=False,
                counter_window_active=False,
                counter_window_expires_tick=0,
                counter_available=False,
                counter_rejected_reason=rejected_reason,
                counter_trigger_reason=trigger_reason,
                counter_cooldown_remaining_ticks=cooldown_remaining,
                counter_reaction_to_seq=reaction_to_seq,
            )
            return
        defender.counter_window_active = True
        defender.counter_window_expires_tick = int(context.current_tick) + int(COUNTER_WINDOW_TICKS)
        defender.counter_target_id = pursuer.snapshot.combatant_id
        defender.counter_trigger_reason = trigger_reason
        defender.counter_reaction_to_seq = reaction_to_seq
        defender.counter_last_rejected_reason = None
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.COUNTER_WINDOW_OPEN,
            actor=defender,
            targets=[pursuer],
            payload={
                "reason": trigger_reason,
                "counter_window_active": True,
                "counter_window_expires_tick": int(defender.counter_window_expires_tick),
                "expires_tick": int(defender.counter_window_expires_tick),
                "counter_available": True,
                "counter_trigger_reason": trigger_reason,
                "counter_cooldown_remaining_ticks": cooldown_remaining,
                "counter_reaction_to_seq": reaction_to_seq,
                "reaction_to_seq": reaction_to_seq,
                "counter_range_cm": self._counter_range_cm(defender),
                "distance_post_move_cm": int(distance_post_move),
                "stamina_current": int(defender.stamina),
                "stamina_max": int(stamina_max(defender)),
            },
            importance=12,
            cinematic_tags=["debug", "counter"],
            presentation_hints={"replay_client_ignore": True},
        )
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.COUNTER_WINDOW_OPENED,
            actor=defender,
            targets=[pursuer],
            payload={
                "reason": trigger_reason,
                "counter_window_active": True,
                "counter_window_expires_tick": int(defender.counter_window_expires_tick),
                "expires_tick": int(defender.counter_window_expires_tick),
                "counter_available": True,
                "counter_trigger_reason": trigger_reason,
                "counter_cooldown_remaining_ticks": cooldown_remaining,
                "counter_reaction_to_seq": reaction_to_seq,
                "reaction_to_seq": reaction_to_seq,
                "counter_range_cm": self._counter_range_cm(defender),
                "distance_post_move_cm": int(distance_post_move),
                "stamina_current": int(defender.stamina),
                "stamina_max": int(stamina_max(defender)),
                "debug_alias_for": CombatV2EventType.COUNTER_WINDOW_OPEN.value,
            },
            importance=12,
            cinematic_tags=["debug", "counter"],
            presentation_hints={"replay_client_ignore": True},
        )

    def _close_counter_window(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        reason: str,
        target: CombatantRuntime | None = None,
        emit_event: bool = True,
    ) -> None:
        was_active = bool(combatant.counter_window_active)
        combatant.counter_window_active = False
        combatant.counter_window_expires_tick = 0
        combatant.counter_target_id = None
        if emit_event and was_active:
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=CombatV2EventType.COUNTER_WINDOW_CLOSE,
                actor=combatant,
                targets=[target] if target is not None else [],
                payload={
                    "reason": str(reason),
                    "counter_window_active": False,
                    "counter_trigger_reason": combatant.counter_trigger_reason,
                    "counter_reaction_to_seq": combatant.counter_reaction_to_seq,
                    "reaction_to_seq": combatant.counter_reaction_to_seq,
                },
                importance=6,
                cinematic_tags=["debug", "counter"],
                presentation_hints={"replay_client_ignore": True},
            )

    @causal_producer
    def _try_execute_counter(self, *, context: SimulationContext, attacker: CombatantRuntime) -> bool:
        from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
        if is_warden_r2(attacker.snapshot):
            if attacker.counter_window_active:
                self._close_counter_window(context=context, combatant=attacker, reason="warden_no_instant_counter")
            return False
        if not bool(attacker.counter_window_active):
            return False
        if attacker.guard_active and attacker.counter_trigger_reason == "perfect_block":
            exit_guard(context=context, actor=attacker, reason="counter_attack")
            attacker.ai_state = "blocking"
        target = context.combatants_by_id.get(str(attacker.counter_target_id or ""))
        if int(context.current_tick) > int(attacker.counter_window_expires_tick):
            self._close_counter_window(context=context, combatant=attacker, reason="expired", target=target)
            return False
        rejected_reason = self._counter_rejection_reason(
            context=context,
            defender=attacker,
            pursuer=target,
        )
        if rejected_reason is not None:
            attacker.counter_last_rejected_reason = rejected_reason
            self._close_counter_window(context=context, combatant=attacker, reason=rejected_reason, target=target)
            context.record_decision_trace(
                actor=attacker,
                event_type="DECISION",
                reason="counter_attack_rejected",
                movement_intent="hold",
                target=target.snapshot.combatant_id if target is not None else None,
                selected_combat_action="counter_attack",
                executed_actions=[],
                suppressed_actions=[{"action": "counter_attack", "reason": rejected_reason}],
                stamina_current=int(attacker.stamina),
                stamina_max=int(stamina_max(attacker)),
                stamina_action_blocked_reason="not_enough_stamina" if rejected_reason == "not_enough_stamina" else None,
                combat_action_ready=False,
                movement_action_ready=False,
                counter_window_active=False,
                counter_available=False,
                counter_rejected_reason=rejected_reason,
                counter_trigger_reason=attacker.counter_trigger_reason,
                counter_cooldown_remaining_ticks=max(0, int(attacker.counter_cooldown_until_tick) - int(context.current_tick)),
                counter_reaction_to_seq=attacker.counter_reaction_to_seq,
            )
            return False
        assert target is not None
        self._resolve_counter_attack(context=context, attacker=attacker, target=target)
        attacker.attack_phase = "recovery"
        attacker.attack_recovery_until_tick = context.current_tick + defense_tuning.ATTACK_RECOVERY_TICKS["counter_punch"]
        return True

    @causal_producer
    def _resolve_counter_attack(
        self,
        *,
        context: SimulationContext,
        attacker: CombatantRuntime,
        target: CombatantRuntime,
    ) -> None:
        from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
        if is_warden_r2(attacker.snapshot):
            return
        if (is_reaction_locked(attacker, context.current_tick) or attacker.pending_basic_attack is not None
                or parry_locked(attacker, context.current_tick)
                or context.current_tick < attacker.attack_recovery_until_tick):
            return
        exit_guard(context=context, actor=attacker, reason="counter_attack")
        stamina_change = spend_stamina(
            context=context,
            combatant=attacker,
            amount=COUNTER_COST,
            reason=COUNTER_ATTACK_VARIANT,
            extra_payload={"counter": True},
        )
        attack_interval = max(1, int(attacker.snapshot.basic_attack_interval_ticks))
        attacker.counter_cooldown_until_tick = int(context.current_tick) + int(COUNTER_COOLDOWN_TICKS)
        attacker.counter_last_executed_tick = int(context.current_tick)
        if bool(attacker.retreat_mode_active):
            self._exit_retreat_mode(context=context, combatant=attacker, target=target, reason="counter_attack_executed")
        attacker.forced_reengage_until_tick = max(
            int(attacker.forced_reengage_until_tick),
            int(context.current_tick) + int(RETREAT_LOCKOUT_AFTER_COUNTER_TICKS),
        )
        attacker.retreat_cooldown_until_tick = max(
            int(attacker.retreat_cooldown_until_tick),
            int(context.current_tick) + int(RETREAT_LOCKOUT_AFTER_COUNTER_TICKS),
        )
        if COUNTER_CONSUMES_BASIC_COOLDOWN:
            attacker.next_basic_attack_tick = max(
                int(attacker.next_basic_attack_tick),
                int(context.current_tick) + attack_interval,
            )
        attacker.state = "active"
        attacker.ai_state = "attacking"
        attacker.last_target_id = target.snapshot.combatant_id
        attacker.last_basic_attack_variant = COUNTER_ATTACK_VARIANT
        self._update_facing_toward(attacker, target)
        reaction_to_seq = attacker.counter_reaction_to_seq
        trigger_reason = attacker.counter_trigger_reason
        self._close_counter_window(context=context, combatant=attacker, reason="executed", target=target)
        counter_payload = {
            "action_type": "counter_attack",
            "startup_ticks": 0, "active_ticks": defense_tuning.ATTACK_ACTIVE_TICKS,
            "recovery_ticks": defense_tuning.ATTACK_RECOVERY_TICKS["counter_punch"],
            "counter": True,
            "reaction_to_seq": reaction_to_seq,
            "counter_reaction_to_seq": reaction_to_seq,
            "counter_trigger_reason": trigger_reason,
            "attack_variant": COUNTER_ATTACK_VARIANT,
            "animation_hint": COUNTER_ANIMATION_HINT,
            "stamina_before": stamina_change.before if stamina_change is not None else float(attacker.stamina),
            "stamina_after": stamina_change.after if stamina_change is not None else float(attacker.stamina),
            "stamina_before_action": stamina_change.before if stamina_change is not None else float(attacker.stamina),
            "stamina_after_action": stamina_change.after if stamina_change is not None else float(attacker.stamina),
            "stamina_spent_this_tick": stamina_change.amount if stamina_change is not None else 0.0,
            "counter_cooldown_until_tick": int(attacker.counter_cooldown_until_tick),
            "counter_consumes_basic_cooldown": bool(COUNTER_CONSUMES_BASIC_COOLDOWN),
            "retreat_lockout_until_tick": int(attacker.forced_reengage_until_tick),
        }
        attacker.anatomical_attack_index += 1
        emit_attack_start_events(
            context=context,
            source=attacker,
            target=target,
            attack_type="counter",
            emit_basic_attack_start=False,
            extra_payload={
                "distance_to_target": int(self._distance_cm(attacker, target)),
                "basic_attack_range_cm": int(current_basic_attack_range_cm(attacker)),
                "counter_range_cm": self._counter_range_cm(attacker),
                **counter_payload,
            },
        )
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.COUNTER_ATTACK_START,
            actor=attacker,
            targets=[target],
            payload={
                "distance_to_target": int(self._distance_cm(attacker, target)),
                "basic_attack_range_cm": int(current_basic_attack_range_cm(attacker)),
                "counter_range_cm": self._counter_range_cm(attacker),
                **counter_payload,
            },
            importance=18,
            cinematic_tags=["debug", "counter"],
            presentation_hints={
                "replay_client_ignore": True,
                "animation_hint": COUNTER_ANIMATION_HINT,
                "attack_variant": COUNTER_ATTACK_VARIANT,
            },
        )
        resolution = resolve_direct_damage(
            context=context,
            source=attacker,
            target=target,
            raw_power=max(1, int(current_attack_power(attacker))),
            attack_type="counter",
            hit_location_variant=COUNTER_ATTACK_VARIANT,
        )
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.ATTACK,
            actor=attacker,
            targets=[target],
            payload={
                "attack_type": "counter",
                "target_id": target.snapshot.combatant_id,
                "distance_to_target": int(self._distance_cm(attacker, target)),
                "basic_attack_range_cm": int(current_basic_attack_range_cm(attacker)),
                "counter_range_cm": self._counter_range_cm(attacker),
                "damage": resolution.final_damage,
                "effective_attack_interval_ticks": attack_interval,
                **counter_payload,
                **resolution.payload(),
            },
            importance=22,
            cinematic_tags=["counter_attack"],
            presentation_hints={
                "animation_hint": COUNTER_ANIMATION_HINT,
                "attack_variant": COUNTER_ATTACK_VARIANT,
                "is_crit": bool(resolution.is_critical),
                "was_missed": bool(resolution.missed),
                "was_dodged": bool(resolution.dodged),
            },
        )
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.COUNTER_ATTACK,
            actor=attacker,
            targets=[target],
            payload={
                "attack_type": "counter",
                "target_id": target.snapshot.combatant_id,
                "distance_to_target": int(self._distance_cm(attacker, target)),
                "basic_attack_range_cm": int(current_basic_attack_range_cm(attacker)),
                "counter_range_cm": self._counter_range_cm(attacker),
                "damage": resolution.final_damage,
                "effective_attack_interval_ticks": attack_interval,
                **counter_payload,
                **resolution.payload(),
            },
            importance=22,
            cinematic_tags=["debug", "counter"],
            presentation_hints={
                "replay_client_ignore": True,
                "animation_hint": COUNTER_ANIMATION_HINT,
                "attack_variant": COUNTER_ATTACK_VARIANT,
                "is_crit": bool(resolution.is_critical),
                "was_missed": bool(resolution.missed),
                "was_dodged": bool(resolution.dodged),
            },
        )
        context.record_decision_trace(
            actor=attacker,
            event_type="DECISION",
            reason="counter_attack_executed",
            movement_intent="hold",
            target=target.snapshot.combatant_id,
            selected_combat_action="counter_attack",
            selected_movement_action="hold",
            executed_actions=["counter_attack"],
            suppressed_actions=[],
            distance_pre_tick_cm=int(self._distance_cm(attacker, target)),
            distance_metric="center_to_center",
            stamina_current=int(attacker.stamina),
            stamina_max=int(stamina_max(attacker)),
            stamina_before_action=counter_payload["stamina_before_action"],
            stamina_after_action=counter_payload["stamina_after_action"],
            stamina_spent_this_tick=counter_payload["stamina_spent_this_tick"],
            combat_action_ready=True,
            movement_action_ready=False,
            basic_attack_cooldown_remaining_ticks=max(0, int(attacker.next_basic_attack_tick) - int(context.current_tick)),
            counter_window_active=False,
            counter_available=True,
            counter_trigger_reason=trigger_reason,
            counter_cooldown_remaining_ticks=max(0, int(attacker.counter_cooldown_until_tick) - int(context.current_tick)),
            counter_reaction_to_seq=reaction_to_seq,
            raw_payload={"attack_variant": COUNTER_ATTACK_VARIANT, "counter": True},
        )
        resolution_payload = {
            "effective_attack_interval_ticks": attack_interval,
            **counter_payload,
        }
        if not resolution.hit:
            emit_damage_resolution_event(
                context=context,
                source=attacker,
                target=target,
                resolution=resolution,
                attack_type="counter",
                extra_payload=resolution_payload,
            )
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=CombatV2EventType.COUNTER_DODGE if resolution.dodged else CombatV2EventType.COUNTER_MISS,
                actor=attacker,
                targets=[target],
                position_x_cm=int(target.position_x_cm),
                position_z_cm=int(target.position_z_cm),
                facing_deg=int(target.facing_deg),
                payload={
                    "attack_type": "counter",
                    "target_id": target.snapshot.combatant_id,
                    **resolution_payload,
                    **resolution.payload(),
                    "remaining_hp": int(target.hp),
                    "missed": bool(resolution.missed),
                    "dodged": bool(resolution.dodged),
                    "was_missed": bool(resolution.missed),
                    "was_dodged": bool(resolution.dodged),
                },
                importance=20,
                cinematic_tags=["debug", "counter"],
                presentation_hints={
                    "replay_client_ignore": True,
                    "animation_hint": "idle",
                    "is_crit": bool(resolution.is_critical),
                    "was_missed": bool(resolution.missed),
                    "was_dodged": bool(resolution.dodged),
                },
            )
            return
        damage = int(resolution.final_damage)
        target.hp = max(0, int(target.hp - damage))
        target.last_attacker_id = attacker.snapshot.combatant_id
        attacker.damage_dealt += damage
        target.damage_taken += damage
        attacker.last_damage_tick = int(context.current_tick)
        target.last_damage_tick = int(context.current_tick)
        attacker.ticks_without_damage = 0
        target.ticks_without_damage = 0
        record_damage_threat(source=attacker, target=target, amount=damage)
        emit_damage_resolution_event(
            context=context,
            source=attacker,
            target=target,
            resolution=resolution,
            attack_type="counter",
            extra_payload=resolution_payload,
            hit_cinematic_tags=["counter_hit"],
        )
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.COUNTER_DAMAGE,
            actor=attacker,
            targets=[target],
            position_x_cm=int(target.position_x_cm),
            position_z_cm=int(target.position_z_cm),
            facing_deg=int(target.facing_deg),
            payload={
                "attack_type": "counter",
                "target_id": target.snapshot.combatant_id,
                **resolution_payload,
                **resolution.payload(),
                "remaining_hp": int(target.hp),
                "missed": False,
                "dodged": False,
                "was_missed": False,
                "was_dodged": False,
            },
            importance=30,
            cinematic_tags=["debug", "counter"],
            presentation_hints={
                "replay_client_ignore": True,
                "animation_hint": "hit_react",
                "is_crit": bool(resolution.is_critical),
                "was_missed": False,
                "was_dodged": False,
            },
        )
        if target.hp <= 0:
            self._handle_death(context=context, killer=attacker, target=target)

    @causal_producer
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

    @causal_producer
    def _move_for_search_if_needed(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
    ) -> None:
        if not can_move(combatant, context.current_tick):
            sync_runtime_control_state(combatant)
            context.record_decision_trace(
                actor=combatant,
                event_type="DECISION",
                reason="root_prevents_move" if combatant.control_state == "rooted" else "movement_unavailable",
                movement_intent="hold",
            )
            return
        if context.perception_runtime is None:
            return
        old_x = int(combatant.position_x_cm)
        old_z = int(combatant.position_z_cm)
        if should_select_new_search_point(context=context, combatant=combatant):
            if combatant.current_search_point_cm is not None:
                combatant.last_search_point_cm = dict(combatant.current_search_point_cm)
                combatant.search_arrived_tick = int(context.current_tick)
                combatant.search_points_reached += 1
                context.emitter.emit(
                    tick=context.current_tick,
                    phase=context.current_phase,
                    event_type=CombatV2EventType.SEARCH_POINT_REACHED,
                    actor=combatant,
                    position_x_cm=old_x,
                    position_z_cm=old_z,
                    payload={
                        "search_point": dict(combatant.current_search_point_cm),
                        "search_point_id": combatant.search_point_id,
                        "reason": "arrived_no_target_visible",
                    },
                    importance=3,
                    cinematic_tags=["search"],
                    presentation_hints={"replay_client_ignore": True},
                )
            selection = select_search_point(context=context, combatant=combatant)
            combatant.current_search_point_cm = dict(selection.point_cm)
            combatant.current_search_waypoint_cm = dict(selection.point_cm)
            combatant.current_search_point_radius_cm = int(selection.radius_cm)
            combatant.search_point_id = selection.point_id
            combatant.search_started_tick = int(context.current_tick)
            combatant.search_points_selected += 1
            remember_selected_search_point(combatant, selection)
            if selection.search_trace_reason not in {"search_normal_patrol", "investigate_last_known_target"}:
                context.search_convergence_selection_count += 1
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=CombatV2EventType.SEARCH_POINT_SELECTED,
                actor=combatant,
                position_x_cm=old_x,
                position_z_cm=old_z,
                payload={
                    "search_point": dict(selection.point_cm),
                    "search_point_id": selection.point_id,
                    "reason": selection.reason,
                    "search_trace_reason": selection.search_trace_reason,
                    "candidate_count": int(selection.candidate_count),
                    "path_found": bool(selection.path_found),
                    "terrain_utility_score": selection.terrain_utility_score,
                    "anchor_radius_cm": 450,
                    "obstacle_clearance_cm": 140,
                },
                importance=4,
                cinematic_tags=["search"],
                presentation_hints={"replay_client_ignore": True},
            )
        destination = dict(combatant.current_search_point_cm or {"x": old_x, "z": old_z})
        speed_cm = int(current_move_speed_cm_per_tick(combatant))
        if speed_cm <= 0:
            return

        from app.services.combat_v2.traversal_runtime import choose_route, start as start_traversal, advance as advance_traversal
        route=choose_route(context,combatant,destination)
        if route is not None:
            link,reverse,entry=route
            if (old_x,old_z)==(entry["x"],entry["z"]):
                if start_traversal(context,combatant,link,reverse):
                    advance_traversal(context,combatant)
                    return
            else:
                destination=entry
        next_x, next_z, path_payload = self._next_search_step(
            context=context,
            combatant=combatant,
            destination=destination,
            speed_cm=speed_cm,
        )
        next_x, next_z, blocked_by = self._legalize_movement_segment(
            context=context,
            old_x=old_x,
            old_z=old_z,
            new_x=next_x,
            new_z=next_z,
            radius_cm=int(combatant.snapshot.occupancy_radius_cm),
            actor_id=combatant.snapshot.combatant_id,
        )
        if context.arena_tactics is not None and route is None:
            step = context.arena_tactics.sidestep(context, combatant, destination, next_x, next_z, speed_cm)
            if step:
                from app.services.combat_v2.arena_tactics import tag
                next_x, next_z = step
                blocked_by = None
                path_payload["arena_tactic"] = tag("change_angle")
        if next_x == old_x and next_z == old_z:
            combatant.state = "active"
            combatant.ai_state = "searching"
            combatant.idle_ticks += 1
            combatant.idle_ticks_without_reason += 1
            context.record_decision_trace(
                actor=combatant,
                event_type="DECISION",
                reason="no_path_to_search_point" if not bool(path_payload.get("path_found", True)) else "hold_search_position",
                movement_intent="hold",
                search_point=dict(combatant.current_search_point_cm or destination),
                search_point_id=combatant.search_point_id,
                path_found=bool(path_payload.get("path_found", True)),
            )
            combatant.current_search_point_cm = None
            return

        actual_delta = self._distance_between_points_cm(old_x, old_z, int(next_x), int(next_z))
        move_stamina_cost = movement_stamina_cost(actual_delta)
        if move_stamina_cost > 0 and not can_spend_stamina(combatant, move_stamina_cost):
            combatant.state = "active"
            combatant.ai_state = "searching"
            combatant.stamina_exhausted = True
            context.record_decision_trace(
                actor=combatant,
                event_type="DECISION",
                reason="search_move_blocked_not_enough_stamina",
                movement_intent="hold",
                search_point=dict(combatant.current_search_point_cm or destination),
                search_point_id=combatant.search_point_id,
                path_found=bool(path_payload.get("path_found", True)),
                selected_movement_action="search",
                suppressed_actions=[{"action": "search", "reason": "not_enough_stamina"}],
                stamina_current=int(combatant.stamina),
                stamina_max=int(stamina_max(combatant)),
                stamina_before_action=float(combatant.stamina),
                stamina_after_action=float(combatant.stamina),
                stamina_action_blocked_reason="not_enough_stamina",
            )
            return
        stamina_change = spend_stamina(
            context=context,
            combatant=combatant,
            amount=move_stamina_cost,
            reason="move_search",
        )
        combatant.position_x_cm = int(next_x)
        combatant.position_z_cm = int(next_z)
        combatant.desired_x_cm = int(destination["x"])
        combatant.desired_z_cm = int(destination["z"])
        combatant.state = "moving"
        combatant.ai_state = "searching"
        self._clear_backpedal_state(combatant)
        combatant.idle_ticks = 0
        combatant.idle_ticks_without_reason = 0
        self._update_facing_toward_point(combatant, int(destination["x"]), int(destination["z"]))
        payload: dict[str, Any] = {
            "movement_reason": "search",
            "movement_state": "search",
            "movement_intent": "regroup",
            "intent_reason": "phase8_search_or_last_known",
            "desired_position": {"x": int(destination["x"]), "z": int(destination["z"])},
            "search_point": {"x": int(destination["x"]), "z": int(destination["z"])},
            "search_point_id": combatant.search_point_id,
            "search_reason": "no_visible_target",
            "from": {"x": old_x, "z": old_z},
            "to": {"x": int(next_x), "z": int(next_z)},
            "step_cm": actual_delta,
            "actual_move_delta_cm": actual_delta,
            "movement_duration_ms": self._tick_duration_ms(context),
            "distance_to_target_cm": None,
            "preferred_range_cm": int(combatant.snapshot.preferred_range_cm),
            "basic_attack_range_cm": int(current_basic_attack_range_cm(combatant)),
            "current_move_speed_cm_per_tick": int(speed_cm),
        }
        if blocked_by:
            payload["blocked_by_obstacle_id"] = blocked_by
            payload["terrain_decision_reason"] = "search_segment_blocked"
        if stamina_change is not None:
            payload.update(
                {
                    "stamina_before_action": stamina_change.before,
                    "stamina_after_action": stamina_change.after,
                    "stamina_spent_this_tick": stamina_change.amount,
                    "stamina_action_reason": stamina_change.reason,
                }
            )
        payload.update(path_payload)
        move_event = context.emitter.emit(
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
            path = context.arena_runtime.find_path(start, target_point, movement_profile={"occupancy_radius_cm": int(combatant.snapshot.occupancy_radius_cm)})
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
        from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
        if is_warden_r2(combatant.snapshot) and combatant.warden_action_state.get("status") == "windup":
            return
        if not can_move(combatant, context.current_tick):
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

    @causal_producer
    def _move_for_positioning(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        is_casting: bool = False,
        selected_combat_action: str | None = None,
        combat_action_ready: bool | None = None,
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
            self._clear_backpedal_state(combatant)
            combatant.continuous_retreat_ticks = 0
            if bool(combatant.retreat_mode_active):
                self._exit_retreat_mode(context=context, combatant=combatant, target=target, reason="hold_no_movement_decision")
            context.record_decision_trace(
                actor=combatant,
                event_type="DECISION",
                reason="hold_no_movement_decision",
                movement_intent="hold",
                target=target.snapshot.combatant_id,
                retreat_mode_active=bool(combatant.retreat_mode_active),
                retreat_budget_ticks_remaining=int(combatant.retreat_budget_ticks_remaining),
                retreat_reason=combatant.retreat_reason,
                retreat_exit_reason=combatant.retreat_exit_reason,
                retreat_distance_gain_cm=int(combatant.retreat_distance_gain_cm),
                retreat_stuck_counter=int(combatant.retreat_stuck_counter),
                retreat_cooldown_until_tick=int(combatant.retreat_cooldown_until_tick),
                forced_reengage_until_tick=int(combatant.forced_reengage_until_tick),
                hazard_oscillation_detected=bool(combatant.hazard_oscillation_detected),
            )
            return
        if movement.movement_reason in {"retreat", "reposition"}:
            if not self._can_enter_retreat_mode(context=context, combatant=combatant, target=target, movement=movement):
                if bool(combat_action_ready):
                    combatant.state = "active"
                    combatant.ai_state = "engaging"
                    context.record_decision_trace(
                        actor=combatant,
                        event_type="DECISION",
                        reason="retreat_blocked_ready_attack",
                        movement_intent="hold",
                        target=target.snapshot.combatant_id,
                        selected_combat_action=selected_combat_action,
                        selected_movement_action=movement.movement_reason,
                        executed_actions=[],
                        suppressed_actions=[],
                        combat_action_ready=True,
                        movement_action_ready=False,
                        combat_action_suppressed_reason=None,
                        retreat_mode_active=bool(combatant.retreat_mode_active),
                        retreat_budget_ticks_remaining=int(combatant.retreat_budget_ticks_remaining),
                        retreat_reason=combatant.retreat_reason,
                        retreat_exit_reason=combatant.retreat_exit_reason,
                        retreat_distance_gain_cm=int(combatant.retreat_distance_gain_cm),
                        retreat_stuck_counter=int(combatant.retreat_stuck_counter),
                        retreat_cooldown_until_tick=int(combatant.retreat_cooldown_until_tick),
                        forced_reengage_until_tick=int(combatant.forced_reengage_until_tick),
                        hazard_oscillation_detected=bool(combatant.hazard_oscillation_detected),
                    )
                    return
                if self._movement_requires_retreat_budget(movement):
                    # A rejected retreat cannot strand a displaced melee fighter
                    # outside attack range in an endless guard loop. Re-evaluate
                    # the existing engagement action from the authoritative position.
                    options = resolve_available_offensive_options(
                        combatant=combatant, target=target, context=context,
                    )
                    if not options.has_legal_attack and options.reason_if_no_legal_action in {
                        "target_outside_melee_range_no_ranged_action", "melee_blocked_by_obstacle",
                    }:
                        self._force_engagement_approach(
                            context=context, combatant=combatant, target=target, options=options,
                        )
                        return
                    combatant.state = "casting" if is_casting else "active"
                    combatant.ai_state = "guarding"
                    combatant.continuous_retreat_ticks = 0
                    self._clear_backpedal_state(combatant)
                    blocked_reason = self._retreat_budget_blocked_reason(context=context, combatant=combatant)
                    context.record_decision_trace(
                        actor=combatant,
                        event_type="DECISION",
                        reason=blocked_reason,
                        movement_intent="hold",
                        target=target.snapshot.combatant_id,
                        selected_combat_action=selected_combat_action,
                        selected_movement_action=movement.movement_reason,
                        executed_actions=["guard"],
                        suppressed_actions=[{"action": str(movement.movement_reason), "reason": blocked_reason}],
                        combat_action_ready=bool(combat_action_ready),
                        movement_action_ready=False,
                        combat_action_suppressed_reason=blocked_reason,
                        retreat_mode_active=bool(combatant.retreat_mode_active),
                        retreat_budget_ticks_remaining=int(combatant.retreat_budget_ticks_remaining),
                        retreat_reason=combatant.retreat_reason,
                        retreat_exit_reason=combatant.retreat_exit_reason,
                        retreat_distance_gain_cm=int(combatant.retreat_distance_gain_cm),
                        retreat_stuck_counter=int(combatant.retreat_stuck_counter),
                        retreat_cooldown_until_tick=int(combatant.retreat_cooldown_until_tick),
                        forced_reengage_until_tick=int(combatant.forced_reengage_until_tick),
                        hazard_oscillation_detected=bool(combatant.hazard_oscillation_detected),
                    )
                    return
            else:
                self._enter_retreat_mode(context=context, combatant=combatant, target=target, movement=movement)
        self._apply_movement_decision(
            context=context,
            combatant=combatant,
            target=target,
            movement=movement,
            keep_casting_state=is_casting,
            selected_combat_action=selected_combat_action,
            combat_action_ready=combat_action_ready,
        )

    @causal_producer
    def _force_engagement_approach(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        options: OffensiveOptions,
    ) -> None:
        if is_reaction_locked(combatant, context.current_tick):
            return
        old_x = int(combatant.position_x_cm)
        old_z = int(combatant.position_z_cm)
        if options.reason_if_no_legal_action == "melee_blocked_by_obstacle":
            desired = {"x": int(target.position_x_cm), "z": int(target.position_z_cm)}
            intent_reason = "melee_blocked_by_obstacle"
            selected_action = "blocked_melee_reposition"
        else:
            desired = self._desired_position_at_target_range(
                combatant=combatant,
                target=target,
                desired_range_cm=min(
                    MELEE_ENGAGE_DISTANCE_CM,
                    max(0, int(options.nearest_required_range_cm) - 20),
                ),
            )
            intent_reason = "target_outside_melee_range_no_ranged_action"
            selected_action = "forced_approach"
        speed_cm = max(0, int(current_move_speed_cm_per_tick(combatant)))
        if speed_cm <= 0:
            combatant.engaging_silent_ticks += 1
            self._emit_decision_blocked(
                context=context,
                combatant=combatant,
                target=target,
                options=options,
                reason=str(options.reason_if_no_legal_action or "target_outside_melee_range_no_ranged_action"),
                path_found=None,
            )
            return
        from app.services.combat_v2.traversal_runtime import choose_route, start as start_traversal, advance as advance_traversal
        route=choose_route(context,combatant,desired)
        if route is not None:
            link,reverse,entry=route
            if (old_x,old_z)==(entry["x"],entry["z"]):
                if start_traversal(context,combatant,link,reverse):
                    advance_traversal(context,combatant)
                    return
            else:
                desired=entry
        next_x, next_z, path_payload = self._next_engagement_step(
            context=context,
            combatant=combatant,
            destination=desired,
            speed_cm=speed_cm,
        )
        next_x, next_z, blocked_by = self._legalize_movement_segment(
            context=context,
            old_x=old_x,
            old_z=old_z,
            new_x=next_x,
            new_z=next_z,
            radius_cm=int(combatant.snapshot.occupancy_radius_cm),
            actor_id=combatant.snapshot.combatant_id,
        )
        if context.arena_tactics is not None and route is None:
            step = context.arena_tactics.sidestep(context, combatant, desired, next_x, next_z, speed_cm)
            if step:
                from app.services.combat_v2.arena_tactics import tag
                next_x, next_z = step
                blocked_by = None
                path_payload["arena_tactic"] = tag("change_angle")
        actual_delta = self._distance_between_points_cm(old_x, old_z, int(next_x), int(next_z))
        if actual_delta <= 0:
            combatant.engaging_silent_ticks += 1
            self._emit_decision_blocked(
                context=context,
                combatant=combatant,
                target=target,
                options=options,
                reason="no_path_to_target" if not bool(path_payload.get("path_found", True)) else str(options.reason_if_no_legal_action or intent_reason),
                blocked_by=blocked_by,
                path_found=bool(path_payload.get("path_found", True)),
            )
            return
        move_stamina_cost = movement_stamina_cost(actual_delta)
        if move_stamina_cost > 0 and not can_spend_movement_stamina_with_attack_reserve(combatant, move_stamina_cost):
            combatant.engaging_silent_ticks += 1
            combatant.state = "active"
            combatant.ai_state = "guarding"
            reserve_blocked = bool(can_spend_stamina(combatant, move_stamina_cost))
            combatant.stamina_exhausted = not reserve_blocked
            blocked_reason = "stamina_reserved_for_attack" if reserve_blocked else "not_enough_stamina"
            self._emit_decision_blocked(
                context=context,
                combatant=combatant,
                target=target,
                options=options,
                reason="not_enough_stamina",
                blocked_by=blocked_by,
                path_found=bool(path_payload.get("path_found", True)),
            )
            context.record_decision_trace(
                actor=combatant,
                event_type="DECISION",
                reason="engage_blocked_stamina_reserve" if reserve_blocked else "engage_blocked_not_enough_stamina",
                movement_intent="hold",
                target=target.snapshot.combatant_id,
                selected_movement_action="engage",
                executed_actions=["guard"],
                suppressed_actions=[{"action": "engage", "reason": blocked_reason}],
                stamina_current=int(combatant.stamina),
                stamina_max=int(stamina_max(combatant)),
                stamina_before_action=float(combatant.stamina),
                stamina_after_action=float(combatant.stamina),
                stamina_action_blocked_reason=blocked_reason,
                movement_action_ready=False,
                combat_action_suppressed_reason=blocked_reason,
                raw_payload={
                    "stamina_reserved_for_attack": reserve_blocked,
                    "attack_stamina_reserve": int(min(float(basic_attack_stamina_cost("jab")), stamina_max(combatant))),
                    "movement_stamina_cost": int(move_stamina_cost),
                },
            )
            return
        stamina_change = spend_stamina(
            context=context,
            combatant=combatant,
            amount=move_stamina_cost,
            reason="move_engage",
        )

        combatant.position_x_cm = int(next_x)
        combatant.position_z_cm = int(next_z)
        combatant.desired_x_cm = int(desired["x"])
        combatant.desired_z_cm = int(desired["z"])
        combatant.state = "moving"
        combatant.ai_state = "engaging"
        combatant.idle_ticks = 0
        combatant.engaging_silent_ticks = 0
        self._clear_backpedal_state(combatant)
        self._update_facing_toward(combatant, target)
        payload: dict[str, Any] = {
            "movement_reason": "engage",
            "movement_state": "engage",
            "movement_intent": "approach",
            "intent_reason": intent_reason,
            "engagement_reason": intent_reason,
            "selected_engagement_action": selected_action,
            "desired_position": {"x": int(desired["x"]), "z": int(desired["z"])},
            "from": {"x": old_x, "z": old_z},
            "to": {"x": int(next_x), "z": int(next_z)},
            "distance_cm": int(options.distance_to_target_cm),
            "distance_to_target_cm": int(options.distance_to_target_cm),
            "step_cm": int(actual_delta),
            "actual_move_delta_cm": int(actual_delta),
            "movement_duration_ms": self._tick_duration_ms(context),
            "target_id": target.snapshot.combatant_id,
            "current_move_speed_cm_per_tick": int(speed_cm),
            **options.payload(),
        }
        if stamina_change is not None:
            payload.update(
                {
                    "stamina_before_action": stamina_change.before,
                    "stamina_after_action": stamina_change.after,
                    "stamina_spent_this_tick": stamina_change.amount,
                    "stamina_action_reason": stamina_change.reason,
                }
            )
        if blocked_by:
            payload["blocked_by_obstacle_id"] = blocked_by
            payload["terrain_decision_reason"] = "engagement_segment_blocked"
            payload["engagement_reason"] = "los_blocked_repositioning"
        payload.update(path_payload)
        move_event = context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.MOVE,
            actor=combatant,
            targets=[target],
            payload=payload,
            importance=6,
            cinematic_tags=["move", "engage"],
            presentation_hints={
                "animation_hint": "run",
                "movement_reason": "engage",
                "movement_duration_ms": self._tick_duration_ms(context),
            },
        )
        update_zone_memberships(
            context=context,
            combatant=combatant,
            current_tick=context.current_tick,
        )
        self._maybe_open_counter_window(
            context=context,
            defender=target,
            pursuer=combatant,
            distance_pre_tick=int(options.distance_to_target_cm),
            distance_post_move=int(self._distance_cm(combatant, target)),
            reaction_to_seq=int(move_event.seq),
            movement_reason="engage",
            intent_reason=str(intent_reason),
        )

    def _next_engagement_step(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        destination: dict[str, int],
        speed_cm: int,
    ) -> tuple[int, int, dict[str, Any]]:
        start = {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)}
        target_point = {"x": int(destination["x"]), "z": int(destination["z"])}
        path_payload: dict[str, Any] = {"path_found": True}
        if context.arena_runtime is not None:
            path = context.arena_runtime.find_path(start, target_point, movement_profile={"tags": list(combatant.snapshot.tag_codes), "occupancy_radius_cm": int(combatant.snapshot.occupancy_radius_cm)})
            path_payload["path_found"] = bool(path.found)
            if path.found and len(path.waypoints) > 1:
                waypoint = path.waypoints[1]
                target_point = dict(waypoint.position_cm)
                path_id = f"{combatant.snapshot.combatant_id}:engage:{context.current_tick}:{path.goal_cell.x}:{path.goal_cell.z}"
                combatant.current_path_id = path_id
                combatant.current_path_waypoints = [dict(item.position_cm) for item in path.waypoints]
                combatant.current_path_index = 1
                combatant.path_goal_cm = dict(destination)
                path_payload.update(
                    {
                        "path_id": path_id,
                        "path_waypoints": [dict(item.position_cm) for item in path.waypoints],
                        "path_next_waypoint_index": 1,
                        "path_fallback_used": bool(path.fallback_used),
                    }
                )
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

    def _desired_position_at_target_range(
        self,
        *,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        desired_range_cm: int,
    ) -> dict[str, int]:
        distance = max(1, self._distance_cm(combatant, target))
        dx = int(target.position_x_cm) - int(combatant.position_x_cm)
        dz = int(target.position_z_cm) - int(combatant.position_z_cm)
        desired = max(0, int(desired_range_cm))
        return {
            "x": int(round(float(target.position_x_cm) - (float(dx) / float(distance)) * float(desired))),
            "z": int(round(float(target.position_z_cm) - (float(dz) / float(distance)) * float(desired))),
        }

    def _emit_decision_blocked(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        options: OffensiveOptions,
        reason: str,
        blocked_by: str | None = None,
        path_found: bool | None = None,
    ) -> None:
        combatant.state = "active"
        combatant.ai_state = "engaging"
        payload: dict[str, Any] = {
            "reason": reason,
            "target_id": target.snapshot.combatant_id,
            "decision_blocked_reason": reason,
            "selected_engagement_action": "blocked",
            **options.payload(),
        }
        if blocked_by:
            payload["blocked_by_obstacle_id"] = blocked_by
        if path_found is not None:
            payload["path_found"] = bool(path_found)
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.DECISION_BLOCKED,
            actor=combatant,
            targets=[target],
            payload=payload,
            importance=3,
            cinematic_tags=["debug", "decision_blocked"],
            presentation_hints={"replay_client_ignore": True},
        )

    @causal_producer
    def _apply_movement_decision(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        movement: MovementDecision,
        keep_casting_state: bool = False,
        selected_combat_action: str | None = None,
        combat_action_ready: bool | None = None,
    ) -> None:
        if is_reaction_locked(combatant, context.current_tick):
            return
        old_x = int(combatant.position_x_cm)
        old_z = int(combatant.position_z_cm)
        distance_pre_tick = int(self._distance_cm(combatant, target))
        basic_cooldown_remaining = max(0, int(combatant.next_basic_attack_tick) - int(context.current_tick))
        new_x = int(movement.next_x_cm)
        new_z = int(movement.next_z_cm)
        new_x, new_z, blocked_by = self._legalize_movement_segment(
            context=context,
            old_x=old_x,
            old_z=old_z,
            new_x=new_x,
            new_z=new_z,
            radius_cm=int(combatant.snapshot.occupancy_radius_cm),
            actor_id=combatant.snapshot.combatant_id,
        )
        backpedal_requested = bool(movement.backpedal)
        if new_x == old_x and new_z == old_z:
            combatant.state = "casting" if keep_casting_state else "active"
            if not backpedal_requested:
                combatant.continuous_retreat_ticks = 0
                context.record_decision_trace(
                    actor=combatant,
                    event_type="DECISION",
                    reason="movement_blocked",
                    movement_intent=movement.movement_reason,
                    target=target.snapshot.combatant_id,
                    blocked_by=blocked_by,
                    backpedal=False,
                    backpedal_bonus_active=False,
                    retreat_mode_active=bool(combatant.retreat_mode_active),
                    retreat_budget_ticks_remaining=int(combatant.retreat_budget_ticks_remaining),
                    retreat_reason=combatant.retreat_reason,
                    retreat_exit_reason=combatant.retreat_exit_reason,
                    retreat_distance_gain_cm=int(combatant.retreat_distance_gain_cm),
                    retreat_stuck_counter=int(combatant.retreat_stuck_counter),
                    retreat_cooldown_until_tick=int(combatant.retreat_cooldown_until_tick),
                    forced_reengage_until_tick=int(combatant.forced_reengage_until_tick),
                    hazard_oscillation_detected=bool(combatant.hazard_oscillation_detected),
                )
                if bool(combatant.retreat_mode_active):
                    self._exit_retreat_mode(context=context, combatant=combatant, target=target, reason="movement_blocked")
                return
            # Backpedal/kite/retreat intent with no displacement: still emit MOVE (payload reflects blocked state).

        actual_delta_cm = self._distance_between_points_cm(old_x, old_z, new_x, new_z)
        move_stamina_cost = movement_stamina_cost(actual_delta_cm)
        if backpedal_requested:
            sync_backpedal_window(combatant=combatant, tick=int(context.current_tick))
            moved_away_for_budget = self._moved_away_from_target(
                old_x=old_x,
                old_z=old_z,
                new_x=new_x,
                new_z=new_z,
                target=target,
            )
            _bonus_ok, backpedal_block_reason = evaluate_backpedal_bonus(
                combatant=combatant,
                tick=int(context.current_tick),
                moved_away=moved_away_for_budget,
                blocked=bool(blocked_by),
                actual_move_delta_cm=int(actual_delta_cm),
            )
            if backpedal_block_reason in {"backpedal_cooldown", "backpedal_budget_exhausted"}:
                combatant.state = "casting" if keep_casting_state else "active"
                combatant.ai_state = "guarding"
                combatant.backpedal_forced_end_reason = backpedal_block_reason
                context.record_decision_trace(
                    actor=combatant,
                    event_type="DECISION",
                    reason="backpedal_blocked_budget",
                    movement_intent="hold",
                    target=target.snapshot.combatant_id,
                    selected_combat_action=selected_combat_action,
                    selected_movement_action=movement.movement_reason,
                    executed_actions=["guard"],
                    suppressed_actions=[{"action": str(movement.movement_reason), "reason": str(backpedal_block_reason)}],
                    distance_pre_tick_cm=distance_pre_tick,
                    distance_metric="center_to_center",
                    stamina_current=int(combatant.stamina),
                    stamina_max=int(stamina_max(combatant)),
                    movement_action_ready=False,
                    combat_action_suppressed_reason=str(backpedal_block_reason),
                    backpedal=True,
                    backpedal_bonus_active=False,
                    backpedal_forced_end_reason=str(backpedal_block_reason),
                    backpedal_cooldown_until_tick=int(combatant.backpedal_cooldown_until_tick),
                    backpedal_ticks_remaining=int(backpedal_ticks_remaining_in_window(combatant)),
                    retreat_mode_active=bool(combatant.retreat_mode_active),
                    retreat_budget_ticks_remaining=int(combatant.retreat_budget_ticks_remaining),
                    forced_reengage_until_tick=int(combatant.forced_reengage_until_tick),
                )
                return
        can_pay_move = (
            can_spend_stamina(combatant, move_stamina_cost)
            if movement.movement_reason == "avoid_hazard"
            else can_spend_movement_stamina_with_attack_reserve(combatant, move_stamina_cost)
        )
        if move_stamina_cost > 0 and not can_pay_move:
            combatant.state = "casting" if keep_casting_state else "active"
            combatant.ai_state = "guarding"
            reserve_blocked = bool(can_spend_stamina(combatant, move_stamina_cost))
            combatant.stamina_exhausted = not reserve_blocked
            blocked_reason = "stamina_reserved_for_attack" if reserve_blocked else "not_enough_stamina"
            context.record_decision_trace(
                actor=combatant,
                event_type="DECISION",
                reason="movement_blocked_stamina_reserve" if reserve_blocked else "movement_blocked_not_enough_stamina",
                movement_intent="hold",
                target=target.snapshot.combatant_id,
                selected_combat_action=selected_combat_action,
                selected_movement_action=movement.movement_reason,
                executed_actions=["guard"],
                suppressed_actions=[
                    {"action": str(movement.movement_reason), "reason": blocked_reason}
                ],
                distance_pre_tick_cm=distance_pre_tick,
                distance_metric="center_to_center",
                stamina_current=int(combatant.stamina),
                stamina_max=int(stamina_max(combatant)),
                stamina_before_action=float(combatant.stamina),
                stamina_after_action=float(combatant.stamina),
                stamina_action_blocked_reason=blocked_reason,
                movement_action_ready=False,
                combat_action_suppressed_reason=blocked_reason,
                raw_payload={
                    "stamina_reserved_for_attack": reserve_blocked,
                    "attack_stamina_reserve": int(min(float(basic_attack_stamina_cost("jab")), stamina_max(combatant))),
                    "movement_stamina_cost": int(move_stamina_cost),
                },
            )
            return
        stamina_change = spend_stamina(
            context=context,
            combatant=combatant,
            amount=move_stamina_cost,
            reason=f"move_{movement.movement_reason}",
        )
        combatant.position_x_cm = new_x
        combatant.position_z_cm = new_z
        combatant.desired_x_cm = int(movement.destination_x_cm)
        combatant.desired_z_cm = int(movement.destination_z_cm)
        combatant.state = "casting" if keep_casting_state else "moving"
        moved_away = self._moved_away_from_target(
            old_x=old_x,
            old_z=old_z,
            new_x=new_x,
            new_z=new_z,
            target=target,
        )
        self._set_backpedal_state(
            context=context,
            combatant=combatant,
            target=target,
            requested=backpedal_requested,
            moved_away=moved_away,
            blocked=bool(blocked_by),
            actual_move_delta_cm=int(actual_delta_cm),
        )
        if movement.backpedal:
            combatant.continuous_retreat_ticks += 1
        else:
            combatant.continuous_retreat_ticks = 0
        if movement.intent_reason and str(movement.intent_reason).startswith("reengage_"):
            combatant.reengage_count += 1
        if movement.movement_intent == "pressure":
            combatant.pressure_count += 1
        if combatant.backpedal_bonus_active:
            combatant.ai_state = "backpedaling"
        elif movement.movement_reason in {"retreat", "kite", "reposition", "avoid_hazard"}:
            combatant.ai_state = "repositioning"
            combatant.reposition_attempts += 1
        else:
            combatant.ai_state = "engaging"
        self._update_facing_toward(combatant, target)
        payload = movement.payload()
        reengage_reason = (
            movement.intent_reason
            if movement.intent_reason is not None and str(movement.intent_reason).startswith("reengage_")
            else None
        )
        pressure_reason = movement.intent_reason if movement.movement_intent == "pressure" else None
        payload.update(
            {
                "from": {"x": old_x, "z": old_z},
                "to": {"x": new_x, "z": new_z},
                "actual_move_delta_cm": self._distance_between_points_cm(old_x, old_z, new_x, new_z),
                "target_id": target.snapshot.combatant_id,
                "movement_duration_ms": self._tick_duration_ms(context),
                "backpedal": bool(combatant.is_backpedaling),
                "backpedal_bonus_active": bool(combatant.backpedal_bonus_active),
                "backpedal_blocked": bool(combatant.backpedal_blocked),
                "facing_target_id": combatant.backpedal_target_id,
                "backpedal_ticks_remaining": int(backpedal_ticks_remaining_in_window(combatant)),
                "backpedal_cooldown_until_tick": int(combatant.backpedal_cooldown_until_tick),
                "backpedal_forced_end_reason": combatant.backpedal_forced_end_reason,
                "reengage_reason": reengage_reason,
                "pressure_reason": pressure_reason,
                "backpedal_fatigue_status": "deferred",
            }
        )
        if blocked_by:
            payload["blocked_by_obstacle_id"] = blocked_by
            payload["terrain_decision_reason"] = "movement_segment_blocked"
        payload.update(
            {
                "retreat_mode_active": bool(combatant.retreat_mode_active),
                "retreat_budget_ticks_remaining": int(combatant.retreat_budget_ticks_remaining),
                "retreat_reason": combatant.retreat_reason,
                "retreat_distance_gain_cm": int(combatant.retreat_distance_gain_cm),
                "retreat_stuck_counter": int(combatant.retreat_stuck_counter),
                "retreat_cooldown_until_tick": int(combatant.retreat_cooldown_until_tick),
                "forced_reengage_until_tick": int(combatant.forced_reengage_until_tick),
                "hazard_oscillation_detected": bool(combatant.hazard_oscillation_detected),
            }
        )
        move_event = context.emitter.emit(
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
        distance_post_move = int(self._distance_cm(combatant, target))
        suppression_reason = None
        if selected_combat_action is not None and selected_combat_action != "none":
            suppression_reason = self._movement_suppression_reason(combatant=combatant, movement=movement)
        retreat_exit_reason = self._update_retreat_after_move(
            context=context,
            combatant=combatant,
            target=target,
            distance_post_move=distance_post_move,
            movement=movement,
        )
        if retreat_exit_reason is not None:
            self._exit_retreat_mode(
                context=context,
                combatant=combatant,
                target=target,
                reason=retreat_exit_reason,
            )
        suppressed_actions: list[dict[str, Any]] = []
        if selected_combat_action is not None and selected_combat_action != "none":
            suppressed_actions.append(
                {
                    "action": str(selected_combat_action),
                    "reason": suppression_reason,
                }
            )
        context.record_decision_trace(
            actor=combatant,
            event_type="DECISION",
            reason="movement_execution",
            movement_intent=movement.movement_reason,
            target=target.snapshot.combatant_id,
            selected_combat_action=selected_combat_action,
            selected_movement_action=movement.movement_reason,
            executed_actions=["move"],
            suppressed_actions=suppressed_actions,
            distance_pre_tick_cm=distance_pre_tick,
            distance_post_move_cm=distance_post_move,
            distance_metric="center_to_center",
            stamina_current=int(combatant.stamina),
            stamina_max=int(stamina_max(combatant)),
            stamina_before_action=stamina_change.before if stamina_change is not None else float(combatant.stamina),
            stamina_after_action=stamina_change.after if stamina_change is not None else float(combatant.stamina),
            stamina_spent_this_tick=stamina_change.amount if stamina_change is not None else 0.0,
            combat_action_ready=combat_action_ready,
            movement_action_ready=True,
            basic_attack_cooldown_remaining_ticks=basic_cooldown_remaining,
            movement_committed_this_tick=True,
            combat_action_suppressed_reason=suppression_reason,
            retreat_mode_active=bool(combatant.retreat_mode_active),
            retreat_budget_ticks_remaining=int(combatant.retreat_budget_ticks_remaining),
            retreat_reason=combatant.retreat_reason,
            retreat_exit_reason=combatant.retreat_exit_reason,
            retreat_distance_gain_cm=int(combatant.retreat_distance_gain_cm),
            retreat_stuck_counter=int(combatant.retreat_stuck_counter),
            retreat_cooldown_until_tick=int(combatant.retreat_cooldown_until_tick),
            forced_reengage_until_tick=int(combatant.forced_reengage_until_tick),
            hazard_oscillation_detected=bool(combatant.hazard_oscillation_detected),
        )
        update_zone_memberships(
            context=context,
            combatant=combatant,
            current_tick=context.current_tick,
        )
        self._maybe_open_counter_window(
            context=context,
            defender=target,
            pursuer=combatant,
            distance_pre_tick=distance_pre_tick,
            distance_post_move=distance_post_move,
            reaction_to_seq=int(move_event.seq),
            movement_reason=str(movement.movement_reason),
            intent_reason=str(movement.intent_reason or ""),
        )

    @causal_producer
    def _try_recovery_response(self, *, context, actor):
        targets = [context.combatants_by_id[cid] for cid in sorted(actor.visible_target_ids)
                   if cid in context.combatants_by_id
                   and context.combatants_by_id[cid].snapshot.team_id != actor.snapshot.team_id
                   and context.combatants_by_id[cid].hp > 0
                   and recovery_ticks_remaining(context.combatants_by_id[cid], context.current_tick)]
        # Prefer an actionable nearby window, with combatant ID as deterministic tie-break.
        targets.sort(key=lambda target: (self._distance_cm(actor, target), target.snapshot.combatant_id))
        for target in targets:
            decision = evaluate_punish(context=context, actor=actor, target=target,
                                      line_clear=self._basic_attack_line_clear(context, actor, target))
            context.record_decision_trace(actor=actor, target=target.snapshot.combatant_id,
                reason="recovery_response", selected_combat_action=decision["chosen_action"], raw_payload=decision)
            if not decision["punish_window_available"]:
                continue
            if decision["chosen_action"] == "punish_attack":
                exit_guard(context=context, actor=actor, reason="recovery_punish")
                self._resolve_basic_attack(context=context, attacker=actor, target=target, schedule_startup=True)
                if actor.pending_basic_attack is not None:
                    actor.punish_commit = {**decision, "punish_started_tick": context.current_tick}
                    return True
            # Declining a window retains existing normal/movement policy. Holding
            # guard or conserving stamina lasts only while this recovery exists.
            return decision["chosen_action"] in {"guard", "recover_stamina"}
        return False

    def _record_punish_result(self, context, attacker, target, outcome, damage):
        data = attacker.punish_commit
        if data is None:
            return
        remaining = recovery_ticks_remaining(target, context.current_tick) if target is not None else 0
        context.record_decision_trace(actor=attacker, target=target.snapshot.combatant_id if target else None,
            reason="punish_resolved", selected_combat_action="punish_attack",
            raw_payload={**data, "punish_outcome": outcome, "punish_damage": damage,
                "target_recovery_ticks_remaining": remaining,
                "punish_success": remaining > 0 and damage > 0 and outcome in {"hit", "block", "perfect_block"}})
        attacker.punish_commit = None

    @causal_producer
    def _resolve_basic_attack(
        self,
        context: SimulationContext,
        attacker: CombatantRuntime,
        target: CombatantRuntime,
        *, schedule_startup: bool = False, chain_variant: str | None = None,
    ) -> None:
        from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2, ATTACKS, timing
        warden_r2 = is_warden_r2(attacker.snapshot)
        if warden_r2:
            schedule_startup = True
        if warden_r2 and chain_variant is not None:
            # One committed server action is one punch, never a presentation combo.
            clear_chain(attacker, "warden_single_punch")
            return
        chain_authorized = False
        previous_recovery = attacker.attack_recovery_until_tick
        previous_seq = attacker.attack_start_seq
        if chain_variant is not None:
            preview = preview_chain(context, attacker)
            chain_authorized = (schedule_startup and preview["chain_window_available"]
                and chain_variant in preview["chain_candidates"]
                and attacker.chain_target_id == target.snapshot.combatant_id
                and context.current_tick >= attacker.chain_window_opened_tick + chain_tuning.CHAIN_MIN_RECOVERY_TICKS)
            if not chain_authorized:
                return
        if not chain_authorized and not can_basic_attack(attacker, context.current_tick):
            return
        attack_interval = max(1, int(attacker.snapshot.basic_attack_interval_ticks))
        if not chain_authorized and context.current_tick < int(attacker.next_basic_attack_tick):
            attacker.state = "active"
            return
        if not self._basic_attack_line_clear(context, attacker, target):
            attacker.blocked_attack_attempts += 1
            attacker.ai_state = "repositioning"
            attacker.state = "active"
            context.record_decision_trace(
                actor=attacker,
                event_type="DECISION",
                reason="melee_blocked_by_obstacle",
                movement_intent="reposition",
                target=target.snapshot.combatant_id,
                los_clear=False,
                melee_blocked=True,
            )
            return

        if bool(attacker.retreat_mode_active):
            self._exit_retreat_mode(context=context, combatant=attacker, target=target, reason="basic_attack_executed")
        attacker.state = "active"
        attacker.ai_state = "attacking"
        attacker.last_target_id = target.snapshot.combatant_id
        self._update_facing_toward(attacker, target)
        attack_variant = BasicAttackVariant(chain_variant, f"basic_{chain_variant}") if chain_authorized else select_basic_attack_variant(
            context=context, attacker=attacker, target=target)
        if chain_authorized:
            attacker.last_basic_attack_variant = chain_variant
        stamina_cost = basic_attack_stamina_cost(attack_variant.variant) * (chain_tuning.CHAIN_STAMINA_MODIFIER if chain_authorized else 1.0)
        if stamina_cost > 0 and not can_spend_stamina(attacker, stamina_cost):
            attacker.state = "active"
            attacker.ai_state = "guarding"
            attacker.stamina_exhausted = True
            context.record_decision_trace(
                actor=attacker,
                event_type="DECISION",
                reason="basic_attack_blocked_not_enough_stamina",
                movement_intent="hold",
                target=target.snapshot.combatant_id,
                selected_combat_action="basic_attack",
                executed_actions=["guard"],
                suppressed_actions=[{"action": "basic_attack", "reason": "not_enough_stamina"}],
                stamina_current=int(attacker.stamina),
                stamina_max=int(stamina_max(attacker)),
                stamina_before_action=float(attacker.stamina),
                stamina_after_action=float(attacker.stamina),
                stamina_action_blocked_reason="not_enough_stamina",
                combat_action_ready=False,
                movement_action_ready=False,
                combat_action_suppressed_reason="not_enough_stamina",
                raw_payload={"attack_variant": attack_variant.variant},
            )
            return
        stamina_change = spend_stamina(
            context=context,
            combatant=attacker,
            amount=stamina_cost,
            reason=f"basic_attack_{attack_variant.variant}",
        )
        attacker.chain_depth = attacker.chain_depth + 1 if chain_authorized else 1
        clear_chain(attacker, "committed" if chain_authorized else "new_attack")
        startup = defense_tuning.ATTACK_STARTUP_TICKS[attack_variant.variant] if schedule_startup else 0
        recovery = defense_tuning.ATTACK_RECOVERY_TICKS[attack_variant.variant] if schedule_startup else 0
        active_ticks = defense_tuning.ATTACK_ACTIVE_TICKS
        warden_power = None
        if warden_r2:
            kit_timing = timing(ATTACKS["stone_fist"], int(context.tick_rate))
            if schedule_startup:
                startup, active_ticks, recovery = (kit_timing["windup_ticks"], kit_timing["active_ticks"], kit_timing["recovery_ticks"])
            warden_power = max(1, round(int(current_attack_power(attacker)) * ATTACKS["stone_fist"].damage_multiplier))
        if schedule_startup:
            attack_interval = max(attack_interval, startup + active_ticks + recovery)
        attacker.next_basic_attack_tick = context.current_tick + attack_interval
        attack_variant_payload = {
            "initiative_target_id": attacker.initiative_target_id,
            "initiative_until_tick": attacker.initiative_until_tick,
            "initiative_reason": attacker.initiative_reason,
            "chain_depth": attacker.chain_depth,
            "authorized_chain_transition": chain_authorized,
            "chain_from_attack_seq": previous_seq if chain_authorized else None,
            "previous_recovery_until_tick": previous_recovery if chain_authorized else None,
            **attack_parry_metadata(attack_variant.variant),
            "startup_ticks": startup, "active_ticks": active_ticks,
            "recovery_ticks": recovery, "active_tick": context.current_tick + startup,
            "recovery_until_tick": context.current_tick + startup + active_ticks + recovery,
            "attack_variant": attack_variant.variant,
            "animation_hint": attack_variant.animation_hint,
            "stamina_before_action": stamina_change.before if stamina_change is not None else float(attacker.stamina),
            "stamina_after_action": stamina_change.after if stamina_change is not None else float(attacker.stamina),
            "stamina_spent_this_tick": stamina_change.amount if stamina_change is not None else 0.0,
        }
        if context.arena_tactics is not None:
            attack_variant_payload["arena_tactic"] = context.arena_tactics.attack(context, attacker, target)
        if warden_r2:
            attack_variant_payload.update(warden_action="stone_fist", warden_raw_power=warden_power,
                action_id=f"{attacker.snapshot.combatant_id}:{int(context.current_tick)}:stone_fist",
                warden_phase=attacker.warden_phase, origin=[int(attacker.position_x_cm), int(attacker.position_z_cm)],
                committed_facing_deg=int(attacker.facing_deg),
                animation_hint="warden_punch_left" if attacker.anatomical_attack_index % 2 == 0 else "warden_punch_right")
        attacker.anatomical_attack_index += 1
        emit_attack_start_events(
            context=context,
            source=attacker,
            target=target,
            attack_type="basic",
            emit_basic_attack_start=True,
            extra_payload={
                "attack_interval_ticks": attack_interval,
                "effective_attack_interval_ticks": attack_interval,
                "distance_to_target": int(self._distance_cm(attacker, target)),
                "basic_attack_range_cm": int(current_basic_attack_range_cm(attacker)),
                "melee_engage_distance_cm": int(MELEE_ENGAGE_DISTANCE_CM),
                **attack_variant_payload,
            },
        )
        if schedule_startup:
            attacker.attack_start_seq = context.events[-1].seq
            attacker.attack_phase = "startup"
            attacker.attack_started_tick = context.current_tick
            attacker.attack_active_tick = context.current_tick + startup
            attacker.attack_recovery_until_tick = attack_variant_payload["recovery_until_tick"]
            attacker.pending_basic_attack = {**attack_variant_payload,
                "target_id": target.snapshot.combatant_id, "attack_interval": attack_interval}
            observe_attack_start(context=context, source=attacker, target=target, attack_seq=attacker.attack_start_seq)
            return
        self._commit_basic_attack(context, attacker, target, attack_variant_payload, attack_interval)

    @causal_producer
    def _commit_basic_attack(self, context, attacker, target, attack_variant_payload, attack_interval):
        resolution = resolve_direct_damage(
            context=context,
            source=attacker,
            target=target,
            raw_power=(int(attack_variant_payload["warden_raw_power"])
                       if "warden_raw_power" in attack_variant_payload
                       else max(1, int(current_attack_power(attacker)))),
            attack_type="basic",
            hit_location_variant=attack_variant_payload["attack_variant"],
        )
        attacker.last_basic_attack_outcome = resolution.outcome
        target.last_defense_outcome = resolution.outcome
        target.last_defense_tick = context.current_tick
        target.last_defense_source_id = attacker.snapshot.combatant_id
        if context.arena_tactics is not None:
            context.arena_tactics.damage(target, context.current_tick, resolution.final_damage, resolution.outcome)
        self._record_punish_result(context, attacker, target, resolution.outcome, resolution.final_damage)

        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.ATTACK,
            actor=attacker,
            targets=[target],
            payload={
                "attack_type": "basic",
                "target_id": target.snapshot.combatant_id,
                "distance_to_target": int(self._distance_cm(attacker, target)),
                "basic_attack_range_cm": int(current_basic_attack_range_cm(attacker)),
                "melee_engage_distance_cm": int(MELEE_ENGAGE_DISTANCE_CM),
                "damage": resolution.final_damage,
                "effective_attack_interval_ticks": attack_interval,
                **attack_variant_payload,
                **resolution.payload(),
            },
            importance=20,
            cinematic_tags=["basic_attack"],
            presentation_hints={
                "animation_hint": attack_variant_payload["animation_hint"],
                "attack_variant": attack_variant_payload["attack_variant"],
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
                extra_payload={
                    "effective_attack_interval_ticks": attack_interval,
                    **attack_variant_payload,
                },
            )
            return

        damage = int(resolution.final_damage)
        target.hp = max(0, int(target.hp - damage))
        target.last_attacker_id = attacker.snapshot.combatant_id
        attacker.damage_dealt += damage
        target.damage_taken += damage
        attacker.last_damage_tick = int(context.current_tick)
        target.last_damage_tick = int(context.current_tick)
        attacker.ticks_without_damage = 0
        target.ticks_without_damage = 0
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
            extra_payload={
                "effective_attack_interval_ticks": attack_interval,
                **attack_variant_payload,
            },
            hit_cinematic_tags=["basic_hit"],
        )

        if target.hp > 0:
            return

        self._handle_death(context=context, killer=attacker, target=target)

    @causal_producer
    def _advance_basic_attack(self, *, context, attacker):
        pending = attacker.pending_basic_attack
        if pending is None:
            return
        target = context.combatants_by_id.get(pending["target_id"])
        interrupted = attacker.hp <= 0 or attacker.is_downed or attacker.control_state == "stun" or is_reaction_locked(attacker, context.current_tick)
        invalid_target = target is None or target.hp <= 0
        due = context.current_tick >= attacker.attack_active_tick
        out_of_contact = due and not invalid_target and (self._distance_cm(attacker, target) > current_basic_attack_range_cm(attacker)
            or not self._basic_attack_line_clear(context, attacker, target))
        if interrupted or invalid_target or out_of_contact:
            clear_chain(attacker, "interrupted" if interrupted else "invalid_target")
            attacker.last_basic_attack_outcome = "interrupted" if interrupted else "whiff"
            self._record_punish_result(context, attacker, target, attacker.last_basic_attack_outcome, 0)
            context.emitter.emit(tick=context.current_tick, phase=context.current_phase,
                event_type=CombatV2EventType.ATTACK_CANCELLED, actor=attacker,
                targets=[target] if target else [], payload={"target_id": pending["target_id"],
                    "attack_variant": pending["attack_variant"],
                    "reason": "interrupted" if interrupted else "target_left_contact", "animation_hint": "idle"})
            if context.observation is not None:
                context.observation.cancelled(actor_id=pending["target_id"], seq=attacker.attack_start_seq,
                                              event=context.events[-1])
            attacker.pending_basic_attack = None
            attacker.attack_phase = "recovery"
            return
        if not due:
            return
        attacker.attack_phase = "active"
        if try_resolve_parry(context=context, source=attacker, target=target):
            record_outcome(context, attacker, target, "parried")
            context.record_decision_trace(actor=attacker, target=target.snapshot.combatant_id,
                reason="chain_outcome", raw_payload=preview_chain(context, attacker))
            self._record_punish_result(context, attacker, target, "parried", 0)
            attacker.pending_basic_attack = None
            return
        self._commit_basic_attack(context, attacker, target, pending, pending["attack_interval"])
        attacker.pending_basic_attack = None
        attacker.attack_phase = "recovery"
        record_outcome(context, attacker, target, attacker.last_basic_attack_outcome)
        from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
        if is_warden_r2(attacker.snapshot):
            clear_chain(attacker, "warden_single_punch")
        context.record_decision_trace(actor=attacker, target=target.snapshot.combatant_id,
            reason="chain_outcome", raw_payload=preview_chain(context, attacker))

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
        radius_cm: int = 0,
        actor_id: str | None = None,
    ) -> tuple[int, int, str | None]:
        return legalize_movement_segment(
            context=context,
            old_x=old_x,
            old_z=old_z,
            new_x=new_x,
            new_z=new_z,
            radius_cm=radius_cm,
            actor_id=actor_id,
        )

    def _build_result(self, context: SimulationContext) -> SimulationResult:
        if context.decision_trace is not None:
            fc = context.first_contact_tick_recorded
            fd = context.first_damage_tick_recorded
            ndtl = bool(context.end_reason == "time_limit" and fd is None)
            context.decision_trace.finalize_battle_summary(
                end_reason=str(context.end_reason or "unknown"),
                final_hp_by_combatant={cid: int(c.hp) for cid, c in context.combatants_by_id.items()},
                final_position_by_combatant={
                    cid: {"x": int(c.position_x_cm), "z": int(c.position_z_cm)}
                    for cid, c in context.combatants_by_id.items()
                },
                combatants_by_id=context.combatants_by_id,
                max_ticks=int(context.current_tick),
                time_limit_reached=bool(context.end_reason == "time_limit"),
                total_damage_by_team=dict(context.team_damage_total),
                search_convergence_count=int(context.search_convergence_selection_count),
                fixture_name=context.trace_fixture_name,
                trace_max_ticks=int(self.max_ticks),
                first_contact_tick=int(fc) if fc is not None else None,
                first_damage_tick=int(fd) if fd is not None else None,
                no_damage_time_limit=ndtl,
            )
        if context.hp_link_event_capture is not None:
            context.hp_link_event_capture.finalize(context)
        return SimulationResult(
            battle_uuid=context.battle_uuid,
            winner_team=context.winner_team if context.combat_profile in ("raid_full_hero_v2", "raid_full_hero_v2_precision_v1", "raid_full_hero_v2_precision_v2") else context.winner_team or "draw",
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
                (self._serialize_combatant_state(context.combatants_by_id[combatant_id],technical_failure=True)
                 if context.combat_profile == 'raid_full_hero_v2_precision_v2' and context.end_reason == 'technical_failure'
                 else self._serialize_combatant_state(context.combatants_by_id[combatant_id]))
                for combatant_id in context.ordered_combatant_ids
            ],
            events=list(context.events),
            decision_trace=context.decision_trace,
            traversal_checkpoints=self._traversal_checkpoints or None,
            **({
                "fixture_experiment": HP_LINK_FIXTURE_MARKER,
                "hp_link_diagnostics": [row.to_dict() for row in context.hp_link_state.diagnostics],
                "hp_link_state": context.hp_link_state.local_dump(),
            } if context.hp_link_state is not None else {}),
        )

    def _emit_battle_ended(self, context: SimulationContext) -> None:
        first_contact = int(context.first_contact_tick_recorded) if context.first_contact_tick_recorded is not None else None
        first_damage = int(context.first_damage_tick_recorded) if context.first_damage_tick_recorded is not None else None
        no_damage_tl = bool(
            (context.end_reason or "") == "time_limit"
            and first_damage is None
        )
        pending_total_events = len(context.events) + 1
        payload = {
            "winner_team": context.winner_team if context.combat_profile in ("raid_full_hero_v2", "raid_full_hero_v2_precision_v1", "raid_full_hero_v2_precision_v2") else context.winner_team or "draw",
            "end_reason": context.end_reason or "unknown",
            "max_ticks": self.max_ticks,
            "total_ticks": context.current_tick,
            "total_events": int(pending_total_events),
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
            "final_hp_by_combatant": {
                cid: int(c.hp) for cid, c in context.combatants_by_id.items()
            },
            "final_position_by_combatant": {
                cid: {"x": int(c.position_x_cm), "z": int(c.position_z_cm)}
                for cid, c in context.combatants_by_id.items()
            },
            "first_contact_tick": first_contact,
            "first_damage_tick": first_damage,
            "total_damage_by_team": dict(context.team_damage_total),
            "no_damage_time_limit": bool(no_damage_tl),
        }
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.BATTLE_ENDED,
            payload=payload,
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

    def _update_idle_damage_telemetry(self, context: SimulationContext, combatant: CombatantRuntime) -> None:
        if combatant.last_damage_tick is None:
            combatant.ticks_without_damage = int(context.current_tick)
        else:
            combatant.ticks_without_damage = max(0, int(context.current_tick) - int(combatant.last_damage_tick))
        combatant.ticks_since_last_event += 1
        combatant.ticks_since_last_move += 1
        combatant.ticks_since_last_attack += 1
        if combatant.current_target_id is not None and combatant.target_visible and combatant.ai_state in {
            "engaging",
            "attacking",
            "repositioning",
            "backpedaling",
        }:
            combatant.engaging_silent_ticks += 1
        if combatant.state == "active" and combatant.current_target_id is None:
            combatant.idle_ticks += 1

    def _clear_backpedal_state(self, combatant: CombatantRuntime) -> None:
        combatant.is_backpedaling = False
        combatant.backpedal_target_id = None
        combatant.backpedal_blocked = False
        combatant.backpedal_bonus_active = False
        combatant.backpedal_direction = None
        combatant.backpedal_forced_end_reason = None

    def _set_backpedal_state(
        self,
        *,
        context: SimulationContext,
        combatant: CombatantRuntime,
        target: CombatantRuntime,
        requested: bool,
        moved_away: bool,
        blocked: bool,
        actual_move_delta_cm: int,
    ) -> None:
        combatant.backpedal_forced_end_reason = None
        if not requested:
            self._clear_backpedal_state(combatant)
            return

        sync_backpedal_window(combatant=combatant, tick=int(context.current_tick))

        combatant.is_backpedaling = True
        combatant.backpedal_target_id = target.snapshot.combatant_id
        combatant.backpedal_blocked = bool(blocked or not moved_away)

        bonus_ok, forced = evaluate_backpedal_bonus(
            combatant=combatant,
            tick=int(context.current_tick),
            moved_away=moved_away,
            blocked=blocked,
            actual_move_delta_cm=int(actual_move_delta_cm),
        )
        combatant.backpedal_bonus_active = bool(bonus_ok)
        if not bonus_ok:
            combatant.backpedal_forced_end_reason = forced

        if bonus_ok:
            note_backpedal_bonus_tick(combatant=combatant, tick=int(context.current_tick))

        combatant.backpedal_direction = {
            "x": int(combatant.position_x_cm) - int(target.position_x_cm),
            "z": int(combatant.position_z_cm) - int(target.position_z_cm),
        }

    def _moved_away_from_target(
        self,
        *,
        old_x: int,
        old_z: int,
        new_x: int,
        new_z: int,
        target: CombatantRuntime,
    ) -> bool:
        old_distance = self._distance_between_points_cm(old_x, old_z, int(target.position_x_cm), int(target.position_z_cm))
        new_distance = self._distance_between_points_cm(new_x, new_z, int(target.position_x_cm), int(target.position_z_cm))
        return new_distance > old_distance

    def _distance_sq(self, source: CombatantRuntime, target: CombatantRuntime) -> int:
        dx = int(target.position_x_cm) - int(source.position_x_cm)
        dz = int(target.position_z_cm) - int(source.position_z_cm)
        return (dx * dx) + (dz * dz)

    def _distance_cm(self, source: CombatantRuntime, target: CombatantRuntime) -> int:
        from app.services.combat_v2.qualified_contract import active
        if active(source):
            from app.services.combat_v2.qualified_geometry import distance
            return distance(source.position_x_cm,source.position_z_cm,target.position_x_cm,target.position_z_cm)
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
        source.facing_deg = qg.facing(dx,dz)%360 if qualified(source) else int(round((math.degrees(math.atan2(dz, dx)) + 360.0) % 360.0))

    def _distance_between_points_cm(self, ax: int, az: int, bx: int, bz: int) -> int:
        from app.services.combat_v2.qualified_contract import active
        if active():
            from app.services.combat_v2.qualified_geometry import distance
            return distance(ax,az,bx,bz)
        dx = int(bx) - int(ax)
        dz = int(bz) - int(az)
        return int(round(math.sqrt(float(dx * dx + dz * dz))))

    def _serialize_combatant_state(
        self,
        combatant: CombatantRuntime,
        *, technical_failure: bool = False,
    ) -> dict[str, Any]:
        if technical_failure:
            from app.services.combat_v2.rational_runtime import technical_state
            return technical_state(combatant)
        result = {
            **({"anatomy_version": 2, "zone_order": list(combatant.snapshot.zone_order),
                "anatomical_attack_index": combatant.anatomical_attack_index}
               if combatant.snapshot.anatomy_version == 2 else {}),
            "combatant_id": combatant.snapshot.combatant_id,
            "hero_id": int(combatant.snapshot.hero_id),
            "team_id": combatant.snapshot.team_id,
            "hp": int(combatant.hp),
            "stamina": int(combatant.stamina),
            "state": combatant.state,
            "position_x_cm": int(combatant.position_x_cm),
            "position_z_cm": int(combatant.position_z_cm),
            "facing_deg": int(combatant.facing_deg),
            "guard_active": combatant.guard_active,
            "parry_start_tick": combatant.parry_start_tick,
            "parry_active_until_tick": combatant.parry_active_until_tick,
            "parry_recovery_until_tick": combatant.parry_recovery_until_tick,
            "parry_cooldown_until_tick": combatant.parry_cooldown_until_tick,
            "parry_target_id": combatant.parry_target_id,
            "parry_reaction_to_attack_seq": combatant.parry_reaction_to_attack_seq,
            "last_parry_outcome": combatant.last_parry_outcome,
            "initiative_target_id": combatant.initiative_target_id,
            "initiative_until_tick": combatant.initiative_until_tick,
            "initiative_reason": combatant.initiative_reason,
            "injury_movement_hold_tick": combatant.injury_movement_hold_tick,
            "last_hit_zone": combatant.last_hit_zone,
            "zone_trauma": dict(combatant.zone_trauma),
            "injuries": dict(combatant.injuries),
            "localized_effect_cooldowns": dict(sorted(combatant.localized_effect_cooldowns.items())),
            "chain_depth": combatant.chain_depth,
            "chain_window_until_tick": combatant.chain_window_until_tick,
            "chain_target_id": combatant.chain_target_id,
            "last_basic_attack_outcome": combatant.last_basic_attack_outcome,
            "guard_started_tick": combatant.guard_started_tick,
            "guard_until_tick": combatant.guard_until_tick,
            "guard_lockout_until_tick": combatant.guard_lockout_until_tick,
            "posture_current": combatant.posture_current,
            "posture_max": combatant.posture_max,
            "attack_phase": combatant.attack_phase,
            "attack_active_tick": combatant.attack_active_tick,
            "attack_recovery_until_tick": combatant.attack_recovery_until_tick,
            "is_downed": combatant.is_downed,
            "downed_until_tick": combatant.downed_until_tick,
            "knockdown_recovery_until_tick": combatant.knockdown_recovery_until_tick,
            "knockdown_immunity_until_tick": combatant.knockdown_immunity_until_tick,
            "last_knockdown_source_id": combatant.last_knockdown_source_id,
            "knockdown_get_up_started": combatant.knockdown_get_up_started,
            "hit_stagger_until_tick": combatant.hit_stagger_until_tick,
            "hit_reaction_immunity_until_tick": combatant.hit_reaction_immunity_until_tick,
            "current_target_id": combatant.current_target_id,
            "desired_x_cm": combatant.desired_x_cm,
            "desired_z_cm": combatant.desired_z_cm,
            "ai_state": combatant.ai_state,
            "target_visible": bool(combatant.target_visible),
            "visible_target_ids": list(combatant.visible_target_ids),
            "primary_target_id": combatant.primary_target_id,
            "current_search_waypoint_cm": combatant.current_search_waypoint_cm,
            "current_search_point_cm": combatant.current_search_point_cm,
            "search_point_id": combatant.search_point_id,
            "search_started_tick": combatant.search_started_tick,
            "search_arrived_tick": combatant.search_arrived_tick,
            "last_search_point_cm": combatant.last_search_point_cm,
            "last_known_target_position_cm": combatant.last_known_target_position_cm,
            "last_seen_target_tick": combatant.last_seen_target_tick,
            "is_backpedaling": bool(combatant.is_backpedaling),
            "backpedal_target_id": combatant.backpedal_target_id,
            "backpedal_started_tick": combatant.backpedal_started_tick,
            "backpedal_blocked": bool(combatant.backpedal_blocked),
            "backpedal_bonus_active": bool(combatant.backpedal_bonus_active),
            "backpedal_ticks_used_current_window": int(combatant.backpedal_ticks_used_current_window),
            "backpedal_window_started_tick": combatant.backpedal_window_started_tick,
            "backpedal_cooldown_until_tick": int(combatant.backpedal_cooldown_until_tick),
            "continuous_retreat_ticks": int(combatant.continuous_retreat_ticks),
            "reengage_count": int(combatant.reengage_count),
            "pressure_count": int(combatant.pressure_count),
            "backpedal_bonus_ticks_total": int(combatant.backpedal_bonus_ticks_total),
            "backpedal_budget_exhausted_count": int(combatant.backpedal_budget_exhausted_count),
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
            "melee_engage_distance_cm": int(MELEE_ENGAGE_DISTANCE_CM),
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
            "ticks_without_damage": int(combatant.ticks_without_damage),
            "last_damage_tick": combatant.last_damage_tick,
            "search_points_selected": int(combatant.search_points_selected),
            "search_points_reached": int(combatant.search_points_reached),
            "search_sequence_index": int(combatant.search_sequence_index),
            "recent_search_point_ids": list(combatant.recent_search_point_ids),
            "recent_search_points_cm": [dict(point) for point in combatant.recent_search_points_cm],
            "search_candidate_rejected": int(combatant.search_candidate_rejected),
            "search_path_failed": int(combatant.search_path_failed),
            "idle_ticks_without_reason": int(combatant.idle_ticks_without_reason),
            "blocked_attack_attempts": int(combatant.blocked_attack_attempts),
            "reposition_attempts": int(combatant.reposition_attempts),
            "idle_ticks": int(combatant.idle_ticks),
            "ticks_since_last_event": int(combatant.ticks_since_last_event),
            "ticks_since_last_move": int(combatant.ticks_since_last_move),
            "ticks_since_last_attack": int(combatant.ticks_since_last_attack),
            "engaging_silent_ticks": int(combatant.engaging_silent_ticks),
        }
        from app.services.combat_v2.vault_warden_kit_v2 import is_warden_r2
        if is_warden_r2(combatant.snapshot):
            result.update(warden_phase=combatant.warden_phase,
                warden_exposure_start_tick=combatant.warden_exposure_start_tick,
                warden_exposure_end_tick=combatant.warden_exposure_end_tick,
                warden_action_state=dict(combatant.warden_action_state),
                pending_basic_attack=combatant.pending_basic_attack,
                attack_started_tick=combatant.attack_started_tick)
        if combatant.active_traversal is not None:
            result["active_traversal"] = dict(combatant.active_traversal)
        if combatant.terminal_airborne is not None:
            result["terminal_airborne"] = dict(combatant.terminal_airborne)
        from app.services.combat_v2.rational_math import active
        if active(combatant):
            from app.services.combat_v2.rational_runtime import public_tree as encode_rational
            from app.services.combat_v2.precision_numeric import public_tree
            result['stamina'] = float(round(combatant.stamina,3))
            result = encode_rational(result)
            public_tree(result,'checkpoint')
        return result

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
        from app.services.combat_v2.traversal_runtime import terminal_airborne
        target.terminal_airborne = terminal_airborne(context,target)
        from app.services.combat_v2.vault_warden_kit_v2 import clear_terminal_state
        clear_terminal_state(target)
        exit_guard(context=context, actor=target, reason="death")
        target.pending_basic_attack = None
        target.attack_phase = "idle"
        target.state = "dead"
        target.is_downed = False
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
                **({"terminal_airborne": target.terminal_airborne} if target.terminal_airborne else {}),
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
        from app.services.combat_v2.traversal_runtime import terminal_airborne
        target.terminal_airborne = terminal_airborne(context,target)
        from app.services.combat_v2.vault_warden_kit_v2 import clear_terminal_state
        clear_terminal_state(target)
        exit_guard(context=context, actor=target, reason="death")
        target.pending_basic_attack = None
        target.attack_phase = "idle"
        target.state = "dead"
        target.is_downed = False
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
                **({"terminal_airborne": target.terminal_airborne} if target.terminal_airborne else {}),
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
    enable_decision_trace: bool = False,
    hp_link_fixture: HpLinkFixture | None = None,
    hp_link_event_capture: HpLinkEventCollector | None = None,
) -> SimulationResult:
    """Run the Combat V2 MVP kernel using a convenience function."""

    return CombatV2SimulationKernel(max_ticks=max_ticks).run_battle(
        initial_state,
        enable_decision_trace=enable_decision_trace,
        hp_link_fixture=hp_link_fixture,
        hp_link_event_capture=hp_link_event_capture,
    )


__all__ = [
    "CombatV2SimulationKernel",
    "DEFAULT_FIVE_V_FIVE_MAX_TICKS",
    "DEFAULT_ONE_V_ONE_MAX_TICKS",
    "SimulationResult",
    "default_max_ticks_for_initial_state",
    "run_battle",
]
