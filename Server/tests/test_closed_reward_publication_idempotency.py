"""Synthetic terminal fixtures, real PostgreSQL production publication path.

No worker simulation, recreated historic job, auth, UI or mouse claim. These
checks complement the separately completed real 5v5/Raid worker journeys.
"""
import copy
import hashlib
import json
import random
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.domain.hero_synergy import MIN_ROUNDS_FOR_TRUST_GAIN
from app.database.models.battle_room import BattleResult, BattleRoomMode, PlayerResourceInventory
from app.database.models.resource import GameResource, ResourceCategory
from app.database.session import AsyncSessionLocal
from app.services.battle_execution.planning import project_terminal_room
from app.services.combat_v2.simulation_kernel import SimulationResult
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from tests.test_combat_v2_hardening import _hero, _room, _user

OUT = Path(__file__).resolve().parents[2] / "artifacts/player-journeys-20261206"


def sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


async def snapshot(room_id, user_ids, hero_ids):
    async with AsyncSessionLocal() as session:
        receipt = await session.scalar(select(BattleResult).where(BattleResult.room_id == room_id))
        return dict(
            receipt_count=await session.scalar(text("SELECT count(*) FROM battle_results WHERE room_id=:room_id"), dict(room_id=room_id)),
            receipt=None if receipt is None else dict(id=receipt.id, room_id=receipt.room_id,
                winner_team=receipt.winner_team, rewards=copy.deepcopy(receipt.rewards),
                battle_log_sha256=sha(receipt.battle_log), recap_sha256=sha(receipt.tactical_recap)),
            users=[list(row) for row in (await session.execute(text(
                "SELECT id,balance::text,reserved::text FROM users WHERE id=ANY(:ids) ORDER BY id"
            ), dict(ids=user_ids))).all()],
            resources=[list(row) for row in (await session.execute(text(
                "SELECT user_id,resource_id,quantity FROM player_resource_inventory WHERE user_id=ANY(:ids) ORDER BY user_id,resource_id"
            ), dict(ids=user_ids))).all()],
            trust=[list(row) for row in (await session.execute(text(
                "SELECT hero_a_id,hero_b_id,trust_points,updated_at::text FROM hero_pair_trust WHERE hero_a_id=ANY(:ids) OR hero_b_id=ANY(:ids) ORDER BY hero_a_id,hero_b_id"
            ), dict(ids=hero_ids))).all()],
            notifications=[list(row) for row in (await session.execute(text(
                "SELECT id,event_key FROM chat_messages WHERE event_key LIKE :prefix ORDER BY id"
            ), dict(prefix=f"battle:{room_id}:recipient:%"))).all()],
            physical_items=[list(row) for row in (await session.execute(text(
                "SELECT id,owner_user_id,stack_qty FROM item_instances WHERE owner_user_id=ANY(:ids) ORDER BY id"
            ), dict(ids=user_ids))).all()],
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,count", [(BattleRoomMode.one_v_one, 1), (BattleRoomMode.five_v_five, 5)])
async def test_default_terminal_publication_and_retry_preserve_rewards(async_session, monkeypatch, mode, count):
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_PROFILE", "")
    a, b = await _user(async_session, "publication_a"), await _user(async_session, "publication_b")
    heroes = []
    for user in (a, b):
        heroes.append([(await _hero(async_session, owner_id=user.id, name=f"Publication{i}")).id for i in range(count)])
    resources = []
    for category in (ResourceCategory.basic, ResourceCategory.structural, ResourceCategory.energetic, ResourceCategory.bio):
        resource = GameResource(code="publication_" + uuid4().hex, name="Synthetic publication fixture", category=category)
        async_session.add(resource)
        await async_session.flush()
        resources.append(resource.id)
        for user in (a, b):
            async_session.add(PlayerResourceInventory(user_id=user.id, resource_id=resource.id, quantity=7))
    await async_session.commit()
    room = await _room(async_session, creator_id=a.id, mode=mode,
        team_a_ids=[a.id], team_b_ids=[b.id], team_a_hero_ids=heroes[0], team_b_hero_ids=heroes[1])
    initial = await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(room.id)
    # Explicit synthetic zero-event completed input. It exercises settlement,
    # never purports to reconstruct or simulate the deleted real worker job.
    result = SimulationResult(battle_uuid=initial.battle_uuid, winner_team="a", end_reason="elimination",
        total_ticks=MIN_ROUNDS_FOR_TRUST_GAIN, total_events=0, phase="ENDED")
    payload = dict(initial_state=initial.model_dump(mode="json"), reward_commitment=None)
    job = SimpleNamespace(job_id="synthetic-publication-" + uuid4().hex, room_id=room.id,
        state="COMPLETED", payload=payload)
    battle = SimpleNamespace(winner_team="a")
    uids, hids = [a.id, b.id], heroes[0] + heroes[1]
    before = await snapshot(room.id, uids, hids)
    rng_state = random.getstate()
    random.seed(12061206)
    try:
        async with AsyncSessionLocal() as session, session.begin():
            first = await project_terminal_room(session, job, battle, result=result)
            first_id = first.id
    finally:
        random.setstate(rng_state)
    published = await snapshot(room.id, uids, hids)
    rewards = published["receipt"]["rewards"]
    assert before["receipt"] is None and published["receipt"]["id"] == first_id
    assert before["receipt_count"] == 0 and published["receipt_count"] == 1
    assert len(published["notifications"]) == 2
    if count == 1:
        assert rewards == {}, "Default normal 1v1 deliberately has no reward entitlement"
        assert published["users"] == before["users"] and published["resources"] == before["resources"]
        assert published["physical_items"] == before["physical_items"] == []
    else:
        assert set(rewards) == set(map(str, uids))
        for uid, balance, reserved in published["users"]:
            old_balance = next(row[1] for row in before["users"] if row[0] == uid)
            from decimal import Decimal
            assert Decimal(balance) - Decimal(old_balance) == Decimal(rewards[str(uid)]["currency"])
            assert reserved == next(row[2] for row in before["users"] if row[0] == uid)
        expected = Counter({(uid, rid): qty for uid, rid, qty in before["resources"]})
        for uid, reward in rewards.items():
            for resource in reward["resources"]:
                expected[(int(uid), resource["resource_id"])] += resource["quantity"]
        assert any(reward["resources"] for reward in rewards.values()), "Seeded real distributor must exercise resource writes"
        assert Counter({(uid, rid): qty for uid, rid, qty in published["resources"]}) == expected
        assert published["trust"] and published["physical_items"] == []
    repeats = []
    for _ in range(3):
        async with AsyncSessionLocal() as session, session.begin():
            again = await project_terminal_room(session, job, battle, result=result)
            assert again.id == first_id
        after = await snapshot(room.id, uids, hids)
        assert after == published, "Duplicate production publication must not alter receipt/economic/notification/trust state"
        repeats.append(dict(snapshot_sha256=sha(after), receipt_id=again.id))
    evidence = dict(scope="synthetic completed combat input; production project_terminal_room + real PostgreSQL; no simulation/auth/UI",
        database="arena_gate2ec_clean_test", mode=mode.value, initial_sha256=sha(payload),
        synthetic_result_sha256=sha(result.model_dump(mode="json")), synthetic_job_id=job.job_id,
        before=before, first_published=published, before_sha256=sha(before), published_sha256=sha(published),
        duplicate_publications=repeats, checks="first effect matches receipt; 3 committed duplicate calls preserve all snapshotted state", status="PASS")
    OUT.mkdir(exist_ok=True, parents=True)
    (OUT / f"reward-publication-{mode.value}.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
