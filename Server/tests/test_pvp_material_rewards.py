"""Real PostgreSQL normal-room reward admission and fenced finalization checks."""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timezone
from uuid import uuid4
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.core.config import settings
from app.database.models.battle_room import BattleResult, BattleRoom, BattleRoomMode
from app.database.models.combat_execution import CombatExecutionBudget, CombatExecutionJob
from app.database.models.craft import CraftRecipe, CraftRecipeResource
from app.database.models.models import Item, ItemInstance, ItemOwnership, ItemType
from app.database.models.resource import GameResource
from app.database.session import AsyncSessionLocal
from app.services.battle_execution.contract import ExecutionError, ExecutionPolicy
from app.services.battle_execution.execution import execute
from app.services.battle_execution.planning import submit_locked_room
from app.services.battle_execution.store import ExecutionStore
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from tests.test_combat_v2_hardening import _hero, _room, _user

PROFILE = "mvp_pvp_material_reward_v1"
POLICY = ExecutionPolicy(enabled=True, max_running=4, max_heavy=4, lease_seconds=180,
                         max_runtime_seconds=3600, heartbeat_seconds=5)


@pytest_asyncio.fixture
async def reward_setup(async_session, monkeypatch):
    material = Item(name="Reward test alloy " + uuid4().hex, type=ItemType.material,
                    slot_type="artifact")
    output = Item(name="Reward test token " + uuid4().hex, type=ItemType.artifact,
                  slot_type="artifact", bonus_luck=1)
    # Other physical-craft fixtures allocate explicit legacy resource IDs.
    # Keep this distinct disposable link independent of their sequence state,
    # using the same bounded fixture-only allocation pattern as those tests.
    resource_id = int(await async_session.scalar(select(func.coalesce(func.max(GameResource.id), 0)))) + 1
    resource = GameResource(id=resource_id, code="mvp03_" + uuid4().hex, name="legacy recipe link")
    async_session.add_all([material, output, resource])
    if await async_session.get(CombatExecutionBudget, 1) is None:
        async_session.add(CombatExecutionBudget(id=1))
    await async_session.flush()
    recipe = CraftRecipe(name="Physical recipe", item_type="artifact", craft_time_sec=2,
                         result_item_id=output.id)
    async_session.add(recipe)
    await async_session.flush()
    async_session.add(CraftRecipeResource(recipe_id=recipe.id, resource_id=resource.id,
        item_template_id=material.id, quantity=2, type="physical"))
    a, b = await _user(async_session, "reward_a"), await _user(async_session, "reward_b")
    ha = await _hero(async_session, owner_id=a.id, name="Strong", health=250,
                     defense=80, speed=50, agility=50)
    hb = await _hero(async_session, owner_id=b.id, name="Opponent", health=100,
                     defense=10, speed=10, agility=10)
    await async_session.commit()
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_PROFILE", PROFILE, raising=False)
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_MATERIAL_TEMPLATE_ID", material.id, raising=False)
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_OWNED_DATA_DIRECTORY",
        str(await async_session.scalar(select(func.current_setting("data_directory")))), raising=False)
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_ACTIVATION_ID", str(uuid4()), raising=False)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    # Bounded UNIT fixture only; production admission retains its canonical bound.
    monkeypatch.setattr("app.services.combat_v2.simulation_kernel.default_max_ticks_for_initial_state", lambda initial: 60)
    return dict(a=a.id, b=b.id, ha=ha.id, hb=hb.id, material=material.id)


async def admit(data):
    async with AsyncSessionLocal() as session:
        room = await _room(session, creator_id=data["a"], mode=BattleRoomMode.one_v_one,
            team_a_ids=[data["a"]], team_b_ids=[data["b"]],
            team_a_hero_ids=[data["ha"]], team_b_hero_ids=[data["hb"]])
        room.ready_a, room.ready_b = [data["a"]], [data["b"]]
        job_id = await submit_locked_room(session, room, POLICY)
        await session.commit()
        job = await session.get(CombatExecutionJob, job_id)
        return job_id, room.id, copy.deepcopy(job.payload)


