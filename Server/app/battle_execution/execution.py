"""Pure child-process execution, exact prefix replay and authenticated artifacts.

The HMAC authenticates a current internal attempt, not universal combat proof.
Private producer evidence still passes the existing independent validator.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import time
import zlib

from .contract import ExecutionError, canonical_bytes, checksum, source_identity, validate_contract
from .execution_timing import span

ARTIFACT_VERSION = "execution_artifact_v2"
LEGACY_ARTIFACT_VERSION = "execution_artifact_v1"
MAX_ARTIFACT_BYTES = 256 * 1024 * 1024


class InfrastructureAbort(BaseException):
    """Must escape the kernel's combat-failure handler without a game outcome."""


def validate_prefix(initial, events):
    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    reject_experimental_result(events)
    from app.schemas.combat_v2_events import BattleEvent
    roster = {p.combatant_id for p in initial.participants}
    previous_tick = -1
    for seq, raw in enumerate(events):
        event = BattleEvent.model_validate(raw)
        if (event.battle_uuid != initial.battle_uuid or event.seq != seq
                or event.tick < previous_tick or event.schema_version != initial.event_schema_version
                or (event.actor_combatant_id is not None and event.actor_combatant_id not in roster)
                or set(event.target_ids) - roster):
            raise ExecutionError("EXECUTION_PREFIX_MISMATCH", "event identity/order/actor")
        previous_tick = event.tick


