"""HTTP safety boundary checks for the canonical lifecycle router."""
from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_canonical_room_mutation_is_fail_closed(test_client, test_user_token):
    response = await test_client.post(
        "/raid-v2/rooms",
        headers={"Authorization": f"Bearer {test_user_token}", "Idempotency-Key": "api-room-1"},
        json={"incarnation_id": "missing", "category": "SOLO"},
    )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "RAID_FEATURE_DISABLED"


@pytest.mark.asyncio
async def test_canonical_catalog_is_readable_when_empty(test_client):
    response = await test_client.get("/raid-v2/catalog")
    assert response.status_code == 200
    assert response.json()["catalog"] is None