async def staged(data):
    job_id, room_id, payload = await admit(data)
    async with AsyncSessionLocal() as session:
        lease = await ExecutionStore(session, POLICY).claim("mvp03-test", source_sha256=payload["source_identity"]["sha256"])
        assert lease and lease.job_id == job_id
        await session.commit()
        await ExecutionStore(session, POLICY).start(lease)
        await session.commit()
    artifact, diagnostics = await asyncio.to_thread(execute, payload, secret=lease.secret)
    async with AsyncSessionLocal() as session:
        await ExecutionStore(session, POLICY).stage(lease, artifact)
        await session.commit()
    return lease, room_id, payload, artifact


async def finish(lease):
    async with AsyncSessionLocal() as session:
        store = ExecutionStore(session, POLICY)
        await store.finalize(lease)
        await store.confirm_finalization(lease)
        await session.commit()


async def receipt(room_id):
    async with AsyncSessionLocal() as session:
        result = await session.scalar(select(BattleResult).where(BattleResult.room_id == room_id))
        return copy.deepcopy(result.rewards)


@pytest.mark.asyncio
async def test_normal_admission_freezes_reward_policy_and_accounts(reward_setup):
    lease, _, payload, _ = await staged(reward_setup)
    await finish(lease)
    committed = payload.get("reward_commitment")
    assert committed, "Normal durable admission currently discards the explicit reward policy"
    assert committed["profile"] == PROFILE
    assert {p["user_id"] for p in committed["participants"]} == {reward_setup["a"], reward_setup["b"]}
    assert committed["material"]["template_item_id"] == reward_setup["material"]


@pytest.mark.asyncio
async def test_normal_fenced_completion_awards_once_and_retry_replays(reward_setup, monkeypatch, test_client):
    lease, room_id, payload, artifact = await staged(reward_setup)
    # Delayed legacy tasks must yield to the durable room binding, even before
    # a room result exists. They may never add the old currency/drop policy.
    from app.routers.battle_room import _simulate_and_persist, _planning_deadline_task
    from app.services.reward_distributor import RewardDistributor
    async def legacy_must_not_pay(*args, **kwargs):
        raise AssertionError("legacy distributor entered a durable room")
    with monkeypatch.context() as legacy_guard:
        legacy_guard.setattr(RewardDistributor, "distribute_pvp", legacy_must_not_pay)
        await _simulate_and_persist(room_id)
        await _planning_deadline_task(room_id)
    if "reward_commitment" in payload:
        from app.services.item_ownership import ItemOwnershipService
        from app.database.models.combat_v2 import CombatV2Battle, CombatV2BattleEvent
        original = ItemOwnershipService.create_reward_item
        async def fail_after_grant(self, *args, **kwargs):
            await original(self, *args, **kwargs)
            raise RuntimeError("controlled fenced-finalization before COMMIT")
        monkeypatch.setattr(ItemOwnershipService, "create_reward_item", fail_after_grant)
        with pytest.raises(RuntimeError, match="before COMMIT"):
            await finish(lease)
        async with AsyncSessionLocal() as session:
            job = await session.get(CombatExecutionJob, lease.job_id)
            battle = await session.get(CombatV2Battle, job.battle_id)
            assert job.state == "RESULT_READY" and battle.status == "prepared"
            assert await session.scalar(select(BattleResult).where(BattleResult.room_id == room_id)) is None
            assert await session.scalar(select(func.count()).select_from(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == job.battle_id)) == 0
            assert await session.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id.in_([reward_setup["a"], reward_setup["b"]]))) == 0
        monkeypatch.setattr(ItemOwnershipService, "create_reward_item", original)
    await asyncio.gather(finish(lease), finish(lease))
    rewards = await receipt(room_id)
    assert rewards, "Normal durable completion currently stores rewards={}"
    winner = artifact["body"]["simulation_result"]["winner_team"]
    assert winner in {"a", "b"}, "Controlled real-kernel fixture must produce a winner"
    uid = reward_setup[winner]
    awarded = rewards[str(uid)]
    assert awarded["quantity"] == 1 and awarded["reason"] == "AWARDED"
    assert awarded["award_id"] == f"pvp-material:{payload['battle_uuid']}:{uid}"
    async with AsyncSessionLocal() as session:
        instance = await session.get(ItemInstance, awarded["item_instance_id"])
        ownership = await session.get(ItemOwnership, instance.id)
        assert instance.owner_user_id == uid and instance.stack_qty == 1
        assert ownership.owner_user_id == uid and ownership.location_type == "WAREHOUSE"
    await finish(lease)
    assert await receipt(room_id) == rewards
    from tests.test_equipment_physical_integrity import headers
    response = await test_client.post(f"/battle/room/{room_id}/ready", headers=headers(uid),
        json={"recipient_user_id": 999999, "quantity": 99, "winner_team": "b", "profile": "forged"})
    assert response.status_code == 200
    assert await receipt(room_id) == rewards


