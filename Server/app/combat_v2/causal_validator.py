"""Independent structural/branch verifier. Local integrity is not authenticity.

Only a receipt retained by the trusted producer process can attest origin. A
caller-provided checksum (including a recomputed checksum) cannot replace it.
This module neither imports nor calls any life-settlement service.
"""
import json
import re
import hashlib
from fractions import Fraction
from app.services.combat_v2.causal_contract import CAPABILITY, VERSION, GRAPH_VERSION
from app.services.combat_v2.causal_registry import OPERATIONS, BRANCHES, COMMON, REGISTRY_CHECKSUM
from app.services.combat_v2.causal_trace import exact, MAX_NODES, MAX_BYTES, MAX_CALL_DEPTH, ProducerReceipt
from app.services.combat_v2.precision_numeric import checksum, canonical, PrecisionError
from app.services.combat_v2.precision_evidence import validate_contact, shadow_decision
from app.services.combat_v2.causal_validation_state import ValidationWork, StationaryScopeIndex, detached
from app.services.combat_v2 import causal_compact


def fail(detail):
    raise PrecisionError("INVALID_CAUSAL_CERTIFICATE", detail)


def number_tree(value):
    if type(value) is float:
        fail("untyped numeric source")
    if type(value) is int and abs(value) > 2**53-1:
        fail("unsafe JSON integer")
    if isinstance(value, dict):
        if "number_kind" in value:
            if (set(value) != {"number_kind", "numerator", "denominator"}
                or value["number_kind"] not in ("rational", "binary64", "decimal")):
                fail("numeric encoding")
            for key in ("numerator", "denominator"):
                s = value[key]
                if type(s) is not str or len(s) > 1235 or re.fullmatch(r"0|-?[1-9][0-9]*", s) is None or int(s).bit_length() > 4096:
                    fail("numeric bounds/canonical form")
            if int(value["denominator"]) <= 0:
                fail("rational denominator")
        if set(value) == {"integer"}:
            s = value["integer"]
            if type(s) is not str or len(s) > 1235 or re.fullmatch(r"0|-?[1-9][0-9]*", s) is None or int(s).bit_length() > 4096:
                fail("integer encoding")
        for child in value.values():
            number_tree(child)
    elif isinstance(value, list):
        for child in value:
            number_tree(child)


