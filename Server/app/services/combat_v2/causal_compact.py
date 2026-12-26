"""V private, lossless dictionary-coded history. No gameplay or trust shortcuts.

Pool entries are structurally interned exact JSON values. References are strictly
backward; equality, not a hash collision, decides reuse. Each invocation remains
an ordered record. Implicit id/battle/previous-edge fields are restored by the
read-only view. A wire commitment authenticates neither its author nor gameplay.
"""
from collections.abc import Sequence
from dataclasses import dataclass
import json
import re
from app.services.combat_v2.precision_numeric import canonical, checksum, PrecisionError

CAPABILITY = "scalable_causal_v1"
GRAPH_VERSION = "causal_execution_graph_v2"
VERSION = "causal_execution_certificate_v3"
ENCODING = "structural_pool_v1"
MAX_NODES = 250_000
MAX_BYTES = 128 * 1024 * 1024
MAX_VALUES = 2_000_000
MAX_DEPTH = 128
MAX_LOGICAL_ELEMENTS = 100_000_000


def fail(detail):
    raise PrecisionError("INVALID_COMPACT_CAUSAL_GRAPH", detail)


def is_compact(graph):
    return isinstance(graph, dict) and graph.get("version") == GRAPH_VERSION


class Builder:
    def __init__(self, max_nodes=MAX_NODES, max_bytes=MAX_BYTES):
        self.records, self.values, self.lookup = [], [], {}
        self.lengths = []
        self.logical_elements = 0
        self.bytes = 0
        self.max_nodes, self.max_bytes = min(max_nodes, MAX_NODES), min(max_bytes, MAX_BYTES)

    def charge(self, value):
        size = len(canonical(value).encode("ascii"))
        if self.bytes + size > self.max_bytes:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", "V compact records and shared values")
        self.bytes += size

    def intern(self, value, depth=0):
        if depth >= MAX_DEPTH:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", "V shared value depth")
        if value is None:
            entry = ("n",)
        elif type(value) is bool:
            entry = ("b", value)
        elif type(value) is int:
            entry = ("i", value)
        elif type(value) is str:
            entry = ("s", value)
        elif type(value) in (list, tuple):
            entry = ("a", *(self.intern(v, depth + 1) for v in value))
        elif type(value) is dict and all(type(k) is str for k in value):
            entry = ("o", *((self.intern(k, depth + 1), self.intern(value[k], depth + 1)) for k in sorted(value)))
        else:
            fail("non-exact value in producer pool")
        found = self.lookup.get(entry)
        if found is not None:
            return found
        if len(self.values) >= MAX_VALUES:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", "V shared value count")
        refs = entry[1:] if entry[0] == "a" else [r for pair in entry[1:] for r in pair] if entry[0] == "o" else ()
        length = len(entry) + sum(self.lengths[r] for r in refs)
        if length > 2_000_000:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", "V expanded shared value")
        self.charge(entry)
        index = len(self.values)
        self.values.append(entry)
        self.lengths.append(length)
        self.lookup[entry] = index
        return index

    def add(self, kind, operation, payload, tick, seq_after, parents):
        index = len(self.records)
        if index >= self.max_nodes:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", "V node count")
        refs = tuple(dict.fromkeys(parents))
        if any(type(p) is not int or not 0 <= p < index for p in refs):
            raise PrecisionError("INVALID_CAUSAL_EDGE", operation)
        # The sequential edge is implicit, never removed from logical history.
        refs = tuple(p for p in refs if p != index - 1)
        row = (tick, seq_after, self.intern(kind), self.intern(operation), refs, self.intern(payload))
        if self.logical_elements + self.lengths[row[5]] > MAX_LOGICAL_ELEMENTS:
            raise PrecisionError("CAUSAL_GRAPH_BUDGET_EXCEEDED", "V aggregate logical expansion")
        self.logical_elements += self.lengths[row[5]]
        self.charge(row)
        self.records.append(row)
        return index

    def finish(self):
        # Tuples are immutable even if a caller retains this builder. Drop the
        # construction hash table before validation/export to avoid double live state.
        records, values = tuple(self.records), tuple(self.values)
        self.lookup.clear()
        return records, values

    def release_construction_state(self):
        """The closed X producer owns the lifetime boundary, not this builder.

        finish() returned immutable tuples; releasing these construction lists
        cannot mutate that evidence. Budgets/counters remain available for
        diagnostics. Call only after the owner successfully created its receipt.
        """
        self.records.clear()
        self.values.clear()
        self.lengths.clear()
        self.lookup.clear()


