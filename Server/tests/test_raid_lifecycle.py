"""Focused PostgreSQL gates for the canonical Raid lifecycle control plane."""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.database.models.hero import Hero, HeroRole, HeroStats
from app.database.models.raid_canonical import RaidLifecycleLease, RaidLifecycleLeaseStatus
from app.database.session import AsyncSessionLocal
from app.core.config import settings
from app.services.raid_lifecycle import (
    ActorContext, RaidCatalogService, RaidIncarnationService, RaidLifecycleError,
    RaidLifecycleWorkerService, RaidReconciliationService, RaidRoomService, now_utc,
)


LIFECYCLE_TABLES = (
    "raid_lifecycle_leases", "raid_lifecycle_transitions",
    "raid_room_cancellation_votes", "raid_room_participants",
    "raid_catalog_publications", "raid_ticket_reservations",
    "raid_room_lock_snapshots", "raid_hero_reservations", "raid_room_clans",
    "raid_canonical_rooms", "raid_boss_incarnations", "raid_boss_identities",
    "raid_catalog_versions",
)


@pytest_asyncio.fixture(autouse=True)
async def clean_lifecycle(async_session):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Canonical lifecycle evidence requires PostgreSQL")
    yield
    await async_session.rollback()
    # TRUNCATE is not a release operation and skips the reservation trigger.
    await async_session.execute(text("""
        UPDATE raid_hero_reservations SET state='RELEASED', released_at=clock_timestamp(),
            terminal_at=clock_timestamp(), release_reason='fixture teardown'
        WHERE state <> 'RELEASED'
    """))
    await async_session.commit()
    await async_session.execute(text("TRUNCATE TABLE " + ", ".join(LIFECYCLE_TABLES) + " RESTART IDENTITY CASCADE"))
    await async_session.execute(text("DELETE FROM heroes WHERE name LIKE 'raid-lifecycle-test-%'"))
    await async_session.commit()


def admin() -> ActorContext:
    return ActorContext(900001, "admin", "ADMIN")


async def _catalog(session, *, suffix: str | None = None):
    suffix = suffix or uuid4().hex
    categories = ["SOLO"] * 3 + ["TWO_CLAN"] * 3 + ["THREE_CLAN"] * 2 + ["APEX"]
    bosses = [{"canonical_code": f"{suffix}-{i}", "display_name": f"Boss {i}", "category": category} for i, category in enumerate(categories)]
    publication = await RaidCatalogService(session).publish(admin(), operation_key=f"publish:{suffix}", catalog_key=f"test-{suffix}", bosses=bosses)
    return publication


@pytest.mark.asyncio
async def test_catalog_exact_nine_and_idempotent(async_session):
    publication = await _catalog(async_session)
    duplicate = await RaidCatalogService(async_session).publish(admin(), operation_key=publication.operation_key, catalog_key="ignored", bosses=[])
    assert duplicate.id == publication.id
    with pytest.raises(RaidLifecycleError) as denied:
        await RaidCatalogService(async_session).publish(ActorContext(1, "user"), operation_key="bad", catalog_key="bad", bosses=[])
    assert denied.value.code == "RAID_ADMIN_REQUIRED"


@pytest.mark.asyncio
async def test_room_join_queue_claim_lock_ready_start(async_session, test_user):
    publication = await _catalog(async_session)
    identity_id = await async_session.scalar(text("SELECT id FROM raid_boss_identities WHERE catalog_version_id=:id AND category='SOLO' LIMIT 1"), {"id": publication.catalog_version_id})
    incarnation = await RaidIncarnationService(async_session).schedule(admin(), identity_id=identity_id, operation_key="inc-1")
    await RaidIncarnationService(async_session).open_due(admin(), incarnation_id=incarnation.id, operation_key="open-1")
    hero = Hero(owner_id=test_user.id, name=f"raid-lifecycle-test-{uuid4().hex}", primary_role=HeroRole.VANGUARD,
                current_hp=140, hero_generation_level=1, stats=HeroStats(health=100,defense=10,willpower=5))
    async_session.add(hero)
    await async_session.flush()
    await async_session.commit()
    actor = ActorContext(test_user.id, "user")
    room = await RaidRoomService(async_session).create(actor, incarnation_id=incarnation.id, category="SOLO", idempotency_key="room-1")
    participant = await RaidRoomService(async_session).join(actor, room_id=room.id, hero_id=hero.id, operation_key="join-1")
    await RaidRoomService(async_session).queue(actor, room_id=room.id, operation_key="queue-1")
    claimed = await RaidRoomService(async_session).claim_next(admin(), incarnation_id=incarnation.id, operation_key="claim-1")
    assert claimed is not None and claimed.id == room.id
    snapshot = await RaidRoomService(async_session).lock(actor, room_id=room.id, operation_key="lock-1")
    assert snapshot.room_id == room.id
    assert (await RaidRoomService(async_session).lock(actor, room_id=room.id, operation_key="lock-duplicate")).id == snapshot.id
    await async_session.refresh(participant)
    ready = await RaidRoomService(async_session).ready(actor, room_id=room.id, hero_id=hero.id, ready=True,
        operation_key="ready-1", expected_lock_id=snapshot.id, expected_readiness_version=participant.readiness_state_version)
    assert str(ready.state.value if hasattr(ready.state, "value") else ready.state) == "READY_COUNTDOWN"
    linkage = await RaidRoomService(async_session).start(actor, room_id=room.id, operation_key="start-1", early=True)
    assert linkage.status.value == "PENDING"
    assert await async_session.scalar(text("SELECT COUNT(*) FROM raid_reward_settlements WHERE room_id=:id"), {"id": room.id}) == 0


