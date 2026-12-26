"""Prepare, but never publish or schedule, an owned-local r2 successor.

The caller must still perform the real identity lock, current-incarnation and
deadline checks, blocker scan, durable write, room-lock freeze and settlement.
This detached plan is deliberately NOT an activation or an installer. No
database, worker, catalog or historical incarnation is modified here.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Mapping
from uuid import NAMESPACE_URL, UUID, uuid5

from app.core.mvp_raid_profile import PROFILE
from app.services.mvp_raid_input import BOSS_CODE, CONTENT_REVISION, boss_definition, digest
from app.services.vault_warden_content_v2 import candidate_definition


REVISION = "mvp-vault-warden-r2"
PLAN_VERSION = "warden-r2-successor-candidate-v1"
ROOT = Path(__file__).resolve().parents[3]


def _canonical_uuid(value) -> str:
    return str(UUID(str(value)))


def _utc(value) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if not isinstance(parsed, datetime) or parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("predecessor timestamps must include a timezone")
    return parsed.astimezone(timezone.utc)


def _runtime_fingerprint() -> str:
    """Fingerprint implementation dependencies; live execution must enforce it."""
    roots = [ROOT / "Server/app/services/combat_v2", ROOT / "Server/app/schemas", ROOT / "Server/app/core"]
    paths = [path for root in roots for path in root.rglob("*.py")]
    paths.extend(ROOT / "Server/app/services" / name for name in (
        "mvp_raid_input.py", "raid_combat_bridge.py", "raid_lifecycle.py",
        "vault_warden_content_v2.py", "vault_warden_incarnation_v2.py"))
    paths.append(ROOT / "Server/config/game_config.yaml")
    paths.extend((ROOT / "Server/data/combat_v2/arenas").glob("*.json"))
    entries = {str(path.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
               for path in sorted(set(paths))}
    return digest(entries)


def prepare_successor_candidate(*, identity: Mapping, predecessor: Mapping, opt_in: bool = False) -> dict:
    """Create an immutable-by-digest *candidate*, without claiming readiness.

    Inputs are detached records, not proof of a row lock, current incarnation,
    worker eligibility or elapsed deadline. The candidate cannot authorize a
    write: its ``activation_permitted`` flag is always false.
    """
    if opt_in is not True:
        raise ValueError("explicit r2 candidate opt-in required")
    identity_id = _canonical_uuid(identity.get("id"))
    predecessor_id = _canonical_uuid(predecessor.get("id"))
    if _canonical_uuid(predecessor.get("boss_identity_id")) != identity_id:
        raise ValueError("predecessor belongs to another identity")
    sequence = predecessor.get("incarnation_sequence")
    if type(sequence) is not int or sequence < 1 or predecessor.get("state") != "DEFEATED":
        raise ValueError("a defeated predecessor with a positive sequence is required")
    defeated_at, respawn_at = _utc(predecessor.get("defeated_at")), _utc(predecessor.get("respawn_at"))
    if respawn_at < defeated_at:
        raise ValueError("respawn deadline precedes defeat")
    old_policy = copy.deepcopy(identity.get("policy_snapshot"))
    if not isinstance(old_policy, dict):
        raise ValueError("identity policy missing")
    material = (old_policy.get("reward_policy") or {}).get("local_material")
    expected = boss_definition(material or {})
    if (identity.get("canonical_code") != BOSS_CODE or identity.get("balance_policy_version") != CONTENT_REVISION
            or any(identity.get(key) != value for key, value in expected.items())
            or identity.get("current_xp") != 0 or identity.get("evolution_tier") != 0):
        raise ValueError("identity does not match the exact existing local r1 definition")
    candidate = candidate_definition(material)
    policy = copy.deepcopy(candidate["policy_snapshot"])
    if candidate["canonical_code"] != BOSS_CODE or candidate["balance_policy_version"] != REVISION:
        raise ValueError("candidate identity or revision mismatch")
    operation_key = f"{PROFILE}:successor:{predecessor_id}"
    incarnation_id = str(uuid5(NAMESPACE_URL, f"raid-incarnation:{operation_key}"))
    next_sequence = sequence + 1
    snapshot = {"identity_id": identity_id, "level": identity["current_level"],
        "xp": 0, "evolution_tier": 0, "predecessor_incarnation_id": predecessor_id,
        "predecessor_respawn_at": respawn_at.isoformat(), "content_revision": REVISION,
        "boss_definition": policy}
    plan = {"version": PLAN_VERSION, "activation_permitted": False,
        "unverified_live_requirements": ["owned_database", "identity_row_lock", "latest_predecessor",
            "deadline_elapsed", "no_unfinished_rooms_reservations_or_settlements", "room_lock_and_bridge_enforce_frozen_policy"],
        "boss_identity_id": identity_id, "incarnation_id": incarnation_id,
        "incarnation_sequence": next_sequence, "state": "SCHEDULED_CANDIDATE_ONLY",
        "open_operation_key": operation_key, "balance_policy_version": REVISION,
        "arena_family": identity["arena_family"],
        "deterministic_respawn_seed": hashlib.sha256(f"{identity_id}:{next_sequence}:{REVISION}".encode()).hexdigest(),
        "ready_after_utc": respawn_at.isoformat(), "boss_state_snapshot": snapshot,
        "runtime_fingerprint_sha256": _runtime_fingerprint()}
    plan["candidate_sha256"] = digest(plan)
    return plan


def _verify_successor_candidate(plan: Mapping, *, require_current_runtime: bool) -> None:
    candidate = copy.deepcopy(dict(plan))
    supplied = candidate.pop("candidate_sha256", None)
    if not supplied or supplied != digest(candidate):
        raise ValueError("candidate hash mismatch")
    if candidate.get("version") != PLAN_VERSION or candidate.get("activation_permitted") is not False:
        raise ValueError("candidate is not a detached non-activating plan")
    fingerprint = candidate.get("runtime_fingerprint_sha256")
    if not isinstance(fingerprint, str) or len(fingerprint) != 64 or any(ch not in "0123456789abcdef" for ch in fingerprint):
        raise ValueError("candidate runtime fingerprint is malformed")
    if require_current_runtime and fingerprint != _runtime_fingerprint():
        raise ValueError("runtime fingerprint changed")
    state = candidate.get("boss_state_snapshot") or {}
    policy = state.get("boss_definition") or {}
    policy_hash = policy.get("content_sha256")
    if (state.get("identity_id") != candidate.get("boss_identity_id")
            or state.get("content_revision") != REVISION
            or candidate.get("balance_policy_version") != REVISION
            or policy.get("content_revision") != REVISION
            or not policy_hash or digest({k: v for k, v in policy.items() if k != "content_sha256"}) != policy_hash):
        raise ValueError("frozen policy or identity mismatch")


def verify_successor_candidate(plan: Mapping) -> None:
    """Fail closed on changed candidate, policy, runtime or activation flag."""
    _verify_successor_candidate(plan, require_current_runtime=True)


def verify_settled_predecessor_candidate(plan: Mapping, *, expected_policy: Mapping) -> None:
    """Check a terminal predecessor's frozen content, independent of current code.

    This is only for a defeated, unblocked predecessor after the identity lock
    and deadline checks. It never authorizes execution of that predecessor:
    room lock and combat bridge continue to use the strict runtime verifier.
    A new successor receives and verifies a fresh fingerprint before creation.
    """
    _verify_successor_candidate(plan, require_current_runtime=False)
    if plan["boss_state_snapshot"]["boss_definition"] != dict(expected_policy):
        raise ValueError("settled predecessor content differs from current approved r2 policy")


__all__ = ["PLAN_VERSION", "prepare_successor_candidate", "verify_successor_candidate", "verify_settled_predecessor_candidate"]