def execute(payload, *, secret: str, prior_prefix=None, on_prefix=None, prefix_interval_ticks=10,
            observer=None):
    """Run from initial state; checkpoints are never resumed.

    observer is an internal diagnostic hook, never part of the player API.
    Its overhead must be disclosed when used for profiling/fault injection.
    """
    with span("execution_dependencies"):
        from app.schemas.combat_v2_replay import InitialBattleState
        from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
        from app.services.combat_v2.tactical_contract import active as tactical
    with span("execution_input_validation"):
        validate_contract(payload)
        initial = InitialBattleState.model_validate(payload["initial_state"])
        prior = prior_prefix or []
        validate_prefix(initial, prior)
    if type(prefix_interval_ticks) is not int or prefix_interval_ticks <= 0:
        raise ExecutionError("INVALID_EXECUTION_POLICY", "prefix interval")
    last_persisted = len(prior)
    prefix_verified = not prior
    timings = {}

    kernel = CombatV2SimulationKernel(max_ticks=payload["parameters"]["max_ticks"])
    # Re-execution from the signed initial state deterministically rebuilds
    # per-battle memory before prefix verification. Never consult a live flag.
    if "arena_policy" in payload:
        kernel.arena_policy = payload["arena_policy"]
    if "duel_learning" in payload:
        kernel.dodge_support = {int(hid):cells for hid,cells in
            payload["duel_learning"].get("legacy_cells",{}).items()}
        kernel.dodge_policies = {int(hid):row["artifact"] for hid,row in
            payload["duel_learning"]["actors"].items() if row["artifact"] is not None}
    pinned = any("profile_pin" in s for s in payload.get("physical_sources", ()))
    if pinned:
        from app.services.combat_v2.observation import CombatObservation
        kernel.observation = CombatObservation()
    process_tick = kernel._process_tick

    def observed_tick(context):
            nonlocal last_persisted, prefix_verified
            process_tick(context)
            if observer:
                observer("tick", context.current_tick)
            if context.current_tick % prefix_interval_ticks:
                return
            # Same validator used by the existing recovery contract. This only
            # observes state after the complete tick and performs no RNG/query.
            if tactical(initial):
                from app.services.combat_v2.tactical_execution import capture
                capture(kernel, context, initial)
            events = [e.model_dump(mode="json") for e in context.events]
            validate_prefix(initial, events)
            if not prefix_verified and len(events) >= len(prior):
                if events[:len(prior)] != prior:
                    raise InfrastructureAbort("EXECUTION_PREFIX_MISMATCH")
                prefix_verified = True
            if prefix_verified and len(events) > last_persisted and on_prefix:
                try:
                    on_prefix(events)
                except Exception as exc:
                    raise InfrastructureAbort(getattr(exc, "code", "PREFIX_PERSISTENCE_UNAVAILABLE")) from exc
                last_persisted = len(events)

    # The actual producer remains the canonical kernel. A per-instance observer
    # runs strictly after its tick; no global patch, subclass or scheduling change.
    # Exact direct/observed graph parity is a required integration gate.
    kernel._process_tick = observed_tick
    start_cpu, start_wall = time.process_time(), time.perf_counter()
    try:
        with span("execution_kernel"):
            result = kernel.run_battle(initial, enable_decision_trace=payload["parameters"]["enable_decision_trace"])
    finally:
        # The observer closes over this kernel. Remove the instance override on
        # both success and failure so its graph need not wait for cyclic GC
        # while staging decodes another copy. Restoring a saved bound method on
        # the instance would create another self-cycle; use class lookup again.
        del kernel._process_tick
    timings["combat"] = {"cpu": time.process_time() - start_cpu, "wall": time.perf_counter() - start_wall}
    # The kernel's optional trace is an arbitrary Python type. Keep its exact
    # canonical developer export private, covered by the attempt HMAC, rather
    # than asking Pydantic to serialize it or changing the kernel result model.
    with span("execution_result_serialization"):
        from app.services.combat_v2.hp_link_runtime import reject_experimental_result
        reject_experimental_result(result)
        raw_result = result.model_dump(mode="json", exclude={"decision_trace"})
        raw_result["decision_trace"] = None
        from app.services.combat_v2.causal_trace import exact
        # v2 uses the existing lossless private numeric tags (including Fraction
        # and the exact binary64 value), never a lossy public float conversion.
        decision_trace = exact(result.decision_trace.to_dict()) if result.decision_trace is not None else None
        if raw_result["events"][:len(prior)] != prior:
            raise ExecutionError("EXECUTION_PREFIX_MISMATCH", "terminal result disagrees with durable prefix")
    with span("execution_source_verification"):
        if payload["source_identity"] != source_identity():
            raise ExecutionError("EXECUTION_SOURCE_MISMATCH", "deployment changed during execution")
    graph = kernel.last_causal_graph
    receipt = kernel.last_causal_receipt
    audit = kernel.last_precision_evidence.audit() if kernel.last_precision_evidence else None
    start_cpu, start_wall = time.process_time(), time.perf_counter()
    with span("execution_artifact_encoding"):
        graph_bytes = canonical_bytes(graph) if graph is not None else None
        if graph_bytes is not None and len(graph_bytes) > MAX_ARTIFACT_BYTES:
            raise ExecutionError("EXECUTION_ARTIFACT_BUDGET", "private graph transport")
        body = {"version": ARTIFACT_VERSION, "input_checksum": checksum(payload),
                "source_sha256": payload["source_identity"]["sha256"], "simulation_result": raw_result,
                "private_graph": base64.b64encode(gzip.compress(graph_bytes, mtime=0)).decode("ascii") if graph_bytes else None,
                "producer_receipt": vars(receipt) if receipt is not None else None, "precision_audit": audit,
                "decision_trace": decision_trace}
        if pinned:
            body["observation"] = kernel.observation.export()
        if "duel_learning" in payload:
            body["dodge_counters"] = kernel.dodge_counters
        artifact = {"body": body, "signature": hmac.new(secret.encode("ascii"), canonical_bytes(body), hashlib.sha256).hexdigest()}
    timings["artifact_encoding"] = {"cpu": time.process_time() - start_cpu, "wall": time.perf_counter() - start_wall}
    if observer:
        observer("result_generated", None)
    return artifact, {"phases": timings, "events": result.total_events, "ticks": result.total_ticks,
                      "graph_records": len(graph["nodes"]) if graph else 0,
                      "ordered_query_uses": getattr(getattr(kernel.last_precision_evidence, "producer_trace", None), "query_count", 0),
                      "prefix_verified": True, "whole_combat_proven": False}


