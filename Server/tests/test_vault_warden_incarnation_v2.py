"""Detached successor preparation; no database, scheduling or worker access."""
import copy
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

import pytest

from app.core.mvp_raid_profile import PROFILE
from app.services.mvp_raid_input import boss_definition, digest
from app.services import vault_warden_incarnation_v2 as candidate


def rows():
    material = {"template_item_id": 2, "type": "material", "name": "Test Alloy"}
    identity = {**boss_definition(material), "id": "2d8f44be-c9f3-441b-8793-e8f6190b8700",
                "current_xp": 0, "evolution_tier": 0}
    predecessor = {"id": "f52abb06-e8d7-4883-b249-7c704de93959", "boss_identity_id": identity["id"],
        "incarnation_sequence": 3, "state": "DEFEATED",
        "defeated_at": datetime(2026, 11, 17, tzinfo=timezone.utc),
        "respawn_at": datetime(2026, 11, 18, tzinfo=timezone.utc)}
    return identity, predecessor


def test_opt_in_plan_preserves_input_identity_history_and_frozen_reward():
    identity, predecessor = rows()
    before = copy.deepcopy((identity, predecessor))
    plan = candidate.prepare_successor_candidate(identity=identity, predecessor=predecessor, opt_in=True)
    candidate.verify_successor_candidate(plan)
    assert (identity, predecessor) == before
    assert plan == candidate.prepare_successor_candidate(identity=identity, predecessor=predecessor, opt_in=True)
    assert plan["boss_identity_id"] == identity["id"]
    assert plan["incarnation_sequence"] == 4
    assert plan["incarnation_id"] == str(uuid5(NAMESPACE_URL, f"raid-incarnation:{PROFILE}:successor:{predecessor['id']}"))
    assert plan["state"] == "SCHEDULED_CANDIDATE_ONLY" and plan["activation_permitted"] is False
    assert plan["ready_after_utc"] == "2026-11-18T00:00:00+00:00"
    frozen = plan["boss_state_snapshot"]["boss_definition"]
    assert frozen["content_revision"] == "mvp-vault-warden-r2"
    assert frozen["reward_policy"] == identity["policy_snapshot"]["reward_policy"]
    assert frozen["contribution_policy"] == identity["policy_snapshot"]["contribution_policy"]
    assert frozen["local_profile"] == identity["policy_snapshot"]["local_profile"]
    assert len(frozen["boss_combatant"]["skills"]) == 3


def test_opt_in_and_defeated_identity_matching_are_required():
    identity, predecessor = rows()
    with pytest.raises(ValueError):
        candidate.prepare_successor_candidate(identity=identity, predecessor=predecessor)
    for changed in (dict(predecessor, state="OPEN"), dict(predecessor, boss_identity_id="5bba36f7-a429-4915-bb30-67e4c30e5fc4"),
                    dict(predecessor, incarnation_sequence=0), dict(predecessor, respawn_at="2026-11-16T00:00:00+00:00"),
                    dict(predecessor, respawn_at="2026-11-18T00:00:00")):
        with pytest.raises(ValueError):
            candidate.prepare_successor_candidate(identity=identity, predecessor=changed, opt_in=True)
    changed_identity = copy.deepcopy(identity)
    changed_identity["policy_snapshot"]["reward_policy"]["entries"][0]["quantity"] = 5
    with pytest.raises(ValueError):
        candidate.prepare_successor_candidate(identity=changed_identity, predecessor=predecessor, opt_in=True)


def test_hashes_detect_plan_policy_and_runtime_drift(monkeypatch):
    identity, predecessor = rows()
    plan = candidate.prepare_successor_candidate(identity=identity, predecessor=predecessor, opt_in=True)
    changed = copy.deepcopy(plan)
    changed["boss_state_snapshot"]["boss_definition"]["reward_policy"]["entries"][0]["quantity"] = 5
    with pytest.raises(ValueError, match="candidate hash"):
        candidate.verify_successor_candidate(changed)
    changed["candidate_sha256"] = digest({k: v for k, v in changed.items() if k != "candidate_sha256"})
    with pytest.raises(ValueError, match="frozen policy"):
        candidate.verify_successor_candidate(changed)
    monkeypatch.setattr(candidate, "_runtime_fingerprint", lambda: "different-runtime")
    with pytest.raises(ValueError, match="runtime fingerprint"):
        candidate.verify_successor_candidate(plan)