def _validate_structure(graph, initial, events, work):
    """O(nodes + payload bytes). Does NOT establish producer authenticity."""
    from app.services.combat_v2.raid_profile_contract import validate_profile
    from app.services.combat_v2.precision_evidence import valid_hash
    validate_profile(initial)
    fields = {"version", "execution", "initial_checksum", "source_checksum", "nodes", "contacts", "events_checksum", "end_reason", "authoritative", "checksum"}
    version = causal_compact.GRAPH_VERSION if work.compact else GRAPH_VERSION
    capability = causal_compact.CAPABILITY if work.compact else CAPABILITY
    if (type(graph) is not dict or set(graph) != fields or graph["version"] != version
        or graph["execution"] != capability or graph["authoritative"] is not False
        or capability not in initial.get("required_capabilities", []) or not valid_hash(graph["source_checksum"])):
        fail("graph version/capability/authority")
    if not work.compact and checksum({k:v for k,v in graph.items() if k != "checksum"}) != graph["checksum"]:
        fail("graph checksum")
    for participant in initial["participants"]:
        work.participants.setdefault(participant["combatant_id"], participant)
    if graph["initial_checksum"] != work.initial_checksum or graph["events_checksum"] != work.events_checksum:
        fail("frozen input/event identity")
    if (graph["end_reason"] not in ("elimination", "time_limit") or not events
        or events[-1]["event_type"] != "BATTLE_ENDED" or events[-1]["payload"].get("end_reason") != graph["end_reason"]):
        fail("technical/incomplete terminal")
    nodes = graph["nodes"]
    if (not (type(nodes) is causal_compact.LogicalNodes if work.compact else isinstance(nodes, list))
        or not 1 <= len(nodes) <= MAX_NODES):
        fail("graph budget/empty ancestry")
    roster = {p["combatant_id"] for p in initial["participants"]}
    stack, states, revisions, contacts, anatomy, operations = [], {}, {}, {}, {}, set()
    state_actors, blob_hashes, call_operations, query_nodes = {}, {}, {}, set()
    returned = {}
    event_count, last_tick, total_bytes = 0, 0, 0
    prefix = checksum([])
    nodefields = {"id", "battle_uuid", "tick", "seq_after", "kind", "operation", "parents", "payload", "checksum"}
    for index, node in enumerate(nodes):
        if type(node) is not dict or set(node) != nodefields:
            fail("node fields")
        if node["id"] != index or type(node["id"]) is not int or node["battle_uuid"] != initial["battle_uuid"]:
            fail("node identity/foreign battle")
        if (type(node["tick"]) is not int or type(node["seq_after"]) is not int or node["tick"] < last_tick or node["seq_after"] != event_count
            or node["tick"] > events[-1]["tick"]):
            fail("node time/future event")
        last_tick = node["tick"]
        parents = node["parents"]
        if (type(parents) is not list or len(parents) != len(set(parents))
            or any(type(p) is not int or not 0 <= p < index for p in parents)
            or (index and (not parents or parents[0] != index-1)) or (not index and parents)):
            fail("missing/dangling/cyclic/forward parent")
        if not work.compact and checksum({k:v for k,v in node.items() if k != "checksum"}) != node["checksum"]:
            fail("node checksum")
        if not work.compact:
            total_bytes += len(canonical(node).encode())
        if total_bytes > MAX_BYTES:
            fail("graph byte budget")
        # The compact adapter validates each reachable shared numeric object
        # once, including the identical canonical 4096-bit/string rules below.
        # Its immutable view cannot introduce a new scalar during decoding.
        if not work.compact:
            number_tree(node["payload"])
        data, kind, op = node["payload"], node["kind"], node["operation"]
        if type(data) is not dict:
            fail("payload type")
        if kind == "root":
            if index != 0 or op != "frozen_initial" or type(data.get("entrypoint")) is not str or not data["entrypoint"] or data != dict(initial=exact(initial), source_checksum=graph["source_checksum"], registry_checksum=REGISTRY_CHECKSUM, entrypoint=data["entrypoint"], parameters=data.get("parameters")):
                fail("frozen root/source/registry")
            p = data["parameters"]
            if (type(p) is not dict or set(p) != {"max_ticks", "decision_trace", "max_nodes", "max_bytes"}
                or type(p["max_ticks"]) is not int or p["max_ticks"] < 1 or type(p["decision_trace"]) is not bool
                or type(p["max_nodes"]) is not int or not len(nodes) <= p["max_nodes"] <= MAX_NODES
                or type(p["max_bytes"]) is not int or not 1 <= p["max_bytes"] <= MAX_BYTES
                or events[-1]["tick"] > p["max_ticks"]
                or (graph["end_reason"] == "time_limit" and events[-1]["tick"] != p["max_ticks"])):
                fail("execution parameters/budget/terminal binding")
        elif kind == "state":
            cid = data.get("actor")
            if op != "actor_revision" or set(data) != {"actor", "previous", "changes"} or cid not in roster or data["previous"] != revisions.get(cid):
                fail("actor revision ancestry")
            if data["previous"] is not None and data["previous"] not in parents:
                fail("actor parent")
            if not isinstance(data["changes"], dict) or not data["changes"]:
                fail("empty revision")
            states.setdefault(cid, {}).update(data["changes"])
            revisions[cid] = index
            state_actors[index] = cid
        elif kind in ("call", "return"):
            if op not in OPERATIONS:
                fail("unknown producer")
            if kind == "call":
                if set(data) != {"inputs", "caller"} or data["caller"] != (stack[-1] if stack else None):
                    fail("producer invocation ancestry")
                if stack and stack[-1] not in parents:
                    fail("missing caller")
                stack.append(index)
                call_operations[index] = op
                if len(stack) > MAX_CALL_DEPTH:
                    fail("call depth")
            else:
                if (set(data) != {"call", "outputs", "arguments_after"} or not stack
                    or data["call"] != stack.pop() or call_operations.get(data["call"]) != op or data["call"] not in parents):
                    fail("producer return order")
                operations.add(op)
                returned[data["call"]] = data["outputs"]
                if op == "damage_resolution._deterministic_roll":
                    args = nodes[data["call"]]["payload"]["inputs"]
                    parts = [initial["seed_fingerprint"], initial["battle_uuid"], str(node["tick"]),
                             args["source"]["actor"], args["target"]["actor"],
                             str(args["skill_id"] if args["skill_id"] is not None else "basic"),
                             args["attack_type"], args["roll_namespace"] or "", args["roll_kind"]]
                    value = int.from_bytes(hashlib.sha256("|".join(parts).encode()).digest()[:8], "big")
                    if data["outputs"] != exact(round(Fraction(value, 2**64), 12)):
                        fail("RNG namespace/input/result")
        elif kind == "event":
            if op != "event_emitter.emit" or set(data) != {"event", "prefix_checksum"} or event_count >= len(events) or data["event"] != exact(events[event_count]):
                fail("event sequence association")
            prefix = checksum([prefix, events[event_count]])
            if data["prefix_checksum"] != prefix:
                fail("event prefix")
            event_count += 1
        elif kind == "blob":
            if op != "immutable_value" or set(data) != {"sha256", "value"} or checksum(data["value"]) != data["sha256"]:
                fail("immutable value")
            blob_hashes[index] = data["sha256"]
        elif kind == "query":
            if op not in OPERATIONS or OPERATIONS[op]["stage"] != "terrain" or set(data) != {"inputs", "outputs"}:
                fail("pure query contract")
            operations.add(op)
            query_nodes.add(index)
        elif kind == "query_batch":
            if op != "ordered_terrain_queries" or set(data) != {"queries", "caller"} or data["caller"] != (stack[-1] if stack else None):
                fail("query batch caller")
            if not isinstance(data["queries"], list) or not 1 <= len(data["queries"]) <= 4096:
                fail("query batch bounds")
            for q in data["queries"]:
                if type(q) is not int or not 0 <= q < index or q not in query_nodes:
                    fail("dangling query")
        elif kind == "initialization":
            if op != "runtime_roster" or set(data) != {"actors"} or len(data["actors"]) != len(roster):
                fail("initialization")
        elif kind == "contact":
            if op != "preclamp_capture" or set(data) != {"contact", "calls", "actors"} or data["calls"] != stack:
                fail("capture producer stack")
        elif kind == "contact_event":
            if op != "contact_event_join" or set(data) != {"contact", "preclamp", "event", "prefix_checksum"}:
                fail("contact fields")
            contact = dict(data["contact"])
            contact.pop("effective_attack_source")
            validate_contact(contact)
            seq = contact["seq"]
            if contact["target"] not in roster or contact["source"] not in roster | {None} or seq in contacts or seq != event_count-1:
                fail("contact identity")
            if any(type(data[k]) is not int or data[k] not in parents for k in ("preclamp", "event")):
                fail("contact dependency")
            pre, event = nodes[data["preclamp"]], nodes[data["event"]]
            if pre["kind"] != "contact" or event["kind"] != "event" or pre["payload"]["contact"] != {k:v for k,v in data["contact"].items() if k not in ("seq", "event_checksum")}:
                fail("preclamp provenance")
            if checksum(events[seq]) != contact["event_checksum"] or data["prefix_checksum"] != prefix or contact["tick"] != node["tick"]:
                fail("contact event binding")
            before = work.state_at(pre["payload"]["actors"]["target"]["revision"])
            snapshot = work.participants[contact["target"]]
            if str(before["hp"]) != contact["pre_hp"] or str(snapshot["max_hp"]) != contact["maximum"] or str(snapshot["stamina_base"]) != contact["stamina_effective"]:
                fail("exact contact resource provenance")
            prior = before["zone_trauma"].get(contact["zone"], 0) if contact["zone"] else 0
            q = Fraction(int(prior["numerator"]), int(prior["denominator"])) if isinstance(prior,dict) else Fraction(prior)
            if str(round(q * 1000000)) != contact["prior_zone_trauma_micro"]:
                fail("prior trauma state revision")
            if contact["kind"] == "periodic" and unlocalized_proof(nodes, pre, initial, contact, target_state=before) is None:
                fail("expired/missing/foreign periodic effect contract")
            for call in pre["payload"]["calls"]:
                if call_operations.get(call) == "damage_resolution.resolve_direct_damage":
                    resolution = returned.get(call)
                    if (resolution is None or str(resolution["final_damage"]) != contact["damage"]
                        or str(resolution["raw_power"]) != contact["raw_damage"]
                        or (resolution["hit_location"] or {}).get("hit_zone") != contact["zone"]):
                        fail("damage/delivery/anatomy output provenance")
            contacts[seq] = index
        elif kind == "anatomy":
            a = data.get("anatomy", {})
            seq = a.get("seq")
            if op != "anatomy_capture" or set(data) != {"anatomy"} or seq not in contacts or contacts[seq] not in parents or seq in anatomy:
                fail("anatomy ancestry")
            c = nodes[contacts[seq]]["payload"]["contact"]
            if any(a[k] != c[k] for k in ("source", "target", "zone", "seq")) or a["prior_micro"] != c["prior_zone_trauma_micro"] or a["post_defense_preclamp"] != c["damage"]:
                fail("anatomy provenance")
            anatomy[seq] = index
        else:
            fail("unknown node kind")

        def refs(value):
            if isinstance(value, dict):
                if set(value) == {"actor", "revision"}:
                    r = value["revision"]
                    # These maps contain only earlier nodes whose complete
                    # contents already passed validation. Compact references
                    # need not decode an entire actor/arena merely to check
                    # its kind and identity on every use.
                    if (type(r) is not int or not 0 <= r < index or r not in state_actors
                        or state_actors[r] != value["actor"] or revisions.get(value["actor"]) != r):
                        fail("foreign/stale actor reference")
                if set(value) == {"value_ref", "sha256"}:
                    r = value["value_ref"]
                    if (type(r) is not int or not 0 <= r < index or r not in blob_hashes
                        or blob_hashes[r] != value["sha256"]):
                        fail("dangling value reference")
                for v in value.values(): refs(v)
            elif isinstance(value, list):
                for v in value: refs(v)
        refs(data)
        if kind == "contact":
            work.capture(node, states)
    if stack or event_count != len(events) or not nodes[0]["kind"] == "root":
        fail("unfinished producer execution")
    if work.compact:
        total_bytes = nodes.storage_bytes
    if total_bytes > nodes[0]["payload"]["parameters"]["max_bytes"]:
        fail("declared graph byte budget")
    expected = {str(seq): dict(contact=ref, anatomy=anatomy.get(seq)) for seq,ref in contacts.items()}
    if graph["contacts"] != expected:
        fail("missing/extra contact index")
    return {"contacts": contacts, "anatomy": anatomy, "operations": sorted(operations), "bytes": total_bytes}


