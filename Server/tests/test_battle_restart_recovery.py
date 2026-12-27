"""A stopped, crashed or replaced server never leaves a battle half finished.

Run alone on a fresh disposable PostgreSQL. Rooms, bets and heroes go through the
ordinary HTTP API; a "restart" is a new dispatcher on the same database, and
resumed battles are computed by real worker processes.
"""
import asyncio
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
import time
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.database.models.battle_room import BattleRoom
from app.database.models.combat_execution import CombatExecutionArtifact, CombatExecutionJob, ExecutionRoomBinding
from app.database.session import AsyncSessionLocal
from app.main import app
from app.services.battle_execution import contract, store
from app.services.battle_execution.contract import ExecutionError, ExecutionPolicy, checksum
from app.services.battle_execution.database import DatabaseTarget
from app.services.battle_execution.dispatcher import Dispatcher
from app.services.battle_execution.execution import execute
from app.services.battle_execution.planning import sweep_due_planning
from app.services.battle_execution.store import TERMINAL, ExecutionStore
from tests.test_navigation_persisted_room_e2e import _player

pytestmark = pytest.mark.asyncio
POLICY = ExecutionPolicy(enabled=True, lease_seconds=60, max_runtime_seconds=1800, prefix_interval_ticks=100)
SHORT_LEASE = replace(POLICY, lease_seconds=5, heartbeat_seconds=2)
MODES = [("one_v_one", 1), ("five_v_five", 5)]


@pytest_asyncio.fixture(autouse=True)
async def clean(async_session, monkeypatch):
    monkeypatch.setenv("FIXED_BETTING_ENABLED", "true")
    monkeypatch.setenv("FIXED_BETTING_WINDOW_SECONDS", "3")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_PROFILE", "", raising=False)
    monkeypatch.setattr(app.state, "battle_execution_automatic_duels_only", False, raising=False)
    install(monkeypatch, POLICY)
    await async_session.execute(text("TRUNCATE combat_execution_jobs, battle_rooms, battle_queue CASCADE"))
    await async_session.execute(text("UPDATE combat_execution_budget SET policy_checksum=NULL, policy_json=NULL"))
    await async_session.commit()


def install(monkeypatch, policy):
    monkeypatch.setattr(app.state, "battle_execution_policy", policy, raising=False)


@contextmanager
def other_server_version():
    """Everything admitted or claimed inside belongs to another deployed build."""
    real = contract.source_identity

    def other():
        value = real()
        files = {**value["files"], "only_in_the_other_build.py": "0" * 64}
        return {**value, "files": files, "sha256": checksum({"files": files, "runtime": value["runtime"]})}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(contract, "source_identity", other)
        patch.setattr(store, "source_identity", other)
        yield


async def call(policy, method, *args, **kwargs):
    async with AsyncSessionLocal.begin() as db:
        return await getattr(ExecutionStore(db, policy), method)(*args, **kwargs)


async def job_row(job_id):
    async with AsyncSessionLocal() as db:
        return await db.get(CombatExecutionJob, job_id)


async def players(session, count):
    a, heroes_a = await _player(session, "a", count)
    b, heroes_b = await _player(session, "b", count)
    fan, _ = await _player(session, "fan", 0)
    return a, heroes_a, b, heroes_b, fan


async def ok(request):
    response = await request
    assert response.status_code == 200, response.text
    return response.json()


async def ready(client, room, headers):
    view = await ok(client.get(f"/battle/room/{room}", headers=headers))
    return await client.post(f"/battle/room/{room}/ready", headers={**headers, "Idempotency-Key": str(uuid4())},
                             json={"consent_token": view["consent_token"]})


async def battle(client, people, mode, *, bet=True):
    """A frozen battle with a spectator's bet, as the ordinary client makes it."""
    a, heroes_a, b, heroes_b, fan = people
    room = (await ok(client.post("/battle/room/create", headers=a, json={"mode": mode, "hero_ids": heroes_a})))["id"]
    await ok(client.post(f"/battle/room/{room}/join", headers=b, json={"hero_ids": heroes_b}))
    if mode == "five_v_five":
        for headers in (a, b):
            assert (await ready(client, room, headers)).status_code == 200
    job = (await ok(client.get(f"/battle/room/{room}", headers=a)))["execution"]["job_id"]
    if bet:
        await place_bet(client, fan, job)
    return room, job