def decode_private_graph(encoded):
    if encoded is None:
        return None
    if not isinstance(encoded, str) or len(encoded) > MAX_ARTIFACT_BYTES * 2:
        raise ExecutionError("EXECUTION_ARTIFACT_BUDGET", "encoded graph")
    try:
        compressed = base64.b64decode(encoded, validate=True)
        reader = zlib.decompressobj(31)
        raw = reader.decompress(compressed, MAX_ARTIFACT_BYTES + 1)
        if len(raw) > MAX_ARTIFACT_BYTES or reader.unconsumed_tail or not reader.eof or reader.unused_data:
            raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "compressed limit/truncation/trailing bytes")
        return json.loads(raw)
    except (ValueError, zlib.error, UnicodeError, RecursionError) as exc:
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "private graph encoding") from exc


def validate_artifact(payload, artifact, secret):
    with span("artifact_validation"):
        return _validate_artifact(payload, artifact, secret)


def _validate_artifact(payload, artifact, secret):
    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    if isinstance(artifact, dict) and isinstance(artifact.get("body"), dict):
        reject_experimental_result(artifact["body"].get("simulation_result"))
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.simulation_kernel import SimulationResult
    from app.services.combat_v2.causal_contract import active as causal
    validate_contract(payload)
    if not isinstance(artifact, dict) or set(artifact) != {"body", "signature"}:
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "envelope")
    body = artifact["body"]
    fields = {"version", "input_checksum", "source_sha256", "simulation_result", "private_graph", "producer_receipt", "precision_audit"}
    if "duel_learning" in payload:
        fields.add("dodge_counters")
        counters = body.get("dodge_counters") if isinstance(body,dict) else None
        required = {hid: row["artifact"]["checksum"] for hid,row in payload["duel_learning"]["actors"].items()
                    if row["artifact"] is not None}
        if (not isinstance(counters, dict) or set(counters)!=set(required)
                or any(not isinstance(e,dict) or e.get("policy_checksum")!=required[hid]
                       or type(e.get("invoked")) is not bool
                       or any(type(e.get(k)) is not int or e[k]<0 for k in ("opportunities","attempts","confirmed","unknown"))
                       or e["confirmed"]>e["attempts"] for hid,e in counters.items())):
            raise ExecutionError("INVALID_EXECUTION_ARTIFACT","learned decision evidence")
    if isinstance(body, dict) and body.get("version") == ARTIFACT_VERSION:
        fields.add("decision_trace")
    if any("profile_pin" in s for s in payload.get("physical_sources", ())):
        from app.services.combat_v2.observation import OBSERVATION_SCHEMA, MAX_BYTES, MAX_RECORDS
        fields.add("observation")
        observation = body.get("observation") if isinstance(body, dict) else None
        if (not isinstance(observation, dict) or observation.get("schema") != OBSERVATION_SCHEMA
                or observation.get("battle_uuid") != payload["battle_uuid"]
                or not isinstance(observation.get("records"), list) or len(observation["records"]) > MAX_RECORDS
                or type(observation.get("truncated")) is not bool or len(canonical_bytes(observation)) > MAX_BYTES):
            raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "private observation")
    if not isinstance(body, dict) or set(body) != fields:
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "body fields")
    raw = canonical_bytes(body)
    if len(raw) > MAX_ARTIFACT_BYTES:
        raise ExecutionError("EXECUTION_ARTIFACT_BUDGET", "artifact body")
    expected = hmac.new(secret.encode("ascii"), raw, hashlib.sha256).hexdigest()
    if not isinstance(artifact["signature"], str) or not hmac.compare_digest(expected, artifact["signature"]):
        raise ExecutionError("UNAUTHENTICATED_EXECUTION_ARTIFACT", "attempt credential")
    if (body["version"] not in (ARTIFACT_VERSION, LEGACY_ARTIFACT_VERSION) or body["input_checksum"] != checksum(payload)
            or body["source_sha256"] != payload["source_identity"]["sha256"]):
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "frozen identity")
    initial = InitialBattleState.model_validate(payload["initial_state"])
    result = SimulationResult.model_validate(body["simulation_result"])
    validate_prefix(initial, body["simulation_result"]["events"])
    if result.battle_uuid != initial.battle_uuid or result.total_events != len(result.events):
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "result identity/count")
    if (not result.events or result.phase != "ENDED" or result.events[-1].event_type != "BATTLE_ENDED"
            or result.events[-1].tick != result.total_ticks
            or result.events[-1].payload.get("winner_team") != result.winner_team
            or result.events[-1].payload.get("end_reason") != result.end_reason
            or any(event.event_type == "BATTLE_ENDED" for event in result.events[:-1])):
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "terminal event/result disagreement")
    if result.total_ticks > payload["parameters"]["max_ticks"]:
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "execution tick limit")
    _validate_decision_trace(payload, body, initial, result)
    graph = decode_private_graph(body["private_graph"])
    if causal(initial) and result.end_reason != "technical_failure":
        from app.services.combat_v2.causal_trace import ProducerReceipt
        from app.services.combat_v2.causal_validator import validate
        if graph is None or not isinstance(body["producer_receipt"], dict):
            raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "producer graph/receipt required")
        try:
            receipt = ProducerReceipt(**body["producer_receipt"])
            validate(graph, initial=payload["initial_state"], events=body["simulation_result"]["events"],
                     receipt=receipt, trusted_source_checksum=payload["source_identity"]["kernel_sha256"])
        except (TypeError, ValueError) as exc:
            raise ExecutionError("INVALID_EXECUTION_ARTIFACT", str(exc)) from exc
    elif graph is not None or body["producer_receipt"] is not None:
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "unexpected private producer evidence")
    if result.end_reason == "technical_failure" and (result.winner_team is not None or result.final_combatant_states):
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "technical failure has no final state")
    return result