def _structure_with_work(graph, initial, events, work):
    try:
        work.admit(initial, events)
        work.compact = causal_compact.is_compact(graph)
        # Always validate/freeze wire records here. A caller cannot supply a
        # previously decoded view or a flag that skips transport validation.
        work.graph = causal_compact.logical_graph(graph, admitted_initial=work.initial) if work.compact else detached(graph)
        return _validate_structure(work.graph, work.initial, work.events, work)
    except PrecisionError:
        raise
    except (ValueError, KeyError, TypeError, IndexError, RecursionError, OverflowError) as exc:
        raise PrecisionError("INVALID_CAUSAL_CERTIFICATE", "malformed graph: " + type(exc).__name__) from exc


def validate_structure(graph, initial, events):
    return _structure_with_work(graph, initial, events, ValidationWork())


def _validate_with_work(graph, *, initial, events, receipt, trusted_source_checksum, work):
    retained_receipt = (ProducerReceipt(receipt.graph_checksum, receipt.initial_checksum,
        receipt.source_checksum, receipt.events_checksum, receipt.end_reason)
        if type(receipt) is ProducerReceipt else None)
    verified = _structure_with_work(graph, initial, events, work)
    admitted = work.graph
    if (retained_receipt is None or retained_receipt != ProducerReceipt(admitted["checksum"], work.initial_checksum,
        trusted_source_checksum, work.events_checksum, admitted["end_reason"]) or admitted["source_checksum"] != trusted_source_checksum):
        fail("trusted producer receipt/source required")
    return verified


