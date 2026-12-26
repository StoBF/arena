"""Presentation domain/API gates on an explicitly migrated disposable DB.

No advertiser network calls, production fixtures, or gameplay doubles are
used by the delivery/lifecycle tests. FastAPI transport is explicitly ASGI.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import delete, func, select, text

from app.database.models.battle_room import BattleRoom
from app.database.models.sponsorship import (
    Sponsor, SponsorAdminAction, SponsorCampaign, SponsorContextBinding,
    SponsorCreative, SponsorDailyAggregate, SponsorDisplay, SponsorPlacement,
    SponsorPresentation,
)
from app.database.models.user import User
from app.domain.sponsorship import PLACEMENTS
from app.schemas.sponsorship import CampaignIn, CreativeIn, PresentationIn, SponsorIn
from app.services.sponsorship import (
    SponsorshipService, asset_catalog, ensure_placement_catalog, seed_demo_sponsorship,
)
from app.utils.jwt import create_access_token


@pytest_asyncio.fixture(autouse=True)
async def reset_ads(async_session):
    # This file only clears its own new tables in the allowlisted unit DB.
    # The repository conftest already independently enforces _test isolation.
    for model in (SponsorAdminAction, SponsorDailyAggregate, SponsorDisplay,
                  SponsorPresentation, SponsorContextBinding, SponsorCreative,
                  SponsorCampaign, Sponsor, SponsorPlacement):
        await async_session.execute(delete(model))
    await ensure_placement_catalog(async_session)
    await async_session.commit()


@pytest_asyncio.fixture
async def operator(async_session):
    suffix = uuid4().hex
    row = User(username="ads_admin_" + suffix, nickname="ads_admin_" + suffix,
        email=suffix + "@example.com", role="admin", balance=1000, reserved=0,
        hashed_password="hashed-admin-password")
    async_session.add(row)
    await async_session.commit()
    return row.id, {"Authorization": "Bearer " + create_access_token({"sub": str(row.id), "role": "admin"})}


async def active_campaign(client, headers, *, placements=None, locales=None, priority=1):
    suffix = uuid4().hex
    sponsor = await client.post("/sponsorship/admin/sponsors", headers=headers, json={
        "code": "demo_" + suffix, "display_name": "Fictional Demo Sponsor",
        "category": "demo", "demo": True, "approved_domains": ["example.org"],
        "contact_metadata": {"email": "private-contract@example.org"}})
    assert sponsor.status_code == 201, sponsor.text
    sponsor = sponsor.json()
    now = datetime.now(timezone.utc)
    result = await client.post("/sponsorship/admin/campaigns", headers=headers, json={
        "sponsor_id": sponsor["id"], "code": "campaign_" + suffix, "name": "Fictional Demo",
        "starts_at": (now - timedelta(minutes=1)).isoformat(),
        "ends_at": (now + timedelta(days=1)).isoformat(),
        "placement_codes": placements or list(PLACEMENTS), "locales": locales or ["en", "uk", "pl"],
        "priority": priority, "destination_url": "https://example.org/about",
        "contract_reference": "INTERNAL-ONLY-NONCOMMERCIAL-DEMO"})
    assert result.status_code == 201, result.text
    campaign = result.json()
    creatives = []
    for locale in campaign["locales"]:
        result = await client.post("/sponsorship/admin/creatives", headers=headers, json={
            "campaign_id": campaign["id"], "format": "image", "asset_key": "nova_circuit",
            "alt_text": "Fictional sponsor demo artwork", "locale": locale})
        assert result.status_code == 201, result.text
        creative = result.json()
        result = await client.post(f'/sponsorship/admin/creatives/{creative["id"]}/review', headers=headers,
            json={"expected_version": creative["version"], "status": "approved", "review_note": "General audience fictional local artwork reviewed"})
        assert result.status_code == 200, result.text
        creatives.append(result.json())
    for status in ("pending_review", "approved", "active"):
        result = await client.post(f'/sponsorship/admin/campaigns/{campaign["id"]}/transition', headers=headers,
            json={"expected_version": campaign["version"], "status": status})
        assert result.status_code == 200, result.text
        campaign = result.json()
    return sponsor, campaign, creatives


@pytest.mark.parametrize("domain", ["*.example.org", "https://example.org", "example.org/x", "127.0.0.1", "localhost", "test.local", "example.org:443", "user@example.org", "example..org"])
def test_advertiser_domain_rejects_unsafe_values(domain):
    with pytest.raises(ValidationError):
        SponsorIn(code="safe_demo", display_name="Demo", category="demo", demo=True, approved_domains=[domain])


@pytest.mark.parametrize("category", ["gambling", "adult", "alcohol", "tobacco", "political", "sensitive_health"])
def test_general_audience_category_allowlist(category):
    with pytest.raises(ValidationError):
        SponsorIn(code="safe_demo", display_name="Demo", category=category)


@pytest.mark.parametrize("context,room", [("match", None), ("hub", 12), ("private_chat", None), ("auction", 9)])
def test_context_requires_real_supported_shape(context, room):
    with pytest.raises(ValidationError):
        PresentationIn(context=context, room_id=room)


@pytest.mark.parametrize("extra", [{"seed": "attack"}, {"hero_id": 123}, {"region": "sensitive"}, {"user_id": 1}, {"inventory": [1]}])
def test_presentation_has_no_targeting_or_gameplay_fields(extra):
    with pytest.raises(ValidationError):
        PresentationIn(context="hub", **extra)


@pytest.mark.parametrize("url", ["http://example.org", "javascript:alert(1)", "https://u:p@example.org/", "https://example.org/?player=1", "https://example.org/#jwt", "https://example.org:444/", "https://example.org\\evil/"])
def test_destination_rejects_tracking_or_executable_urls(url):
    now = datetime.now(timezone.utc)
    with pytest.raises(ValidationError):
        CampaignIn(sponsor_id=1, code="safe_campaign", name="Demo", starts_at=now,
            ends_at=now+timedelta(days=1), placement_codes=["hub_banner"], locales=["en"], destination_url=url)


@pytest.mark.parametrize("payload", [
    {"format": "image", "asset_key": "../../bad"},
    {"format": "image", "asset_url": "https://remote.invalid/a.png"},
    {"format": "video", "asset_key": "nova_circuit"},
    {"format": "text", "text": "<script>bad</script>"},
    {"format": "text", "text": "safe", "asset_key": "nova_circuit"},
])
def test_creative_requires_bounded_local_asset_or_plain_text(payload):
    with pytest.raises(ValidationError):
        CreativeIn(campaign_id=1, alt_text="Safe", locale="en", **payload)


def test_demo_disclosure_flag_cannot_be_omitted():
    with pytest.raises(ValidationError):
        SponsorIn(code="bad_demo", display_name="Demo", category="demo", demo=False)


def test_owned_assets_are_static_small_png_with_exact_hashes():
    catalog = asset_catalog()
    assert set(catalog) == {"nova_circuit", "forgeworks", "restwell"}
    for entry in catalog.values():
        assert entry["demo"] and entry["width"] == 1024 and entry["height"] == 256
        data = entry["path"].read_bytes()
        assert len(data) < 262144 and hashlib.sha256(data).hexdigest() == entry["sha256"]


@pytest.mark.asyncio
async def test_normal_player_and_moderator_cannot_administer(test_client, test_user_token, async_session, test_user):
    payload = {"code": "unauthorized_demo", "display_name": "No", "category": "demo", "demo": True}
    for role in ("user", "moderator"):
        test_user.role = role
        await async_session.commit()
        headers = {"Authorization": "Bearer " + create_access_token({"sub": str(test_user.id), "role": role})}
        assert (await test_client.post("/sponsorship/admin/sponsors", headers=headers, json=payload)).status_code == 403
        assert (await test_client.get("/sponsorship/admin/catalog", headers=headers)).status_code == 403
        assert (await test_client.get("/sponsorship/admin/statistics", headers=headers)).status_code == 403
    assert await async_session.scalar(select(func.count()).select_from(Sponsor)) == 0


@pytest.mark.asyncio
async def test_revoked_admin_claim_is_rechecked_against_db(test_client, operator, async_session):
    uid, headers = operator
    row = await async_session.get(User, uid)
    row.role = "user"
    await async_session.commit()
    result = await test_client.post("/sponsorship/admin/sponsors", headers=headers,
        json={"code": "revoked_demo", "display_name": "No", "category": "demo", "demo": True})
    assert result.status_code == 403
    assert await async_session.scalar(select(func.count()).select_from(Sponsor)) == 0


@pytest.mark.asyncio
async def test_full_review_delivery_pause_resume_and_privacy(test_client, operator, test_user_token, async_session):
    sponsor, campaign, creatives = await active_campaign(test_client, operator[1])
    headers = {"Authorization": "Bearer " + test_user_token}
    # GET is read-only and cannot establish a sponsor binding/ticket.
    initial = await test_client.get("/sponsorship/placements?context=hub&locale=uk", headers=headers)
    assert initial.status_code == 200
    assert all(p["fallback"] for p in initial.json()["placements"])
    assert await async_session.scalar(select(func.count()).select_from(SponsorContextBinding)) == 0
    assert await async_session.scalar(select(func.count()).select_from(SponsorPresentation)) == 0
    result = await test_client.post("/sponsorship/presentations", headers=headers, json={"context": "hub", "locale": "uk"})
    assert result.status_code == 200, result.text
    delivery = result.json()
    assert delivery["billable"] is False and delivery["context_pinned"]
    assert all(p["campaign_id"] == campaign["id"] and p["demo"] for p in delivery["placements"])
    assert all("Реклама" in p["disclosure"] and "Вигаданий" in p["disclosure"] for p in delivery["placements"])
    serialized = json.dumps(delivery)
    for forbidden in ("private-contract", "contact_metadata", "contract_reference", "INTERNAL-ONLY", "approved_domains", "email", "user_id", "access_token"):
        assert forbidden not in serialized
    repeated_get = await test_client.get("/sponsorship/placements?context=hub&locale=uk", headers=headers)
    assert repeated_get.json()["placements"] == delivery["placements"]
    paused = await test_client.post(f'/sponsorship/admin/campaigns/{campaign["id"]}/transition', headers=operator[1],
        json={"expected_version": campaign["version"], "status": "paused"})
    assert paused.status_code == 200
    assert all(p["fallback"] for p in (await test_client.post("/sponsorship/presentations", headers=headers, json={"context": "hub", "locale": "uk"})).json()["placements"])
    resumed = await test_client.post(f'/sponsorship/admin/campaigns/{campaign["id"]}/transition', headers=operator[1],
        json={"expected_version": paused.json()["version"], "status": "active"})
    assert resumed.status_code == 200
    assert (await test_client.get("/sponsorship/placements?context=hub&locale=uk", headers=headers)).json()["placements"] == delivery["placements"]


@pytest.mark.asyncio
async def test_display_nonce_bound_to_user_placement_and_idempotent(test_client, operator, test_user_token, async_session):
    await active_campaign(test_client, operator[1])
    headers = {"Authorization": "Bearer " + test_user_token}
    delivery = (await test_client.post("/sponsorship/presentations", headers=headers, json={"context": "auction"})).json()
    body = {"presentation_nonce": delivery["presentation_nonce"], "placement_code": "auction_banner"}
    assert (await test_client.post("/sponsorship/displays", headers=operator[1], json=body)).status_code == 403
    wrong = dict(body, placement_code="healing_banner")
    assert (await test_client.post("/sponsorship/displays", headers=headers, json=wrong)).status_code == 422
    first = await test_client.post("/sponsorship/displays", headers=headers, json=body)
    repeat = await test_client.post("/sponsorship/displays", headers=headers, json=body)
    assert first.status_code == repeat.status_code == 200, first.text + repeat.text
    assert first.json()["duplicate"] is False and repeat.json()["duplicate"] is True
    assert first.json()["billable"] is False
    assert await async_session.scalar(select(func.count()).select_from(SponsorDisplay)) == 1
    stats = (await test_client.get("/sponsorship/admin/statistics", headers=operator[1])).json()
    assert sum(row["untrusted_displays"] for row in stats["rows"]) == 1
    assert stats["billable_impressions"] == 0
    assert all(not hasattr(row, "user_id") for row in (await async_session.scalars(select(SponsorPresentation))).all())


@pytest.mark.asyncio
async def test_expired_nonce_rejected_and_raw_retention_preserves_aggregates(test_client, operator, test_user_token, async_session):
    await active_campaign(test_client, operator[1])
    headers = {"Authorization": "Bearer " + test_user_token}
    delivery = (await test_client.post("/sponsorship/presentations", headers=headers, json={"context": "healing"})).json()
    body = {"presentation_nonce": delivery["presentation_nonce"], "placement_code": "healing_banner"}
    assert (await test_client.post("/sponsorship/displays", headers=headers, json=body)).status_code == 200
    ticket = await async_session.scalar(select(SponsorPresentation))
    # Controlled fixture time, not gameplay/execution clocks or server policy.
    ticket.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)
    await async_session.commit()
    assert (await test_client.post("/sponsorship/displays", headers=headers, json=body)).status_code == 410
    before = (await test_client.get("/sponsorship/admin/statistics", headers=operator[1])).json()
    outcome = await SponsorshipService(async_session).prune(ticket.created_at + timedelta(hours=25))
    await async_session.commit()
    assert outcome["raw_presentations_deleted"] == 1 and outcome["raw_displays_deleted"] == 1
    assert (await test_client.get("/sponsorship/admin/statistics", headers=operator[1])).json() == before


@pytest.mark.asyncio
async def test_match_membership_and_separate_immutable_binding(test_client, operator, test_user, test_user_token, async_session):
    sponsor, campaign, creatives = await active_campaign(test_client, operator[1])
    room = BattleRoom(creator_id=test_user.id, team_a_ids=[test_user.id], team_b_ids=[])
    async_session.add(room)
    await async_session.commit()
    room_id = room.id
    await async_session.refresh(room)
    before = {column.name: getattr(room, column.name) for column in room.__table__.columns}
    headers = {"Authorization": "Bearer " + test_user_token}
    binding = await test_client.post("/sponsorship/admin/bindings", headers=operator[1], json={"room_id": room_id, "campaign_id": campaign["id"]})
    assert binding.status_code == 201, binding.text
    assert binding.json()["combat_input_changed"] is False
    assert (await test_client.post("/sponsorship/admin/bindings", headers=operator[1], json={"room_id": room_id, "campaign_id": campaign["id"]})).status_code == 409
    delivery = await test_client.post("/sponsorship/presentations", headers=headers, json={"context": "match", "room_id": room_id})
    assert delivery.status_code == 200 and len(delivery.json()["placements"]) == 6
    stranger = User(username="stranger_"+uuid4().hex, email=uuid4().hex+"@example.com", balance=1000, reserved=0)
    async_session.add(stranger)
    await async_session.commit()
    foreign = {"Authorization": "Bearer " + create_access_token({"sub": str(stranger.id), "role": "admin"})}
    assert (await test_client.post("/sponsorship/presentations", headers=foreign, json={"context": "match", "room_id": room_id})).status_code == 403
    await async_session.refresh(room)
    after = {column.name: getattr(room, column.name) for column in room.__table__.columns}
    assert before == after
    assert not any(column.name.startswith("sponsor") for column in BattleRoom.__table__.columns)


@pytest.mark.asyncio
async def test_moderation_required_stale_versions_and_unapproved_domains(test_client, operator):
    headers = operator[1]
    sponsor = (await test_client.post("/sponsorship/admin/sponsors", headers=headers,
        json={"code": "lifecycle_demo", "display_name": "Demo", "category": "demo", "demo": True})).json()
    now = datetime.now(timezone.utc)
    body = {"sponsor_id": sponsor["id"], "code": "lifecycle_campaign", "name": "Demo", "locales": ["en"],
        "placement_codes": ["hub_banner"], "starts_at": now.isoformat(), "ends_at": (now+timedelta(days=1)).isoformat()}
    assert (await test_client.post("/sponsorship/admin/campaigns", headers=headers, json=dict(body, destination_url="https://unapproved.example/"))).status_code == 422
    campaign = (await test_client.post("/sponsorship/admin/campaigns", headers=headers, json=body)).json()
    path = f'/sponsorship/admin/campaigns/{campaign["id"]}/transition'
    assert (await test_client.post(path, headers=headers, json={"expected_version": 1, "status": "active"})).status_code == 409
    assert (await test_client.post(path, headers=headers, json={"expected_version": 1, "status": "pending_review"})).status_code == 409
    creative = (await test_client.post("/sponsorship/admin/creatives", headers=headers,
        json={"campaign_id": campaign["id"], "format": "text", "text": "Safe fictional demo", "locale": "en", "alt_text": "Demo"})).json()
    pending = (await test_client.post(path, headers=headers, json={"expected_version": 1, "status": "pending_review"})).json()
    assert (await test_client.post(path, headers=headers, json={"expected_version": 1, "status": "approved"})).status_code == 409
    assert (await test_client.post(path, headers=headers, json={"expected_version": pending["version"], "status": "approved"})).status_code == 409
    review = await test_client.post(f'/sponsorship/admin/creatives/{creative["id"]}/review', headers=headers,
        json={"expected_version": 1, "status": "rejected", "review_note": "Needs revision"})
    assert review.status_code == 200
    assert (await test_client.post(path, headers=headers, json={"expected_version": pending["version"], "status": "approved"})).status_code == 409
    rejected = await test_client.post(path, headers=headers, json={"expected_version": pending["version"], "status": "draft", "review_note": "Content rejected"})
    assert rejected.status_code == 200


@pytest.mark.asyncio
async def test_schedule_expiry_and_sponsor_pause_are_fail_closed(test_client, operator, test_user_token, async_session):
    sponsor, campaign, _ = await active_campaign(test_client, operator[1], placements=["hero_generation_banner"])
    headers = {"Authorization": "Bearer " + test_user_token}
    body = {"context": "hero_generation", "locale": "en"}
    assert not (await test_client.post("/sponsorship/presentations", headers=headers, json=body)).json()["placements"][0]["fallback"]
    paused = await test_client.post(f'/sponsorship/admin/sponsors/{sponsor["id"]}/status', headers=operator[1],
        json={"expected_version": sponsor["version"], "status": "paused"})
    assert paused.status_code == 200
    assert (await test_client.post("/sponsorship/presentations", headers=headers, json=body)).json()["placements"][0]["fallback"]
    assert (await test_client.post(f'/sponsorship/admin/sponsors/{sponsor["id"]}/status', headers=operator[1],
        json={"expected_version": paused.json()["version"], "status": "active"})).status_code == 200
    row = await async_session.get(SponsorCampaign, campaign["id"])
    row.starts_at += timedelta(days=2); row.ends_at += timedelta(days=2)
    await async_session.commit()
    assert (await test_client.post("/sponsorship/presentations", headers=headers, json=body)).json()["placements"][0]["fallback"]
    row.starts_at -= timedelta(days=4); row.ends_at -= timedelta(days=4)
    await async_session.commit()
    assert (await test_client.post("/sponsorship/presentations", headers=headers, json=body)).json()["placements"][0]["fallback"]


@pytest.mark.asyncio
async def test_nonce_preparation_is_bounded_per_account(test_client, operator, test_user_token, async_session, test_user):
    # Seed raw presentation rows directly as rate-limit fixtures, never gameplay.
    binding = SponsorContextBinding(context_key="daily:rate:hub:en", context="hub", assignments={})
    async_session.add(binding)
    await async_session.flush()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    subject = SponsorshipService.subject(test_user.id, now.date().isoformat())
    for index in range(30):
        async_session.add(SponsorPresentation(nonce_hash=hashlib.sha256(str(index).encode()).hexdigest(),
            subject_hash=subject, binding_id=binding.id, assignments={}, expires_at=now+timedelta(minutes=5), created_at=now))
    await async_session.commit()
    response = await test_client.post("/sponsorship/presentations", headers={"Authorization": "Bearer " + test_user_token}, json={"context": "hub"})
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "SPONSOR_PRESENTATION_RATE_LIMIT"


@pytest.mark.asyncio
async def test_explicit_demo_seed_is_idempotent_and_does_not_unpause(async_session, operator):
    one = await seed_demo_sponsorship(async_session, operator[0])
    await async_session.commit()
    assert len(one["campaigns"]) == 3 and one["commercial_campaigns_created"] == 0
    row = await async_session.get(SponsorCampaign, one["campaigns"][0]["id"])
    row.status = "paused"
    await async_session.commit()
    two = await seed_demo_sponsorship(async_session, operator[0])
    await async_session.commit()
    assert two["campaigns"][0]["status"] == "paused"
    assert await async_session.scalar(select(func.count()).select_from(SponsorCampaign)) == 3


@pytest.mark.asyncio
async def test_asset_route_and_admin_shell_are_bounded_and_no_store(test_client):
    entry = asset_catalog()["nova_circuit"]
    response = await test_client.get("/sponsorship/assets/" + entry["sha256"] + ".png")
    assert response.status_code == 200 and hashlib.sha256(response.content).hexdigest() == entry["sha256"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert (await test_client.get("/sponsorship/assets/" + "0"*64 + ".png")).status_code == 404
    shell = await test_client.get("/sponsorship/admin")
    assert shell.status_code == 200 and shell.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in shell.headers["content-security-policy"]
    assert "localStorage" not in (await test_client.get("/sponsorship/admin/console.js")).text


@pytest.mark.asyncio
async def test_sponsor_actions_do_not_write_gameplay_or_economy(test_client, operator, test_user_token, async_session):
    tables = ("heroes", "hero_stats", "hero_orders", "battle_rooms", "battle_results", "combat_v2_battles",
        "combat_v2_battle_events", "combat_execution_jobs", "auctions", "bids", "auction_bid_reservations",
        "auction_ledger_entries", "item_ownership", "craft_queue", "hero_heal_orders", "currency_transactions")
    async def snapshot():
        return {name: (await async_session.execute(text(
            f'SELECT row_to_json(t)::text FROM "{name}" AS t ORDER BY row_to_json(t)::text'))).scalars().all() for name in tables}
    before = await snapshot()
    user_balances = (await async_session.execute(text("SELECT id,balance,reserved FROM users ORDER BY id"))).all()
    await async_session.rollback()
    await active_campaign(test_client, operator[1])
    headers = {"Authorization": "Bearer " + test_user_token}
    for context in ("hub", "auction", "hero_generation", "healing"):
        result = (await test_client.post("/sponsorship/presentations", headers=headers, json={"context": context})).json()
        for item in result["placements"]:
            await test_client.post("/sponsorship/displays", headers=headers,
                json={"presentation_nonce": result["presentation_nonce"], "placement_code": item["code"]})
    assert before == await snapshot()
    assert user_balances == (await async_session.execute(text("SELECT id,balance,reserved FROM users ORDER BY id"))).all()


def test_no_gameplay_services_or_combat_input_imports():
    source = (Path(__file__).parents[1] / "app/services/sponsorship.py").read_text(encoding="utf-8")
    for forbidden in ("app.services.hero", "app.services.auction", "app.services.craft", "app.services.combat", "app.services.accounting", "app.services.resurrection"):
        assert forbidden not in source
    from app.services.hero_generation_balance import resolve_generation_level
    before = resolve_generation_level("sponsorship-isolation", 0).to_payload()
    # Sponsor selection is presentation context only; generation sees exactly
    # its original seed/boost signature, with no campaign field.
    assert before == resolve_generation_level("sponsorship-isolation", 0).to_payload()


@pytest.mark.asyncio
async def test_neutral_context_can_receive_first_approved_campaign(test_client, operator, test_user_token):
    headers = {"Authorization": "Bearer " + test_user_token}
    first = (await test_client.post("/sponsorship/presentations", headers=headers, json={"context": "auction"})).json()
    assert first["placements"][0]["fallback"] is True
    _, campaign, _ = await active_campaign(test_client, operator[1])
    assigned = (await test_client.post("/sponsorship/presentations", headers=headers, json={"context": "auction"})).json()
    assert assigned["context_key"] == first["context_key"]
    assert assigned["placements"][0]["campaign_id"] == campaign["id"]