async def place_bet(client, fan, job):
    """A spectator stakes 100 coins on team a; in a raid these are the raiders."""
    quote = await ok(client.get(f"/betting/fixed/jobs/{job}", headers=fan))
    offer = next(o for o in quote["offers"] if o["market_type"] == "pvp_outcome")
    await ok(client.post("/betting/fixed/tickets", headers=fan, json=dict(
        offer_id=offer["id"], outcome="a", stake=100, expected_odds=offer["odds"]["a"],
        odds_version=offer["odds_version"], request_key=str(uuid4()))))


async def raid(session, client, monkeypatch, worker):
    """A frozen raid with a spectator's bet, and the limits it was frozen under."""
    from tests.test_raid_combat_bridge import _admitted_raid
    monkeypatch.setenv("FIXED_BETTING_WINDOW_SECONDS", "15")
    fan, _ = await _player(session, "fan", 0)
    linkage, job_id, hero = await _admitted_raid(session, client, monkeypatch, worker)
    before = await books()
    await place_bet(client, fan, job_id)
    stored = (await job_row(job_id)).policy_json
    policy = ExecutionPolicy(**{key: stored[key] for key in ExecutionPolicy.__dataclass_fields__ if key in stored})
    return linkage.id, job_id, hero, policy, before


async def open_window(job_id):
    async with AsyncSessionLocal() as db:
        await db.execute(text("SELECT pg_sleep(GREATEST(0, EXTRACT(epoch FROM eligible_at-clock_timestamp())))"
                              " FROM combat_execution_jobs WHERE job_id=:job"), {"job": job_id})


async def lease_ends(job_id):
    async with AsyncSessionLocal() as db:
        await db.execute(text("SELECT pg_sleep(GREATEST(0, EXTRACT(epoch FROM lease_expires_at-clock_timestamp())) + 0.1)"
                              " FROM combat_execution_jobs WHERE job_id=:job"), {"job": job_id})


async def claimed(policy, job_id):
    await open_window(job_id)
    lease = await call(policy, "claim", "stopped-server", source_sha256=store.source_identity()["sha256"])
    assert lease and lease.job_id == job_id
    return lease


async def restart(policy, *job_ids, seconds=400):
    """One server life: start, find unfinished work, stop once it is all final."""
    url = make_url(settings.DATABASE_URL)
    dispatcher = Dispatcher(database_url=url.render_as_string(hide_password=False), policy=policy,
        database_target=DatabaseTarget(url.host, url.port, url.database, url.username),
        planning_sweep=sweep_due_planning)
    deadline = time.monotonic() + seconds
    try:
        await dispatcher.verify()
        while True:
            await dispatcher.tick()
            jobs = [await job_row(job_id) for job_id in job_ids]
            if all(job.state in TERMINAL for job in jobs) or time.monotonic() > deadline:
                return jobs
            await asyncio.sleep(0.1)
    finally:
        await dispatcher.shutdown()


async def books():
    """Every place where money, items or experience could be written twice."""
    async with AsyncSessionLocal() as db:
        out = {"users": [tuple(row) for row in await db.execute(text(
            "SELECT id, balance, reserved FROM users ORDER BY id"))]}
        for table in ("fixed_bet_receipts", "currency_transactions", "wallet_postings", "battle_results",
                      "hero_progress_events", "item_instances", "combat_execution_outbox", "chat_messages",
                      "raid_reward_settlements", "raid_settlement_effects"):
            out[table] = await db.scalar(text(f"SELECT count(*) FROM {table}"))
        out["tickets"] = [tuple(row) for row in await db.execute(text(
            "SELECT id, state, payout FROM fixed_bet_tickets ORDER BY id"))]
        out["trust"] = await db.scalar(text("SELECT coalesce(sum(trust_points), 0) FROM hero_pair_trust"))
        return out


