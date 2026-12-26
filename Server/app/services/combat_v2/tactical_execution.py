"""T terminal boundary: immutable verified prefix, independent cancellation path."""
from dataclasses import asdict, dataclass
import json
from fractions import Fraction

from app.services.combat_v2.precision_numeric import canonical, checksum, integer, public_tree, PrecisionError
from app.services.combat_v2.tactical_recovery import VERSION, sha_text, read_record, terminal_payload
from app.services.combat_v2.rational_registry import POLICY, REGISTRY_CHECKSUM

# Internal recovery cadence, not simulation timing. Full prefix validation is
# intentionally periodic; a recovery checkpoint may lag the failure by 10 ticks.
RECOVERY_INTERVAL_TICKS = 10


@dataclass(frozen=True)
class VerifiedCheckpoint:
    record_json: str
    sha256: str

    def read(self):
        if sha_text(self.record_json) != self.sha256:
            raise PrecisionError("RECOVERY_PREFIX_INTEGRITY_FAILURE", "last validated checkpoint checksum")
        return json.loads(self.record_json)


def capture(kernel, context, initial):
    """Validation finishes before replacing the prior immutable recovery boundary."""
    from app.services.combat_v2.precision_runtime import validate_dynamic
    from app.services.combat_v2.qualified_geometry import point
    from app.schemas.combat_v2_events import BattleEvent
    from app.schemas.combat_v2_replay import ReplayCheckpoint
    from app.services.combat_v2.replay_versioning import validate_event_payload
    validate_dynamic(context)
    integer(context.current_tick, "checkpoint.tick")
    roster = {p.combatant_id for p in initial.participants}
    if (context.battle_uuid != initial.battle_uuid or set(context.combatants_by_id) != roster
            or set(context.ordered_combatant_ids) != roster or len(context.ordered_combatant_ids) != len(roster)):
        raise PrecisionError("RECOVERY_IDENTITY_FAILURE", "runtime roster/battle")
    for key, actor in context.combatants_by_id.items():
        if actor.snapshot.combatant_id != key or actor.snapshot not in initial.participants:
            raise PrecisionError("RECOVERY_IDENTITY_FAILURE", "actor source")
        if not 0 <= actor.hp <= actor.snapshot.max_hp:
            raise PrecisionError("INVALID_PHYSICAL_INPUT", "checkpoint HP")
        if actor.desired_x_cm is not None or actor.desired_z_cm is not None:
            point(actor.desired_x_cm, actor.desired_z_cm)
        for field in ("path_goal_cm", "current_search_waypoint_cm", "current_search_point_cm",
                      "last_search_point_cm", "last_known_target_position_cm", "retreat_safe_anchor"):
            value = getattr(actor, field)
            if value is not None:
                point(value.get("x"), value.get("z"))
        for value in actor.current_path_waypoints + actor.recent_search_points_cm:
            point(value.get("x"), value.get("z"))
        public_tree(actor.perception_state, "checkpoint.perception_cache")
        for field in ("current_target_id", "last_attacker_id", "last_target_id", "primary_target_id",
                      "backpedal_target_id", "counter_target_id", "parry_target_id", "last_knockdown_source_id"):
            if getattr(actor, field) is not None and getattr(actor, field) not in roster:
                raise PrecisionError("RECOVERY_IDENTITY_FAILURE", "runtime." + field)
        if set(actor.cast_target_ids + actor.visible_target_ids) - roster:
            raise PrecisionError("RECOVERY_IDENTITY_FAILURE", "target collections")
        for effect in actor.active_effects:
            if (effect.source_combatant_id not in roster or effect.target_combatant_id != key
                    or not isinstance(effect.effect_instance_id, str) or not effect.effect_instance_id):
                raise PrecisionError("RECOVERY_IDENTITY_FAILURE", "effect source/target")
            integer(effect.applied_at_tick, "effect.applied_at_tick")
            integer(effect.expires_at_tick, "effect.expires_at_tick")
            if effect.next_tick_at is not None:
                integer(effect.next_tick_at, "effect.next_tick_at")
    projectiles = []
    for projectile in kernel._active_projectiles:
        if (projectile.source_combatant_id not in roster or projectile.target_combatant_id not in roster
                or not isinstance(projectile.projectile_id, str) or not projectile.projectile_id):
            raise PrecisionError("RECOVERY_IDENTITY_FAILURE", "projectile identity")
        for prefix in ("spawn", "impact"):
            point(getattr(projectile, prefix + "_x_cm"), getattr(projectile, prefix + "_z_cm"))
        if projectile.target_x_cm is not None or projectile.target_z_cm is not None:
            point(projectile.target_x_cm, projectile.target_z_cm)
        for field in ("spawned_at_tick", "impact_tick", "speed_cm_per_tick"):
            integer(getattr(projectile, field), "projectile." + field)
        projectiles.append(asdict(projectile))
    events = []
    last_tick = 0
    for seq, event in enumerate(context.events):
        raw = event.model_dump(mode="json")
        BattleEvent.model_validate(raw)
        decision = validate_event_payload(raw["event_type"], raw["payload"])
        if (not decision.ok or event.seq != seq or event.battle_uuid != initial.battle_uuid
                or event.schema_version != initial.event_schema_version or event.tick < last_tick
                or event.tick > context.current_tick or event.event_type == "BATTLE_ENDED"
                or (event.actor_combatant_id is not None and event.actor_combatant_id not in roster)
                or set(event.target_ids) - roster):
            raise PrecisionError("RECOVERY_PREFIX_INTEGRITY_FAILURE", "event identity/order/schema")
        events.append(raw)
        last_tick = event.tick
    checkpoint = ReplayCheckpoint(
        schema_version=initial.checkpoint_schema_version, checkpoint_schema_version=initial.checkpoint_schema_version,
        battle_uuid=initial.battle_uuid, tick=context.current_tick, seq_after=len(events),
        combatant_states=[kernel._serialize_combatant_state(context.combatants_by_id[cid]) for cid in context.ordered_combatant_ids],
        arena_state=dict(arena_id=initial.arena_id, arena_version=initial.arena_version,
                         arena_checksum=initial.arena_checksum, mode=initial.mode,
                         phase=context.current_phase, tick_rate=initial.tick_rate, active_projectiles=projectiles),
        metadata=dict(checkpoint_kind="last_valid_recovery", final_state_available=False),
    ).model_dump(mode="json")
    data = dict(events=events, checkpoint=checkpoint)
    public_tree(data, "verified_checkpoint")
    text = canonical(data)
    return VerifiedCheckpoint(text, sha_text(text))


