"""PostgreSQL-only contract and concurrency checks for migration 0033.

No test invokes a raid simulation, reward calculation or worker. Canonical
rows are truncated after each test so the broader suite remains unaffected.
"""
from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.database.session import AsyncSessionLocal
from app.database.models.hero import Hero, HeroRole


CANONICAL_TABLES = (
    "raid_lifecycle_leases", "raid_lifecycle_transitions",
    "raid_room_cancellation_votes", "raid_room_participants",
    "raid_catalog_publications",
    "raid_admin_actions", "raid_ticket_reservations", "raid_outbox",
    "raid_settlement_effects", "raid_reward_settlements",
    "raid_contribution_snapshots", "raid_combat_linkages",
    "raid_room_lock_snapshots", "raid_hero_reservations", "raid_room_clans",
    "raid_canonical_rooms", "raid_boss_incarnations", "raid_boss_identities",
    "raid_catalog_versions",
)


@pytest_asyncio.fixture(autouse=True)
async def clean_canonical(async_session):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Canonical raid foundation evidence requires PostgreSQL")
    yield
    # IntegrityError assertions intentionally exercise constraint failures;
    # ensure the connection is usable even if a test exits before rollback.
    await async_session.rollback()
    # TRUNCATE does not run the row-level trigger that frees a hero from a raid.
    # Release the reservations first, as the game does, or the test heroes stay
    # claimed by the raid and PostgreSQL refuses to delete them.
    await async_session.execute(text("""
        UPDATE raid_hero_reservations SET state='RELEASED', released_at=clock_timestamp(),
            terminal_at=clock_timestamp(), release_reason='fixture teardown'
        WHERE state <> 'RELEASED'
    """))
    await async_session.commit()
    await async_session.execute(text("TRUNCATE TABLE " + ", ".join(CANONICAL_TABLES) + " RESTART IDENTITY CASCADE"))
    await async_session.execute(text("DELETE FROM heroes WHERE name LIKE 'raid-schema-test-%'"))
    await async_session.commit()


async def _foundation(session, user_id: int, *, suffix: str | None = None):
    suffix = suffix or uuid4().hex
    catalog = str(uuid4())
    identity = str(uuid4())
    incarnation = str(uuid4())
    room = str(uuid4())
    await session.execute(text("""
        INSERT INTO raid_catalog_versions(id,catalog_key,version,is_active,policy_snapshot)
        VALUES (:id,:key,1,false,'{}'::jsonb)
    """), {"id": catalog, "key": f"test-{suffix}"})
    await session.execute(text("""
        INSERT INTO raid_boss_identities(id,catalog_version_id,canonical_code,display_name,category,max_clans,max_heroes,arena_family,balance_policy_version,policy_snapshot)
        VALUES (:id,:catalog,:code,'Test Boss','SOLO',1,5,'solo','policy-1','{}'::jsonb)
    """), {"id": identity, "catalog": catalog, "code": f"boss-{suffix}"})
    await session.execute(text("""
        INSERT INTO raid_boss_incarnations(id,boss_identity_id,incarnation_sequence,state,deterministic_respawn_seed,balance_policy_version,arena_family,boss_state_snapshot)
        VALUES (:id,:identity,1,'ALIVE',:seed,'policy-1','solo','{}'::jsonb)
    """), {"id": incarnation, "identity": identity, "seed": f"seed-{suffix}"})
    await session.execute(text("""
        INSERT INTO raid_canonical_rooms(id,incarnation_id,creator_user_id,raid_leader_user_id,room_category,state,room_idempotency_key,capacity_snapshot,clan_count_required,hero_count_required)
        VALUES (:id,:incarnation,:user,:user,'SOLO','PREPARING',:key,'{}'::jsonb,1,1)
    """), {"id": room, "incarnation": incarnation, "user": user_id, "key": f"room-{suffix}"})
    await session.commit()
    return catalog, identity, incarnation, room


async def _test_hero(session, user_id: int) -> int:
    """Create a minimal real hero so PostgreSQL FK/concurrency paths execute."""
    hero = Hero(
        owner_id=user_id,
        name=f"raid-schema-test-{uuid4().hex}",
        primary_role=HeroRole.VANGUARD,
    )
    session.add(hero)
    await session.flush()
    hero_id = hero.id
    await session.commit()
    return hero_id


