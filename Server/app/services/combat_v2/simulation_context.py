"""Mutable Combat V2 simulation state container."""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from typing import Any, Literal, TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.combat_v2.hp_link_events import HpLinkEventCollector
    from app.services.combat_v2.hp_link_runtime import HpLinkEncounterActorIdentity, HpLinkState

from app.schemas.combat_v2_events import BattleEvent
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.arena.arena_loader import load_arena_definition, validate_arena_identity
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.decision_trace import CombatV2DecisionTrace
from app.services.combat_v2.decision_trace import DecisionTraceRecorder
from app.services.combat_v2.event_emitter import BattleEventEmitter
from app.services.combat_v2.perception_runtime import PerceptionRuntime
from app.services.combat_v2.runtime_factory import CombatRuntimeFactory
from app.services.combat_v2.runtime_models import CombatantRuntime, TeamId


SimulationPhase = Literal["ENGAGEMENT", "MID_FIGHT", "FATIGUE", "ENDED"]
WinnerTeam = TeamId | Literal["draw"] | None


@dataclass(slots=True)
class SimulationContext:
    """Mutable deterministic state used by the Combat V2 kernel."""

    battle_uuid: str
    seed_fingerprint: str
    tick_rate: int
    current_tick: int
    current_phase: SimulationPhase
    rng: random.Random
    combatants_by_id: dict[str, CombatantRuntime]
    combatant_id_by_hero_id: dict[int, str]
    ordered_combatant_ids: list[str]
    events: list[BattleEvent] = field(default_factory=list)
    winner_team: WinnerTeam = None
    terminal: bool = False
    end_reason: str | None = None
    emitter: BattleEventEmitter | None = None
    arena_runtime: ArenaRuntime | None = None
    perception_runtime: PerceptionRuntime | None = None
    decision_trace_recorder: DecisionTraceRecorder | None = None
    global_ticks_without_visual_contact: int = 0
    team_damage_total: dict[str, int] = field(default_factory=lambda: {"a": 0, "b": 0})
    search_convergence_selection_count: int = 0
    first_contact_tick_recorded: int | None = None
    first_damage_tick_recorded: int | None = None
    combat_profile: str | None = None
    required_capabilities: tuple[str, ...] = ()
    trace_fixture_name: str | None = None
    precision_evidence: Any = None
    numeric_execution: str | None = None
    numeric_dependencies: dict = field(default_factory=dict)
    # Internal fixture input only; never sourced from InitialBattleState metadata.
    hp_link_state: HpLinkState | None = None
    # Explicit detached experiment; not part of local state or public replay.
    hp_link_event_capture: HpLinkEventCollector | None = None
    # Constructor-owned original provenance; never restored from subsystem payloads.
    hp_link_encounter_identity: tuple[HpLinkEncounterActorIdentity, ...] = field(default=(), repr=False)
    # Private optional observer, never an input or a replay event.
    observation: Any = field(default=None, repr=False, compare=False)
    dodge_ledger: Any = field(default=None, repr=False, compare=False)
    arena_tactics: Any = field(default=None, repr=False, compare=False)

    @classmethod
    def from_initial_state(
        cls,
        initial_state: InitialBattleState,
        *,
        enable_decision_trace: bool = False,
    ) -> "SimulationContext":
        """Build a fresh mutable context from an initial snapshot."""

        precision_evidence = None
        if initial_state.combat_profile in ('raid_full_hero_v2_precision_v1', 'raid_full_hero_v2_precision_v2'):
            from app.services.combat_v2.precision_profile import preflight
            from app.services.combat_v2.precision_evidence import ContactCollector
            if initial_state.combat_profile == "raid_full_hero_v2_precision_v2":
                from app.services.combat_v2.rational_profile import preflight
                from app.services.combat_v2.rational_evidence import ContactCollector
            from app.services.combat_v2.precision_numeric import public_integer, public_tree
            public_tree(initial_state.model_dump(mode='json'),'initial')
            for snapshot in initial_state.participants:
                preflight(snapshot)
            for team in ('a','b'):
                public_integer(sum(p.max_hp for p in initial_state.participants if p.team_id==team),'team.hp_capacity')
            precision_evidence = ContactCollector(initial_state.model_dump(mode='json'))
        loaded_arena = load_arena_definition(initial_state.arena_id)
        arena_definition = validate_arena_identity(
            arena_id=initial_state.arena_id,
            arena_version=initial_state.arena_version,
            arena_checksum=initial_state.arena_checksum,
            definition=loaded_arena,
        )
        arena_runtime = ArenaRuntime(arena_definition)
        from app.services.combat_v2.footprint_navigation import validate_spawn_footprints
        validate_spawn_footprints(arena_runtime, initial_state.participants)
        from app.services.combat_v2.hp_link_runtime import capture_hp_link_encounter_identity
        hp_link_encounter_identity = capture_hp_link_encounter_identity(initial_state.participants)
        combatants_by_id, ordered_combatant_ids = CombatRuntimeFactory.create_runtime_roster(initial_state)
        from app.services.combat_v2.qualified_contract import CAPABILITY as EXECUTION
        execution = EXECUTION if EXECUTION in initial_state.required_capabilities else None
        for runtime in combatants_by_id.values():
            runtime.numeric_execution = execution
        ordered_combatant_ids = sorted(
            ordered_combatant_ids,
            key=lambda cid: (
                -combatants_by_id[cid].snapshot.initiative,
                combatants_by_id[cid].snapshot.team_id,
                combatants_by_id[cid].snapshot.slot_index,
                cid,
            ),
        )
        events: list[BattleEvent] = []
        decision_trace_recorder = DecisionTraceRecorder() if bool(enable_decision_trace) else None
        emitter = BattleEventEmitter(
            event_schema_version=initial_state.event_schema_version,
            battle_uuid=initial_state.battle_uuid,
            tick_rate=initial_state.tick_rate,
            sink=events,
            decision_trace_recorder=decision_trace_recorder,
            combatants_by_id=combatants_by_id,
            precision_evidence=precision_evidence,
        )
        return cls(
            numeric_execution=execution,
            precision_evidence=precision_evidence,
            combat_profile=initial_state.combat_profile,
            required_capabilities=tuple(initial_state.required_capabilities),
            battle_uuid=initial_state.battle_uuid,
            seed_fingerprint=initial_state.seed_fingerprint,
            tick_rate=int(initial_state.tick_rate),
            current_tick=0,
            current_phase="ENGAGEMENT",
            rng=random.Random(_seed_to_int(initial_state.seed_fingerprint)),
            combatants_by_id=combatants_by_id,
            hp_link_encounter_identity=hp_link_encounter_identity,
            combatant_id_by_hero_id={
                int(runtime.snapshot.hero_id): runtime.snapshot.combatant_id
                for runtime in combatants_by_id.values()
            },
            ordered_combatant_ids=ordered_combatant_ids,
            events=events,
            emitter=emitter,
            arena_runtime=arena_runtime,
            perception_runtime=PerceptionRuntime(),
            decision_trace_recorder=decision_trace_recorder,
            trace_fixture_name=getattr(initial_state, "trace_fixture_name", None),
        )

    @property
    def decision_trace(self) -> CombatV2DecisionTrace | None:
        if self.decision_trace_recorder is None:
            return None
        return self.decision_trace_recorder.trace

    def record_decision_trace(
        self,
        *,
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
        if self.decision_trace_recorder is None:
            return
        self.decision_trace_recorder.record_manual(
            tick=int(self.current_tick),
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
            executed_actions=executed_actions,
            suppressed_actions=suppressed_actions,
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
            available_actions=available_actions,
            chosen_action=chosen_action,
            chosen_skill_id=chosen_skill_id,
            chosen_skill_name=chosen_skill_name,
            rejected_actions=rejected_actions,
            skill_candidates=skill_candidates,
            raw_payload=raw_payload,
        )

    def alive_combatants(self, team_id: TeamId | None = None) -> list[CombatantRuntime]:
        """Return alive combatants in deterministic runtime order."""

        alive: list[CombatantRuntime] = []
        for combatant_id in self.ordered_combatant_ids:
            runtime = self.combatants_by_id[combatant_id]
            if runtime.state == "dead" or runtime.hp <= 0:
                continue
            if team_id is not None and runtime.snapshot.team_id != team_id:
                continue
            alive.append(runtime)
        return alive

    def enemy_team_id(self, team_id: TeamId) -> TeamId:
        """Return the opposing team id."""

        return "b" if team_id == "a" else "a"

    def combatant_for_hero_id(self, hero_id: int | str | None) -> CombatantRuntime | None:
        """Resolve a hero id to the corresponding runtime combatant when present."""

        if hero_id in (None, ""):
            return None
        try:
            normalized_hero_id = int(str(hero_id).strip())
        except (TypeError, ValueError):
            return None
        combatant_id = self.combatant_id_by_hero_id.get(normalized_hero_id)
        if combatant_id is None:
            return None
        return self.combatants_by_id.get(combatant_id)

    def check_terminal_state(self) -> bool:
        """Update terminal state when one or both teams are eliminated."""

        alive_a = self.alive_combatants("a")
        alive_b = self.alive_combatants("b")
        if alive_a and alive_b:
            self.terminal = False
            self.winner_team = None
            self.end_reason = None
            return False

        self.terminal = True
        self.end_reason = self.end_reason or "elimination"
        if self.combat_profile in ("raid_full_hero_v2", "raid_full_hero_v2_precision_v1", "raid_full_hero_v2_precision_v2"):
            from app.services.combat_v2.raid_outcome import resolve_outcome
            self.winner_team = resolve_outcome(boss_alive=bool(alive_b),raiders_alive=bool(alive_a))
        elif alive_a and not alive_b:
            self.winner_team = "a"
        elif alive_b and not alive_a:
            self.winner_team = "b"
        else:
            self.winner_team = "draw"
        return True


def _seed_to_int(seed_fingerprint: str) -> int:
    digest = hashlib.sha256(str(seed_fingerprint).encode("utf-8")).digest()
    return int.from_bytes(digest[:16], byteorder="big", signed=False)


__all__ = ["SimulationContext", "SimulationPhase", "WinnerTeam"]