def cancelled(initial, source_sha256, safe, failure_tick, error):
    """No access to failed actors, emitter, decision trace or normal final serializer."""
    from app.schemas.combat_v2_events import BattleEvent
    from app.services.combat_v2.simulation_kernel import SimulationResult
    data = dict(events=[], checkpoint=None) if safe is None else safe.read()
    cp = data["checkpoint"]
    record = dict(battle_uuid=initial.battle_uuid, initial_json=canonical(initial.model_dump(mode="json")),
                  initial_sha256=checksum(initial.model_dump(mode="json")), source_sha256=source_sha256,
                  policy=POLICY, registry_sha256=REGISTRY_CHECKSUM, error=error,
                  failure_tick=failure_tick, safe_tick=cp["tick"] if cp else 0, safe_seq_after=len(data["events"]),
                  final_state_status="LAST_VALID_CHECKPOINT_ONLY" if cp else "UNAVAILABLE",
                  final_state_available=False, verified_prefix_only=True, **data)
    text = canonical(record)
    envelope = dict(version=VERSION, record_json=text, sha256=sha_text(text))
    read_record(envelope, initial)
    event = BattleEvent(schema_version=initial.event_schema_version, battle_uuid=initial.battle_uuid,
                        seq=len(data["events"]), tick=failure_tick, time_ms=round(Fraction(failure_tick * 1000, initial.tick_rate)),
                        phase="ENDED", event_type="BATTLE_ENDED", importance=100,
                        payload=terminal_payload(envelope, record), cinematic_tags=["technical_failure"])
    return SimulationResult(battle_uuid=initial.battle_uuid, winner_team=None, end_reason="technical_failure",
                            total_ticks=failure_tick, total_events=len(data["events"]) + 1, phase="ENDED",
                            ordered_combatant_ids=[p.combatant_id for p in initial.participants],
                            final_combatant_states=[], surviving_combatant_ids={}, terminal_recovery=envelope,
                            events=[BattleEvent.model_validate(e) for e in data["events"]] + [event])


