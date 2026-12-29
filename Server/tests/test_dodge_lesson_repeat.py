"""A free lesson that met too few openings is given back; its repeat must be able to succeed.

The practice plan is deterministic, so an unchanged repeat met the same openings and
failed for ever. Real SQL and a real practice process; only the two failures marked
below are set at the supervisor boundary.
"""
import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.database.session import AsyncSessionLocal
from app.services.battle_execution.contract import ExecutionPolicy
from app.services.battle_execution.training_worker import TrainingWorker, _lock
from app.services.combat_v2 import dodge_learning as learning
from app.services.combat_v2.dodge_policy import digest
from app.services.hero_training import fail_lesson, public_report
from tests.test_stage3_1_model import snapshot
from tests.test_stage3_lesson import actors, claim, details, verify_zero

POLICY = ExecutionPolicy(enabled=True, max_running=1, lease_seconds=45, heartbeat_seconds=2)
FEW = "NO_VERIFIED_OPPORTUNITIES"


def seeds(plan):
    return {row["seed"] for row in plan["episodes"]}


def practise(hero, plan):
    state = None
    while state is None or not state["complete"]:
        state = learning.run_block(hero, hero["hero_id"], plan, state)
    return state["report"]


def test_first_plan_is_unchanged_and_a_repeat_has_other_exercises():
    hero = snapshot(10).model_dump(mode="json")
    first, second, third = (learning.lesson_protocol(hero, n) for n in range(3))
    # Recorded before repeats existed: accepted and finished lessons stay valid.
    assert digest(first) == "0ee8629cd832524ce38ba5009f76db80ccbc92bd0df2ae214070593d20f1fa89"
    assert first == learning.lesson_protocol(hero) and second == learning.lesson_protocol(hero, 1)
    assert len(seeds(first) | seeds(second) | seeds(third)) == 3 * len(first["episodes"])
    # Only the exercises differ. The amount of practice and every requirement stay.
    for plan in (second, third):
        changed = {key for key in plan if plan[key] != first.get(key)}
        assert changed == {"episodes", "scope", "retry"}
        assert [row["split"] for row in plan["episodes"]] == [row["split"] for row in first["episodes"]]
    block = learning.run_block(hero, hero["hero_id"], second, None)
    assert block["next_block"] == 1
    for forged in ({**second, "retry": 2}, {**first, "retry": 1}, {k: v for k, v in second.items() if k != "retry"}):
        with pytest.raises(ValueError, match="BINDING"):
            learning.run_block(hero, hero["hero_id"], forged, None)
    with pytest.raises(ValueError, match="CONTINUATION"):
        learning.run_block(hero, hero["hero_id"], third, block)


def test_hero_without_enough_openings_finishes_on_the_repeat():
    hero = snapshot(10, hid=5051).model_dump(mode="json")
    first, second = learning.lesson_protocol(hero), learning.lesson_protocol(hero, 1)
    stuck, passed = practise(hero, first), practise(hero, second)
    assert stuck["training_opportunities"] < first["min_training"] and not stuck["delivered"]
    assert passed["delivered"] and passed["training_opportunities"] >= second["min_training"]
    assert passed["opportunities"] >= second["min_opportunities"] and passed["controls"] >= second["min_controls"]


@pytest.mark.parametrize("reason,attempts,shown", [
    ("regression", 0, "no_benefit"), ("regression", 5, "regression"),
    ("insufficient_evidence", 0, "insufficient_evidence"), ("accepted", 5, "accepted")])
def test_an_unused_tactic_is_not_called_a_risk(reason, attempts, shown):
    group = dict(eligible=30, confirmed=0)
    report = dict(opportunities=30, attempts=attempts, confirmed=0, false_reactions=0, late=0, insufficient_stamina=0,
                  mastery=0, promoted=reason == "accepted", reason=reason, before=group, after=group)
    assert public_report(report)["reason"] == shown and report["reason"] == reason


async def frozen(sid):
    async with AsyncSessionLocal() as db:
        return (await db.execute(text("""SELECT state,last_error,block_index,input_json->'protocol' AS protocol
            FROM training_sessions WHERE id=:id"""), {"id": sid})).mappings().one()