async def raid_hero_is_free(hero):
    from app.database.models.raid_canonical import RaidHeroReservation
    async with AsyncSessionLocal() as db:
        states = (await db.scalars(select(RaidHeroReservation.state).where(RaidHeroReservation.hero_id == hero))).all()
        assert set(states) == {"RELEASED"}
        assert await db.scalar(text("SELECT count(*) FROM hero_activity_claims WHERE hero_id=:hero"), {"hero": hero}) == 0


async def cancelled_for_everyone(client, people, mode, room, before, code):
    a, heroes_a, b, heroes_b, fan = people
    for headers in (a, b):
        result = await ok(client.get(f"/battle/room/{room}/result", headers=headers))
        assert (result["viewer_outcome"], result["winner_team"], result["rewards"]) == ("technical_cancelled", None, {})
        assert (result["execution"]["state"], result["execution"]["error_code"]) == ("TECHNICAL_CANCELLED", code)
        assert result["room_status"] == "cancelled"
        assert (await ok(client.get("/battle/room/participations", headers=headers)))["items"] == []
    after = await books()
    assert after["users"] == before["users"]
    assert after["wallet_postings"] == before["wallet_postings"]
    # The same heroes can fight again at once.
    again, job = await battle(client, people, mode, bet=False)
    assert again != room and (await job_row(job)).state == "QUEUED"


@pytest.mark.parametrize("mode,count", MODES)
@pytest.mark.parametrize("moment", ["queued", "running"])
async def test_battle_of_another_version_is_cancelled_once(async_session, test_client, monkeypatch, mode, count, moment):
    install(monkeypatch, SHORT_LEASE)
    people = await players(async_session, count)
    before = await books()
    with other_server_version():
        room, job_id = await battle(test_client, people, mode)
        if moment == "running":
            await call(SHORT_LEASE, "start", await claimed(SHORT_LEASE, job_id))
    [job] = await restart(SHORT_LEASE, job_id, seconds=60)
    assert (job.state, job.last_error) == ("TECHNICAL_CANCELLED", "EXECUTION_SOURCE_MISMATCH")
    settled = await books()
    assert [ticket[1:] for ticket in settled["tickets"]][-1] == ("REFUNDED", 100)
    await restart(SHORT_LEASE, job_id)
    assert await books() == settled
    await cancelled_for_everyone(test_client, people, mode, room, before, "EXECUTION_SOURCE_MISMATCH")


async def test_live_battle_of_another_version_is_left_alone(async_session, test_client):
    people = await players(async_session, 1)
    with other_server_version():
        room, job_id = await battle(test_client, people, "one_v_one")
        lease = await claimed(POLICY, job_id)
        await call(POLICY, "start", lease)
    before = await books()
    [job] = await restart(POLICY, job_id, seconds=3)
    assert (job.state, job.generation, job.last_error) == ("RUNNING", 1, None)
    assert await books() == before
    await call(POLICY, "heartbeat", lease)


@pytest.mark.parametrize("code", ["EXECUTION_SOURCE_MISMATCH", "EXECUTION_PREFIX_MISMATCH"])
async def test_battle_that_cannot_be_repeated_is_cancelled(async_session, test_client, monkeypatch, code):
    """The worker itself finds changed code, or a start that differs from the stored one."""
    from app.services.battle_execution import execution, worker
    people = await players(async_session, 1)
    before = await books()
    room, job_id = await battle(test_client, people, "one_v_one")
    lease = await claimed(POLICY, job_id)

    def broken(*args, **kwargs):
        raise ExecutionError(code)
    monkeypatch.setattr(execution, "execute", broken)
    url = make_url(settings.DATABASE_URL)
    result = await worker.run_attempt(dict(policy={key: getattr(POLICY, key) for key in POLICY.__dataclass_fields__},
        database_url=url.render_as_string(hide_password=False),
        database_target=DatabaseTarget(url.host, url.port, url.database, url.username).as_dict(),
        lease={key: getattr(lease, key) for key in lease.__dataclass_fields__}))
    assert result["error_code"] == code
    job = await job_row(job_id)
    assert (job.state, job.last_error) == ("TECHNICAL_CANCELLED", code)
    await cancelled_for_everyone(test_client, people, "one_v_one", room, before, code)


