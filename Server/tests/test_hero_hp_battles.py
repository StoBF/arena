"""Lost HP in real battles: PvP, raids, bets, restarts and the paid restoration.

Run alone on a disposable PostgreSQL. Battles are created through the ordinary
HTTP API and computed by the real worker process; only clocks are moved, by
shifting the moment from which a hero recovers.
"""
import asyncio
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from app.core.config import settings
from app.database.models.combat_execution import CombatExecutionJob
from app.database.session import AsyncSessionLocal
from app.main import app
from app.services.accounting import AccountingService
from tests.test_battle_restart_recovery import (
    POLICY, battle, books, call, claimed, clean, job_row, lease_ends, ok, other_server_version, place_bet, players, restart,
)

pytestmark = pytest.mark.asyncio
FULL = 1_000_000
MAXIMUM = 120 + 2 * 12 + 3 * 8 + 5  # management maximum of the heroes made by players()


def switch(monkeypatch, on):
    """The server and its battle worker processes read the same setting."""
    monkeypatch.setattr(settings, "HERO_HP_PERSISTENCE_ENABLED", on)
    monkeypatch.setenv("HERO_HP_PERSISTENCE_ENABLED", "true" if on else "false")


@pytest_asyncio.fixture(autouse=True)
async def persistence(clean, monkeypatch):
    switch(monkeypatch, True)


async def fighters(session, count=1, *, hp=MAXIMUM):
    people = await players(session, count)
    await give(people[1] + people[3], current_hp=hp, battle_hp_ppm=None)
    return people


async def give(heroes, **values):
    """Test data; hp_marked_at is moved in its own statement, as time does."""
    ago = values.pop("minutes_ago", 0)
    async with AsyncSessionLocal.begin() as db:
        assignments = ",".join(f"{name}=:{name}" for name in values)
        if assignments:
            await db.execute(text(f"UPDATE heroes SET {assignments} WHERE id=ANY(:ids)"), {**values, "ids": heroes})
        await db.execute(text("UPDATE heroes SET hp_marked_at=clock_timestamp()-make_interval(mins=>:ago)"
                              " WHERE id=ANY(:ids)"), {"ago": ago, "ids": heroes})


async def state(*heroes):
    async with AsyncSessionLocal() as db:
        rows = await db.execute(text("SELECT id,current_hp,battle_hp_ppm,hp_marked_at,is_dead FROM heroes"
                                     " WHERE id=ANY(:ids) ORDER BY id"), {"ids": list(heroes)})
        return {row.id: row for row in rows}


async def actors(job_id):
    return {p["hero_id"]: p for p in (await job_row(job_id)).payload["initial_state"]["participants"]}


async def left_after(job_id):
    """The authoritative end of the battle, read from the saved replay."""
    async with AsyncSessionLocal() as db:
        payload = await db.scalar(text(
            "SELECT e.payload_json FROM combat_v2_battle_events e JOIN combat_execution_jobs j ON j.battle_id=e.battle_id"
            " WHERE j.job_id=:job AND e.event_type='BATTLE_ENDED'"), {"job": job_id})
    return payload["final_hp_by_combatant"]


async def roster(client, headers):
    options = await ok(client.get("/battle/arena-options", headers=headers))
    return {hero["id"]: hero for hero in options["roster"]}


async def fight(client, people, mode="one_v_one", *, bet=False):
    room, job_id = await battle(client, people, mode, bet=bet)
    [job] = await restart(POLICY, job_id)
    assert job.state == "COMPLETED", job.last_error
    return room, job_id


async def quote(client, fan, job_id):
    return await ok(client.get(f"/betting/fixed/jobs/{job_id}", headers=fan))


async def stake(client, fan, offer):
    outcome = next(iter(offer["odds"]))
    return await client.post("/betting/fixed/tickets", headers=fan, json=dict(
        offer_id=offer["id"], outcome=outcome, stake=100, expected_odds=offer["odds"][outcome],
        odds_version=offer["odds_version"], request_key=str(uuid4())))