@dataclass(frozen=True, slots=True)
class LogicalNodes(Sequence):
    """Bounded allocations: decode only requested nodes, never expand all history."""
    records: tuple
    values: tuple
    battle_uuid: str
    storage_bytes: int = 0
    logical_elements: int = 0

    def __len__(self):
        return len(self.records)

    def kind_at(self, index):
        """Read an already validated scalar without materializing its payload."""
        return self.values[self.records[index][2]][1]

    def operation_at(self, index):
        return self.values[self.records[index][3]][1]

    def _payload_reference(self, index, path):
        reference = self.records[index][5]
        for key in path:
            entry = self.values[reference]
            if entry[0] == "o" and type(key) is str:
                # Object keys were already validated as unique and sorted.
                # Search references directly; never expand sibling operands.
                low, high = 1, len(entry)
                while low < high:
                    middle = (low + high) // 2
                    if self.values[entry[middle][0]][1] < key:
                        low = middle + 1
                    else:
                        high = middle
                if low == len(entry) or self.values[entry[low][0]][1] != key:
                    raise KeyError(key)
                reference = entry[low][1]
            elif entry[0] == "a" and type(key) is int:
                position = key if key >= 0 else len(entry) - 1 + key
                if not 0 <= position < len(entry) - 1:
                    raise IndexError(key)
                reference = entry[position + 1]
            else:
                raise TypeError("payload field path type")
        return reference

    def payload_field(self, index, *path):
        """Read one field as a detached value from immutable validated storage."""
        return self.value(self._payload_reference(index, path))

    def payload_keys(self, index, *path):
        """Inspect a validated object layout without decoding its field values."""
        entry = self.values[self._payload_reference(index, path)]
        if entry[0] != "o":
            raise TypeError("payload object required")
        return tuple(self.values[key][1] for key, value in entry[1:])

    def value(self, index):
        entry = self.values[index]
        tag = entry[0]
        if tag == "n": return None
        if tag in ("b", "i", "s"): return entry[1]
        if tag == "a": return [self.value(i) for i in entry[1:]]
        return {self.value(k): self.value(v) for k, v in entry[1:]}

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0: index += len(self)
        if not 0 <= index < len(self): raise IndexError(index)
        tick, seq, kind, operation, parents, payload = self.records[index]
        return dict(id=index, battle_uuid=self.battle_uuid, tick=tick, seq_after=seq,
                    kind=self.value(kind), operation=self.value(operation),
                    parents=([index - 1] if index else []) + list(parents),
                    payload=self.value(payload), checksum=None)


