"""Owned PostgreSQL/ASGI Raid identity fixtures, distinct from real saved Raid proof."""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.database.models.hero import Hero
from app.database.models.user import User
from app.database.models.raid_canonical import (
    RaidCanonicalRoom, RaidCatalogVersion, RaidBossIdentity, RaidBossIncarnation,
    RaidRoomParticipant, RaidHeroReservation, RaidRoomLockSnapshot, RaidCombatLinkage)
from app.database.models.sponsorship import SponsorContextBinding, SponsorDisplay, SponsorPresentation, SponsorCampaign
from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest, CombatV2BattleEvent, CombatV2BattleCheckpoint
from app.domain.sponsorship import CONTEXT_PLACEMENTS
from app.routers.sponsorship import limiter
from app.schemas.sponsorship import PresentationIn, BindingIn
from app.services.raid_room_access import canonical_room_principal
from tests.test_hero_generation_integrity import account
from tests.test_sponsorship import active_campaign, operator, reset_ads


@pytest.fixture(autouse=True)
def isolated_limits():
    limiter.reset()


async def raid_fixture(db, *, committed=True, creator_committed=True):
    users, headers = [], []
    for _ in range(3):
        uid, authorization = await account(db)
        users.append(uid); headers.append(authorization)
    catalog = RaidCatalogVersion(id=str(uuid4()), catalog_key=uuid4().hex, version=1, is_active=False, policy_snapshot={})
    db.add(catalog); await db.flush()
    identity = RaidBossIdentity(id=str(uuid4()), catalog_version_id=catalog.id, canonical_code="fixture-" + uuid4().hex,
        display_name="Fixture only", category="SOLO", max_clans=1, max_heroes=5, arena_family="solo", balance_policy_version="fixture", policy_snapshot={})
    db.add(identity); await db.flush()
    incarnation = RaidBossIncarnation(id=str(uuid4()), boss_identity_id=identity.id, incarnation_sequence=1,
        state="DEFEATED" if committed else "ALIVE", deterministic_respawn_seed="fixture", boss_state_snapshot={}, balance_policy_version="fixture", arena_family="solo")
    db.add(incarnation); await db.flush()
    room = RaidCanonicalRoom(id=str(uuid4()), incarnation_id=incarnation.id, creator_user_id=users[0], raid_leader_user_id=users[0],
        room_category="SOLO", state="COMPLETED" if committed else "PREPARING", room_idempotency_key=uuid4().hex,
        clan_count_required=1, hero_count_required=2)
    db.add(room); await db.flush()
    heroes, participants = [], []
    for uid in users[:2]:
        hero = Hero(owner_id=uid, name="Sponsorship fixture", primary_role="VANGUARD")
        db.add(hero); await db.flush()
        reservation = RaidHeroReservation(id=str(uuid4()), room_id=room.id, user_id=uid, hero_id=hero.id,
            state="RELEASED" if committed else "PREPARING", reservation_business_key=uuid4().hex)
        db.add(reservation); await db.flush()
        participant = RaidRoomParticipant(id=str(uuid4()), room_id=room.id, user_id=uid, hero_id=hero.id,
            reservation_id=reservation.id, operation_key=uuid4().hex, participant_state="ACTIVE")
        db.add(participant); heroes.append(hero); participants.append(participant)
    lock, linkage, battle = None, None, None
    if committed:
        roster = participants if creator_committed else participants[1:]
        payload = {"room_id": room.id, "incarnation_id": incarnation.id,
            "participants": [{"id": p.id, "user_id": p.user_id, "hero_id": p.hero_id, "clan_id": None} for p in roster]}
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        lock = RaidRoomLockSnapshot(id=str(uuid4()), room_id=room.id, snapshot_checksum=digest, snapshot_json=payload,
            rng_seed="fixture", arena_id="arena_skirmish_v2", arena_version="1", arena_checksum="fixture",
            contribution_policy_version="fixture", reward_policy_version="fixture")
        completed = datetime.now(timezone.utc) - timedelta(hours=1)
        linkage = RaidCombatLinkage(id=str(uuid4()), room_id=room.id, logical_operation_key=uuid4().hex,
            combat_battle_uuid=str(uuid4()), status="COMPLETED", outcome="RAIDERS_VICTORY", completed_at=completed,
            replay_visible_to_participants_at=completed, replay_public_at=None)
        battle = CombatV2Battle(battle_uuid=linkage.combat_battle_uuid, room_id=None, mode="raid", arena_id="arena_skirmish_v2",
            status="completed", sim_version="fixture", seed_fingerprint="fixture", snapshot_checksum=digest,
            summary_json={"status": "completed", "fixture": True})
        db.add_all([lock, linkage, battle]); await db.flush()
        db.add_all([CombatV2ReplayManifest(battle_id=battle.id, battle_uuid=battle.battle_uuid, room_id=None,
            initial_state_json={"mode": "raid", "fixture": True}, manifest_json={"battle_uuid": battle.battle_uuid}),
            CombatV2BattleEvent(battle_id=battle.id, seq=1, tick=0, phase="fixture", event_type="FIXTURE", payload_json={"unchanged": True}),
            CombatV2BattleCheckpoint(battle_id=battle.id, tick=0, metadata_json={"unchanged": True})])
    await db.commit()
    return dict(users=users, headers=headers, room=room, lock=lock, linkage=linkage, battle=battle,
        identity=identity, incarnation=incarnation, heroes=heroes, participants=participants)