def validate(graph, *, initial, events, receipt, trusted_source_checksum):
    return _validate_with_work(graph, initial=initial, events=events, receipt=receipt,
                               trusted_source_checksum=trusted_source_checksum, work=ValidationWork())


def certificates(graph, *, initial, events, receipt, trusted_source_checksum):
    """Compute conclusions; neither complete nor qualified is an input."""
    return _certificate_batch(graph, initial=initial, events=events, receipt=receipt,
                              trusted_source_checksum=trusted_source_checksum)[0]


def _certificate_batch(graph, *, initial, events, receipt, trusted_source_checksum):
    """One trusted validation for certificate and private shadow consumers.

    The returned view is local to this invocation. There is no API accepting a
    caller-created cached validation result or a prequalified certificate list.
    """
    work = ValidationWork()
    verified = _validate_with_work(graph, initial=initial, events=events, receipt=receipt, trusted_source_checksum=trusted_source_checksum, work=work)
    return (_certificates_from_verified(initial=work.initial, trusted_source_checksum=trusted_source_checksum,
                                       work=work, verified=verified), work.graph)


def _certificates_from_verified(*, initial, trusted_source_checksum, work, verified):
    """Private continuation; the public entry point always creates fresh work."""
    graph = work.graph
    result, seen, unqualified = [], set(), set()
    stationary = StationaryScopeIndex(initial)
    slice_index = None
    first_contact_node = min(verified["contacts"].values(), default=None)
    by_ref = {verified["anatomy"].get(k, v):k for k,v in verified["contacts"].items()}
    nodes = graph["nodes"]
    entrypoint = nodes[0]["payload"]["entrypoint"]
    for index in range(len(nodes)):
        node = None if work.compact else nodes[index]
        kind = nodes.kind_at(index) if work.compact else node["kind"]
        if stationary.valid:
            if node is None:
                node = nodes[index]
            stationary.observe(node)
        if kind in ("call", "return", "query"):
            op = nodes.operation_at(index) if work.compact else node["operation"]
            seen.add(OPERATIONS[op]["stage"])
            if OPERATIONS[op]["numeric_status"] != "QUALIFIED_WITH_BOUNDS":
                unqualified.add(op)
        if index not in by_ref:
            continue
        if node is None:
            node = nodes[index]
        contact_node = graph["nodes"][verified["contacts"][by_ref[node["id"]]]]
        contact = contact_node["payload"]["contact"]
        pre = graph["nodes"][contact_node["payload"]["preclamp"]]
        calls = [graph["nodes"][i]["operation"] for i in pre["payload"]["calls"]]
        stages = seen | {OPERATIONS[op]["stage"] for op in calls}
        required = BRANCHES.get(contact["kind"])
        missing = ["unsupported_contact_kind"] if required is None else [s for s in required if s not in stages]
        if entrypoint != "app.services.combat_v2.simulation_kernel.CombatV2SimulationKernel":
            missing.append("NON_CANONICAL_KERNEL_ENTRYPOINT")
        # A source-site proof for melee delivery; movement ancestry remains required.
        na = {}
        if contact["kind"] == "basic" and "simulation_kernel.CombatV2SimulationKernel._commit_basic_attack" in calls and not any(op.startswith("projectile_runtime.") for op in calls):
            na["projectile_delivery"] = {"status": "NOT_APPLICABLE_PROVEN", "producer": "simulation_kernel.CombatV2SimulationKernel._commit_basic_attack", "capture": pre["id"]}
        if contact["zone"] is None:
            proof = unlocalized_proof(graph["nodes"], pre, initial, contact,
                                      target_state=work.state_at(pre["payload"]["actors"]["target"]["revision"]))
            if proof is None:
                missing.append("unlocalized_effect_contract_proof")
            else:
                na["anatomical_hit_location"] = proof
                if contact["kind"] == "periodic":
                    na["guard_parry"] = proof
        elif contact["seq"] not in verified["anatomy"]:
            missing.append("anatomy_capture")
        partial = sorted(unqualified | {op for op in calls if OPERATIONS[op]["numeric_status"] != "QUALIFIED_WITH_BOUNDS"})
        scope = stationary.proof(contact)
        if scope is not None and not missing:
            partial = []
            na["movement_path"] = {"status":"NOT_APPLICABLE_PROVEN", "domain":scope["domain"], "closure_node":node["id"]}
        contact_slice = None
        slice_remaining = []
        if work.compact:
            # Unsupported histories retain their conservative certificate
            # blockers. Do not rescan the whole prefix for each later contact.
            candidate = (contact_node["id"] == first_contact_node
                         and contact["kind"] == "basic" and contact["zone"] is not None
                         and len(initial["participants"]) == 2
                         and not any(p["skills"] for p in initial["participants"]))
            if candidate:
                from app.services.combat_v2.causal_slice import CausalSliceIndex
                if slice_index is None:
                    slice_index = CausalSliceIndex(graph["nodes"], initial,
                                                   execution_checksum=graph["checksum"])
                contact_slice = slice_index.slice_for(contact_node["id"], verified["anatomy"].get(contact["seq"]))
                if scope is None:
                    from app.services.combat_v2.causal_composed import composed_first_contact
                    scope = composed_first_contact(slice_index, contact, node["id"])
                    if scope is not None and not missing:
                        # A domain may close only the operation obligations it
                        # actually proves, never the entire registry by default.
                        partial = sorted(set(partial) - set(scope["qualified_operations"]))
                slice_remaining = list(contact_slice["unresolved"])
                if scope is not None and not missing and not partial:
                    slice_remaining = [reason for reason in slice_remaining
                                       if reason != "DOMAIN_GLOBAL_SCHEDULER_AND_NUMERIC_PROOF_REQUIRED"]
            else:
                slice_remaining = ["OUTSIDE_SUPPORTED_CONTACT_SLICE_DOMAIN"]
        complete = not missing and not partial
        if work.compact:
            complete = complete and scope is not None and contact_slice is not None and not slice_remaining
        body = dict(version=causal_compact.VERSION if work.compact else VERSION,
                    execution=causal_compact.CAPABILITY if work.compact else CAPABILITY,
                    battle_uuid=initial["battle_uuid"], initial_checksum=work.initial_checksum,
                    source_checksum=trusted_source_checksum, graph_checksum=graph["checksum"], registry_checksum=REGISTRY_CHECKSUM,
                    contact_checksum=checksum(contact), event_prefix_checksum=contact_node["payload"]["prefix_checksum"],
                    seq=contact["seq"], tick=contact["tick"], source=contact["source"], target=contact["target"],
                    contact_node=contact_node["id"], anatomy_node=verified["anatomy"].get(contact["seq"]),
                    obligations=COMMON, required_stages=required, missing=missing, unqualified_operations=partial,
                    qualified_domain=scope,
                    non_applicability=na, complete=complete, qualified=complete, authoritative=False,
                    shadow={"outcome":"NOT_EVALUATED", "reason":"SUBJECT_BINDING_REQUIRED" if complete else "CAUSAL_CLOSURE_INCOMPLETE", "authoritative":False})
        if work.compact:
            body.update(validator_version="incremental_causal_validator_v1", contact_slice=contact_slice,
                        slice_status="DERIVED" if contact_slice is not None else "NOT_EVALUATED_OUTSIDE_SUPPORTED_DOMAIN",
                        unresolved_slice_obligations=slice_remaining, conservative_history_boundary=node["id"],
                        state_revisions=pre["payload"]["actors"],
                        preclamp={key: contact[key] for key in ("damage", "raw_damage", "pre_hp", "maximum", "zone", "prior_zone_trauma_micro")})
        result.append({**body, "checksum": checksum(body)})
    return result