async def terminal_fixture(data, *, winner="a", reason="time_limit", technical=False, completed=None):
    """Controlled service-level terminal inputs, separate from real fenced tests."""
    from app.services.pvp_material_reward import capture_reward_commitment
    async with AsyncSessionLocal() as session:
        room = await _room(session, creator_id=data["a"], mode=BattleRoomMode.one_v_one,
            team_a_ids=[data["a"]], team_b_ids=[data["b"]],
            team_a_hero_ids=[data["ha"]], team_b_hero_ids=[data["hb"]])
        initial = await CombatSnapshotBuilder(session).build_room_battle_snapshot(room.id)
        commitment = await capture_reward_commitment(session, room, initial)
        when = completed or await session.scalar(select(func.clock_timestamp()))
        await session.commit()
        job = SimpleNamespace(room_id=room.id, battle_id=room.id,
            state="TECHNICAL_CANCELLED" if technical else "COMPLETED", finished_at=when,
            payload={"initial_state": initial.model_dump(mode="json"), "reward_commitment": commitment})
        battle = SimpleNamespace(id=room.id, battle_uuid=initial.battle_uuid,
            status="cancelled" if technical else "completed", winner_team=winner)
        result = None if technical else SimpleNamespace(end_reason=reason, winner_team=winner)
        return job, battle, result


async def save_terminal(fixture):
    from app.services.pvp_material_reward import settle_reward_receipts
    job, battle, result = fixture
    async with AsyncSessionLocal() as session, session.begin():
        rewards = await settle_reward_receipts(session, job, battle, result)
        session.add(BattleResult(room_id=job.room_id, winner_team=battle.winner_team,
                                battle_log=[], rewards=rewards))
        await session.flush()
        return rewards


@pytest.mark.asyncio
@pytest.mark.parametrize("winner,reason,technical,expected", [
    ("a", "elimination", False, "AWARDED"),
    ("a", "time_limit", False, "AWARDED"),
    (None, "time_limit", False, "DRAW"),
    ("draw", "elimination", False, "DRAW"),
    (None, "technical_failure", True, "TECHNICAL_CANCELLED"),
    ("a", "EXECUTION_RUNTIME_EXHAUSTED", False, "INELIGIBLE_OUTCOME"),
])
async def test_terminal_eligibility_and_zero_receipts(reward_setup, winner, reason, technical, expected):
    fixture = await terminal_fixture(reward_setup, winner=winner, reason=reason, technical=technical)
    rewards = await save_terminal(fixture)
    a, b = rewards[str(reward_setup["a"])], rewards[str(reward_setup["b"])]
    assert a["reason"] == expected
    assert a["quantity"] == (1 if expected == "AWARDED" else 0)
    assert b["quantity"] == 0
    assert b["reason"] == ("LOSS" if expected == "AWARDED" else expected)
    if not a["quantity"]:
        assert a["delivery"] is None and a["item_instance_id"] is None
    assert a["material"]["type"] == "material" and a["quota"]["limit"] == 3


@pytest.mark.asyncio
async def test_cap_serializes_concurrent_last_win_across_activations(reward_setup, monkeypatch):
    from app.services.pvp_material_reward import rewarded_wins
    for _ in range(2):
        await save_terminal(await terminal_fixture(reward_setup))
    one = await terminal_fixture(reward_setup)
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_ACTIVATION_ID", str(uuid4()))
    two = await terminal_fixture(reward_setup)
    results = await asyncio.gather(save_terminal(one), save_terminal(two))
    rows = [r[str(reward_setup["a"])] for r in results]
    assert sorted(r["quantity"] for r in rows) == [0, 1]
    assert {r["reason"] for r in rows} == {"AWARDED", "DAILY_CAP_REACHED"}
    assert all(r["quota"]["rewarded_wins_today"] == 3 for r in rows)
    async with AsyncSessionLocal() as session:
        assert await rewarded_wins(session, reward_setup["a"], rows[0]["completion_day"]) == 3
        assert await session.scalar(select(func.count()).select_from(ItemInstance).where(
            ItemInstance.owner_user_id == reward_setup["a"])) == 3