def body(case, **extra):
    return {"context": "raid", "raid_room_id": case["room"].id, "locale": "en", **extra}


async def prepare(client, case, index=0, **extra):
    return await client.post("/sponsorship/presentations", headers=case["headers"][index], json=body(case, **extra))


async def protected(db, case):
    result = {}
    for name in ("raid_canonical_rooms", "raid_room_lock_snapshots", "raid_combat_linkages", "raid_room_participants",
            "raid_hero_reservations", "raid_boss_identities", "raid_boss_incarnations", "combat_v2_battles",
            "combat_v2_replay_manifests", "combat_v2_battle_events", "combat_v2_battle_checkpoints", "heroes", "users"):
        result[name] = (await db.execute(text('SELECT row_to_json(x)::text FROM (SELECT * FROM "' + name + '") x ORDER BY row_to_json(x)::text'))).scalars().all()
    return result


@pytest.mark.parametrize("invalid", [None, 16, "16", "F0965237-C293-4CDE-8DD9-D7A8E6DC465B", "f0965237c2934cde8dd9d7a8e6dc465b", " f0965237-c293-4cde-8dd9-d7a8e6dc465b ", "raid:bad"])
def test_raid_uuid_is_explicit_and_canonical(invalid):
    with pytest.raises(ValidationError):
        PresentationIn(context="raid", raid_room_id=invalid)


@pytest.mark.parametrize("payload", [
    {"context": "raid", "raid_room_id": str(uuid4()), "room_id": 16},
    {"context": "match", "room_id": 16, "raid_room_id": str(uuid4())},
    {"context": "hub", "raid_room_id": str(uuid4())},
    {"context": "match", "raid_room_id": str(uuid4())},
    {"context": "raid", "room_id": 16},
])
def test_conflicting_namespaces_rejected(payload):
    with pytest.raises(ValidationError):
        PresentationIn(**payload)
    with pytest.raises(ValidationError):
        BindingIn(campaign_id=1, **payload)


def test_existing_numeric_binding_and_match_context_unchanged():
    assert BindingIn(room_id=18, campaign_id=5).context == "match"
    assert PresentationIn(context="match", room_id=18).raid_room_id is None
    assert CONTEXT_PLACEMENTS["match"] == ("arena_perimeter", "arena_wall", "prematch_card", "result_credit", "replay_overlay", "event_banner")
    assert set(CONTEXT_PLACEMENTS["raid"]).isdisjoint(CONTEXT_PLACEMENTS["match"])


