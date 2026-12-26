"""Candidate-only content checks: no database writes or catalog publication."""
import copy

from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.mvp_raid_input import BOSS_CODE, CONTENT_REVISION, boss_definition, digest
from app.services.vault_warden_content_v2 import candidate_definition


def test_candidate_preserves_original_identity_rewards_and_old_definition():
    material = {"template_item_id": 2, "type": "material", "name": "Test Alloy"}
    original_material = copy.deepcopy(material)
    old_before = boss_definition(material)
    new = candidate_definition(material)
    old_after = boss_definition(material)
    assert old_after == old_before and material == original_material
    assert old_before["balance_policy_version"] == CONTENT_REVISION == "mvp-vault-warden-r1"
    assert new["canonical_code"] == old_before["canonical_code"] == BOSS_CODE
    assert new["balance_policy_version"] == "mvp-vault-warden-r2"
    assert new["max_heroes"] == old_before["max_heroes"] == 5
    for key in ("local_profile", "reward_policy", "contribution_policy", "respawn_seconds"):
        assert new["policy_snapshot"][key] == old_before["policy_snapshot"][key]
    policy = new["policy_snapshot"]
    snapshot = CombatantSnapshot.model_validate(policy["boss_combatant"])
    assert snapshot.snapshot_diagnostics["content_revision"] == "mvp-vault-warden-r2"
    assert snapshot.snapshot_diagnostics["presentation_boss_key"] == policy["presentation_boss_key"]
    assert {skill.skill_code for skill in snapshot.skills} == {"vault_breaker", "stone_sweep", "fault_slam"}
    assert policy["experimental_kit"]["publication"] == "NOT_APPROVED_EXPERIMENTAL"
    without_hash = {key: value for key, value in policy.items() if key != "content_sha256"}
    assert policy["content_sha256"] == digest(without_hash)
    assert candidate_definition(material) == new
