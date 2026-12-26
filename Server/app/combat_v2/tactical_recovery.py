"""Versioned cancellation reader; recovery snapshots never represent final state.

The canonical record is UTF-8 JSON text: readers verify bytes without re-encoding
binary64 numbers. Hash integrity is not authentication. The server must own the
initial input and compare its deployment identity separately.
"""
import hashlib
import json

from app.services.combat_v2.precision_numeric import PrecisionError, canonical, checksum, integer, public_tree
from app.services.combat_v2.rational_registry import POLICY, REGISTRY_CHECKSUM
from app.services.combat_v2.tactical_contract import CAPABILITY

VERSION = "terminal_recovery_v1"
FIELDS = {
    "battle_uuid", "initial_json", "initial_sha256", "source_sha256", "policy", "registry_sha256",
    "error", "failure_tick", "safe_tick", "safe_seq_after", "final_state_status",
    "final_state_available", "verified_prefix_only", "events", "checkpoint",
}


def fail(detail):
    raise PrecisionError("INVALID_TERMINAL_RECOVERY", detail)


def sha_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def read_record(envelope, initial):
    """Fail closed on absent identity/checksum and unsupported recovery semantics."""
    from app.schemas.combat_v2_events import BattleEvent
    from app.schemas.combat_v2_replay import ReplayCheckpoint
    if CAPABILITY not in initial.required_capabilities:
        fail("recovery requires the T execution capability")
    if not isinstance(envelope, dict) or set(envelope) != {"version", "record_json", "sha256"}:
        fail("envelope fields")
    if envelope["version"] != VERSION or not isinstance(envelope["record_json"], str):
        fail("version/record")
    if not digest(envelope["sha256"]) or sha_text(envelope["record_json"]) != envelope["sha256"]:
        fail("record checksum")
    record = json.loads(envelope["record_json"])
    if not isinstance(record, dict) or set(record) != FIELDS:
        fail("record fields")
    public_tree(record, "terminal_recovery")
    if (record["battle_uuid"] != initial.battle_uuid
            or not isinstance(record["initial_json"], str)
            or sha_text(record["initial_json"]) != record["initial_sha256"]
            or json.loads(record["initial_json"]) != initial.model_dump(mode="json")
            or record["initial_sha256"] != checksum(initial.model_dump(mode="json"))
            or not digest(record["source_sha256"])
            or record["policy"] != POLICY or record["registry_sha256"] != REGISTRY_CHECKSUM):
        fail("frozen identity/policy")
    if record["final_state_available"] is not False or record["verified_prefix_only"] is not True:
        fail("unavailable final state must be explicit")
    for key in ("failure_tick", "safe_tick", "safe_seq_after"):
        integer(record[key], key)
    if record["safe_tick"] > record["failure_tick"]:
        fail("checkpoint after failure")
    error = record["error"]
    if (not isinstance(error, dict) or set(error) != {"code", "detail"}
            or any(not isinstance(error[k], str) or not error[k] for k in error)):
        fail("original failure")
    events = record["events"]
    if not isinstance(events, list) or len(events) != record["safe_seq_after"]:
        fail("verified prefix count")
    roster = {p.combatant_id for p in initial.participants}
    last_tick = 0
    for seq, raw in enumerate(events):
        event = BattleEvent.model_validate(raw)
        if (event.battle_uuid != initial.battle_uuid or event.seq != seq
                or event.tick < last_tick or event.tick > record["safe_tick"]
                or event.schema_version != initial.event_schema_version
                or event.event_type == "BATTLE_ENDED"
                or (event.actor_combatant_id is not None and event.actor_combatant_id not in roster)
                or set(event.target_ids) - roster):
            fail("verified prefix identity/order")
        last_tick = event.tick
    cp = record["checkpoint"]
    if cp is None:
        if record["final_state_status"] != "UNAVAILABLE" or events or record["safe_tick"] != 0:
            fail("missing checkpoint cannot certify runtime progress")
    else:
        checkpoint = ReplayCheckpoint.model_validate(cp)
        if (record["final_state_status"] != "LAST_VALID_CHECKPOINT_ONLY"
                or checkpoint.checkpoint_schema_version != initial.checkpoint_schema_version
                or checkpoint.battle_uuid != initial.battle_uuid
                or checkpoint.tick != record["safe_tick"]
                or checkpoint.seq_after != len(events)
                or checkpoint.metadata != {"checkpoint_kind": "last_valid_recovery", "final_state_available": False}
                or {s["combatant_id"] for s in checkpoint.combatant_states} != roster
                or len(checkpoint.combatant_states) != len(roster)):
            fail("recovery checkpoint identity/boundary")
        from app.services.combat_v2.qualified_geometry import point
        snapshots = {p.combatant_id: p for p in initial.participants}
        for state in checkpoint.combatant_states:
            snapshot = snapshots[state["combatant_id"]]
            integer(state.get("hp"), "recovery.hp")
            if state["hp"] > snapshot.max_hp or type(state.get("stamina")) not in (int, float) or not 0 <= state["stamina"] <= snapshot.stamina_base:
                fail("checkpoint HP/stamina domain")
            point(state.get("position_x_cm"), state.get("position_z_cm"))
            integer(state.get("facing_deg"), "recovery.facing", signed=True)
    return record


def validate_manifest(envelope, initial, summary, event_count, checkpoint_ticks):
    record = read_record(envelope, initial)
    if (summary.status != "cancelled" or summary.winner_team is not None
            or summary.total_ticks != record["failure_tick"]
            or event_count != record["safe_seq_after"] + 1 or summary.total_events != event_count
            or checkpoint_ticks != ([] if record["checkpoint"] is None else [record["safe_tick"]])
            or summary.team_a_survivor_ids or summary.team_b_survivor_ids
            or summary.top_damage_combatant_id is not None):
        fail("cancellation summary")
    return record


def validate_package(manifest, events, checkpoints):
    envelope = manifest.terminal_recovery
    if envelope is None:
        if CAPABILITY in manifest.required_capabilities and manifest.summary.status == "cancelled":
            fail("T cancellation requires recovery evidence")
        return None
    record = validate_manifest(envelope, manifest.initial_state, manifest.summary,
                               manifest.event_count, manifest.checkpoint_ticks)
    events = [e.model_dump(mode="json") if hasattr(e, "model_dump") else e for e in events]
    checkpoints = [c.model_dump(mode="json") if hasattr(c, "model_dump") else c for c in checkpoints]
    if (len(events) != manifest.event_count or events[:-1] != record["events"]
            or checkpoints != ([] if record["checkpoint"] is None else [record["checkpoint"]])):
        fail("package differs from verified prefix/checkpoint")
    from app.schemas.combat_v2_events import BattleEvent
    terminal = BattleEvent.model_validate(events[-1])
    if (terminal.event_type != "BATTLE_ENDED" or terminal.battle_uuid != record["battle_uuid"]
            or terminal.seq != record["safe_seq_after"] or terminal.tick != record["failure_tick"]
            or terminal.actor_combatant_id is not None or terminal.target_ids
            or terminal.position_x_cm is not None or terminal.position_z_cm is not None
            or terminal.payload != terminal_payload(envelope, record)):
        fail("minimal terminal identity")
    return record


def terminal_payload(envelope, record):
    return dict(winner_team=None, end_reason="technical_failure", recovery_sha256=envelope["sha256"],
                final_state_status=record["final_state_status"], final_state_available=False,
                verified_prefix_only=True, error_code=record["error"]["code"])