@pytest.mark.asyncio
async def test_canonical_raid_get_readonly_and_private_then_preparation(test_client, async_session):
    case = await raid_fixture(async_session)
    before = await protected(async_session, case)
    for index in (0, 1):
        response = await test_client.get("/sponsorship/placements", headers=case["headers"][index], params=body(case))
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["context_key"] == "raid:" + case["room"].id and data["context_pinned"] is False
        assert data["raid_battle_uuid"] == case["linkage"].combat_battle_uuid
    assert await async_session.scalar(select(func.count()).select_from(SponsorContextBinding)) == 0
    assert await async_session.scalar(select(func.count()).select_from(SponsorPresentation)) == 0
    assert (await prepare(test_client, case, 2)).status_code == 403
    assert await protected(async_session, case) == before


@pytest.mark.asyncio
async def test_before_commit_creator_current_member_and_left_member(test_client, async_session):
    case = await raid_fixture(async_session, committed=False)
    assert (await prepare(test_client, case, 0)).status_code == 200
    assert (await prepare(test_client, case, 1)).status_code == 200
    assert (await prepare(test_client, case, 2)).status_code == 403
    case["participants"][1].participant_state = "LEFT"
    await async_session.commit()
    assert (await prepare(test_client, case, 1)).status_code == 403


@pytest.mark.asyncio
async def test_history_uses_frozen_accounts_not_current_hero_owner(test_client, async_session):
    case = await raid_fixture(async_session)
    case["heroes"][1].owner_id = case["users"][2]  # Controlled ownership-change fixture, not a live trade.
    case["participants"][1].participant_state = "LEFT"
    await async_session.commit()
    assert (await prepare(test_client, case, 1)).status_code == 200
    assert (await prepare(test_client, case, 2)).status_code == 403
    response = await test_client.get(f'/raid-v2/rooms/{case["room"].id}/result', headers=case["headers"][1])
    assert response.status_code == 200 and response.json()["battle_uuid"] == case["linkage"].combat_battle_uuid


@pytest.mark.asyncio
async def test_uncommitted_creator_and_public_timestamp_do_not_grant_private_ads(test_client, async_session):
    case = await raid_fixture(async_session, creator_committed=False)
    assert (await prepare(test_client, case, 0)).status_code == 403
    # The former time-only participant shortcut must not grant canonical history.
    assert (await test_client.get(f'/raid-v2/rooms/{case["room"].id}/result', headers=case["headers"][2])).status_code == 403
    case["linkage"].replay_public_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await async_session.commit()
    assert (await prepare(test_client, case, 2)).status_code == 403


@pytest.mark.asyncio
async def test_operator_binding_is_late_truthful_and_nonbillable_deduplicated(test_client, async_session, operator):
    case = await raid_fixture(async_session)
    _, campaign, _ = await active_campaign(test_client, operator[1], placements=list(CONTEXT_PLACEMENTS["raid"]), locales=["en"])
    before = await protected(async_session, case)
    response = await test_client.post("/sponsorship/admin/bindings", headers=operator[1], json={**body(case), "campaign_id": campaign["id"]})
    assert response.status_code == 201, response.text
    binding = response.json()
    assert binding["context_key"] == "raid:" + case["room"].id and binding["postcombat_assignment"] is True
    assert binding["created_at"] == binding["binding_created_at"]
    response = await prepare(test_client, case)
    assert response.status_code == 200, response.text
    delivery = response.json()
    assert delivery["raid_assignment_after_combat"] is True and delivery["raid_reference"]["boss_identity_id"] == case["identity"].id
    assert set(item["code"] for item in delivery["placements"]) == set(CONTEXT_PLACEMENTS["raid"])
    assert all(item["campaign_id"] == campaign["id"] for item in delivery["placements"])
    assert delivery["billable"] is False and delivery["measurement"] == "untrusted_nonbillable"
    report = {"presentation_nonce": delivery["presentation_nonce"], "placement_code": "raid_arena_wall"}
    left, right = await asyncio.gather(*[test_client.post("/sponsorship/displays", headers=case["headers"][0], json=report) for _ in range(2)])
    assert left.status_code == right.status_code == 200
    assert sorted((left.json()["duplicate"], right.json()["duplicate"])) == [False, True]
    assert await async_session.scalar(select(func.count()).select_from(SponsorDisplay)) == 1
    assert (await test_client.post("/sponsorship/displays", headers=case["headers"][2], json=report)).status_code == 403
    assert await protected(async_session, case) == before