@pytest.mark.asyncio
async def test_quota_uses_frozen_utc_completion_day(reward_setup):
    before = datetime(2031, 4, 3, 23, 59, 59, tzinfo=timezone.utc)
    after = datetime(2031, 4, 4, 0, 0, 0, tzinfo=timezone.utc)
    for _ in range(3):
        row = (await save_terminal(await terminal_fixture(reward_setup, completed=before)))[str(reward_setup["a"])]
        assert row["quantity"] == 1 and row["completion_day"] == "2031-04-03"
    row = (await save_terminal(await terminal_fixture(reward_setup, completed=after)))[str(reward_setup["a"])]
    assert row["quantity"] == 1 and row["quota"]["rewarded_wins_today"] == 1
    assert row["completion_day"] == "2031-04-04"


@pytest.mark.asyncio
async def test_grant_and_receipt_rollback_then_retry_exactly_once(reward_setup, monkeypatch):
    from app.services.item_ownership import ItemOwnershipService
    fixture = await terminal_fixture(reward_setup)
    original = ItemOwnershipService.create_reward_item
    async def after_physical_effect(self, *args, **kwargs):
        await original(self, *args, **kwargs)
        raise RuntimeError("controlled before-COMMIT failure")
    monkeypatch.setattr(ItemOwnershipService, "create_reward_item", after_physical_effect)
    with pytest.raises(RuntimeError, match="before-COMMIT"):
        await save_terminal(fixture)
    async with AsyncSessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(ItemInstance).where(
            ItemInstance.owner_user_id == reward_setup["a"])) == 0
        assert await session.scalar(select(BattleResult).where(BattleResult.room_id == fixture[0].room_id)) is None
    monkeypatch.setattr(ItemOwnershipService, "create_reward_item", original)
    rewards = await save_terminal(fixture)
    assert rewards[str(reward_setup["a"])]["quantity"] == 1


@pytest.mark.asyncio
async def test_frozen_accounts_and_policy_survive_current_config_and_hero_owner_change(reward_setup, monkeypatch):
    from app.database.models.hero import Hero
    fixture = await terminal_fixture(reward_setup)
    activation = fixture[0].payload["reward_commitment"]["activation_id"]
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_PROFILE", "")
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_MATERIAL_TEMPLATE_ID", 0)
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_ACTIVATION_ID", str(uuid4()))
    async with AsyncSessionLocal() as session, session.begin():
        hero = await session.get(Hero, reward_setup["ha"])
        hero.owner_id = reward_setup["b"]  # controlled post-commitment ownership fixture
    rewards = await save_terminal(fixture)
    assert rewards[str(reward_setup["a"])]["quantity"] == 1
    assert rewards[str(reward_setup["a"])]["activation_id"] == activation
    assert rewards[str(reward_setup["b"])]["quantity"] == 0


@pytest.mark.asyncio
async def test_changed_material_or_recipe_rolls_back_without_alternate_grant(reward_setup):
    fixture = await terminal_fixture(reward_setup)
    async with AsyncSessionLocal() as session, session.begin():
        material = await session.get(Item, reward_setup["material"])
        material.name += " changed after admission"
    with pytest.raises(ExecutionError, match="committed material/recipe changed"):
        await save_terminal(fixture)
    async with AsyncSessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(ItemInstance).where(
            ItemInstance.owner_user_id == reward_setup["a"])) == 0
        assert await session.scalar(select(BattleResult).where(BattleResult.room_id == fixture[0].room_id)) is None


@pytest.mark.asyncio
async def test_full_warehouse_reward_is_real_canonical_overflow(reward_setup):
    from app.services.item_ownership import ItemOwnershipService
    async with AsyncSessionLocal() as session, session.begin():
        service = ItemOwnershipService(session)
        for _ in range(100):
            await service.create_reward_item(reward_setup["a"], reward_setup["material"])
    rewards = await save_terminal(await terminal_fixture(reward_setup))
    row = rewards[str(reward_setup["a"])]
    assert row["quantity"] == 1 and row["delivery"] == "overflow"
    async with AsyncSessionLocal() as session:
        ownership = await session.get(ItemOwnership, row["item_instance_id"])
        assert ownership.location_type == "WAREHOUSE"
        assert ownership.warehouse_x is None and ownership.warehouse_y is None
        assert (await session.get(ItemInstance, row["item_instance_id"])).stack_qty == 1