@pytest.mark.parametrize("integrity", [False, True])
async def test_battle_blocked_by_an_earlier_server(async_session, test_client, integrity):
    """Earlier servers refunded the bets but kept such a battle, and its heroes, blocked."""
    people = await players(async_session, 1)
    before = await books()
    room, job_id = await battle(test_client, people, "one_v_one")
    code = "EXECUTION_RECOVERY_INTEGRITY:TEST" if integrity else "EXECUTION_SOURCE_MISMATCH"
    async with AsyncSessionLocal.begin() as db:
        from app.services.fixed_betting import FixedBettingService
        service = ExecutionStore(db, POLICY)
        job = await db.get(CombatExecutionJob, job_id, with_for_update=True)
        await service._transition(job, "RECOVERY_BLOCKED", await service._now(), code)
        await FixedBettingService(db).settle(job, refund_reason="RECOVERY_BLOCKED")
    refunded = await books()
    [job] = await restart(POLICY, job_id, seconds=3 if integrity else 30)
    if integrity:
        assert (job.state, job.last_error) == ("RECOVERY_BLOCKED", code)
        assert await books() == refunded
        return
    assert (job.state, job.last_error) == ("TECHNICAL_CANCELLED", code)
    assert (await books())["fixed_bet_receipts"] == refunded["fixed_bet_receipts"]
    await cancelled_for_everyone(test_client, people, "one_v_one", room, before, code)


@pytest.mark.parametrize("mode,count", MODES)
async def test_interrupted_battle_finishes_with_the_same_result(async_session, test_client, monkeypatch, mode, count):
    """The first server dies after computing the result but before publishing it."""
    first = replace(POLICY, lease_seconds=240)
    install(monkeypatch, first)
    people = await players(async_session, count)
    room, job_id = await battle(test_client, people, mode)
    lease = await claimed(first, job_id)
    await call(first, "start", lease)
    artifact, _ = await asyncio.to_thread(execute, await call(first, "load_payload", lease), secret=lease.secret)
    await call(first, "stage", lease, artifact)
    async with AsyncSessionLocal() as db:
        stored = await db.get(CombatExecutionArtifact, job_id)
        expected = stored.body_checksum
    await lease_ends(job_id)
    before = await books()
    [job] = await restart(first, job_id)
    assert (job.state, job.attempt_count, job.artifact_checksum) == ("COMPLETED", 2, expected), job.last_error
    paid = await books()
    assert paid["battle_results"] == before["battle_results"] + 1
    assert paid["tickets"][-1][1] in ("WON", "LOST")
    winner = artifact["body"]["simulation_result"]["winner_team"]
    for headers in (people[0], people[2]):
        assert (await ok(test_client.get(f"/battle/room/{room}/result", headers=headers)))["winner_team"] == winner
    if mode == "five_v_five":
        assert paid["users"] != before["users"], "5v5 rewards are paid"
    await restart(first, job_id)
    assert await books() == paid


async def test_new_limits_do_not_stop_old_or_new_battles(async_session, test_client, monkeypatch):
    changed = replace(POLICY, max_runtime_seconds=1700)
    one, two, three = [await players(async_session, 1) for _ in range(3)]
    waiting_room = (await ok(test_client.post("/battle/room/create", headers=two[0],
        json={"mode": "one_v_one", "hero_ids": two[1]})))["id"]
    _, queued = await battle(test_client, one, "one_v_one", bet=False)
    install(monkeypatch, changed)
    # A room that had no opponent yet, a brand new room and the queued battle.
    await ok(test_client.post(f"/battle/room/{waiting_room}/join", headers=two[2], json={"hero_ids": two[3]}))
    _, fresh = await battle(test_client, three, "one_v_one", bet=False)
    await open_window(fresh)
    lease = await call(changed, "claim", "new-server", source_sha256=store.source_identity()["sha256"])
    assert lease and lease.job_id == queued, "the battle agreed before the restart goes first"
    assert (await job_row(fresh)).state == "QUEUED"
    async with AsyncSessionLocal() as db:
        bound = await db.get(ExecutionRoomBinding, waiting_room)
        assert bound.job_id and bound.policy_checksum == changed.sha256