@pytest.mark.asyncio
async def test_two_participant_first_assignment_one_binding_and_later_priority_cannot_replace(test_client, async_session, operator):
    case = await raid_fixture(async_session)
    _, first, _ = await active_campaign(test_client, operator[1], placements=list(CONTEXT_PLACEMENTS["raid"]), locales=["en"], priority=1)
    left, right = await asyncio.gather(prepare(test_client, case, 0), prepare(test_client, case, 1))
    assert left.status_code == right.status_code == 200, (left.text, right.text)
    assert left.json()["binding_id"] == right.json()["binding_id"]
    assert await async_session.scalar(select(func.count()).select_from(SponsorContextBinding)) == 1
    _, later, _ = await active_campaign(test_client, operator[1], placements=list(CONTEXT_PLACEMENTS["raid"]), locales=["en"], priority=100)
    assert all(item["campaign_id"] == first["id"] for item in (await prepare(test_client, case)).json()["placements"])
    conflict = await test_client.post("/sponsorship/admin/bindings", headers=operator[1], json={**body(case), "campaign_id": later["id"]})
    assert conflict.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("disable", ["pause", "expiry", "locale"])
async def test_pinned_raid_neutral_without_replacement(test_client, async_session, operator, disable):
    case = await raid_fixture(async_session)
    _, campaign, _ = await active_campaign(test_client, operator[1], placements=list(CONTEXT_PLACEMENTS["raid"]), locales=["en"])
    original = (await prepare(test_client, case)).json()
    if disable == "pause":
        response = await test_client.post(f'/sponsorship/admin/campaigns/{campaign["id"]}/transition', headers=operator[1],
            json={"expected_version": campaign["version"], "status": "paused"})
        assert response.status_code == 200
    elif disable == "expiry":
        row = await async_session.get(SponsorCampaign, campaign["id"])
        row.ends_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)
        await async_session.commit()
    result = await prepare(test_client, case, locale="uk" if disable == "locale" else "en")
    assert result.status_code == 200 and all(item["fallback"] for item in result.json()["placements"])
    assert result.json()["binding_id"] == original["binding_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["user", "moderator", "revoked"])
async def test_binding_current_admin_and_stale_jwt_denial(test_client, async_session, operator, role):
    case = await raid_fixture(async_session)
    actor = await async_session.get(User, operator[0]); actor.role = "user" if role == "revoked" else role
    await async_session.commit()
    response = await test_client.post("/sponsorship/admin/bindings", headers=operator[1], json={**body(case), "campaign_id": 1})
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_existing_match_campaign_cannot_spill_into_raid(test_client, async_session, operator):
    case = await raid_fixture(async_session)
    await active_campaign(test_client, operator[1], placements=list(CONTEXT_PLACEMENTS["match"]), locales=["en"])
    assert all(item["fallback"] for item in (await prepare(test_client, case)).json()["placements"])


@pytest.mark.asyncio
async def test_raid_constraint_and_downgrade_preserve_durable_reference(test_client, async_session, operator, monkeypatch):
    case = await raid_fixture(async_session)
    response = await prepare(test_client, case)
    assert response.status_code == 200
    binding = await async_session.scalar(select(SponsorContextBinding))
    assert binding.context == "raid" and binding.room_id is None and binding.context_key == "raid:" + case["room"].id
    for values in ({"context": "raid", "context_key": "raid:16", "room_id": None},
            {"context": "raid", "context_key": "raid:" + str(uuid4()), "room_id": 16},
            {"context": "unknown", "context_key": "unknown", "room_id": None}):
        with pytest.raises(IntegrityError):
            async with async_session.begin_nested():
                async_session.add(SponsorContextBinding(**values, assignments={}))
                await async_session.flush()
    path = Path(__file__).resolve().parents[1] / "migrations/versions/0050_raid_sponsorship_context.py"
    spec = importlib.util.spec_from_file_location("mvp09_migration", path)
    migration = importlib.util.module_from_spec(spec); spec.loader.exec_module(migration)
    def downgrade(sync_session):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(sync_session.connection())))
        migration.downgrade()
    with pytest.raises(RuntimeError, match="Cannot discard durable"):
        await async_session.run_sync(downgrade)


