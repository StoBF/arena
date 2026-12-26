"""A finished r2 predecessor may precede a newly fingerprinted runtime."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from app.services import vault_warden_incarnation_v2 as plans
from app.services.mvp_raid_input import boss_definition, digest


def test_settled_predecessor_retains_frozen_policy_while_live_runtime_stays_strict(monkeypatch):
    material = {"template_item_id": 2, "type": "material", "name": "Test Alloy"}
    identity = {**boss_definition(material), "id": "2d8f44be-c9f3-441b-8793-e8f6190b8700",
                "current_xp": 0, "evolution_tier": 0}
    predecessor = {"id": "f52abb06-e8d7-4883-b249-7c704de93959", "boss_identity_id": identity["id"],
                   "incarnation_sequence": 3, "state": "DEFEATED",
                   "defeated_at": datetime(2026, 11, 17, tzinfo=timezone.utc),
                   "respawn_at": datetime(2026, 11, 18, tzinfo=timezone.utc)}
    monkeypatch.setattr(plans, "_runtime_fingerprint", lambda: "a" * 64)
    plan = plans.prepare_successor_candidate(identity=identity, predecessor=predecessor, opt_in=True)
    expected = deepcopy(plan["boss_state_snapshot"]["boss_definition"])
    plans.verify_successor_candidate(plan)

    monkeypatch.setattr(plans, "_runtime_fingerprint", lambda: "b" * 64)
    with pytest.raises(ValueError, match="runtime fingerprint changed"):
        plans.verify_successor_candidate(plan)  # Live lock/bridge remain strict.
    plans.verify_settled_predecessor_candidate(plan, expected_policy=expected)

    changed_policy = deepcopy(expected)
    changed_policy["reward_policy"]["entries"][0]["quantity"] += 1
    with pytest.raises(ValueError, match="settled predecessor content"):
        plans.verify_settled_predecessor_candidate(plan, expected_policy=changed_policy)
    tampered = deepcopy(plan)
    tampered["boss_state_snapshot"]["boss_definition"]["reward_policy"]["entries"][0]["quantity"] += 1
    tampered["candidate_sha256"] = digest({k: v for k, v in tampered.items() if k != "candidate_sha256"})
    with pytest.raises(ValueError, match="frozen policy"):
        plans.verify_settled_predecessor_candidate(tampered, expected_policy=expected)

    new_plan = plans.prepare_successor_candidate(identity=identity, predecessor=predecessor, opt_in=True)
    assert new_plan["runtime_fingerprint_sha256"] == "b" * 64
    plans.verify_successor_candidate(new_plan)
