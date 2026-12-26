"""V tracing: compact shared history, with the unchanged U observation boundaries."""
import time
from dataclasses import fields
from decimal import Decimal
from fractions import Fraction
from app.services.combat_v2.causal_trace import ProducerTrace, ProducerReceipt, exact
from app.services.combat_v2.causal_compact import Builder, CAPABILITY, GRAPH_VERSION, ENCODING
from app.services.combat_v2.precision_numeric import checksum, PrecisionError

SCALAR_TYPES = (str, bool, int, float, Fraction, Decimal)


def _unchanged_exact(value, encoded):
    """Compare common live containers to their owned exact snapshot without copying.

    Every child is read on every observation. Identity of a mutable container is
    never evidence of equality. Unhandled types fall back to the full encoder;
    this predicate can only avoid an allocation, never admit a new value domain.
    """
    kind = type(value)
    if value is None or kind in (str, bool):
        return type(encoded) is kind and value == encoded
    if kind is int:
        return type(encoded) is int and value == encoded and value.bit_length() <= 4096
    if kind is Fraction:
        return (type(encoded) is dict and encoded.get("number_kind") == "rational"
                and max(value.numerator.bit_length(), value.denominator.bit_length()) <= 4096
                and encoded.get("numerator") == str(value.numerator)
                and encoded.get("denominator") == str(value.denominator)
                and len(encoded) == 3)
    if kind in (list, tuple):
        return (type(encoded) is list and len(value) == len(encoded)
                and all(_unchanged_exact(v, e) for v, e in zip(value, encoded)))
    if kind is dict:
        return (type(encoded) is dict and len(value) == len(encoded)
                and all(type(k) is str and k in encoded and _unchanged_exact(v, encoded[k])
                        for k, v in value.items()))
    if kind in (set, frozenset) and not value:
        return encoded == {"set": []}
    return False


class ScaledProducerTrace(ProducerTrace):
    def __init__(self, initial, source_checksum, **kwargs):
        self.compact = Builder(kwargs.get("max_nodes", 250_000), kwargs.get("max_bytes", 128 * 1024 * 1024))
        self.build_cpu = 0.0
        self.seal_cpu = 0.0
        self._actor_fields = {}
        self._model_refs = {}
        super().__init__(initial, source_checksum, **kwargs)
        self._roster = frozenset(p["combatant_id"] for p in self.initial["participants"])
        from app.services.combat_v2.efficient_producer_contract import active
        self._release_after_seal = active(self.initial)

    def add(self, kind, operation, payload, parents=()):
        if self.receipt is not None:
            raise PrecisionError("CAUSAL_EXECUTION_CLOSED", operation)
        start = time.process_time()
        index = self.compact.add(kind, operation, payload,
                                 self.context.current_tick if self.context is not None else 0,
                                 self.events_count, parents)
        self.bytes = self.compact.bytes
        self.build_cpu += time.process_time() - start
        return index

    def actor(self, actor):
        # Same complete actor-state comparison as U, with stable dataclass layout
        # and roster lookup cached only inside this execution. Mutable fields are
        # always inspected; no equality-by-object-identity shortcut is permitted.
        cid = actor.snapshot.combatant_id
        if cid not in self._roster:
            raise PrecisionError("CAUSAL_FOREIGN_ACTOR", cid)
        layout = self._actor_fields.get(type(actor))
        if layout is None:
            layout = tuple(f.name for f in fields(actor) if f.name != "snapshot")
            self._actor_fields[type(actor)] = layout
        old = self.states.get(cid, {})
        scalars = self.scalar_states.setdefault(cid, {})
        delta = {}
        for key in layout:
            value = getattr(actor, key)
            if value is None or type(value) in SCALAR_TYPES:
                previous = scalars.get(key)
                if previous is not None and previous[0] is type(value) and previous[1] == value:
                    continue
                encoded = exact(value)
                scalars[key] = (type(value), value)
            else:
                if key in old and _unchanged_exact(value, old[key]):
                    continue
                encoded = exact(value)
            if key not in old or encoded != old[key]:
                delta[key] = encoded
        if delta:
            previous = self.state_refs.get(cid)
            self.state_refs[cid] = self.add("state", "actor_revision", dict(actor=cid, previous=previous, changes=delta),
                                           [previous] if previous is not None else ())
            old.update(delta)
            self.states[cid] = old
        return {"actor": cid, "revision": self.state_refs[cid]}

    def encode(self, value):
        if value is None or type(value) in SCALAR_TYPES:
            return exact(value)
        if hasattr(value, "model_dump"):
            # The live object is retained for mutation detection at seal, so its
            # process-local id cannot be recycled. No pointer enters wire data.
            key = id(value)
            prior = self._model_refs.get(key)
            if prior is not None:
                return prior
            encoded = exact(value.model_dump(mode="python"))
            reference = self.blob(encoded)
            self.frozen_objects.append((value, reference, encoded))
            self._model_refs[key] = reference
            return reference
        return super().encode(value)

    def seal(self, events, end_reason):
        if self._release_after_seal and self.receipt is not None:
            raise PrecisionError("CAUSAL_EXECUTION_CLOSED", "seal")
        start = time.process_time()
        self.flush_queries()
        if self.pending or self.stack or end_reason == "technical_failure":
            raise PrecisionError("CAUSAL_EXECUTION_NOT_CLOSED", "pending/technical")
        from app.services.combat_v2.rational_evidence import source_identity
        if source_identity(True)["checksum"] != self.source_checksum:
            raise PrecisionError("CAUSAL_SOURCE_CHANGED", "installed source changed during execution")
        if any(exact(obj.model_dump(mode="python")) != encoded for obj, reference, encoded in self.frozen_objects):
            raise PrecisionError("CAUSAL_FROZEN_SOURCE_MUTATED", "source object")
        nodes, values = self.compact.finish()
        body = dict(version=GRAPH_VERSION, execution=CAPABILITY, encoding=ENCODING,
                    initial_checksum=checksum(self.initial), source_checksum=self.source_checksum,
                    nodes=nodes, values=values, contacts={str(k): dict(v) for k,v in self.contacts.items()},
                    events_checksum=checksum(events), end_reason=end_reason, authoritative=False)
        graph = {**body, "checksum": checksum(body)}
        self.receipt = ProducerReceipt(graph["checksum"], body["initial_checksum"], self.source_checksum,
                                       body["events_checksum"], end_reason)
        if self._release_after_seal:
            self._release_construction_state()
        self.seal_cpu = time.process_time() - start
        return graph

    def _release_construction_state(self):
        """X only: release live runtime references after every seal check passed.

        The graph owns immutable storage and a copied contact index. The receipt
        closes further writes. A failed seal retains its mutation guards; neither
        a checkpoint nor a construction cache substitutes for sealed evidence.
        """
        if self.receipt is None:
            raise PrecisionError("CAUSAL_EXECUTION_NOT_CLOSED", "construction release before receipt")
        self.clear_query_identities()
        self.compact.release_construction_state()
        for cache in (self.states, self.scalar_states, self.state_refs, self.blobs,
                      self.frozen_objects, self._model_refs, self.query_cache,
                      self.query_sequence):
            cache.clear()
        self.context = None
