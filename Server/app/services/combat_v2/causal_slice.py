"""Contact-local dependency manifests over an already validated execution.

The sequential integrity edge is NOT a semantic dependency. State writers,
invocation control, immutable operands and ordered query uses are. This index
is deliberately invocation-local and has no authority to validate a graph or
promote a contact. Unmodelled global schedulers require a separate domain proof.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Mapping

from app.services.combat_v2.precision_numeric import checksum, PrecisionError

VERSION = "causal_contact_slice_v1"


def _references(value):
    if isinstance(value, dict):
        if set(value) == {"actor", "revision"}:
            yield value["revision"]
        elif set(value) == {"value_ref", "sha256"}:
            yield value["value_ref"]
        for child in value.values():
            yield from _references(child)
    elif isinstance(value, list):
        for child in value:
            yield from _references(child)


def _ranges(refs):
    """Lossless inclusive ranges, not a request to drop intervening evidence."""
    result = []
    for ref in sorted(refs):
        if result and result[-1][1] + 1 == ref:
            result[-1][1] = ref
        else:
            result.append([ref, ref])
    return result


class _RevisionState(Mapping):
    """Read only one requested state without retaining a fullstate checkpoint.

    The index stores writer IDs, not caller-owned mutable values. Values are
    read from the invocation's frozen node reader; its ordinary dict interface
    returns detached values. No cached qualification or payload is reused.
    """
    __slots__ = ("_index", "_revision", "_fields")

    def __init__(self, index, revision):
        self._index, self._revision = index, revision
        self._fields = index._field_revisions[index._state_actors[revision]]

    def __getitem__(self, key):
        revisions = self._fields[key]
        position = bisect_right(revisions, self._revision) - 1
        if position < 0:
            raise KeyError(key)
        return self._index.payload_field(revisions[position], "changes", key)

    def __iter__(self):
        return (key for key, revisions in self._fields.items() if revisions[0] <= self._revision)

    def __len__(self):
        return sum(revisions[0] <= self._revision for revisions in self._fields.values())


class CausalSliceIndex:
    def __init__(self, nodes, initial, state_resolver=None, execution_checksum=None):
        self.nodes, self.initial = nodes, initial
        self.owner, self.children, self.returns = {}, defaultdict(list), {}
        self.call_ids, self.contact_ids, self.initialization = [], [], []
        self._state_ids, self._state_actors = [], {}
        self._field_revisions, self._field_latest = {}, {}
        self._state_cursor = 0
        self._linear_states = True
        self._state_resolver = state_resolver
        self.execution_checksum = execution_checksum
        if nodes and nodes[0]["checksum"] is None and not execution_checksum:
            raise PrecisionError("INVALID_CAUSAL_SLICE", "compact execution commitment required")
        stack = []
        for ref in range(len(nodes)):
            kind = self.kind_at(ref)
            self.owner[ref] = stack[-1] if stack else None
            if stack:
                self.children[stack[-1]].append(ref)
            if kind == "call":
                stack.append(ref)
                self.call_ids.append(ref)
            elif kind == "return":
                call = self.payload_field(ref, "call")
                self.returns[call] = ref
                if not stack or stack.pop() != call:
                    raise PrecisionError("INVALID_CAUSAL_SLICE", "invocation order")
            elif kind == "contact_event":
                self.contact_ids.append(ref)
            elif kind == "initialization":
                self.initialization.append(ref)
            elif kind == "state":
                self._state_ids.append(ref)

    def kind_at(self, reference):
        reader = getattr(self.nodes, "kind_at", None)
        return reader(reference) if reader is not None else self.nodes[reference]["kind"]

    def operation_at(self, reference):
        reader = getattr(self.nodes, "operation_at", None)
        return reader(reference) if reader is not None else self.nodes[reference]["operation"]

    def payload_field(self, reference, *path):
        reader = getattr(self.nodes, "payload_field", None)
        if reader is not None:
            return reader(reference, *path)
        value = self.nodes[reference]["payload"]
        for key in path:
            value = value[key]
        return value

    def payload_keys(self, reference, *path):
        reader = getattr(self.nodes, "payload_keys", None)
        return reader(reference, *path) if reader is not None else tuple(self.payload_field(reference, *path))

    def _index_fields(self, reference):
        # A forward field-writer index is valid only for linear actor ancestry.
        # Public validation has already proved this; retaining the check also
        # preserves the old chain-reader behavior for standalone test callers.
        # Only advance through requested history. An early unsupported search
        # must not materialize all later actor deltas merely to inspect visibility.
        end = bisect_right(self._state_ids, reference)
        while self._state_cursor < end:
            ref = self._state_ids[self._state_cursor]
            actor = self.payload_field(ref, "actor")
            if self.payload_field(ref, "previous") != self._field_latest.get(actor):
                self._linear_states = False
                return
            self._field_latest[actor] = ref
            self._state_actors[ref] = actor
            timeline = self._field_revisions.setdefault(actor, {})
            for key in self.payload_keys(ref, "changes"):
                timeline.setdefault(key, []).append(ref)
            self._state_cursor += 1

    def state_at(self, reference):
        if self._state_resolver is not None:
            return self._state_resolver(reference)
        if reference is None:
            return {}
        if self._linear_states:
            self._index_fields(reference)
        if self._linear_states:
            return _RevisionState(self, reference)
        # Preserve the original explicit-chain behavior for non-linear input.
        # No lifetime/global cache and no fullstate object retained per revision.
        pieces = []
        while reference is not None:
            row = self.nodes[reference]["payload"]
            pieces.append(row["changes"])
            reference = row["previous"]
        result = {}
        for piece in reversed(pieces):
            result.update(piece)
        return result

    def calls_through(self, closure):
        return self.call_ids[:bisect_right(self.call_ids, closure)]

    def calls_between(self, start, end):
        return self.call_ids[bisect_right(self.call_ids, start):bisect_left(self.call_ids, end)]

    def output(self, call):
        ref = self.returns.get(call)
        return self.payload_field(ref, "outputs") if ref is not None else None

    def slice_for(self, contact_node_id, anatomy_node_id=None):
        contact_node = self.nodes[contact_node_id]
        if contact_node["kind"] != "contact_event":
            raise PrecisionError("INVALID_CAUSAL_SLICE", "contact root")
        closure = anatomy_node_id if anatomy_node_id is not None else contact_node_id
        if closure < contact_node_id:
            raise PrecisionError("INVALID_CAUSAL_SLICE", "backwards closure")
        selected, pending = set(), [0, contact_node_id, closure, *self.initialization]
        while pending:
            ref = pending.pop()
            if ref in selected:
                continue
            if type(ref) is not int or not 0 <= ref <= closure:
                raise PrecisionError("INVALID_CAUSAL_SLICE", "future dependency")
            selected.add(ref)
            node = self.nodes[ref]
            data, kind = node["payload"], node["kind"]
            pending.extend(_references(data))
            # Every non-integrity parent is an explicit semantic edge.
            pending.extend(p for p in node["parents"] if p != ref - 1)
            if kind == "state":
                if data["previous"] is not None:
                    pending.append(data["previous"])
                if self.owner[ref] is not None:
                    pending.append(self.owner[ref])
            elif kind == "call":
                caller = data["caller"]
                if caller is not None:
                    pending.append(caller)
                # Conservatively retain all ordered sibling/control operations
                # in a selected invocation, but never an execution suffix.
                pending.extend(r for r in self.children[ref] if r <= closure)
            elif kind == "return":
                pending.append(data["call"])
            elif kind == "query_batch":
                pending.extend(data["queries"])
                if data["caller"] is not None:
                    pending.append(data["caller"])
            elif kind == "contact":
                pending.extend(data["calls"])
            elif kind == "contact_event":
                pending.extend((data["preclamp"], data["event"]))
            elif kind == "anatomy":
                pending.append(contact_node_id)
        groups = defaultdict(set)
        for ref in sorted(selected):
            kind, op = self.kind_at(ref), self.operation_at(ref)
            if kind in ("state", "initialization"):
                groups["state"].add(ref)
            if kind in ("call", "return"):
                groups["control"].add(ref)
            if kind in ("root", "blob", "contact", "contact_event", "anatomy"):
                groups["data"].add(ref)
            if any(part in op for part in ("expire", "periodic", "projectile", "cooldown", "advance", "recovery", "process_tick")):
                groups["temporal"].add(ref)
            if kind in ("query", "query_batch") or any(part in op for part in ("movement", "pathfind", "terrain", "perception", "engagement")):
                groups["environmental"].add(ref)
        body = dict(version=VERSION, battle_uuid=self.initial["battle_uuid"],
                    initial_checksum=checksum(self.initial), source_checksum=self.nodes[0]["payload"]["source_checksum"],
                    contact_node=contact_node_id, anatomy_node=anatomy_node_id,
                    contact_checksum=checksum(contact_node["payload"]["contact"]),
                    closure_node=closure, node_ranges=_ranges(selected), node_count=len(selected),
                    source_execution_checksum=self.execution_checksum,
                    node_commitment=checksum([self.execution_checksum, _ranges(selected)]) if self.execution_checksum else checksum([[r, self.nodes[r]["checksum"]] for r in sorted(selected)]),
                    dependencies={key: _ranges(groups[key]) for key in ("data", "control", "state", "temporal", "environmental")},
                    selection_contract="state_writer_and_invocation_ancestry_v1",
                    minimality="CONSERVATIVE_WITHIN_SELECTED_INVOCATIONS",
                    unresolved=["DOMAIN_GLOBAL_SCHEDULER_AND_NUMERIC_PROOF_REQUIRED"], authoritative=False)
        return {**body, "checksum": checksum(body)}


def verify_slice(actual, expected):
    """Callers must derive expected from a freshly validated execution."""
    if actual != expected:
        raise PrecisionError("INVALID_CAUSAL_SLICE", "different dependency closure")
    return expected
