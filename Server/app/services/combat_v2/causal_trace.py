"""Battle-owned, append-only producer observations; never reconstructed from replay.

The context variable carries only the current battle's tracer and is reset in a
finally block. Stored nodes are immutable canonical bytes, with shared backward
references. A receipt is a server-process provenance boundary, NOT a signature.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, fields, is_dataclass
from decimal import Decimal
from enum import Enum
from fractions import Fraction
from functools import wraps
import inspect
import json
import math

from app.services.combat_v2.causal_contract import CAPABILITY, GRAPH_VERSION
from app.services.combat_v2.precision_numeric import canonical, checksum, PrecisionError

_current = ContextVar("combat_causal_execution", default=None)
MAX_NODES = 250_000
MAX_BYTES = 128 * 1024 * 1024
MAX_CALL_DEPTH = 64


def current():
    return _current.get()


@dataclass(frozen=True)
class ProducerReceipt:
    """Keep within trusted execution/storage; never accept this from a client."""
    graph_checksum: str
    initial_checksum: str
    source_checksum: str
    events_checksum: str
    end_reason: str


def exact(value):
    """Lossless private scalar encoding, including the actual binary64 value."""
    if value is None or type(value) in (str, bool):
        return value
    if isinstance(value, Enum):
        return exact(value.value)
    if type(value) is int:
        if value.bit_length() > 4096:
            raise PrecisionError("UNSUPPORTED_CAUSAL_NUMERIC_DOMAIN", "integer bits")
        return value if abs(value) <= 2**53-1 else {"integer": str(value)}
    if isinstance(value, (Fraction, float, Decimal)):
        if isinstance(value, float) and not math.isfinite(value):
            raise PrecisionError("INVALID_CAUSAL_NUMERIC_VALUE", "nonfinite binary64")
        if isinstance(value, Decimal) and not value.is_finite():
            raise PrecisionError("INVALID_CAUSAL_NUMERIC_VALUE", "nonfinite decimal")
        q = Fraction(value)
        if max(q.numerator.bit_length(), q.denominator.bit_length()) > 4096:
            raise PrecisionError("UNSUPPORTED_CAUSAL_NUMERIC_DOMAIN", "rational bits")
        return {"number_kind": "binary64" if isinstance(value, float) else "decimal" if isinstance(value, Decimal) else "rational",
                "numerator": str(q.numerator), "denominator": str(q.denominator)}
    if isinstance(value, dict):
        if all(type(k) is str for k in value):
            return {k: exact(v) for k, v in value.items()}
        return {"mapping": [[exact(k), exact(v)] for k, v in value.items()]}
    if isinstance(value, (list, tuple)):
        return [exact(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return {"set": sorted((exact(v) for v in value), key=canonical)}
    if is_dataclass(value):
        return {f.name: exact(getattr(value, f.name)) for f in fields(value)}
    if hasattr(value, "model_dump"):
        return exact(value.model_dump(mode="python"))
    raise PrecisionError("UNSUPPORTED_CAUSAL_VALUE", type(value).__qualname__)


class ProducerTrace:
    def __init__(self, initial, source_checksum, *, kernel=None, decision_trace=False, max_nodes=MAX_NODES, max_bytes=MAX_BYTES):
        from app.services.combat_v2.causal_registry import REGISTRY_CHECKSUM
        self.initial = json.loads(canonical(initial))
        self.source_checksum = source_checksum
        self.context = None
        self.nodes = []
        self.bytes = 0
        self.max_nodes, self.max_bytes = min(max_nodes, MAX_NODES), min(max_bytes, MAX_BYTES)
        self.stack = []
        self.states = {}
        self.scalar_states = {}
        self.state_refs = {}
        self.blobs = {}
        self.frozen_objects = []
        self.query_cache = {}
        from app.services.combat_v2.efficient_producer_contract import active
        self._query_identities = None
        if active(self.initial):
            from app.services.combat_v2.causal_query_identity import QueryIdentities
            self._query_identities = QueryIdentities((checksum(self.initial), self.source_checksum))
        self.query_sequence = []
        self.query_count = 0
        self.pending = {}
        self.contacts = {}
        self.event_prefix = checksum([])
        self.events_count = 0
        self.receipt = None
        self.entrypoint = (type(kernel).__module__ + "." + type(kernel).__qualname__) if kernel is not None else "constructed_context"
        self.parameters = dict(max_ticks=kernel.max_ticks if kernel is not None else None, decision_trace=bool(decision_trace),
                               max_nodes=self.max_nodes, max_bytes=self.max_bytes)
        self.add("root", "frozen_initial", {"initial": exact(initial), "source_checksum": source_checksum,
                 "registry_checksum": REGISTRY_CHECKSUM, "entrypoint": self.entrypoint, "parameters": self.parameters})

    def add(self, kind, operation, payload, parents=()):
        if self.receipt is not None:
            raise PrecisionError("CAUSAL_EXECUTION_CLOSED", operation)
        index = len(self.nodes)
        if index >= self.max_nodes:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", "node count")
        refs = list(dict.fromkeys(([index - 1] if index else []) + list(parents)))
        if any(type(p) is not int or not 0 <= p < index for p in refs):
            raise PrecisionError("INVALID_CAUSAL_EDGE", operation)
        row = dict(id=index, battle_uuid=self.initial["battle_uuid"],
                   tick=self.context.current_tick if self.context is not None else 0,
                   seq_after=self.events_count, kind=kind, operation=operation, parents=refs, payload=payload)
        encoded = canonical({**row, "checksum": checksum(row)})
        if self.bytes + len(encoded.encode()) > self.max_bytes:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", f"canonical bytes at {operation}; nodes={index}")
        self.nodes.append(encoded)
        self.bytes += len(encoded.encode())
        return index

    def actor(self, actor):
        cid = actor.snapshot.combatant_id
        if cid not in {p["combatant_id"] for p in self.initial["participants"]}:
            raise PrecisionError("CAUSAL_FOREIGN_ACTOR", cid)
        old = self.states.get(cid, {})
        scalars = self.scalar_states.setdefault(cid, {})
        delta = {}
        for field in fields(actor):
            key = field.name
            if key == "snapshot":
                continue
            value = getattr(actor, key)
            if value is None or type(value) in (str, bool, int, float, Fraction, Decimal):
                previous = scalars.get(key)
                if previous is not None and previous[0] is type(value) and previous[1] == value:
                    continue
                encoded = exact(value)
                scalars[key] = (type(value), value)
            else:
                encoded = exact(value)
            if key not in old or encoded != old[key]:
                delta[key] = encoded
        if delta:
            previous = self.state_refs.get(cid)
            ref = self.add("state", "actor_revision", dict(actor=cid, previous=previous, changes=delta),
                           [previous] if previous is not None else ())
            self.state_refs[cid] = ref
            self.states[cid] = {**old, **delta}
        return {"actor": cid, "revision": self.state_refs[cid]}

    def encode(self, value):
        from app.services.combat_v2.runtime_models import CombatantRuntime
        from app.services.combat_v2.simulation_context import SimulationContext
        if isinstance(value, CombatantRuntime):
            return self.actor(value)
        if isinstance(value, SimulationContext):
            if self.context is not value:
                raise PrecisionError("CAUSAL_FOREIGN_BATTLE", "context")
            return {"context": value.battle_uuid, "tick": value.current_tick,
                    "phase": value.current_phase, "actors": [self.actor(value.combatants_by_id[c]) for c in value.ordered_combatant_ids],
                    "perception": self.blob(exact(vars(value.perception_runtime))) if value.perception_runtime else None,
                    "team_damage": exact(value.team_damage_total), "no_contact_ticks": value.global_ticks_without_visual_contact}
        if hasattr(value, "model_dump"):
            # Frozen source objects are referenced by content, never by an address.
            # Keep the live object solely to detect illegal mutation before sealing.
            for obj, reference, encoded in self.frozen_objects:
                if obj is value:
                    return reference
            encoded = exact(value.model_dump(mode="python"))
            reference = self.blob(encoded)
            self.frozen_objects.append((value, reference, encoded))
            return reference
        if isinstance(value, dict):
            if all(type(k) is str for k in value):
                return {k: self.encode(v) for k, v in value.items()}
            return {"mapping": [[self.encode(k), self.encode(v)] for k,v in value.items()]}
        if isinstance(value, (list, tuple)):
            return [self.encode(v) for v in value]
        # Result dataclasses can contain runtime actors. Keep their state revisions.
        if is_dataclass(value):
            return {f.name: self.encode(getattr(value, f.name)) for f in fields(value)}
        return exact(value)

    def blob(self, value):
        sha = checksum(value)
        if sha not in self.blobs:
            self.blobs[sha] = self.add("blob", "immutable_value", {"sha256": sha, "value": value})
        return {"value_ref": self.blobs[sha], "sha256": sha}

    def bind(self, context):
        self.context = context
        self.add("initialization", "runtime_roster", {"actors": [self.actor(context.combatants_by_id[c])
                 for c in context.ordered_combatant_ids]})

    def begin(self, operation, arguments):
        self.flush_queries()
        if len(self.stack) >= MAX_CALL_DEPTH:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", "call depth")
        inputs = {k: self.encode(v) for k, v in arguments.items() if k not in ("self", "cls")}
        ref = self.add("call", operation, {"inputs": inputs, "caller": self.stack[-1] if self.stack else None}, self.stack[-1:])
        self.stack.append(ref)
        return ref

    def finish(self, operation, call, result, arguments):
        self.flush_queries()
        # Capture argument mutations as well as outputs, before the consumer runs.
        state = {k: self.encode(v) for k, v in arguments.items() if k not in ("self", "cls", "context")}
        self.add("return", operation, {"call": call, "outputs": self.encode(result), "arguments_after": state}, [call])
        if self.stack.pop() != call:
            raise PrecisionError("INVALID_CAUSAL_ORDER", operation)

    def event(self, event):
        self.flush_queries()
        raw = event.model_dump(mode="json")
        if raw["battle_uuid"] != self.initial["battle_uuid"] or raw["seq"] != self.events_count:
            raise PrecisionError("INVALID_CAUSAL_EVENT", "identity/order")
        self.event_prefix = checksum([self.event_prefix, raw])
        ref = self.add("event", "event_emitter.emit", {"event": exact(raw), "prefix_checksum": self.event_prefix}, self.stack[-1:])
        self.events_count += 1
        return ref

    def contact(self, row):
        self.flush_queries()
        frozen = {p["combatant_id"]:p for p in self.initial["participants"]}
        if any(a.snapshot.model_dump(mode="json") != frozen[c] for c,a in self.context.combatants_by_id.items()):
            raise PrecisionError("CAUSAL_FROZEN_SOURCE_MUTATED", "contact actor snapshot")
        actors = {key: self.actor(self.context.combatants_by_id[row[key]]) for key in ("source", "target") if row[key] is not None}
        ref = self.add("contact", "preclamp_capture", {"contact": dict(row), "calls": list(self.stack), "actors": actors}, self.stack[-1:])
        self.pending[row["target"]] = ref

    def join_contact(self, row, event_ref):
        pre = self.pending.pop(row["target"])
        ref = self.add("contact_event", "contact_event_join", {"contact": dict(row), "preclamp": pre,
                       "event": event_ref, "prefix_checksum": self.event_prefix}, [pre, event_ref])
        self.contacts[row["seq"]] = {"contact": ref, "anatomy": None}

    def anatomy(self, row):
        ref = self.add("anatomy", "anatomy_capture", {"anatomy": dict(row)}, [self.contacts[row["seq"]]["contact"]])
        self.contacts[row["seq"]]["anatomy"] = ref

    def seal(self, events, end_reason):
        self.flush_queries()
        if self.pending or self.stack or end_reason == "technical_failure":
            raise PrecisionError("CAUSAL_EXECUTION_NOT_CLOSED", "pending/technical")
        from app.services.combat_v2.rational_evidence import source_identity
        if source_identity(True)["checksum"] != self.source_checksum:
            raise PrecisionError("CAUSAL_SOURCE_CHANGED", "installed source changed during execution")
        if any(exact(obj.model_dump(mode="python")) != encoded for obj, reference, encoded in self.frozen_objects):
            raise PrecisionError("CAUSAL_FROZEN_SOURCE_MUTATED", "source object")
        body = dict(version=GRAPH_VERSION, execution=CAPABILITY, initial_checksum=checksum(self.initial),
                    source_checksum=self.source_checksum, nodes=[json.loads(n) for n in self.nodes],
                    contacts={str(k): v for k, v in self.contacts.items()}, events_checksum=checksum(events),
                    end_reason=end_reason, authoritative=False)
        graph = {**body, "checksum": checksum(body)}
        self.receipt = ProducerReceipt(graph["checksum"], body["initial_checksum"], self.source_checksum,
                                       body["events_checksum"], end_reason)
        return graph

    def query(self, operation, arguments, result):
        # Pure terrain queries still execute every time. Deduplicate their exact
        # input/output values, while retaining EVERY invocation in ordered batches.
        if self._query_identities is not None:
            if self.receipt is not None:
                raise PrecisionError("CAUSAL_EXECUTION_CLOSED", operation)
            ref = self._query_identities.capture(operation, arguments, result, self.encode, self.add)
        else:
            inputs = {k: self.encode(v) for k,v in arguments.items()}
            outputs = self.encode(result)
            key = checksum([operation, inputs])
            if key in self.query_cache:
                ref, expected = self.query_cache[key]
                if outputs != expected:
                    raise PrecisionError("CAUSAL_QUERY_STATE_CONFLICT", operation)
            else:
                ref = self.add("query", operation, dict(inputs=inputs, outputs=outputs))
                self.query_cache[key] = (ref, outputs)
        self.query_sequence.append(ref)
        self.query_count += 1
        if self.query_count > 5_000_000:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", "query observations")
        if len(self.query_sequence) >= 4096:
            self.flush_queries()

    def clear_query_identities(self):
        """Construction-only identities may be released after successful seal."""
        if self.receipt is None:
            raise PrecisionError("CAUSAL_EXECUTION_NOT_CLOSED", "query identity lifetime")
        if self._query_identities is not None:
            self._query_identities.clear()

    def flush_queries(self):
        if self.query_sequence:
            sequence, self.query_sequence = self.query_sequence, []
            self.add("query_batch", "ordered_terrain_queries", {"queries": sequence, "caller": self.stack[-1] if self.stack else None})


@contextmanager
def execution(trace):
    token = _current.set(trace)
    try:
        yield trace
    finally:
        _current.reset(token)


def producer(function):
    """Explicit source-site instrumentation; identity cannot be supplied by a caller."""
    operation = function.__module__.removeprefix("app.services.combat_v2.") + "." + function.__qualname__
    signature = inspect.signature(function)
    # Most terrain calls supply only positional arguments to a fixed signature.
    # Precompute the equivalent bind/apply_defaults suffix once, including all
    # optional keyword-only parameters, in the original declaration order.
    parameters = tuple(signature.parameters.values())
    positional = tuple(p for p in parameters if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD))
    names = tuple(p.name for p in positional)
    suffixes = {}
    if all(p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD) for p in parameters):
        for count in range(len(positional) + 1):
            remaining = parameters[count:]
            if all(p.default is not inspect.Parameter.empty for p in remaining):
                suffixes[count] = {p.name: p.default for p in remaining}

    @wraps(function)
    def observe(*args, **kwargs):
        trace = current()
        if trace is None:
            return function(*args, **kwargs)
        suffix = suffixes.get(len(args)) if not kwargs else None
        if suffix is not None:
            arguments = dict(zip(names, args))
            arguments.update(suffix)
        else:
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            arguments = bound.arguments
        if operation.startswith("arena.terrain_runtime."):
            result = function(*args, **kwargs)
            trace.query(operation, arguments, result)
            return result
        call = trace.begin(operation, arguments)
        result = function(*args, **kwargs)
        trace.finish(operation, call, result, arguments)
        return result
    return observe
