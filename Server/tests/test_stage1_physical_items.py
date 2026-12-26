"""Stage 1: physical gear, custody and replay provenance on disposable PostgreSQL."""
import asyncio
from uuid import uuid4
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.database.models.models import Equipment, InventorySlot, Item, ItemInstance, ItemOwnership
from app.database.session import AsyncSessionLocal
from app.services.equipment import EquipmentService
from app.services.item_ownership import ItemOwnershipService
from tests.test_equipment_physical_integrity import setup, assert_location
from tests.test_equipment_physical_integrity import headers


@pytest.fixture(autouse=True)
async def postgres_only(async_session):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Only PostgreSQL can prove the physical item locks and constraints")


async def grant(session, user, kind, slot, qty=1):
    template = Item(name="Stage1 " + uuid4().hex, type=kind, slot_type=slot)
    session.add(template)
    await session.flush()
    instance = await ItemOwnershipService(session).create_reward_item(user, template.id, quantity=qty)
    await session.commit()
    return int(template.id), instance.item_instance_id


async def snapshot(user):
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(
            ItemInstance.id, ItemInstance.stack_qty, ItemOwnership.version,
            ItemOwnership.location_type, ItemOwnership.hero_id, ItemOwnership.equipment_slot,
            ItemOwnership.warehouse_x, ItemOwnership.warehouse_y, InventorySlot.slot_index,
            Equipment.id,
        ).join(ItemOwnership, ItemOwnership.item_instance_id == ItemInstance.id)
         .outerjoin(InventorySlot, InventorySlot.item_instance_id == ItemInstance.id)
         .outerjoin(Equipment, Equipment.item_instance_id == ItemInstance.id)
         .where(ItemInstance.owner_user_id == user).order_by(ItemInstance.id))).all()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,quantity,slot", [
    ("material", 10, "helmet"), ("material", 1, "helmet"),
    ("consumable", 1, "helmet"), ("equipment", 2, "helmet"),
    ("equipment", 1, "shield"),
])
async def test_invalid_swap_preserves_both_locations(async_session, kind, quantity, slot):
    user, hero, _, original = await setup(async_session)
    await EquipmentService(async_session).equip_item_instance(hero, user, original, "helmet", 1)
    await async_session.commit()
    _, incoming = await grant(async_session, user, kind, slot, quantity)
    before = await snapshot(user)
    with pytest.raises(HTTPException):
        await EquipmentService(async_session).equip_item_instance(hero, user, incoming, "helmet", 1)
    assert await snapshot(user) == before


@pytest.mark.asyncio
async def test_passive_shield_and_exact_twin_source(async_session):
    user, hero, _, _ = await setup(async_session)
    template, one = await grant(async_session, user, "equipment", "shield")
    two = (await ItemOwnershipService(async_session).create_reward_item(user, template)).item_instance_id
    await async_session.commit()
    service = EquipmentService(async_session)
    await service.equip_item_instance(hero, user, one, "shield", 1)
    await async_session.commit()
    from app.services.physical_loadout import lock_loadouts, verify_loadouts
    frozen = await lock_loadouts(async_session, {hero: user})
    assert frozen[hero][0]["item_instance_id"] == one
    assert frozen[hero][0]["ownership_version"] == 2
    await async_session.commit()
    await service.equip_item_instance(hero, user, two, "shield", 1)
    await async_session.commit()
    with pytest.raises(HTTPException) as changed:
        await verify_loadouts(async_session, {hero: user}, frozen)
    assert changed.value.detail["code"] == "ITEM_SOURCE_CHANGED"
    async with AsyncSessionLocal() as observer:
        await assert_location(observer, one, "WAREHOUSE")
        await assert_location(observer, two, "EQUIPPED", hero)