def state_at(nodes, reference):
    pieces = []
    while reference is not None:
        row = nodes[reference]["payload"]
        pieces.append(row["changes"])
        reference = row["previous"]
    state = {}
    for delta in reversed(pieces):
        state.update(delta)
    return state


def unlocalized_proof(nodes, pre, initial, contact, *, target_state=None):
    """Bind N/A to the executed source contract, never to event shape alone."""
    source = next((p for p in initial["participants"] if p["combatant_id"] == contact["source"]), None)
    skill = next((s for s in (source or {}).get("skills", []) if s["skill_instance_id"] == contact["ability"]), None)
    if skill is None or contact["zone"] is not None or contact["prior_zone_trauma_micro"] != "0":
        return None
    proof = dict(status="NOT_APPLICABLE_PROVEN", capture=pre["id"], compiled_skill_checksum=checksum(skill))
    if contact["kind"] == "skill":
        for ref in pre["payload"]["calls"]:
            call = nodes[ref]
            if call["operation"] != "damage_resolution.resolve_direct_damage":
                continue
            args = call["payload"]["inputs"]
            if args.get("hit_location_variant") is None and args.get("skill_id") == contact["ability"]:
                return {**proof, "producer": call["operation"], "call": ref, "contract": "explicit_unlocalized_skill_damage"}
    if contact["kind"] == "periodic":
        calls = [r for r in pre["payload"]["calls"] if nodes[r]["operation"] == "periodic_runtime.resolve_due_periodic_ticks"]
        if not calls:
            return None
        target = target_state if target_state is not None else state_at(nodes, pre["payload"]["actors"]["target"]["revision"])
        effect = next((e for e in target["active_effects"] if e["effect_instance_id"] == contact["effect"]), None)
        if (effect is None or effect["source_combatant_id"] != contact["source"] or effect["target_combatant_id"] != contact["target"]
            or effect["source_skill_instance_id"] != skill["skill_instance_id"] or effect["effect_type"] != "damage"
            or effect["effect_target"] not in ("health", "hp", "self", "self_health", "self_hp")
            or not effect["applied_at_tick"] <= contact["tick"] < effect["expires_at_tick"]):
            return None
        for compiled in skill["effects"]:
            identity = f'{contact["source"]}:{contact["target"]}:{contact["ability"]}:{compiled["effect_row_id"] or 0}:{compiled["effect_type"]}:periodic'
            if (identity == contact["effect"] and compiled["effect_type"] == "damage" and compiled["effect_target"] == effect["effect_target"]
                and compiled["duration_ticks"] > 0 and (compiled["tick_interval_ticks"] or 0) > 0):
                return {**proof, "producer": "periodic_runtime.resolve_due_periodic_ticks", "call": calls[-1],
                        "contract": "compiled_health_dot_direct_hp_branch", "effect_checksum": checksum(effect),
                        "compiled_effect_checksum": checksum(compiled)}
    return None


def verify_certificate(certificate, expected_certificates):
    """Expected conclusions must come from validate + certificates, never a caller flag."""
    expected = next((c for c in expected_certificates if c["seq"] == certificate.get("seq")), None)
    if expected is None or canonical(certificate) != canonical(expected):
        fail("certificate differs from independently derived conclusion")
    return expected