@pytest.mark.asyncio
async def test_reconciliation_empty_after_lifecycle_cleanup(async_session):
    checks = await RaidReconciliationService(async_session).collect()
    assert all(value == 0 for value in checks.values())


@pytest.mark.asyncio
async def test_lifecycle_worker_releases_only_expired_leases(async_session, monkeypatch):
    monkeypatch.setattr(settings, "RAID_WORKER_ENABLED", True)
    expired_at = now_utc() - timedelta(seconds=1)
    lease = RaidLifecycleLease(
        id=str(uuid4()), lease_key=f"phase2h-expired:{uuid4()}", subject_type="test",
        subject_id="fixture", owner_id="dead-worker", status=RaidLifecycleLeaseStatus.CLAIMED.value,
        lease_expires_at=expired_at, heartbeat_at=expired_at,
    )
    async_session.add(lease)
    await async_session.commit()
    result = await RaidLifecycleWorkerService(async_session, worker_id="phase2h-recovery").run_once(at=now_utc())
    await async_session.refresh(lease)
    assert result["recovered_leases"] == 1
    assert lease.status == RaidLifecycleLeaseStatus.RELEASED.value
    assert lease.released_at is not None


@pytest.mark.asyncio
async def test_queue_fifo_single_active_claim(async_session, test_user):
    publication = await _catalog(async_session, suffix="fifo")
    identity_id = await async_session.scalar(text("SELECT id FROM raid_boss_identities WHERE catalog_version_id=:id AND category='SOLO' LIMIT 1"), {"id": publication.catalog_version_id})
    incarnation = await RaidIncarnationService(async_session).schedule(admin(), identity_id=identity_id, operation_key="fifo-inc")
    await RaidIncarnationService(async_session).open_due(admin(), incarnation_id=incarnation.id, operation_key="fifo-open")
    service = RaidRoomService(async_session)
    first = await service.create(ActorContext(test_user.id, "user"), incarnation_id=incarnation.id, category="SOLO", idempotency_key="fifo-room-1")
    second = await service.create(ActorContext(test_user.id, "user"), incarnation_id=incarnation.id, category="SOLO", idempotency_key="fifo-room-2")
    await service.queue(ActorContext(test_user.id, "user"), room_id=first.id, operation_key="fifo-q1")
    await service.queue(ActorContext(test_user.id, "user"), room_id=second.id, operation_key="fifo-q2")
    claimed = await service.claim_next(admin(), incarnation_id=incarnation.id, operation_key="fifo-claim")
    assert claimed.id == first.id
    second_claim = await service.claim_next(admin(), incarnation_id=incarnation.id, operation_key="fifo-claim-2")
    assert second_claim is not None and second_claim.id == first.id


@pytest.mark.asyncio
async def test_cancel_releases_reservation_without_consuming(async_session, test_user):
    publication = await _catalog(async_session, suffix="cancel")
    identity_id = await async_session.scalar(text("SELECT id FROM raid_boss_identities WHERE catalog_version_id=:id AND category='SOLO' LIMIT 1"), {"id": publication.catalog_version_id})
    incarnation = await RaidIncarnationService(async_session).schedule(admin(), identity_id=identity_id, operation_key="cancel-inc")
    await RaidIncarnationService(async_session).open_due(admin(), incarnation_id=incarnation.id, operation_key="cancel-open")
    hero = Hero(owner_id=test_user.id, name=f"raid-lifecycle-test-{uuid4().hex}", primary_role=HeroRole.VANGUARD,
                current_hp=140, hero_generation_level=1, stats=HeroStats(health=100,defense=10,willpower=5))
    async_session.add(hero)
    await async_session.flush()
    await async_session.commit()
    service = RaidRoomService(async_session)
    room = await service.create(ActorContext(test_user.id, "user"), incarnation_id=incarnation.id, category="SOLO", idempotency_key="cancel-room")
    await service.join(ActorContext(test_user.id, "user"), room_id=room.id, hero_id=hero.id, operation_key="cancel-join")
    await service.cancel(ActorContext(test_user.id, "user"), room_id=room.id, operation_key="cancel-room-op", reason="test")
    assert await async_session.scalar(text("SELECT COUNT(*) FROM raid_hero_reservations WHERE room_id=:id AND state='RELEASED'"), {"id": room.id}) == 1
    assert await async_session.scalar(text("SELECT COUNT(*) FROM raid_ticket_reservations WHERE room_id=:id AND state='CONSUMED'"), {"id": room.id}) == 0


@pytest.mark.asyncio
async def test_invalid_catalog_is_typed_failure(async_session):
    with pytest.raises(RaidLifecycleError) as exc:
        await RaidCatalogService(async_session).publish(admin(), operation_key="invalid", catalog_key="invalid", bosses=[])
    assert exc.value.code == "RAID_CATALOG_REQUIRES_NINE_BOSSES"