@pytest.mark.asyncio
async def test_migration_head_and_foundation_tables(async_session):
    revision = await async_session.scalar(text("SELECT version_num FROM alembic_version"))
    from tests.migration_assertions import current_source_head
    assert revision == current_source_head()
    rows = (await async_session.execute(text("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema='public' AND table_name LIKE 'raid_%'
    """))).scalars().all()
    assert set(CANONICAL_TABLES) <= set(rows)


@pytest.mark.asyncio
async def test_duplicate_boss_incarnation_business_key_rejected(async_session, test_user):
    _, identity, _, _ = await _foundation(async_session, test_user.id)
    with pytest.raises(IntegrityError):
        await async_session.execute(text("""
            INSERT INTO raid_boss_incarnations(id,boss_identity_id,incarnation_sequence,state,deterministic_respawn_seed,balance_policy_version,arena_family,boss_state_snapshot)
            VALUES (:id,:identity,1,'ALIVE','second','policy-1','solo','{}'::jsonb)
        """), {"id": str(uuid4()), "identity": identity})
        await async_session.commit()
    await async_session.rollback()


@pytest.mark.asyncio
async def test_one_active_challenge_owner_per_incarnation(async_session, test_user):
    user_id = test_user.id
    _, _, incarnation, room = await _foundation(async_session, user_id)
    second_room = str(uuid4())
    await async_session.execute(text("""
        INSERT INTO raid_canonical_rooms(id,incarnation_id,creator_user_id,raid_leader_user_id,room_category,state,room_idempotency_key,capacity_snapshot,clan_count_required,hero_count_required,is_active_challenge)
        VALUES (:id,:incarnation,:user,:user,'SOLO','LOCKED',:key,'{}'::jsonb,1,1,true)
    """), {"id": second_room, "incarnation": incarnation, "user": user_id, "key": f"second-{uuid4().hex}"})
    await async_session.commit()
    with pytest.raises(IntegrityError):
        await async_session.execute(text("UPDATE raid_canonical_rooms SET is_active_challenge=true,state='LOCKED' WHERE id=:id"), {"id": room})
        await async_session.commit()
    await async_session.rollback()


@pytest.mark.asyncio
async def test_room_idempotency_and_start_operation_keys(async_session, test_user):
    user_id = test_user.id
    _, _, incarnation, room = await _foundation(async_session, user_id)
    original_key = await async_session.scalar(
        text("SELECT room_idempotency_key FROM raid_canonical_rooms WHERE id=:id"),
        {"id": room},
    )
    with pytest.raises(IntegrityError):
        await async_session.execute(text("""
            INSERT INTO raid_canonical_rooms(id,incarnation_id,creator_user_id,raid_leader_user_id,room_category,state,room_idempotency_key,capacity_snapshot,clan_count_required,hero_count_required)
            VALUES (:id,:incarnation,:user,:user,'SOLO','PREPARING',:key,'{}'::jsonb,1,1)
        """), {"id": str(uuid4()), "incarnation": incarnation, "user": user_id, "key": original_key})
        await async_session.commit()
    await async_session.rollback()
    await async_session.execute(text("UPDATE raid_canonical_rooms SET start_operation_key='start-1' WHERE id=:id"), {"id": room})
    await async_session.commit()
    second_room = str(uuid4())
    await async_session.execute(text("""
        INSERT INTO raid_canonical_rooms(id,incarnation_id,creator_user_id,raid_leader_user_id,room_category,state,room_idempotency_key,capacity_snapshot,clan_count_required,hero_count_required)
        VALUES (:id,:incarnation,:user,:user,'SOLO','PREPARING',:key,'{}'::jsonb,1,1)
    """), {"id": second_room, "incarnation": incarnation, "user": user_id, "key": f"second-{uuid4().hex}"})
    await async_session.commit()
    with pytest.raises(IntegrityError):
        await async_session.execute(text("UPDATE raid_canonical_rooms SET start_operation_key='start-1' WHERE id=:id"), {"id": second_room})
        await async_session.commit()
    await async_session.rollback()


@pytest.mark.asyncio
async def test_active_hero_reservation_postgresql_invariant(async_session, test_user):
    user_id = test_user.id
    _, _, incarnation, room = await _foundation(async_session, user_id)
    second = str(uuid4())
    await async_session.execute(text("""
        INSERT INTO raid_canonical_rooms(id,incarnation_id,creator_user_id,raid_leader_user_id,room_category,state,room_idempotency_key,capacity_snapshot,clan_count_required,hero_count_required)
        VALUES (:id,:incarnation,:user,:user,'SOLO','PREPARING',:key,'{}'::jsonb,1,1)
    """), {"id": second, "incarnation": incarnation, "user": user_id, "key": f"room-{uuid4().hex}"})
    hero = await _test_hero(async_session, user_id)
    await async_session.execute(text("""
        INSERT INTO raid_hero_reservations(id,room_id,user_id,hero_id,state,reservation_business_key)
        VALUES (:id,:room,:user,:hero,'PREPARING',:key)
        """), {"id": str(uuid4()), "room": room, "user": user_id, "hero": hero, "key": f"res-{uuid4().hex}"})
    await async_session.commit()
    with pytest.raises(IntegrityError):
        await async_session.execute(text("""
            INSERT INTO raid_hero_reservations(id,room_id,user_id,hero_id,state,reservation_business_key)
            VALUES (:id,:room,:user,:hero,'RUNNING',:key)
        """), {"id": str(uuid4()), "room": second, "user": user_id, "hero": hero, "key": f"res-{uuid4().hex}"})
        await async_session.commit()
    await async_session.rollback()


@pytest.mark.asyncio
async def test_duplicate_linkage_settlement_effect_and_outbox_keys(async_session, test_user):
    _, _, _, room = await _foundation(async_session, test_user.id)
    linkage = str(uuid4())
    await async_session.execute(text("""
        INSERT INTO raid_combat_linkages(id,room_id,logical_operation_key,status)
        VALUES (:id,:room,'logical-1','PENDING')
    """), {"id": linkage, "room": room})
    settlement = str(uuid4())
    await async_session.execute(text("""
        INSERT INTO raid_reward_settlements(id,room_id,combat_linkage_id,outcome,policy_version,input_snapshot,settlement_business_key)
        VALUES (:id,:room,:link,'RAIDERS_VICTORY','reward-1','{}'::jsonb,'settle-1')
    """), {"id": settlement, "room": room, "link": linkage})
    await async_session.execute(text("""
        INSERT INTO raid_settlement_effects(id,settlement_id,effect_key,effect_type,payload_snapshot)
        VALUES (:id,:settlement,'effect-1','RESOURCE','{}'::jsonb)
    """), {"id": str(uuid4()), "settlement": settlement})
    await async_session.execute(text("""
        INSERT INTO raid_outbox(id,event_key,event_type,aggregate_type,aggregate_id,payload_snapshot)
        VALUES (:id,'event-1','RAID_SETTLEMENT','ROOM',:room,'{}'::jsonb)
    """), {"id": str(uuid4()), "room": room})
    await async_session.commit()
    with pytest.raises(IntegrityError):
        await async_session.execute(text("""
            INSERT INTO raid_settlement_effects(id,settlement_id,effect_key,effect_type,payload_snapshot)
            VALUES (:id,:settlement,'effect-1','RESOURCE','{}'::jsonb)
        """), {"id": str(uuid4()), "settlement": settlement})
        await async_session.commit()
    await async_session.rollback()


@pytest.mark.asyncio
async def test_lock_snapshot_is_single_immutable_identity(async_session, test_user):
    _, _, _, room = await _foundation(async_session, test_user.id)
    values = {"room": room, "checksum": f"checksum-{uuid4().hex}"}
    await async_session.execute(text("""
        INSERT INTO raid_room_lock_snapshots(id,room_id,snapshot_checksum,snapshot_json,rng_seed,arena_id,arena_version,arena_checksum,contribution_policy_version,reward_policy_version)
        VALUES (:id,:room,:checksum,'{}'::jsonb,'seed','solo','1','arena-check','contrib-1','reward-1')
    """), {**values, "id": str(uuid4())})
    await async_session.commit()
    with pytest.raises(IntegrityError):
        await async_session.execute(text("""
            INSERT INTO raid_room_lock_snapshots(id,room_id,snapshot_checksum,snapshot_json,rng_seed,arena_id,arena_version,arena_checksum,contribution_policy_version,reward_policy_version)
            VALUES (:id,:room,:checksum,'{}'::jsonb,'seed2','solo','1','arena-check2','contrib-1','reward-1')
        """), {**values, "id": str(uuid4())})
        await async_session.commit()
    await async_session.rollback()


@pytest.mark.asyncio
async def test_simultaneous_active_hero_registration_has_one_winner(async_session, test_user):
    user_id = test_user.id
    _, _, incarnation, room = await _foundation(async_session, user_id)
    room2 = str(uuid4())
    await async_session.execute(text("""
        INSERT INTO raid_canonical_rooms(id,incarnation_id,creator_user_id,raid_leader_user_id,room_category,state,room_idempotency_key,capacity_snapshot,clan_count_required,hero_count_required)
        VALUES (:id,:incarnation,:user,:user,'SOLO','PREPARING',:key,'{}'::jsonb,1,1)
    """), {"id": room2, "incarnation": incarnation, "user": user_id, "key": f"room-{uuid4().hex}"})
    hero = await _test_hero(async_session, user_id)
    await async_session.commit()

    async def attempt(target_room: str):
        async with AsyncSessionLocal() as session:
            try:
                await session.execute(text("""
                    INSERT INTO raid_hero_reservations(id,room_id,user_id,hero_id,state,reservation_business_key)
                    VALUES (:id,:room,:user,:hero,'PREPARING',:key)
                """), {"id": str(uuid4()), "room": target_room, "user": user_id, "hero": hero, "key": f"concurrent-{uuid4().hex}"})
                await session.commit()
                return "won"
            except IntegrityError:
                await session.rollback()
                return "lost"

    results = await asyncio.gather(attempt(room), attempt(room2))
    assert sorted(results) == ["lost", "won"]


def test_raid_flags_remain_closed_by_default():
    assert settings.RAID_WRITES_ENABLED is False
    assert settings.RAID_V2_ENABLED is False
    assert settings.RAID_ADMIN_ENABLED is False
    assert settings.RAID_WORKER_ENABLED is False