async def restore(client, headers, hero, *, key=None, gold=100, **extra):
    return await client.post(f"/healing/{hero}/restore-hp", headers=headers,
                             json=dict(operation_id=key or str(uuid4()), max_gold=gold, **extra))


async def money(hero):
    """Coins of the hero's owner."""
    async with AsyncSessionLocal() as db:
        return await db.scalar(text("SELECT u.balance FROM users u JOIN heroes h ON h.owner_id=u.id WHERE h.id=:h"), {"h": hero})


def code(response, status=409):
    assert response.status_code == status, response.text
    return response.json()["detail"]["code"]


# ── PvP ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode,count", [("one_v_one", 1), ("five_v_five", 5)])
async def test_lost_hp_is_kept_and_the_next_battle_starts_with_it(async_session, test_client, mode, count):
    people = await fighters(async_session, count)
    a, heroes_a, b, heroes_b, fan = people
    room, first = await battle(test_client, people, mode)  # everyone is healthy: the bet is accepted
    started = await actors(first)
    assert all(p["starting_hp"] == p["max_hp"] for p in started.values())
    [job] = await restart(POLICY, first)
    assert job.state == "COMPLETED", job.last_error
    left, saved = await left_after(first), await state(*heroes_a, *heroes_b)
    assert len(saved) == 2 * count
    for hero, actor in started.items():
        final = left[actor["combatant_id"]]
        assert saved[hero].battle_hp_ppm == max(100_000, final * FULL // actor["max_hp"])
        assert (saved[hero].current_hp, saved[hero].is_dead) == (MAXIMUM, False)
        assert saved[hero].hp_marked_at == job.finished_at
    assert min(row.battle_hp_ppm for row in saved.values()) == 100_000, "The losers keep 10 %"

    # The player sees it before the next battle, with the real maximum of the list.
    shown = await roster(test_client, a)
    for hero in heroes_a:
        recovery = shown[hero]["hp_recovery"]
        assert recovery["max_hp"] == MAXIMUM and shown[hero]["current_hp"] == recovery["current_hp"]
        assert saved[hero].battle_hp_ppm // 10_000 <= recovery["percent"] <= saved[hero].battle_hp_ppm // 10_000 + 3
        assert recovery["full"] is (recovery["percent"] == 100)

    # Half of the way back: every hero starts the next battle with exactly that share.
    await give(heroes_a + heroes_b, battle_hp_ppm=200_000, minutes_ago=18)
    room, second = await battle(test_client, people, mode, bet=False)
    for actor in (await actors(second)).values():
        assert actor["max_hp"] * 0.5 - 1 <= actor["starting_hp"] <= actor["max_hp"] * 0.51
    [job] = await restart(POLICY, second)
    assert job.state == "COMPLETED", job.last_error
    assert (await ok(test_client.get(f"/battle/room/{room}/result", headers=a)))["winner_team"] in ("a", "b", "draw")


async def test_hero_of_an_existing_account_starts_with_the_hp_it_had(async_session, test_client):
    people = await fighters(async_session, hp=MAXIMUM)
    await give(people[1], current_hp=MAXIMUM // 2)
    _, job_id = await battle(test_client, people, "one_v_one", bet=False)
    start = await actors(job_id)
    assert start[people[1][0]]["starting_hp"] < start[people[1][0]]["max_hp"] * 0.52
    assert start[people[3][0]]["starting_hp"] == start[people[3][0]]["max_hp"]


async def test_cancelled_battle_leaves_hp_and_its_clock_alone(async_session, test_client):
    people = await fighters(async_session)
    heroes = people[1] + people[3]
    await give(heroes, battle_hp_ppm=400_000, minutes_ago=6)
    before = await state(*heroes)
    with other_server_version():
        _, job_id = await battle(test_client, people, "one_v_one", bet=False)
    [job] = await restart(POLICY, job_id, seconds=60)
    assert job.state == "TECHNICAL_CANCELLED"
    assert await state(*heroes) == before


async def test_server_restart_neither_repeats_nor_loses_the_damage(async_session, test_client):
    """The first server dies after computing the battle, before publishing it."""
    from app.services.battle_execution.execution import execute
    people = await fighters(async_session)
    heroes = people[1] + people[3]
    _, job_id = await battle(test_client, people, "one_v_one", bet=False)
    lease = await claimed(POLICY, job_id)
    await call(POLICY, "start", lease)
    artifact, _ = await asyncio.to_thread(execute, await call(POLICY, "load_payload", lease), secret=lease.secret)
    await call(POLICY, "stage", lease, artifact)
    assert {row.battle_hp_ppm for row in (await state(*heroes)).values()} == {None}
    await lease_ends(job_id)
    [job] = await restart(POLICY, job_id)
    assert job.state == "COMPLETED", job.last_error
    saved, left, start = await state(*heroes), await left_after(job_id), await actors(job_id)
    assert {hero: row.battle_hp_ppm for hero, row in saved.items()} == {
        hero: max(100_000, left[p["combatant_id"]] * FULL // p["max_hp"]) for hero, p in start.items()}
    await restart(POLICY, job_id)
    assert await state(*heroes) == saved, "Another start must not touch HP or its clock again"


async def test_recovery_runs_while_nobody_is_online(async_session, test_client):
    people = await fighters(async_session)
    a, [hero], *_ = people
    for minutes, percent in ((0, 10), (27, 55), (53, 98), (54, 100), (5000, 100)):
        await give([hero], battle_hp_ppm=100_000, minutes_ago=minutes)
        shown = (await roster(test_client, a))[hero]["hp_recovery"]
        assert (shown["percent"], shown["full"]) == (percent, percent == 100)
        single = await ok(test_client.get(f"/heroes/{hero}", headers=a))
        assert single["hp_recovery"]["percent"] == percent and single["current_hp"] == shown["current_hp"]
        status = await ok(test_client.get(f"/heroes/{hero}/status", headers=a))
        assert status["current_hp"] == shown["current_hp"]


# ── Bets ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("side", [1, 3])
async def test_bets_are_closed_when_any_hero_starts_unhealed(async_session, test_client, side):
    people = await fighters(async_session)
    a, heroes_a, b, heroes_b, fan = people
    _, open_job = await battle(test_client, await fighters(async_session), "one_v_one", bet=False)
    await give(people[side], battle_hp_ppm=990_000)
    before = await books()
    _, job_id = await battle(test_client, people, "one_v_one", bet=False)
    # Whatever happens to the hero later, this battle was frozen with less HP.
    await give(people[side], battle_hp_ppm=None)
    assert (await roster(test_client, people[side - 1]))[people[side][0]]["hp_recovery"]["full"]
    listed = {m["job_id"]: m for m in (await ok(test_client.get("/betting/fixed/scheduled", headers=fan)))["matches"]}
    assert listed[job_id]["disabled_reason"] == "HERO_HP_NOT_FULL" and "disabled_reason" not in listed[open_job]
    for viewer in (fan, a):
        shown = await quote(test_client, viewer, job_id)
        assert (shown["can_bet"], shown["disabled_reason"]) == (False, "HERO_HP_NOT_FULL")
        assert {offer["state"] for offer in shown["offers"]} == {"VOID"} and len(shown["offers"]) == 2
        assert {offer["reason"] for offer in shown["offers"]} == {"HERO_HP_NOT_FULL"}
        assert code(await stake(test_client, viewer, shown["offers"][0])) == "HERO_HP_NOT_FULL"
    [job] = await restart(POLICY, job_id)
    assert job.state == "COMPLETED", job.last_error
    after = await books()
    assert after["users"] == before["users"] and after["tickets"] == before["tickets"]


async def test_later_damage_does_not_close_bets_of_a_healthy_start(async_session, test_client):
    people = await fighters(async_session)
    fan = people[4]
    _, job_id = await battle(test_client, people, "one_v_one", bet=False)
    await give(people[1], battle_hp_ppm=300_000)
    shown = await quote(test_client, fan, job_id)
    assert (shown["can_bet"], shown["disabled_reason"]) == (True, None)
    assert (await stake(test_client, fan, shown["offers"][0])).status_code == 200
    participant = await quote(test_client, people[0], job_id)
    assert participant["disabled_reason"] == "PARTICIPANT_CANNOT_BET"


# ── Battles computed inside the server, without the shared queue ────────

@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
@pytest.mark.parametrize("authority", ["full_authority", "disabled"])
async def test_battle_outside_the_queue_keeps_hp_too(async_session, test_client, monkeypatch, authority, on):
    switch(monkeypatch, on)
    monkeypatch.setattr(app.state, "battle_execution_policy", None, raising=False)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", authority)
    people = await fighters(async_session)
    a, [first], b, [second], _ = people
    await give([first], battle_hp_ppm=500_000)
    before = await state(first, second)
    room = (await ok(test_client.post("/battle/room/create", headers=a, json={"mode": "one_v_one", "hero_ids": [first]})))["id"]
    await ok(test_client.post(f"/battle/room/{room}/join", headers=b, json={"hero_ids": [second]}))
    for _ in range(600):  # A duel starts by itself once both heroes are chosen.
        shown = await ok(test_client.get(f"/battle/room/{room}", headers=a))
        if shown["status"] == "completed":
            break
        await asyncio.sleep(0.1)
    assert shown["status"] == "completed"
    winner = (await ok(test_client.get(f"/battle/room/{room}/result", headers=a)))["winner_team"]
    saved = await state(first, second)
    if not on:
        assert saved == before
        return
    assert None not in {row.battle_hp_ppm for row in saved.values()} and {row.current_hp for row in saved.values()} == {MAXIMUM}
    if winner in ("a", "b"):
        assert saved[second if winner == "a" else first].battle_hp_ppm == 100_000
    assert saved[first].battle_hp_ppm <= 510_000, "It entered with half of its HP and cannot leave with more"
    if authority == "full_authority":
        async with AsyncSessionLocal() as db:
            manifest = await db.scalar(text(
                "SELECT m.manifest_json FROM combat_v2_replay_manifests m JOIN combat_v2_battles b ON b.id=m.battle_id"
                " WHERE b.room_id=:room"), {"room": room})
        start = {p["hero_id"]: p for p in manifest["initial_state"]["participants"]}
        assert start[first]["max_hp"] * 0.5 - 1 <= start[first]["starting_hp"] <= start[first]["max_hp"] * 0.51
        assert start[second]["starting_hp"] == start[second]["max_hp"]


# ── Training ────────────────────────────────────────────────────────────

async def test_lesson_needs_full_hp_and_does_not_spend_it(async_session, test_client, monkeypatch):
    from tests.test_stage3_lesson import actors as pupils, claim, details
    monkeypatch.setattr(settings, "ARENA_TRAINING_ENABLED", True)
    uid, hero, _ = await pupils(async_session)
    await give([hero], battle_hp_ppm=900_000)
    shown = await details(test_client, uid, hero)
    assert (shown["eligible"], shown["reason"]) == (False, "not_healthy")
    await give([hero], battle_hp_ppm=900_000, minutes_ago=6)
    shown = await details(test_client, uid, hero)
    assert shown["eligible"] is True, shown["reason"]
    before = await state(hero)
    accepted = await claim(test_client, uid, hero, shown["offer"]["id"], str(uuid4()))
    assert accepted.status_code == 200, accepted.text
    assert await state(hero) == before
    # Switched off, a share left behind is not an obstacle.
    switch(monkeypatch, False)
    uid, hero, _ = await pupils(async_session)
    await give([hero], battle_hp_ppm=100_000)
    assert (await details(test_client, uid, hero))["eligible"] is True


# ── Paid restoration ────────────────────────────────────────────────────

async def test_two_simultaneous_requests_charge_once(async_session, test_client):
    people = await fighters(async_session)
    a, [hero], *_ = people
    for same_request in (True, False):
        await give([hero], battle_hp_ppm=400_000)
        before, ledger = await money(hero), await books()
        keys = [str(uuid4())] * 4 if same_request else [str(uuid4()) for _ in range(4)]
        # All four reach the database before any of them can pay.
        async with AsyncSessionLocal() as owner:
            await owner.execute(text("SELECT 1 FROM users u JOIN heroes h ON h.owner_id=u.id WHERE h.id=:h FOR UPDATE OF u"),
                                {"h": hero})
            requests = [asyncio.create_task(restore(test_client, a, hero, key=key, gold=60)) for key in keys]
            async with AsyncSessionLocal() as watcher:
                for _ in range(200):
                    if await watcher.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()"
                                                 " AND wait_event_type='Lock'")) == len(keys):
                        break
                    await watcher.rollback()
                    await asyncio.sleep(0.05)
                else:
                    pytest.fail("the requests never met")
            await owner.rollback()
        answers = await asyncio.gather(*requests)
        paid = [answer for answer in answers if answer.status_code == 200]
        if same_request:
            assert len(paid) == 4 and all(answer.json() == paid[0].json() for answer in paid)
        else:
            assert len(paid) == 1
            assert {code(answer) for answer in answers if answer.status_code != 200} == {"HERO_HP_ALREADY_FULL"}
        assert paid[0].json()["charged_gold"] == 60 and paid[0].json()["hp"]["full"] is True
        assert before - await money(hero) == 60
        after = await books()
        assert after["wallet_postings"] == ledger["wallet_postings"] + 1
        assert after["currency_transactions"] == ledger["currency_transactions"] + 1
        row = (await state(hero))[hero]
        assert (row.current_hp, row.battle_hp_ppm) == (MAXIMUM, None)
        # A repeated answer after a lost connection costs nothing either.
        assert (await restore(test_client, a, hero, key=keys[answers.index(paid[0])], gold=60)).json() == paid[0].json()
        assert before - await money(hero) == 60


@pytest.mark.parametrize("percent,price", [(10, 90), (50, 50), (99, 1)])
async def test_price_follows_the_lost_part(async_session, test_client, percent, price):
    a, [hero], *_ = await fighters(async_session)
    await give([hero], battle_hp_ppm=percent * 10_000)
    shown = (await ok(test_client.get(f"/heroes/{hero}", headers=a)))["hp_recovery"]
    assert (shown["percent"], shown["restore_gold"]) == (percent, price)
    before = await money(hero)
    answer = await ok(restore(test_client, a, hero, gold=price))
    assert answer["charged_gold"] == price and before - await money(hero) == price


async def test_refused_restoration_costs_nothing(async_session, test_client):
    people = await fighters(async_session)
    a, [hero], b, *_ = people
    before = await books()
    assert code(await restore(test_client, a, hero)) == "HERO_HP_ALREADY_FULL"
    await give([hero], battle_hp_ppm=300_000)
    refused = await restore(test_client, a, hero, gold=69)
    assert code(refused) == "HERO_HP_PRICE_CHANGED" and refused.json()["detail"]["restore_gold"] == 70
    assert (await restore(test_client, b, hero)).status_code == 403
    assert (await restore(test_client, a, hero, gold=0)).status_code == 422
    assert (await restore(test_client, a, hero, expected_owner_epoch=2)).status_code == 409
    assert code(await test_client.post(f"/heroes/{hero}/heal", headers=a)) == "HERO_HP_RESTORE_PAID"
    assert await books() == before
    # 169 coins, 100 of them held by an open bet: one coin is missing.
    async with AsyncSessionLocal.begin() as db:
        owner = await db.scalar(text("SELECT owner_id FROM heroes WHERE id=:h"), {"h": hero})
        await AccountingService(db).adjust_balance(owner, 169 - await money(hero), "test_spend", business_id=[str(uuid4())])
    _, other = await battle(test_client, await fighters(async_session), "one_v_one", bet=False)
    await place_bet(test_client, a, other)
    held = await books()
    assert code(await restore(test_client, a, hero), 400) == "INSUFFICIENT_AVAILABLE_COINS"
    assert await books() == held and (await state(hero))[hero].battle_hp_ppm == 300_000


async def test_hero_in_a_battle_cannot_be_restored(async_session, test_client):
    people = await fighters(async_session)
    a, [hero], *_ = people
    await give([hero], battle_hp_ppm=300_000)
    await battle(test_client, people, "one_v_one", bet=False)
    before = await books()
    assert code(await restore(test_client, a, hero)) == "HERO_ACTIVITY_CONFLICT"
    assert await books() == before


# ── Switched off ────────────────────────────────────────────────────────

async def test_switched_off_everything_is_as_before(async_session, test_client, monkeypatch):
    switch(monkeypatch, False)
    people = await fighters(async_session, hp=MAXIMUM // 4)
    a, [hero], b, [other], fan = people
    _, job_id = await battle(test_client, people, "one_v_one")  # the bet of the spectator is accepted
    assert all(p["starting_hp"] == p["max_hp"] for p in (await actors(job_id)).values())
    before = await state(hero, other)
    [job] = await restart(POLICY, job_id)
    assert job.state == "COMPLETED", job.last_error
    assert await state(hero, other) == before
    shown = (await roster(test_client, a))[hero]
    assert shown["current_hp"] == MAXIMUM // 4
    assert not {"hp_recovery", "battle_hp_ppm", "hp_marked_at", "max_hp_override"} & set(shown)
    assert (await ok(test_client.get(f"/heroes/{hero}", headers=a)))["hp_recovery"] is None
    gold = await money(hero)
    assert code(await restore(test_client, a, hero)) == "HERO_HP_RESTORE_DISABLED"
    healed = await ok(test_client.post(f"/heroes/{hero}/heal", headers=a))
    assert healed["current_hp"] == MAXIMUM and await money(hero) == gold


async def test_nobody_is_stuck_after_switching_off(async_session, test_client, monkeypatch):
    """Heroes were left with 10 % when the owner turned the switch off."""
    people = await fighters(async_session)
    a, [hero], b, [other], fan = people
    await fight(test_client, people)
    await give([hero, other], battle_hp_ppm=100_000)
    switch(monkeypatch, False)
    for headers, mine in ((a, hero), (b, other)):
        shown = await ok(test_client.get(f"/heroes/{mine}", headers=headers))
        assert (shown["current_hp"], shown["hp_recovery"]) == (MAXIMUM, None)
    _, job_id = await battle(test_client, people, "one_v_one")  # with an accepted bet
    assert all(p["starting_hp"] == p["max_hp"] for p in (await actors(job_id)).values())
    [job] = await restart(POLICY, job_id)
    assert job.state == "COMPLETED", job.last_error
    gold = await money(hero)
    await ok(test_client.post(f"/heroes/{hero}/heal", headers=a))
    assert await money(hero) == gold
    # The free restoration is remembered if the switch is turned on again.
    switch(monkeypatch, True)
    assert (await ok(test_client.get(f"/heroes/{hero}", headers=a)))["hp_recovery"]["full"] is True
    assert (await ok(test_client.get(f"/heroes/{other}", headers=b)))["hp_recovery"]["percent"] == 10