def _validate_decision_trace(payload, body, initial, result):
    """Check authenticated diagnostic transport, not universal AI proof.

    The exact trace stays in private durable artifact bytes. Public persistence
    consumes the unchanged SimulationResult without an arbitrary trace object.
    Older v1 artifacts remain readable only for trace-disabled inputs under
    their exact source/input contract; no frozen job is silently upgraded.
    """
    from app.services.combat_v2.decision_trace import CombatV2DecisionTraceRow
    from app.services.combat_v2.causal_validator import number_tree
    requested = payload["parameters"]["enable_decision_trace"]
    if result.decision_trace is not None:
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "trace must use private field")
    if body["version"] == LEGACY_ARTIFACT_VERSION:
        if requested:
            raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "v1 cannot carry requested trace")
        return
    trace = body["decision_trace"]
    if trace is None:
        # Existing technical recovery deliberately drops unfinished diagnostics.
        if requested and result.end_reason != "technical_failure":
            raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "requested trace missing")
        return
    if not requested or type(trace) is not dict or set(trace) != {"summary", "rows"}:
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "unexpected trace envelope")
    try:
        number_tree(trace)
    except ValueError as exc:
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "trace numeric encoding") from exc
    rows, summary = trace["rows"], trace["summary"]
    if type(rows) is not list or type(summary) is not dict:
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "trace rows/summary")
    roster = {p.combatant_id for p in initial.participants} | {""}
    fields = set(CombatV2DecisionTraceRow.__dataclass_fields__)
    previous_tick = -1
    for row in rows:
        if (type(row) is not dict or set(row) != fields or type(row["tick"]) is not int
                or not previous_tick <= row["tick"] <= result.total_ticks
                or type(row["actor"]) is not str or row["actor"] not in roster):
            raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "trace row identity/order")
        previous_tick = row["tick"]
    if (type(summary.get("total_rows")) is not int or summary["total_rows"] != len(rows)
            or type(summary.get("total_ticks")) is not int
            or summary["total_ticks"] != max((row["tick"] for row in rows), default=0)
            or summary.get("winner_team") != result.winner_team
            or summary.get("end_reason") != result.end_reason
            or type(summary.get("trace_max_ticks")) is not int
            or summary["trace_max_ticks"] != payload["parameters"]["max_ticks"]):
        raise ExecutionError("INVALID_EXECUTION_ARTIFACT", "trace summary/result disagreement")