@pytest.mark.asyncio
async def test_assignment_timing_compares_instants_across_timezone_offsets(async_session):
    from app.services.sponsorship import SponsorshipService
    case = await raid_fixture(async_session)
    now = datetime.now(timezone.utc)
    # Persisted real-PG fixture values also remain in SQLAlchemy's identity map
    # with their valid caller-supplied offsets (expire_on_commit=False).
    # This is service-boundary evidence, not a new live fight or a clock change.
    case["linkage"].completed_at = (now - timedelta(minutes=30)).astimezone(timezone(timedelta(hours=3)))
    await async_session.commit()
    delivery = await SponsorshipService(async_session).prepare({"user_id": case["users"][0]}, PresentationIn(**body(case)))
    assert delivery["raid_assignment_after_combat"] is True and delivery["postcombat_assignment"] is True
    await async_session.commit()
    case["linkage"].completed_at = (now + timedelta(minutes=30)).astimezone(timezone(-timedelta(hours=3)))
    await async_session.commit()
    delivery = await SponsorshipService(async_session).prepare({"user_id": case["users"][0]}, PresentationIn(**body(case)))
    assert delivery["raid_assignment_after_combat"] is False and delivery["postcombat_assignment"] is False
    await async_session.commit()


@pytest.mark.asyncio
async def test_neutral_raid_first_advertiser_assignment_gets_actual_time_once(test_client, async_session, operator):
    case = await raid_fixture(async_session)
    neutral = await prepare(test_client, case)
    assert neutral.status_code == 200 and all(item["fallback"] for item in neutral.json()["placements"])
    binding = await async_session.scalar(select(SponsorContextBinding))
    # Explicit chronology fixture for a neutral reservation preceding combat;
    # the real preserved saved Raid and all its timestamps remain untouched.
    earlier = (case["linkage"].completed_at - timedelta(minutes=1)).astimezone(timezone.utc).replace(tzinfo=None)
    binding.created_at = earlier
    await async_session.commit()
    _, campaign, _ = await active_campaign(test_client, operator[1], placements=list(CONTEXT_PLACEMENTS["raid"]), locales=["en"], priority=1)
    response = await test_client.post("/sponsorship/admin/bindings", headers=operator[1], json={**body(case), "campaign_id": campaign["id"]})
    assert response.status_code == 201, response.text
    assigned = response.json()
    assert assigned["raid_assignment_after_combat"] is True
    await async_session.refresh(binding)
    assert binding.created_at > earlier
    frozen_time = binding.created_at
    frozen_public_time = assigned["binding_created_at"]
    await active_campaign(test_client, operator[1], placements=list(CONTEXT_PLACEMENTS["raid"]), locales=["en"], priority=100)
    read = await test_client.get("/sponsorship/placements", headers=case["headers"][0], params=body(case))
    reopened = await prepare(test_client, case, 1)
    assert read.status_code == reopened.status_code == 200
    assert read.json()["binding_created_at"] == reopened.json()["binding_created_at"] == frozen_public_time
    assert all(item["campaign_id"] == campaign["id"] for item in reopened.json()["placements"])
    await async_session.refresh(binding)
    assert binding.created_at == frozen_time