async def test_repeat_practises_on_new_exercises(async_session, test_client, monkeypatch):
    monkeypatch.setattr(settings, "ARENA_TRAINING_ENABLED", True)
    uid, hid, _ = await actors(async_session)
    worker = TrainingWorker(AsyncSessionLocal, "qa-repeat", POLICY)

    async def book():
        state = await details(test_client, uid, hid)
        assert state["eligible"] and state["quota"] == "AVAILABLE"
        answer = await claim(test_client, uid, hid, state["offer"]["id"], str(uuid4()))
        assert answer.status_code == 200, answer.text[:180]
        return answer.json()["id"]

    async def undelivered(sid, reason):
        lease = await worker._claim()
        assert lease.id == sid
        if reason == FEW:  # A finished practice whose openings were too few.
            assert await worker._start(lease, SimpleNamespace(pid=os.getpid()))
            await worker._complete(lease, "0" * 64, dict(complete=True, next_block=1, report={"delivered": False}))
        else:  # A technical failure.
            async with AsyncSessionLocal.begin() as db:
                await fail_lesson(db, await _lock(db, lease), reason)
        state = await details(test_client, uid, hid)
        assert (state["session"]["id"], state["session"]["state"], state["session"]["wait_reason"]) == (sid, "FAILED", reason)

    try:
        first = await book()
        await undelivered(first, FEW)
        second = await book()
        a, b = (await frozen(first)).protocol, (await frozen(second)).protocol
        assert "retry" not in a and b["retry"] == 1 and not seeds(a) & seeds(b)
        # Broken equipment or a stopped process is no reason to change the exercises.
        await undelivered(second, "QA_TECHNICAL")
        third = await book()
        assert (await frozen(third)).protocol == b
        # The real practice process accepts the new plan and commits its first block.
        lease = await worker._claim()
        assert lease.id == third
        await worker._work(lease)
        row = await frozen(third)
        assert (row.state, row.last_error, row.block_index) == ("QUEUED", None, 1)
        await undelivered(third, "QA_FINISHED")
    finally:
        await worker.shutdown()
    assert (await details(test_client, uid, hid))["quota"] == "AVAILABLE"
    await verify_zero(uid)


async def test_one_delivered_lesson_per_account(async_session, test_client, monkeypatch):
    """Repeated and simultaneous requests for both heroes, during the lesson and after it."""
    monkeypatch.setattr(settings, "ARENA_TRAINING_ENABLED", True)
    uid, *heroes = await actors(async_session)
    worker = TrainingWorker(AsyncSessionLocal, "qa-one-lesson", POLICY)

    async def storm(offers, sid, key):
        ready = asyncio.Barrier(9)

        async def send(hid, offer, intent):
            await ready.wait()
            return intent, await claim(test_client, uid, hid, offer, intent)
        jobs = [send(hid, offers[hid], str(uuid4())) for hid in heroes for _ in range(4)]
        for intent, answer in await asyncio.wait_for(asyncio.gather(*jobs, send(heroes[0], offers[heroes[0]], key)), 60):
            if intent == key:  # The lost answer of the first request: the same lesson again.
                assert answer.status_code == 200 and answer.json()["id"] == sid
            else:
                assert answer.status_code == 409, answer.text[:180]

    async def effects():
        async with AsyncSessionLocal() as db:
            return tuple((await db.execute(text("""SELECT
                (SELECT count(*) FROM training_sessions WHERE owner_id=:u AND state='COMPLETED'),
                (SELECT count(*) FROM training_sessions WHERE owner_id=:u AND finished_at IS NULL),
                (SELECT count(*) FROM introductory_claims WHERE account_id=:u AND state='CONSUMED'),
                (SELECT count(*) FROM introductory_claims WHERE account_id=:u AND state NOT IN ('CONSUMED','RELEASED')),
                (SELECT count(*) FROM hero_progress_events WHERE owner_id=:u),
                (SELECT count(*) FROM service_outbox o JOIN training_sessions t ON t.operation_id=o.operation_id
                    WHERE t.owner_id=:u AND o.event_type='DELIVERED'),
                (SELECT coalesce(sum(mastery),0) FROM hero_progress WHERE hero_id=ANY(:h))"""),
                {"u": uid, "h": heroes})).one())

    try:
        for _ in range(12):  # A lesson with too few openings is given back and repeated.
            offers = {hid: (await details(test_client, uid, hid))["offer"]["id"] for hid in heroes}
            key = str(uuid4())
            sid = (await claim(test_client, uid, heroes[0], offers[heroes[0]], key)).json()["id"]
            lease = await worker._claim()
            assert lease.id == sid
            await worker._work(lease)
            await storm(offers, sid, key)
            assert (await effects())[:6] == (0, 1, 0, 1, 0, 0)
            while (await frozen(sid)).state == "QUEUED":
                await worker._work(await worker._claim())
            row = await frozen(sid)
            if row.state == "COMPLETED":
                break
            assert (row.state, row.last_error) == ("FAILED", FEW)
        session = (await details(test_client, uid, heroes[0]))["session"]
        assert session["id"] == sid and session["state"] == "COMPLETED"
        done = await effects()
        assert done == (1, 0, 1, 0, 1, 1, session["report"]["mastery"])
        await storm(offers, sid, key)
        for hid in heroes:
            state = await details(test_client, uid, hid)
            assert (state["quota"], state["eligible"], state["offer"]) == ("CONSUMED", False, None)
        assert await effects() == done
        assert await worker._claim() is None
    finally:
        await worker.shutdown()
    await verify_zero(uid)
