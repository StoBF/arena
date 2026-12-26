"""Concurrent first-party telemetry and actual kernel input/result isolation."""
import asyncio
import pytest
from sqlalchemy import func, select
from app.database.models.sponsorship import SponsorContextBinding, SponsorDailyAggregate, SponsorDisplay
from app.services.battle_execution.contract import checksum
from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_current_behavior_smoke import _state
from tests.test_sponsorship import active_campaign, operator, reset_ads  # fixtures shared explicitly


@pytest.mark.asyncio
async def test_concurrent_context_preparation_has_one_pinned_assignment(test_client, operator, test_user_token, async_session):
    _, campaign, _ = await active_campaign(test_client, operator[1])
    headers = {"Authorization": "Bearer " + test_user_token}
    async def prepare():
        response = await test_client.post("/sponsorship/presentations", headers=headers,
            json={"context": "hero_generation", "locale": "pl"})
        assert response.status_code == 200, response.text
        return response.json()
    left, right = await asyncio.gather(prepare(), prepare())
    assert left["context_key"] == right["context_key"]
    assert left["placements"] == right["placements"]
    assert left["placements"][0]["campaign_id"] == campaign["id"]
    assert left["presentation_nonce"] != right["presentation_nonce"]
    assert await async_session.scalar(select(func.count()).select_from(SponsorContextBinding)) == 1


@pytest.mark.asyncio
async def test_simultaneous_duplicate_reports_count_once(test_client, operator, test_user_token, async_session):
    await active_campaign(test_client, operator[1])
    headers = {"Authorization": "Bearer " + test_user_token}
    delivery = (await test_client.post("/sponsorship/presentations", headers=headers,
        json={"context": "auction"})).json()
    async def report():
        response = await test_client.post("/sponsorship/displays", headers=headers, json={
            "presentation_nonce": delivery["presentation_nonce"], "placement_code": "auction_banner"})
        assert response.status_code == 200, response.text
        return response.json()
    left, right = await asyncio.gather(report(), report())
    assert sorted((left["duplicate"], right["duplicate"])) == [False, True]
    assert left["billable"] is right["billable"] is False
    assert await async_session.scalar(select(func.count()).select_from(SponsorDisplay)) == 1
    assert await async_session.scalar(select(func.sum(SponsorDailyAggregate.untrusted_displays))) == 1


@pytest.mark.asyncio
async def test_actual_kernel_checksums_unchanged_by_sponsor_state_and_measurement(test_client, operator, test_user_token):
    initial = _state()
    input_before = initial.model_dump(mode="json")
    checksum_before = checksum(input_before)
    result_before = run_battle(initial, max_ticks=20).model_dump(mode="json")
    assert result_before["total_ticks"] == 20 and result_before["total_events"] > 0
    await active_campaign(test_client, operator[1])
    headers = {"Authorization": "Bearer " + test_user_token}
    delivery = (await test_client.post("/sponsorship/presentations", headers=headers,
        json={"context": "hub"})).json()
    assert delivery["placements"][0]["fallback"] is False
    response = await test_client.post("/sponsorship/displays", headers=headers, json={
        "presentation_nonce": delivery["presentation_nonce"], "placement_code": delivery["placements"][0]["code"]})
    assert response.status_code == 200
    input_after = initial.model_dump(mode="json")
    result_after = run_battle(initial, max_ticks=20).model_dump(mode="json")
    assert input_before == input_after and checksum_before == checksum(input_after)
    assert result_before == result_after and checksum(result_before) == checksum(result_after)
    # No normalization and no extra events are permitted by this comparison.