def run(kernel, initial_state, enable_decision_trace):
    from contextlib import ExitStack
    from app.services.combat_v2.causal_contract import active as causal_active
    from app.services.combat_v2.causal_trace import ProducerTrace, execution as causal_execution
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.simulation_context import SimulationContext
    from app.services.combat_v2.simulation_kernel import initialize_zone_memberships, initialize_hazard_schedules
    from app.services.combat_v2.raid_outcome import resolve_outcome
    from app.services.combat_v2.rational_evidence import source_identity
    from app.services.combat_v2.tactical_contract import execution
    # Admission must supply a real, valid frozen identity. model_copy is not validation.
    initial = InitialBattleState.model_validate(initial_state.model_dump(mode="json"))
    public_tree(initial.model_dump(mode="json"), "trusted_initial")
    source_sha = source_identity(True)["checksum"]
    kernel._active_projectiles = []
    kernel.last_precision_evidence = None
    kernel.last_numeric_failure = None
    kernel.last_terminal_failure = None
    kernel.last_causal_graph = None
    kernel.last_causal_receipt = None
    safe = None
    failure_tick = 0
    context = None
    with execution(True), ExitStack() as causal_scope:
        try:
            # Pydantic frozen models can still contain mutable nested dicts.
            # Runtime must never share those objects with trusted recovery input.
            runtime_initial = InitialBattleState.model_validate_json(initial.model_dump_json())
            context = SimulationContext.from_initial_state(runtime_initial, enable_decision_trace=enable_decision_trace)
            if causal_active(initial):
                from app.services.combat_v2.causal_compact import CAPABILITY as SCALABLE
                from app.services.combat_v2.causal_scaled_trace import ScaledProducerTrace
                trace_type = ScaledProducerTrace if SCALABLE in initial.required_capabilities else ProducerTrace
                trace = trace_type(initial.model_dump(mode="json"), source_sha, kernel=kernel, decision_trace=enable_decision_trace)
                trace.bind(context)
                context.precision_evidence.producer_trace = trace
                causal_scope.enter_context(causal_execution(trace))
            safe = capture(kernel, context, initial)
            kernel._emit_battle_started(context, initial)
            kernel._emit_spawn_events(context)
            initialize_zone_memberships(context)
            initialize_hazard_schedules(context)
            kernel._emit_effective_combat_stats_if_requested(context, initial)
            safe = capture(kernel, context, initial)
            if not context.check_terminal_state():
                while context.current_tick < kernel.max_ticks:
                    failure_tick = integer(context.current_tick, "failure.tick")
                    from app.services.combat_v2.precision_runtime import validate_dynamic
                    validate_dynamic(context)
                    kernel._process_tick(context)
                    if context.current_tick % RECOVERY_INTERVAL_TICKS == 0:
                        safe = capture(kernel, context, initial)
                    if context.check_terminal_state():
                        break
                    context.current_tick += 1
            if not context.terminal:
                context.terminal = True
                context.end_reason = "time_limit"
                context.winner_team = resolve_outcome(boss_alive=bool(context.alive_combatants("b")),
                                                      raiders_alive=bool(context.alive_combatants("a")), timed_out=True)
            failure_tick = integer(context.current_tick, "terminal.tick")
            safe = capture(kernel, context, initial)
            context.current_phase = "ENDED"
            kernel._emit_battle_ended(context)
            if context.decision_trace is not None:
                context.decision_trace.winner_team = context.winner_team or "draw"
            result = kernel._build_result(context)
            # Validate serialization while cancellation still has its independent path.
            public_tree(result.model_dump(mode="json", exclude={"decision_trace"}), "terminal.result")
            if causal_active(initial):
                kernel.last_causal_graph = trace.seal([e.model_dump(mode="json") for e in context.events], result.end_reason)
                kernel.last_causal_receipt = trace.receipt
            kernel.last_precision_evidence = context.precision_evidence
            return result
        except Exception as exc:
            error = dict(code=getattr(exc, "code", "NUMERIC_RUNTIME_FAILURE"), detail=str(exc) or type(exc).__name__)
            kernel.last_numeric_failure = error
            # Keep original failure even if trusted evidence itself proves unavailable/corrupt.
            try:
                return cancelled(initial, source_sha, safe, failure_tick, error)
            except Exception as terminal_exc:
                kernel.last_terminal_failure = dict(code=getattr(terminal_exc, "code", "TERMINAL_RECOVERY_FAILURE"), detail=str(terminal_exc))
                raise PrecisionError("TERMINAL_RECOVERY_FAILURE", canonical(dict(original=error, terminal=kernel.last_terminal_failure))) from terminal_exc
