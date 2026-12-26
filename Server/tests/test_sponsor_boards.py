"""Physical board contracts using the isolated PostgreSQL fixture only."""
import asyncio
from dataclasses import replace

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from app.database.models.combat_execution import CombatExecutionJob
from app.database.models.sponsorship import SponsorBoardBinding, SponsorCampaign
from app.domain.sponsorship import BOARD_ARENAS, PLACEMENTS
from app.services.sponsor_boards import SponsorBoards, schedule_admission_binding
from tests.test_closed_upgrade_scheduling import enqueue, POLICY
from tests.test_sponsorship import operator, reset_ads, active_campaign

SLOTS = list(BOARD_ARENAS["signal_ring_v1"]["slots"])

@pytest_asyncio.fixture(autouse=True)
async def isolated_jobs(async_session, monkeypatch):
    monkeypatch.setenv("FIXED_BETTING_ENABLED", "false")
    monkeypatch.setattr("app.services.sponsor_boards.schedule_admission_binding", lambda *_: None)
    await async_session.execute(text("TRUNCATE sponsor_board_bindings, combat_execution_jobs CASCADE"))
    await async_session.execute(text("UPDATE combat_execution_budget SET policy_checksum=NULL, policy_json=NULL"))
    await async_session.commit()

@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 1, 2, 3])
async def test_distinct_physical_slots_rotation_and_frozen_gameplay(test_client, operator, async_session, count):
    campaigns = []
    for _ in range(count):
        _, campaign, _ = await active_campaign(test_client, operator[1], placements=SLOTS)
        campaigns.append(campaign)
    policy = replace(POLICY, max_queued=32)
    combinations = set()
    for _ in range(8 if count == 3 else 1):
        job_id = await enqueue(async_session, "signal_ring_v1", policy)
        job = await async_session.get(CombatExecutionJob, job_id, populate_existing=True)
        before = (job.input_checksum, job.payload, job.state, job.battle_id, job.policy_json)
        table_counts = {}
        for table in ("fixed_bet_tickets", "fixed_bet_receipts", "battle_results"):
            table_counts[table] = await async_session.scalar(text("SELECT count(*) FROM " + table))
        service = SponsorBoards(async_session)
        assert await service.freeze_admitted(job.battle_uuid)
        await async_session.commit()
        fresh = await async_session.get(CombatExecutionJob, job_id, populate_existing=True)
        assert (fresh.input_checksum, fresh.payload, fresh.state, fresh.battle_id, fresh.policy_json) == before
        for table, expected in table_counts.items():
            assert await async_session.scalar(text("SELECT count(*) FROM " + table)) == expected
        left = await service._delivery("match:test", fresh, "uk")
        right = await service._delivery("match:test", fresh, "pl")
        assert left["bound"] and left["billable"] is False and 0 < left["validity_seconds"] <= 60
        assert [item["slot_id"] for item in left["boards"]] == SLOTS
        assert [item.get("campaign_id") for item in left["boards"]] == [item.get("campaign_id") for item in right["boards"]]
        assigned = [b["campaign_id"] for b in left["boards"] if not b["fallback"]]
        assert len(assigned) == min(count, 2) and len(set(assigned)) == len(assigned)
        combinations.add(tuple(sorted(assigned)))
        frozen = (await async_session.get(SponsorBoardBinding, job.battle_uuid)).assignments
        assert await service.freeze_admitted(job.battle_uuid)
        assert (await async_session.get(SponsorBoardBinding, job.battle_uuid)).assignments == frozen
        if assigned:
            campaign = await async_session.get(SponsorCampaign, assigned[0])
            campaign.status = "paused"
            await async_session.commit()
            withdrawn = await service._delivery("match:test", fresh, "en")
            board = next(b for b in withdrawn["boards"] if b.get("campaign_id") == assigned[0])
            assert board["fallback"] and board["creative"] is None
            campaign.status = "active"
            await async_session.commit()
    if count == 3:
        assert len(combinations) >= 2

def test_physical_catalog_limit_and_unique_ids():
    ids = [slot for arena in BOARD_ARENAS.values() for slot in arena["slots"]]
    assert len(ids) == len(set(ids)) == 8
    assert all(PLACEMENTS[slot]["display_rules"]["max_texture_bytes"] == 262144 for slot in ids)
    assert all(PLACEMENTS[slot]["formats"] == ["image"] for slot in ids)


@pytest.mark.asyncio
async def test_admission_commit_schedules_binding_without_a_viewer(test_client, operator, async_session, monkeypatch):
    await active_campaign(test_client, operator[1], placements=SLOTS)
    monkeypatch.setattr("app.services.sponsor_boards.schedule_admission_binding", schedule_admission_binding)
    job_id = await enqueue(async_session, "signal_ring_v1")
    job = await async_session.get(CombatExecutionJob, job_id, populate_existing=True)
    # Poll independently; the production callback opens a separate session.
    binding = None
    for _ in range(40):
        await asyncio.sleep(0.1)
        binding = await async_session.get(SponsorBoardBinding, job.battle_uuid, populate_existing=True)
        if binding:
            break
    assert binding and sum(value is not None for value in binding.assignments.values()) == 1