@pytest.mark.asyncio
async def test_disabled_and_old_contracts_remain_unrewarded(reward_setup, monkeypatch):
    from app.services.pvp_material_reward import settle_reward_receipts
    fixture = await terminal_fixture(reward_setup)
    fixture[0].payload.pop("reward_commitment")
    async with AsyncSessionLocal() as session:
        assert await settle_reward_receipts(session, *fixture) == {}
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_PROFILE", "")
    assert (await terminal_fixture(reward_setup))[0].payload["reward_commitment"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [("APP_ENV", "production"),
    ("COMBAT_V2_AUTHORITY_MODE", "prepare_only"), ("MVP_PVP_REWARD_ACTIVATION_ID", ""),
    ("MVP_PVP_REWARD_OWNED_DATA_DIRECTORY", "D:/unowned"), ("MVP_PVP_REWARD_PROFILE", "unknown"),
    ("DATABASE_URL", "postgresql+asyncpg://arenaecdemo@127.0.0.2:55465/arena_gate2ec_unit_test")])
async def test_explicit_profile_gate_rejects_unowned_or_non_authority(reward_setup, monkeypatch, field, value):
    monkeypatch.setattr(settings, field, value)
    with pytest.raises(ExecutionError, match="MVP_REWARD_POLICY_REJECTED"):
        await terminal_fixture(reward_setup)


@pytest.mark.asyncio
async def test_reward_contract_rejects_mutable_amount_recipient_material_and_unknown_fields(reward_setup):
    from app.core.pvp_reward_policy import validate_commitment
    from app.schemas.combat_v2_replay import InitialBattleState
    fixture = await terminal_fixture(reward_setup)
    initial = InitialBattleState.model_validate(fixture[0].payload["initial_state"])
    original = fixture[0].payload["reward_commitment"]
    changes = []
    for key, value in [("quantity", 99), ("daily_limit", 99), ("profile", "unapproved"), ("extra", True)]:
        row = copy.deepcopy(original)
        row[key] = value
        changes.append(row)
    row = copy.deepcopy(original)
    row["participants"][0]["user_id"] = 999999
    changes.append(row)
    row = copy.deepcopy(original)
    row["material"]["bonuses"]["bonus_defense"] = 99
    changes.append(row)
    for changed in changes:
        with pytest.raises(ValueError):
            validate_commitment(changed, initial)


@pytest.mark.asyncio
async def test_owner_result_reads_cannot_grant_or_forge_outcome(reward_setup, test_client):
    from app.database.models.user import User
    from tests.test_equipment_physical_integrity import headers as auth_headers
    fixture = await terminal_fixture(reward_setup)
    rewards = await save_terminal(fixture)
    room_id = fixture[0].room_id
    headers = auth_headers(reward_setup["a"])
    async with AsyncSessionLocal() as session:
        outsider = await _user(session, "reward_outsider")
        await session.commit()
        other = auth_headers(outsider.id)
        before = await session.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id == reward_setup["a"]))
        user = await session.get(User, reward_setup["a"])
        balance, reserved = user.balance, user.reserved
    for _ in range(2):
        response = await test_client.get(f"/battle/room/{room_id}/result", headers=headers,
            params={"recipient_user_id": 999999, "quantity": 99, "winner_team": "b"})
        assert response.status_code == 200 and response.json()["rewards"] == rewards
    response = await test_client.get(f"/battle/room/{room_id}/result", headers=other)
    assert response.status_code == 403
    for suffix in ("result", "finish", "simulate", "reward"):
        response = await test_client.post(f"/battle/room/{room_id}/{suffix}", headers=headers,
            json={"recipient_user_id": 999999, "quantity": 99, "winner_team": "b"})
        assert response.status_code in {404, 405}
    async with AsyncSessionLocal() as session:
        assert await session.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id == reward_setup["a"])) == before
        user = await session.get(User, reward_setup["a"])
        assert (user.balance, user.reserved) == (balance, reserved)
