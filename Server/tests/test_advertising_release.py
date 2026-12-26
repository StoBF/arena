"""Closed-test advertising fixes on an explicitly disposable PostgreSQL DB."""
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import struct
from uuid import uuid4
import zlib

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.database.models.combat_execution import CombatExecutionJob
from app.database.models.sponsorship import SponsorBoardBinding, SponsorCampaign, SponsorCreative
from app.services.sponsor_asset_storage import storage_root, decoder_python, uploaded_catalog
from app.services.sponsor_boards import SponsorBoards
from tests.test_closed_upgrade_scheduling import enqueue, POLICY
from tests.test_sponsor_boards import isolated_jobs
from tests.test_sponsorship import operator, reset_ads, active_campaign
from tests.test_mvp08_sponsor_upload import chunk, configured_storage, upload


def distinct_png(color):
    width, height = 400, 100
    rows = (b"\0" + bytes((*color, 255)) * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


@pytest.mark.asyncio
async def test_two_uploaded_creatives_freeze_in_order_withdraw_and_persist(test_client, operator, async_session, configured_storage):
    headers = operator[1]
    uploaded = []
    for color in ((225, 35, 40), (20, 130, 245)):
        response = await upload(test_client, headers, distinct_png(color))
        assert response.status_code == 201, response.text
        uploaded.append(response.json())
    assert uploaded[0]["sha256"] != uploaded[1]["sha256"]
    code = "rotation_" + uuid4().hex
    response = await test_client.post("/sponsorship/admin/sponsors", headers=headers,
        json={"code": code, "display_name": "Red and Blue Studio", "category": "demo", "demo": True})
    assert response.status_code == 201
    now = datetime.now(timezone.utc)
    response = await test_client.post("/sponsorship/admin/campaigns", headers=headers, json={
        "sponsor_id": response.json()["id"], "code": code, "name": "Red and Blue Rotation",
        "starts_at": (now - timedelta(minutes=1)).isoformat(), "ends_at": (now + timedelta(days=1)).isoformat(),
        "placement_codes": ["signal_north_west"], "locales": ["en"], "priority": 100})
    assert response.status_code == 201, response.text
    campaign = response.json()
    creative_ids = []
    for asset in uploaded:
        response = await test_client.post("/sponsorship/admin/creatives", headers=headers,
            json={"campaign_id": campaign["id"], "format": "image", "asset_key": asset["asset_key"], "locale": "en", "alt_text": "Owned color fixture"})
        assert response.status_code == 201, response.text
        creative = response.json()
        creative_ids.append(creative["id"])
        response = await test_client.post(f'/sponsorship/admin/creatives/{creative["id"]}/review', headers=headers,
            json={"expected_version": creative["version"], "status": "approved", "review_note": "Reviewed color fixture"})
        assert response.status_code == 200
    for state in ("pending_review", "approved", "active"):
        response = await test_client.post(f'/sponsorship/admin/campaigns/{campaign["id"]}/transition', headers=headers,
            json={"expected_version": campaign["version"], "status": state})
        assert response.status_code == 200, response.text
        campaign = response.json()
    job_id = await enqueue(async_session, "signal_ring_v1")
    job = await async_session.get(CombatExecutionJob, job_id, populate_existing=True)
    original = (job.input_checksum, dict(job.payload), job.state)
    service = SponsorBoards(async_session)
    assert await service.freeze_admitted(job.battle_uuid)
    await async_session.commit()
    binding = await async_session.get(SponsorBoardBinding, job.battle_uuid)
    assert binding.assignments["signal_north_west"]["playlists"]["en"] == creative_ids
    delivery = await service._delivery("match:test", job, "en")
    board = delivery["boards"][0]
    assert not board["fallback"] and board["rotation"]["rule"] == "battle_clock_v1"
    assert board["rotation"]["interval_ms"] == 15000
    assert [creative["sha256"] for creative in board["rotation"]["creatives"]] == [asset["sha256"] for asset in uploaded]
    assert delivery["boards"][1]["fallback"]
    assert (job.input_checksum, dict(job.payload), job.state) == original
    # Fresh metadata/catalog reads recover the same immutable bytes from disk.
    for asset in uploaded:
        response = await test_client.get("/sponsorship/assets/" + asset["sha256"] + ".png")
        assert response.status_code == 200 and hashlib.sha256(response.content).hexdigest() == asset["sha256"]
        assert uploaded_catalog()[asset["asset_key"]]["sha256"] == asset["sha256"]
    # Loss of one member preserves its frozen index rather than shifting rotation.
    creative = await async_session.get(SponsorCreative, creative_ids[1])
    creative.moderation_status = "rejected"
    await async_session.commit()
    damaged = (await service._delivery("match:test", job, "en"))["boards"][0]
    assert damaged["rotation"]["creatives"][0]["sha256"] == uploaded[0]["sha256"]
    assert damaged["rotation"]["creatives"][1] is None
    response = await test_client.post(f'/sponsorship/admin/campaigns/{campaign["id"]}/transition', headers=headers,
        json={"expected_version": campaign["version"], "status": "expired"})
    assert response.status_code == 200
    withdrawn = (await service._delivery("match:test", job, "en"))["boards"][0]
    assert withdrawn["fallback"] and withdrawn["creative"] is None
    assert (await async_session.get(SponsorBoardBinding, job.battle_uuid)).assignments == binding.assignments


@pytest.mark.asyncio
async def test_status_names_actual_unavailable_decoder_without_paths(test_client, monkeypatch, configured_storage):
    monkeypatch.setattr(settings, "SPONSOR_IMAGE_DECODER_PYTHON", str(configured_storage / "missing.exe"))
    response = await test_client.get("/sponsorship/status")
    assert response.status_code == 200
    status = response.json()
    assert status["available"] and status["schema_available"] and status["storage_available"]
    assert not status["upload_available"] and not status["decoder_available"]
    assert status["causes"][0]["code"] == "SPONSOR_UPLOAD_DECODER_NOT_CONFIGURED"
    assert str(configured_storage) not in response.text
    assert status["authentication"] == "current_database_admin_required"


def test_normal_profile_has_persistent_upload_defaults(monkeypatch):
    import sys
    monkeypatch.setattr(settings, "SPONSOR_ASSET_DIRECTORY", "")
    monkeypatch.setattr(settings, "SPONSOR_IMAGE_DECODER_PYTHON", "")
    root = Path(__file__).resolve().parents[2]
    assert storage_root(required=True) == root / "data/sponsorship"
    assert decoder_python() == Path(sys.executable)


@pytest.mark.asyncio
async def test_status_and_upload_agree_default_runtime(test_client, operator, monkeypatch, configured_storage):
    # The server's installed runtime may use Pillow or the Control Center's Qt
    # codec. Readiness must exercise the same actual decoder as uploads.
    monkeypatch.setattr(settings, "SPONSOR_IMAGE_DECODER_PYTHON", "")
    status = (await test_client.get("/sponsorship/status")).json()
    assert status["upload_available"] and status["decoder_available"]
    response = await upload(test_client, operator[1])
    assert response.status_code == 201,response.text
    assert response.json()["canonicalized"]


@pytest.mark.asyncio
@pytest.mark.parametrize("advertising_failure", [False, True])
async def test_claim_race_and_optional_failure_isolation(test_client, operator, async_session, monkeypatch, advertising_failure):
    from app.services.battle_execution.store import ExecutionStore
    await active_campaign(test_client, operator[1], placements=["signal_north_west"], locales=["en"])
    job_id = await enqueue(async_session, "signal_ring_v1")
    job = await async_session.get(CombatExecutionJob, job_id, populate_existing=True)
    assert await async_session.get(SponsorBoardBinding, job.battle_uuid) is None
    original = job.input_checksum
    if advertising_failure:
        async def broken(*args):
            raise RuntimeError("controlled optional advertising failure")
        monkeypatch.setattr(SponsorBoards, "freeze_admitted", broken)
    lease = await ExecutionStore(async_session, POLICY).claim("advertising-race-regression", source_sha256=job.source_sha256)
    assert lease and lease.job_id == job_id
    await async_session.commit()
    binding = await async_session.get(SponsorBoardBinding, job.battle_uuid)
    assert (binding is None) is advertising_failure
    fresh = await async_session.get(CombatExecutionJob, job_id, populate_existing=True)
    assert fresh.state == "LEASED" and fresh.input_checksum == original
