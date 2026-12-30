"""Narrow local capability checks against the owned UNIT connection."""
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
import pytest

from app.core.config import settings
from app.core.mvp_raid_profile import PROFILE, OWNED_DATA, configured, marker, matches_policy, require_owned
from tests.migration_assertions import current_source_head


def local_settings(monkeypatch):
    for name, value in dict(MVP_RAID_PROFILE=PROFILE, MVP_RAID_OWNED_DATA_DIRECTORY=str(OWNED_DATA),
                            MVP_RAID_ACTIVATION_ID=str(uuid4()), MVP_RAID_MATERIAL_TEMPLATE_ID=1).items():
        monkeypatch.setattr(settings, name, value)


@pytest.mark.asyncio
async def test_local_capability_binds_actual_owned_unit_and_never_claims_public_approval(async_session, monkeypatch):
    local_settings(monkeypatch)
    context = await require_owned(async_session)
    assert context["database"] == "arena_gate2ec_unit_test"
    assert context["schema_revision"] == current_source_head()
    assert context["development_only"] and context["production_launch_approved"] is False
    assert context["whole_combat_proven"] is False
    assert marker()["permanent_death"] is False and marker()["absorption"] is False
    assert marker()["boss_progression"] is False and marker()["currency_rewards"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [
    ("MVP_RAID_PROFILE", ""),
    ("APP_ENV", "production"),
    ("MVP_RAID_OWNED_DATA_DIRECTORY", str(Path("D:/unowned-raid"))),
    ("MVP_RAID_ACTIVATION_ID", "not-a-uuid"),
    ("DATABASE_URL", "postgresql+asyncpg://unowned@127.0.0.1:5432/unowned"),
])
async def test_local_capability_rejects_missing_or_forged_activation_before_any_authority(async_session, monkeypatch, field, value):
    local_settings(monkeypatch)
    monkeypatch.setattr(settings, field, value)
    assert not configured()
    with pytest.raises(HTTPException) as failure:
        await require_owned(async_session)
    assert failure.value.status_code == 503
    assert failure.value.detail["code"] == "MVP_RAID_PROFILE_REJECTED"


def test_frozen_nonfatal_marker_is_exact_and_does_not_accept_bool_as_revision():
    assert matches_policy({"local_profile": marker()})
    for key, value in [("version", True), ("permanent_death", True), ("currency_rewards", True)]:
        invalid = marker()
        invalid[key] = value
        assert not matches_policy({"local_profile": invalid})
    assert not matches_policy({})