async def test_new_limits_wait_for_an_interrupted_battle(async_session, test_client, monkeypatch):
    """Nobody may take over while the previous server could still own a battle."""
    install(monkeypatch, SHORT_LEASE)
    one, two = [await players(async_session, 1) for _ in range(2)]
    _, interrupted = await battle(test_client, one, "one_v_one", bet=False)
    await call(SHORT_LEASE, "start", await claimed(SHORT_LEASE, interrupted))
    changed = replace(SHORT_LEASE, max_runtime_seconds=1700)
    install(monkeypatch, changed)
    with pytest.raises(ExecutionError) as refused:
        await call(changed, "claim", "new-server", source_sha256=store.source_identity()["sha256"])
    assert refused.value.code == "EXECUTION_POLICY_MISMATCH"
    # A duel agreed in this moment keeps its heroes and starts a little later.
    a, heroes_a, b, heroes_b, _ = two
    room = (await ok(test_client.post("/battle/room/create", headers=a, json={"mode": "one_v_one", "hero_ids": heroes_a})))["id"]
    await ok(test_client.post(f"/battle/room/{room}/join", headers=b, json={"hero_ids": heroes_b}))
    await lease_ends(interrupted)
    assert await call(changed, "reap") == [interrupted]
    async with AsyncSessionLocal.begin() as db:
        await sweep_due_planning(db, changed)
    assert (await ok(test_client.get(f"/battle/room/{room}", headers=a)))["execution"]["state"] == "QUEUED"
    lease = await call(changed, "claim", "new-server", source_sha256=store.source_identity()["sha256"])
    assert lease and lease.job_id == interrupted


async def test_unready_team_room_expires_after_new_limits(async_session, test_client, monkeypatch):
    a, heroes_a, b, heroes_b, _ = await players(async_session, 5)
    room = (await ok(test_client.post("/battle/room/create", headers=a, json={"mode": "five_v_five", "hero_ids": heroes_a})))["id"]
    await ok(test_client.post(f"/battle/room/{room}/join", headers=b, json={"hero_ids": heroes_b}))
    changed = replace(POLICY, max_runtime_seconds=1700)
    install(monkeypatch, changed)
    async with AsyncSessionLocal.begin() as db:
        assert await sweep_due_planning(db, changed) == []
        row = await db.get(BattleRoom, room)
        assert row.status.value == "planning"
        row.planning_ends_at -= timedelta(hours=1)
    async with AsyncSessionLocal.begin() as db:
        assert await sweep_due_planning(db, changed) == [{"event": "room_cancelled", "room_id": room}]
    for headers in (a, b):
        assert (await ok(test_client.get("/battle/room/participations", headers=headers)))["items"] == []


async def test_matchmaking_ticket_survives_a_new_version_and_new_limits(async_session, test_client, monkeypatch):
    a, heroes_a, b, heroes_b, _ = await players(async_session, 1)

    async def submit(headers, hero):
        return await ok(test_client.post("/battle/queue/submit", headers=headers, json=dict(
            hero_id=hero, expected_owner_epoch=1, operation_key=str(uuid4()))))
    with other_server_version():
        ticket = await submit(a, heroes_a[0])
    install(monkeypatch, replace(POLICY, max_runtime_seconds=1700))
    await restart(app.state.battle_execution_policy)
    assert [row["id"] for row in await ok(test_client.get("/battle/queue", headers=a))] == [ticket["queue_id"]]
    room = (await submit(b, heroes_b[0]))["matched_room_id"]
    execution = (await ok(test_client.get(f"/battle/room/{room}", headers=a)))["execution"]
    assert execution["state"] == "QUEUED"
    job = await job_row(execution["job_id"])
    assert job.source_sha256 == contract.source_identity()["sha256"]


