"""Disposable PostgreSQL: a completed r2 predecessor survives runtime upgrade."""
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.core import mvp_raid_profile as local
from app.database.session import AsyncSessionLocal
from app.services import vault_warden_incarnation_v2 as verifier
from app.services.raid_lifecycle import RaidIncarnationService
from tests.test_mvp09b_raid_successor import NOW, history


@pytest.fixture(autouse=True)
def owned_data(monkeypatch):
    from demo_owned import DATA
    monkeypatch.setattr(local, "OWNED_DATA", DATA)


@pytest.mark.asyncio
async def test_settled_r2_can_issue_new_runtime_without_mutating_old_plan(async_session, monkeypatch):
    case = await history(async_session, monkeypatch)
    monkeypatch.setenv("MVP_WARDEN_R2_SUCCESSOR", "explicit-local-r2-v1")
    # Simulate a fixed, previously approved runtime while other independent
    # arena work may proceed; the second value below represents the upgrade.
    monkeypatch.setattr(verifier, "_runtime_fingerprint", lambda: "a" * 64)
    async with AsyncSessionLocal() as db:
        current = await RaidIncarnationService(db).schedule_due_local_successor(identity_id=case["identity"].id)
        prior_id = current.id
        frozen = current.boss_state_snapshot["warden_r2_candidate"]
        old_fingerprint = frozen["runtime_fingerprint_sha256"]
        await db.execute(text("UPDATE raid_boss_incarnations SET state='DEFEATED', defeated_at=:defeated, respawn_at=:respawn WHERE id=:id"),
                         {"id": prior_id, "defeated": NOW - timedelta(days=2), "respawn": NOW - timedelta(days=1)})
        await db.commit()
    # The fixture's synthetic defeat has no real victory linkage. Isolate only
    # the upgrade here; normal blocker checks are covered in the existing suite.
    async def already_settled(_service, _predecessor):
        return []
    monkeypatch.setattr(RaidIncarnationService, "_successor_blockers", already_settled)
    monkeypatch.delenv("MVP_WARDEN_R2_SUCCESSOR", raising=False)
    new_fingerprint = "b" * 64 if old_fingerprint != "b" * 64 else "a" * 64
    monkeypatch.setattr(verifier, "_runtime_fingerprint", lambda: new_fingerprint)
    async with AsyncSessionLocal() as db:
        successor = await RaidIncarnationService(db).schedule_due_local_successor(identity_id=case["identity"].id)
        assert successor.incarnation_sequence == 3 and successor.balance_policy_version == "mvp-vault-warden-r2"
        assert successor.boss_state_snapshot["warden_r2_candidate"]["runtime_fingerprint_sha256"] == new_fingerprint
        old = (await db.execute(text("SELECT boss_state_snapshot FROM raid_boss_incarnations WHERE id=:id"), {"id": prior_id})).scalar_one()
        assert old["warden_r2_candidate"] == frozen
        assert (await RaidIncarnationService(db).schedule_due_local_successor(identity_id=case["identity"].id)).id == successor.id