def logical_graph(graph, *, admitted_initial=None):
    """Validate storage independently, then return an invocation-local frozen view.

    This does not replace semantic validation or a trusted ProducerReceipt.
    No caller supplied 'validated' flag is accepted, and no global cache exists.
    admitted_initial selects X allocation reuse only. It is not a trust token:
    every structural/budget/commitment check below and the consumer's complete
    initial/source/receipt joins remain required, even for a forged hint.
    """
    if not is_compact(graph):
        return graph
    from app.services.combat_v2.efficient_producer_contract import active
    reuse_immutable = admitted_initial is not None and active(admitted_initial)
    fields = {"version", "execution", "initial_checksum", "source_checksum", "nodes", "values", "encoding",
              "contacts", "events_checksum", "end_reason", "authoritative", "checksum"}
    if set(graph) != fields or graph["execution"] != CAPABILITY or graph["encoding"] != ENCODING or graph["authoritative"] is not False:
        fail("wire schema/encoding/authority")
    # Freeze the commitment's scalar metadata and contact index before reading
    # mutable wire containers. Hash the frozen records below, never a raw graph
    # which can change between its hash and the creation of a verified view.
    from app.services.combat_v2.causal_validation_state import detached
    header = {k: detached(v) for k, v in graph.items() if k not in ("nodes", "values")}
    records, values = graph["nodes"], graph["values"]
    if type(records) not in (list, tuple) or not 1 <= len(records) <= MAX_NODES or type(values) not in (list, tuple) or not 1 <= len(values) <= MAX_VALUES:
        fail("record/value budget")
    frozen, depths, lengths = [], [], []
    total = 0
    for index, value in enumerate(values):
        if index >= MAX_VALUES: fail("shared value count")
        if type(value) not in (list, tuple) or not value: fail("pool entry")
        # Validate the detached entry, not a caller list followed by a later
        # copy. Nested object pairs are the only compound pool-entry fields.
        original_value = value
        value = tuple(tuple(part) if type(part) in (list, tuple) else part for part in value)
        tag = value[0]
        refs = []
        if tag == "n":
            if len(value) != 1: fail("null entry")
        elif tag in ("b", "i", "s"):
            if len(value) != 2 or type(value[1]) is not {"b": bool, "i": int, "s": str}[tag]: fail("scalar entry")
            if tag == "i" and abs(value[1]) > 2**53 - 1: fail("untyped large integer")
        elif tag == "a":
            refs = list(value[1:])
        elif tag == "o":
            keys = []
            for pair in value[1:]:
                if type(pair) not in (list, tuple) or len(pair) != 2: fail("object entry")
                k, v = pair
                if type(k) is not int or not 0 <= k < index or frozen[k][0] != "s": fail("object key")
                keys.append(frozen[k][1]);refs.extend((k, v))
            if keys != sorted(set(keys)): fail("duplicate/unsorted object key")
        else: fail("pool tag")
        if any(type(r) is not int or not 0 <= r < index for r in refs): fail("dangling/cyclic/future shared reference")
        depth = 1 + max((depths[r] for r in refs), default=0)
        # Bound expansion as well as compact storage: malicious exponential DAGs
        # must fail before allocating an expanded value.
        length = len(value) + sum(lengths[r] for r in refs)
        if depth > MAX_DEPTH or length > 2_000_000: fail("shared expansion resource budget")
        depths.append(depth);lengths.append(length)
        # Existing strict tag/ref checks establish that every accepted child is
        # a builtin immutable scalar, or an object pair of exact integer refs.
        # Tuple subclasses and mutable nested lists keep the detached path.
        if (reuse_immutable and type(original_value) is tuple and type(tag) is str
                and (tag != "o" or all(type(pair) is tuple for pair in original_value[1:]))):
            value = original_value
        frozen.append(value)
        if tag == "o" and ("number_kind" in keys or keys == ["integer"]):
            numeric = {frozen[k][1]: frozen[v] for k, v in value[1:]}
            if "number_kind" in numeric:
                if set(numeric) != {"number_kind", "numerator", "denominator"} or numeric["number_kind"] not in (("s", "binary64"), ("s", "decimal"), ("s", "rational")):
                    fail("typed numeric object")
                components = (numeric["numerator"], numeric["denominator"])
            else:
                components = (numeric["integer"],)
            for component in components:
                if component[0] != "s" or len(component[1]) > 1235 or re.fullmatch(r"0|-?[1-9][0-9]*", component[1]) is None or int(component[1]).bit_length() > 4096:
                    fail("private numeric bounds/canonical form")
            if "denominator" in numeric and int(numeric["denominator"][1]) <= 0:
                fail("rational denominator")
        total += len(canonical(value).encode("ascii"))
        if total > MAX_BYTES: fail("shared byte budget")
    rows = []
    logical_elements = 0
    reachable = bytearray(len(frozen))
    for index, row in enumerate(records):
        if index >= MAX_NODES: fail("record count")
        if type(row) not in (list, tuple) or len(row) != 6: fail("compact record")
        original_row = row
        tick, seq, kind, operation, parents, payload = row
        if type(parents) not in (list, tuple): fail("record parent")
        parents = tuple(parents)
        if any(type(x) is not int for x in (tick, seq, kind, operation, payload)) or tick < 0 or seq < 0: fail("record scalars")
        if any(not 0 <= r < len(frozen) for r in (kind, operation, payload)): fail("record value reference")
        if frozen[kind][0] != "s" or frozen[operation][0] != "s" or frozen[payload][0] != "o": fail("record value type")
        logical_elements += lengths[payload]
        if logical_elements > MAX_LOGICAL_ELEMENTS: fail("aggregate logical expansion budget")
        for r in (kind, operation, payload): reachable[r] = 1
        if any(type(p) is not int or not 0 <= p < index or p == index - 1 for p in parents) or len(set(parents)) != len(parents): fail("record parent")
        row = (original_row if reuse_immutable and type(original_row) is tuple
               and type(original_row[4]) is tuple
               else (tick, seq, kind, operation, parents, payload))
        total += len(canonical(row).encode("ascii"))
        if total > MAX_BYTES: fail("record byte budget")
        rows.append(row)
    for index in range(len(frozen) - 1, -1, -1):
        if not reachable[index]:
            fail("unreferenced shared value")
        entry = frozen[index]
        if entry[0] == "a":
            for reference in entry[1:]: reachable[reference] = 1
        elif entry[0] == "o":
            for key, value in entry[1:]: reachable[key] = reachable[value] = 1
    frozen_records, frozen_values = tuple(rows), tuple(frozen)
    if reuse_immutable:
        # These tables are validation scratch, not dependency history. Their
        # obligations are complete; the entire frozen graph remains committed.
        del rows, frozen, depths, lengths, reachable
    body = {k: v for k, v in header.items() if k != "checksum"}
    body.update(nodes=frozen_records, values=frozen_values)
    if checksum(body) != header["checksum"]:
        fail("wire checksum")
    root = LogicalNodes(frozen_records, frozen_values, "", total, logical_elements)
    root_payload = root[0]["payload"]
    initial = root_payload.get("initial")
    if type(initial) is not dict or type(initial.get("battle_uuid")) is not str: fail("root battle identity")
    root = LogicalNodes(root.records, root.values, initial["battle_uuid"], total, logical_elements)
    parameters = root_payload.get("parameters", {})
    if type(parameters) is not dict or type(parameters.get("max_bytes")) is not int or total > parameters["max_bytes"]: fail("declared byte budget")
    return {k: v for k, v in header.items() if k != "encoding"} | {"nodes": root}


def decompress(data, *, max_bytes=MAX_BYTES * 2):
    """Bounded optional export reader; malformed/truncated/trailing data rejected."""
    import zlib
    try:
        reader = zlib.decompressobj(31)
        raw = reader.decompress(data, max_bytes + 1)
        if len(raw) > max_bytes or reader.unconsumed_tail or not reader.eof or reader.unused_data:
            fail("compressed stream limit/truncation/trailing bytes")
        graph = json.loads(raw)
        if not is_compact(graph):
            fail("unknown compressed graph version")
        logical_graph(graph)
        return graph
    except (ValueError, zlib.error, UnicodeError, RecursionError) as exc:
        fail("compressed graph: " + type(exc).__name__)
