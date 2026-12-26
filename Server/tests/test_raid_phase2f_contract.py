"""Focused Phase 2F API/flag contract checks."""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.main import app


@pytest.mark.asyncio
async def test_canonical_read_surface_and_disabled_marker(test_client):
    response = await test_client.get("/raid-v2/catalog")
    assert response.status_code == 200
    payload = response.json()
    assert "feature_enabled" in payload
    assert payload["feature_enabled"] is False
    assert "/raid-v2/calendar" in app.openapi()["paths"]
    assert "/raid-v2/bosses/{identity_id}" in app.openapi()["paths"]


def test_phase2f_defaults_remain_fail_closed():
    assert settings.RAID_V2_ENABLED is False
    assert settings.RAID_WRITES_ENABLED is False
    assert settings.RAID_COMBAT_BRIDGE_ENABLED is False
    assert settings.RAID_SETTLEMENT_ENABLED is False