@pytest.mark.asyncio
async def test_exact_backwards_move_and_receipt_replay(async_session, test_client):
    user, _, _, iid = await setup(async_session)
    auth = headers(user)
    for version, destination in ((1, 23), (2, 20)):
        payload = {"item_instance_id": iid, "expected_version": version, "warehouse_x": destination % 5,
                   "warehouse_y": destination // 5, "request_id": str(uuid4())}
        moved = await test_client.post("/inventory/move", json=payload, headers=auth)
        assert moved.status_code == 200, moved.text
        replay = await test_client.post("/inventory/move", json=payload, headers=auth)
        assert replay.json() == moved.json()
    async with AsyncSessionLocal() as observer:
        held = await assert_location(observer, iid, "WAREHOUSE")
        assert (held.warehouse_x, held.warehouse_y, held.version) == (0, 4, 3)
        assert await observer.scalar(select(InventorySlot.item_instance_id).where(
            InventorySlot.user_id == user, InventorySlot.slot_index == 23)) is None


@pytest.mark.asyncio
async def test_full_grid_strip_keeps_instance_pending_delivery(async_session):
    user, hero, template, original = await setup(async_session)
    equipment = EquipmentService(async_session)
    await equipment.equip_item_instance(hero, user, original, "helmet", 1)
    await async_session.commit()
    instances = [ItemInstance(owner_user_id=user, template_item_id=template, stack_qty=1) for _ in range(100)]
    async_session.add_all(instances)
    await async_session.flush()
    slots = (await async_session.scalars(select(InventorySlot).where(
        InventorySlot.user_id == user).order_by(InventorySlot.slot_index))).all()
    for i, instance in enumerate(instances):
        async_session.add(ItemOwnership(item_instance_id=instance.id, owner_user_id=user,
            location_type="WAREHOUSE", warehouse_x=i % 5, warehouse_y=i // 5, version=1))
        slots[i].item_instance_id = instance.id
    await async_session.commit()
    await equipment.strip_entire_loadout_to_owner(hero, user)
    await async_session.commit()
    async with AsyncSessionLocal() as observer:
        held = await assert_location(observer, original, "WAREHOUSE")
        assert (held.warehouse_x, held.warehouse_y, held.version) == (None, None, 3)
    assert len(await snapshot(user)) == 101


@pytest.mark.asyncio
async def test_revival_consumes_only_exact_unclaimed_owned_single(async_session):
    user, _, _, original = await setup(async_session)
    template, revival = await grant(async_session, user, "consumable", "artifact")
    before = await snapshot(user)
    svc = ItemOwnershipService(async_session)
    for iid, version in ((original, 1), (revival, 2)):
        with pytest.raises(HTTPException):
            async with async_session.begin():
                await svc.consume_revival_item(user, iid, template_item_id=template, expected_version=version)
    assert await snapshot(user) == before
    async with async_session.begin():
        result = await svc.consume_revival_item(user, revival, template_item_id=template, expected_version=1)
    assert result.state == "CONSUMED"
    with pytest.raises(HTTPException):
        async with async_session.begin():
            await svc.consume_revival_item(user, revival, template_item_id=template, expected_version=1)
    async with AsyncSessionLocal() as observer:
        held = await assert_location(observer, revival, "CONSUMED")
        assert held.version == 2


@pytest.mark.asyncio
async def test_stale_craft_worker_and_failure_marker_cannot_replace_successor(async_session, test_user):
    from app.database.models.craft import CraftQueue, CraftOutput, CraftInputReservation
    from app.services.crafting_completion import CanonicalCraftingService, CraftCommandError
    from tests.test_crafting_operational_hardening import _job
    queue = await _job(async_session, test_user)
    uid, qid = int(queue.user_id), int(queue.id)
    # A successor acquired this operation; simulate the former process
    # returning after takeover with the same configured worker name.
    async with AsyncSessionLocal() as successor, successor.begin():
        row = await successor.get(CraftQueue, qid, with_for_update=True)
        row.queue_version = 3
        row.claim_owner = "shared-worker"
        row.claim_acquired_at = datetime.utcnow()
        row.claim_expires_at = datetime.utcnow() + timedelta(minutes=2)
    old_attempt = ("shared-worker", 2)
    async with AsyncSessionLocal() as old:
        service = CanonicalCraftingService(old)
        with pytest.raises(CraftCommandError) as error:
            await service.complete(uid, qid, claim=old_attempt)
        assert error.value.code == "STALE_CRAFT_CLAIM"
        await service._mark_failure(uid, qid, RuntimeError("stale worker"), claim=old_attempt)
    async with AsyncSessionLocal() as observer:
        row = await observer.get(CraftQueue, qid)
        assert (row.queue_version, row.claim_owner, row.status) == (3, "shared-worker", "IN_PROGRESS")
        assert await observer.scalar(select(CraftOutput.id).where(CraftOutput.craft_job_id==qid)) is None
        assert await observer.scalar(select(CraftInputReservation.state).where(
            CraftInputReservation.craft_job_id==qid)) == "RESERVED"
    async with AsyncSessionLocal() as winner:
        result = await CanonicalCraftingService(winner).complete(uid, qid, claim=("shared-worker", 3))
    async with AsyncSessionLocal() as retry:
        receipt = await CanonicalCraftingService(retry).complete(uid, qid)
        assert result.output_item_instance_id == receipt.output_item_instance_id


@pytest.mark.asyncio
async def test_terminal_failure_releases_only_this_jobs_real_reservation(async_session, test_user, monkeypatch):
    from app.database.models.craft import CraftQueue, CraftInputReservation
    from app.services.crafting_completion import CanonicalCraftingService, CraftCommandError
    from tests.test_crafting_operational_hardening import _job
    queue = await _job(async_session, test_user)
    uid, qid = int(queue.user_id), int(queue.id)
    queue.max_attempts = 1
    await async_session.commit()
    async def fail(*args, **kwargs):
        raise RuntimeError("fault after consumption before materialization")
    async with AsyncSessionLocal() as worker:
        service = CanonicalCraftingService(worker)
        monkeypatch.setattr(service, "_materialize_output", fail)
        with pytest.raises(CraftCommandError):
            await service.complete(uid, qid)
    async with AsyncSessionLocal() as observer:
        row = await observer.get(CraftQueue, qid)
        assert row.status == "FAILED_TERMINAL"
        reservation = await observer.scalar(select(CraftInputReservation).where(CraftInputReservation.craft_job_id==qid))
        assert reservation.state == "RELEASED"
        held = await assert_location(observer, reservation.reserved_item_instance_id, "WAREHOUSE")
        assert held.owner_user_id == uid and held.version == 2
        assert (await observer.get(ItemInstance, held.item_instance_id)).stack_qty == 2


@pytest.mark.asyncio
async def test_craft_lost_response_and_changed_target(async_session, test_user, test_client):
    from tests.test_crafting_operational_hardening import _job
    job = await _job(async_session, test_user)
    auth = {**headers(job.user_id), "Idempotency-Key": "capture:craft:C"}
    body = {"queue_id": job.id}
    first = await test_client.post("/craft/finish", headers=auth, json=body)
    assert first.status_code == 200, first.text
    replay = await test_client.post("/craft/finish", headers=auth, json=body)
    assert replay.status_code == 200 and replay.json() == first.json()
    conflict = await test_client.post("/craft/finish", headers=auth, json={"queue_id": job.id + 1})
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "ITEM_INTENT_CONFLICT"
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text("select count(*) from craft_outputs where craft_job_id=:q"),
                               {"q": job.id}) == 1
        assert await db.scalar(text("select count(*) from craft_outbox where craft_job_id=:q "
                                    "and event_type='CRAFT_COMPLETED'"), {"q":job.id}) == 1


@pytest.mark.asyncio
async def test_template_revision_changes_require_refreshed_proof(async_session, test_client):
    user, hero, template, iid = await setup(async_session)
    async with AsyncSessionLocal() as db, db.begin():
        await db.execute(text("UPDATE items SET bonus_defense=7 WHERE id=:t"), {"t":template})
    request = dict(hero_id=hero, item_instance_id=iid, expected_version=1, slot="helmet")
    old = await test_client.post("/equipment/", headers=headers(user), json=request)
    assert old.status_code == 409 and old.json()["detail"]["code"] == "ITEM_SOURCE_CHANGED"
    refreshed = await test_client.get("/inventory/grid", headers=headers(user))
    copy = refreshed.json()["slots"][0]["item"]
    assert (copy["property_revision"], copy["template"]["property_revision"]) == (1, 2)
    request.update(expected_property_revision=copy["property_revision"],
                   expected_template_revision=copy["template"]["property_revision"])
    success = await test_client.post("/equipment/", headers=headers(user), json=request)
    assert success.status_code == 200 and success.json()["item_instance_id"] == iid


@pytest.mark.asyncio
async def test_equipment_races_craft_reservation(async_session):
    from app.database.models.craft import CraftQueue, CraftRecipe
    user, hero, _, iid = await setup(async_session)
    recipe = CraftRecipe(name="Physical test", item_type="artifact")
    async_session.add(recipe)
    await async_session.flush()
    queue = CraftQueue(user_id=user, recipe_id=recipe.id, ready_at=datetime.utcnow())
    async_session.add(queue)
    await async_session.commit()
    gate = asyncio.Barrier(2)
    async def contender(equip):
        async with AsyncSessionLocal() as session:
            try:
                async with session.begin():
                    pid = await session.scalar(text("select pg_backend_pid()"))
                    await gate.wait()
                    if equip:
                        await EquipmentService(session).equip_item_instance(hero, user, iid, "helmet", 1)
                    else:
                        await ItemOwnershipService(session).reserve_for_crafting(user, iid, queue.id, expected_version=1)
                return pid, True
            except HTTPException as error:
                assert error.status_code == 409
                return pid, False
    outcomes = await asyncio.wait_for(asyncio.gather(contender(True), contender(False)), 25)
    assert len({pid for pid, ok in outcomes}) == 2
    assert sum(ok for pid,ok in outcomes)==1
    async with AsyncSessionLocal() as observer:
        row = await assert_location(observer, iid, "EQUIPPED" if outcomes[0][1] else "CRAFT_RESERVED")
        assert row.version == 2


@pytest.mark.asyncio
async def test_equipment_receipts_and_claimed_copy_guard(async_session, test_client):
    user, hero, template, iid = await setup(async_session)
    auth = {**headers(user), "Idempotency-Key": "capture:training:T"}
    body = {"hero_id": hero, "item_instance_id": iid, "slot": "helmet",
            "expected_version": 1, "expected_owner_epoch": 1}
    response = await test_client.post("/equipment/", headers=auth, json=body)
    assert response.status_code == 200, response.text
    before = await snapshot(user)
    assert (await test_client.post("/equipment/", headers=auth, json=body)).json() == response.json()
    assert (await test_client.post("/equipment/", headers=auth, json=dict(body, expected_version=2))).status_code == 409
    from app.services.hero_activity import acquire_claim, release_claim
    authority = dict(hero_id=hero, owner_epoch=1, operation_id=str(uuid4()), kind="practice")
    async with AsyncSessionLocal() as db, db.begin():
        await acquire_claim(db, owner_id=user, **authority)
    # Even direct SQL cannot mutate a committed template or replace a copy.
    for sql in ("UPDATE items SET bonus_defense=99 WHERE id=:t",
                "DELETE FROM equipment WHERE item_instance_id=:i",
                "UPDATE item_instances SET stack_qty=4 WHERE id=:i"):
        with pytest.raises(IntegrityError):
            async with AsyncSessionLocal() as db, db.begin():
                await db.execute(text(sql), {"i":iid, "t":template})
    takeoff = {"item_instance_id": iid, "expected_version": 2, "expected_owner_epoch": 1}
    assert (await test_client.post("/equipment/unequip", headers=auth, json=takeoff)).status_code == 409
    assert await snapshot(user) == before
    async with AsyncSessionLocal() as db, db.begin():
        assert await release_claim(db, **authority)
    receipt = await test_client.post("/equipment/unequip", headers=auth, json=takeoff)
    assert receipt.status_code == 200 and receipt.json()["version"] == 3
    assert (await test_client.post("/equipment/unequip", headers=auth, json=takeoff)).json() == receipt.json()
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text("SELECT count(*) FROM item_operation_receipts WHERE actor_id=:u"),
                               {"u":user}) == 2
        assert await db.scalar(text("SELECT count(*) FROM item_operation_outbox WHERE actor_id=:u"),
                               {"u":user}) == 2


@pytest.mark.asyncio
async def test_sold_listing_replay_hides_buyer_equipment(async_session, test_client):
    from tests.test_mvp_physical_trading import hero, setup as market_setup

    ids = await market_setup(async_session, listed=False)
    buyer_hero = await hero(async_session, ids["buyer"])
    seller, buyer = headers(ids["seller"]), headers(ids["buyer"])
    key = "closed-listing-" + uuid4().hex
    body = dict(item_instance_id=ids["instance"], expected_version=1, start_price="10.00",
                buyout_price="25.00", duration=1, quantity=1, idempotency_key=key)
    listing = await test_client.post("/auctions/", headers=seller, json=body)
    assert listing.status_code == 200, listing.text
    auction = listing.json()["id"]
    assert listing.json()["item_instance"]["location_type"] == "AUCTION_ESCROW"
    bought = await test_client.post(f"/auctions/{auction}/buyout", headers=buyer, json={})
    assert bought.status_code == 200, bought.text
    assert bought.json()["item_instance"]["version"] == 3
    equipped = await test_client.post("/equipment/", headers=buyer, json=dict(
        hero_id=buyer_hero, item_instance_id=ids["instance"], expected_version=3, slot="helmet"))
    assert equipped.status_code == 200, equipped.text
    for receipt in (
        await test_client.post("/auctions/", headers=seller, json=body),
        await test_client.get(f"/auctions/commands/{key}", headers=seller),
        await test_client.get(f"/auctions/{auction}", headers=seller),
    ):
        assert receipt.status_code == 200, receipt.text
        data = receipt.json()
        assert (data["id"], data["item_instance_id"], data["status"]) == (auction, ids["instance"], "sold")
        assert data["item_instance"] is None
    async with AsyncSessionLocal() as db:
        current = await assert_location(db, ids["instance"], "EQUIPPED", buyer_hero)
        assert (current.owner_user_id, current.version) == (ids["buyer"], 4)


@pytest.mark.asyncio
async def test_real_pvp_admission_freezes_exact_sources_without_changing_replay(async_session):
    import copy
    from app.database.models.hero import HeroStats
    from app.database.models.combat_execution import CombatExecutionJob
    from app.database.models.battle_room import BattleRoomMode
    from app.services.battle_execution.contract import ExecutionPolicy, ExecutionError, checksum, validate_contract
    from app.services.battle_execution.planning import submit_locked_room
    from app.services.physical_loadout import verify_execution_sources
    from tests.test_combat_v2_hardening import _room

    player, hero, template, iid = await setup(async_session)
    other, opponent, _, _ = await setup(async_session)
    async_session.add_all([HeroStats(hero_id=hero, health=200, speed=40, defense=40, agility=40),
                           HeroStats(hero_id=opponent, health=60, speed=8, defense=6)])
    await async_session.commit()
    await EquipmentService(async_session).equip_item_instance(hero, player, iid, "helmet", 1)
    await async_session.commit()
    room = await _room(async_session, creator_id=player, mode=BattleRoomMode.one_v_one,
                       team_a_ids=[player], team_b_ids=[other],
                       team_a_hero_ids=[hero], team_b_hero_ids=[opponent])
    room.ready_a, room.ready_b = [player], [other]
    policy = ExecutionPolicy(enabled=True, lease_seconds=300)
    job_id = await submit_locked_room(async_session, room, policy)
    await async_session.commit()
    async with AsyncSessionLocal() as db:
        job = await db.get(CombatExecutionJob, job_id)
        assert checksum(job.payload) == job.input_checksum
        evidence = job.payload["physical_sources"]
        assert len(evidence) == 2 and evidence[0]["hero_id"] == hero
        assert evidence[0]["items"] == [dict(
            item_instance_id=iid, ownership_version=2, template_item_id=template,
            property_revision=1, template_revision=1, slot="helmet", quantity=1, owner_user_id=player)]
        assert evidence[1]["items"] == []
        assert "physical_sources" not in job.payload["manifest"]
        assert "physical_sources" not in job.payload["initial_state"]
        assert job.payload["initial_state"]["participants"][0]["equipment_bonus"]["defense"] == 3
        await verify_execution_sources(db, job.payload)
        different = copy.deepcopy(job.payload)
        different["physical_sources"][0]["items"][0]["ownership_version"] += 1
        assert checksum(different) != job.input_checksum
        with pytest.raises(ExecutionError):
            await verify_execution_sources(db, different)
        different["physical_sources"][0]["items"][0]["quantity"] = 2
        with pytest.raises(ExecutionError):
            validate_contract(different, require_current_source=False)
        source_hash = job.source_sha256
        room_id = job.room_id

    await _finish_physical_duel(job_id, policy, source_hash, room_id, player, hero, iid)


async def _finish_physical_duel(job_id, policy, source_hash, room_id, player, hero, iid):
    """Run the actual detached kernel once; both stale deliveries must fail closed."""
    from sqlalchemy import func
    from app.database.models.battle_room import BattleResult
    from app.database.models.combat_execution import CombatExecutionJob, CombatExecutionOutbox
    from app.services.battle_execution.contract import ExecutionError
    from app.services.battle_execution.execution import execute
    from app.services.battle_execution.store import ExecutionStore

    async def claim():
        async with AsyncSessionLocal.begin() as db:
            lease = await ExecutionStore(db, policy).claim("shared-runner", source_sha256=source_hash)
            assert lease and lease.job_id == job_id
            return lease

    async def reject_lost_authority(lease, phase):
        # Inject a lost claim *only* within the rollback transaction; this also
        # checks that the worker does not trust a cached participant or gear.
        async with AsyncSessionLocal() as db:
            deleted = await db.execute(text("""
                DELETE FROM hero_activity_claims WHERE hero_id=:hero AND owner_id=:actor
                  AND kind='room' AND operation_id=:room
            """), dict(hero=hero, actor=player, room=str(room_id)))
            assert deleted.rowcount == 1
            with pytest.raises(ExecutionError, match="EXECUTION_RESERVATION_MISMATCH"):
                await getattr(ExecutionStore(db, policy), phase)(lease)
            await db.rollback()

    # Do not shorten or bypass the installed pre-match betting window.
    # This is its actual SQL deadline, not a sleep used to order a race.
    async with AsyncSessionLocal() as db:
        await db.execute(text("""
            SELECT pg_sleep(GREATEST(0, EXTRACT(epoch FROM eligible_at - clock_timestamp())))
              FROM combat_execution_jobs WHERE job_id=:job
        """), {"job": job_id})
    first = await claim()
    await reject_lost_authority(first, "start")
    async with AsyncSessionLocal.begin() as db:
        await ExecutionStore(db, policy).start(first)
    async with AsyncSessionLocal.begin() as db:
        await ExecutionStore(db, policy).fail(first, "TEST_WORKER_HANDOFF")
    second = await claim()
    assert second.generation == first.generation + 1 and second.attempt_id != first.attempt_id
    async with AsyncSessionLocal.begin() as db:
        store = ExecutionStore(db, policy)
        await store.start(second)
        payload = await store.load_payload(second)
    artifact, metrics = await asyncio.to_thread(execute, payload, secret=second.secret)
    async with AsyncSessionLocal.begin() as db:
        await ExecutionStore(db, policy).stage(second, artifact)
    async with AsyncSessionLocal() as db:
        with pytest.raises(ExecutionError, match="STALE_EXECUTION_FENCE"):
            await ExecutionStore(db, policy).finalize(first)
    await reject_lost_authority(second, "finalize")
    for _ in range(2):  # Lost response after committed publication.
        async with AsyncSessionLocal.begin() as db:
            store = ExecutionStore(db, policy)
            await store.finalize(second)
            await store.confirm_finalization(second)
    async with AsyncSessionLocal() as db:
        job = await db.get(CombatExecutionJob, job_id)
        assert (job.state, job.generation, job.attempt_count) == ("COMPLETED", 2, 2)
        assert await db.scalar(select(func.count()).select_from(BattleResult).where(
            BattleResult.room_id == room_id)) == 1
        assert await db.scalar(select(func.count()).select_from(CombatExecutionOutbox).where(
            CombatExecutionOutbox.job_id == job_id)) == 1
        assert await db.scalar(text("SELECT count(*) FROM hero_activity_claims WHERE kind='room' AND operation_id=:r"),
                               {"r": str(room_id)}) == 0
        current = await assert_location(db, iid, "EQUIPPED", hero)
        assert (current.owner_user_id, current.version) == (player, 2)
        assert metrics["events"] > 0
        print(dict(job=job_id, room=room_id, player=player, hero=hero, gear=iid,
                   state=job.state, attempts=job.attempt_count, generation=job.generation,
                   results=1, outbox=1, active_claims=0, events=metrics["events"], ticks=metrics["ticks"]))


@pytest.mark.asyncio
async def test_real_raid_lock_persists_private_equipment_even_under_legacy_projection(async_session):
    from app.database.models.hero import Hero, HeroStats
    from app.database.models.raid_canonical import (
        RaidRoomLockSnapshot, RaidCatalogVersion, RaidBossIdentity, RaidBossIncarnation,
    )
    from app.services.raid_lifecycle import ActorContext, RaidRoomService
    from app.services.raid_combat_bridge import RaidCombatBridgeService, RaidCombatBridgeError
    from app.services.physical_loadout import raid_battle_identity
    from tests.test_raid_lifecycle import admin
    player, hero, template, iid = await setup(async_session)
    async_session.add(HeroStats(hero_id=hero))
    stored = await async_session.get(Hero, hero)
    stored.current_hp = 140  # 100 + 2*10 + 3*5 + 5*1
    await async_session.commit()
    await EquipmentService(async_session).equip_item_instance(hero, player, iid, "helmet", 1)
    await async_session.commit()
    # This is a private roster test, not a catalog publication. Publishing
    # would deactivate an unrelated catalog and pollute later API checks.
    token = uuid4().hex
    catalog = RaidCatalogVersion(id=str(uuid4()), catalog_key=token, version=1, is_active=False, policy_snapshot={})
    identity = RaidBossIdentity(id=str(uuid4()), catalog_version=catalog, canonical_code=token,
        display_name="Stage1 fixture", category="SOLO", max_clans=1, max_heroes=5,
        arena_family="solo", balance_policy_version="fixture-v1", policy_snapshot={})
    async_session.add_all([catalog, identity])
    await async_session.flush()
    incarnation = RaidBossIncarnation(id=str(uuid4()), boss_identity_id=identity.id,
        incarnation_sequence=1, state="ALIVE", deterministic_respawn_seed=token,
        boss_state_snapshot={}, balance_policy_version="fixture-v1", arena_family="solo")
    async_session.add(incarnation)
    await async_session.commit()
    actor = ActorContext(player, "user")
    service = RaidRoomService(async_session)
    room = await service.create(actor, incarnation_id=incarnation.id, category="SOLO", idempotency_key=str(uuid4()))
    member = await service.join(actor, room_id=room.id, hero_id=hero, operation_key=str(uuid4()))
    await service.queue(actor, room_id=room.id, operation_key=str(uuid4()))
    await service.claim_next(admin(), incarnation_id=incarnation.id, operation_key=str(uuid4()))
    snapshot = await service.lock(actor, room_id=room.id, operation_key=str(uuid4()))
    await async_session.refresh(member)
    await service.ready(actor, room_id=room.id, hero_id=hero, ready=True, operation_key=str(uuid4()),
                        expected_lock_id=snapshot.id, expected_readiness_version=member.readiness_state_version)
    linkage = await service.start(actor, room_id=room.id, early=True, operation_key=str(uuid4()))
    async with AsyncSessionLocal() as db:
        frozen = await db.get(RaidRoomLockSnapshot, snapshot.id)
        assert frozen.physical_sources[0]["items"][0]["item_instance_id"] == iid
        assert frozen.physical_sources[0]["items"][0]["template_item_id"] == template
        assert frozen.physical_sources[0]["items"][0]["ownership_version"] == 2
        assert frozen.snapshot_json["combatants"][0]["equipment_bonus"] == {}
        bridge = RaidCombatBridgeService(db)
        await bridge._verify_raid_sources(room.id, raid_battle_identity(linkage.id, frozen.snapshot_checksum))
        with pytest.raises(RaidCombatBridgeError) as wrong:
            await bridge._verify_raid_sources(room.id, str(uuid4()))
        assert wrong.value.code == "RAID_ITEM_SOURCE_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["equip", "dismantle"])
async def test_crafted_copy_races_equipment_in_both_commit_orders(async_session, test_user, first):
    from app.database.models.craft import CraftDisenchantJournal
    from app.database.models.hero import Hero
    from app.services.crafting_completion import CanonicalCraftingService
    from tests.test_crafting_operational_hardening import _job
    actor = int(test_user.id)
    job = await _job(async_session, test_user)
    result = await CanonicalCraftingService(async_session).complete(actor, job.id)
    iid = int(result.output_item_instance_id)
    hero = Hero(owner_id=actor, name="Dismantle race", primary_role="STRIKER")
    async_session.add(hero)
    await async_session.commit()
    hid = hero.id
    gate = asyncio.Barrier(2)
    locked = asyncio.Event()
    pids = set()

    async def command(kind):
        async with AsyncSessionLocal() as db:
            try:
                async with db.begin():
                    pids.add(await db.scalar(text("select pg_backend_pid()")))
                    if kind == first:
                        await db.execute(select(ItemInstance.id).where(ItemInstance.id == iid).with_for_update())
                        locked.set()
                    else:
                        await locked.wait()
                    await gate.wait()
                    if kind == "equip":
                        await EquipmentService(db).equip_item_instance(hid, actor, iid, "artifact", 1)
                    else:
                        await CanonicalCraftingService(db).disenchant(
                            actor, iid, 1, operation_key="capture:craft:C")
                return kind
            except HTTPException as error:
                assert error.status_code == 409
                return None

    outcomes = await asyncio.wait_for(asyncio.gather(command("equip"), command("dismantle")), timeout=60)
    assert len(pids) == 2 and [v for v in outcomes if v] == [first]
    async with AsyncSessionLocal() as observer:
        row = await assert_location(observer, iid, "EQUIPPED" if first == "equip" else "CONSUMED")
        assert row.version == 2
        receipt = await observer.scalar(select(CraftDisenchantJournal.id).where(
            CraftDisenchantJournal.source_item_instance_id == iid))
        assert (receipt is not None) == (first == "dismantle")