async def test_raid_of_another_version_is_cancelled_once(async_session, test_client, monkeypatch):
    from app.database.models.raid_canonical import RaidCombatLinkage
    from app.services.raid_combat_bridge import RaidCombatBridgeService
    with other_server_version():
        linkage_id, job_id, hero, policy, before = await raid(async_session, test_client, monkeypatch, "old-bridge")
    [job] = await restart(policy, job_id, seconds=60)
    assert (job.state, job.last_error) == ("TECHNICAL_CANCELLED", "EXECUTION_SOURCE_MISMATCH")
    for _ in range(2):
        async with AsyncSessionLocal() as db:
            await RaidCombatBridgeService(db, worker_id="new-bridge").run_once()
        async with AsyncSessionLocal() as db:
            row = await db.get(RaidCombatLinkage, linkage_id)
            assert (row.status, row.outcome) == ("FAILED_TERMINAL", "TECHNICAL_FAILURE")
            assert await db.scalar(text("SELECT count(*) FROM raid_reward_settlements")) == 0
        await raid_hero_is_free(hero)
        after = await books()
        assert after["users"] == before["users"] and after["tickets"][-1][1:] == ("REFUNDED", 100)
        assert after["fixed_bet_receipts"] == before["fixed_bet_receipts"] + 2


@pytest.mark.parametrize("moment", ["running", "computed"])
async def test_interrupted_raid_finishes_and_pays_once(async_session, test_client, monkeypatch, moment):
    """The server dies during a raid. The next one ends it the same way and pays for it once."""
    from app.database.models.raid_canonical import RaidCombatLinkage
    from app.services.raid_combat_bridge import RaidCombatBridgeService
    from app.services.raid_settlement_worker import RaidSettlementWorkerService
    monkeypatch.setattr(settings, "RAID_SETTLEMENT_ENABLED", True)
    monkeypatch.setattr(settings, "RAID_SETTLEMENT_WORKER_ENABLED", True)
    monkeypatch.setattr(settings, "BATTLE_EXECUTION_LEASE_SECONDS", 60)
    linkage_id, job_id, hero, policy, before = await raid(async_session, test_client, monkeypatch, "stopped-bridge")
    lease = await claimed(policy, job_id)
    await call(policy, "start", lease)
    battle_input = await call(policy, "load_payload", lease)
    work = asyncio.ensure_future(asyncio.to_thread(execute, battle_input, secret=lease.secret))
    while moment == "computed" and not work.done():
        await call(policy, "heartbeat", lease)  # a live server keeps its battle, however slow it is
        await asyncio.wait({work}, timeout=policy.heartbeat_seconds)
    artifact, _ = await work
    if moment == "computed":
        await call(policy, "stage", lease, artifact)

    async def raid_workers():
        """One pass of both: end the raid whose battle is over, then pay for it."""
        async with AsyncSessionLocal() as db:
            await RaidCombatBridgeService(db, worker_id="new-bridge").run_once()
        async with AsyncSessionLocal() as db:
            await RaidSettlementWorkerService(db, worker_id="new-cashier").run_once()
        async with AsyncSessionLocal() as db:
            return await db.get(RaidCombatLinkage, linkage_id)
    assert (await raid_workers()).status == "IN_PROGRESS"
    await lease_ends(job_id)
    [job] = await restart(policy, job_id)
    assert (job.state, job.attempt_count, job.artifact_checksum) == (
        "COMPLETED", 2, checksum(artifact["body"])), job.last_error
    ended = await raid_workers()
    assert (ended.status, ended.outcome) == ("COMPLETED", "RAIDERS_VICTORY")
    await raid_hero_is_free(hero)
    paid = await books()
    async with AsyncSessionLocal() as db:
        raider = await db.scalar(text("SELECT owner_id FROM heroes WHERE id=:hero"), {"hero": hero})
    start = {row[0]: row[1:] for row in before["users"]}
    changed = {uid: (balance - start[uid][0], reserved - start[uid][1])
               for uid, balance, reserved in paid["users"] if (balance, reserved) != start[uid]}
    # Exact sums: a second payment of either kind changes them.
    assert changed.pop(raider, None) == (100, 0), "the raid pays its only raider 100 coins"
    assert list(changed.values()) == [(80, 0)], "100 coins staked at 1.80 return 180"
    assert paid["tickets"][-1][1:] == ("WON", 180)
    assert paid["raid_settlement_effects"] == before["raid_settlement_effects"] + 1
    assert paid["fixed_bet_receipts"] == before["fixed_bet_receipts"] + 2
    await restart(policy, job_id)
    await raid_workers()
    assert await books() == paid, "another start pays nothing again"
