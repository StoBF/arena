"""One player cannot flood bids, lots and coin bets, and ordinary play never meets the limit.

Requests go through the ordinary HTTP API on a disposable PostgreSQL. Every client
here has the same address, so only the account can tell players apart.
"""
import asyncio
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.core import action_limits
from app.core.action_limits import ActionLimiter
from app.core.config import settings
from app.database.session import AsyncSessionLocal
from app.main import app
from tests.test_battle_restart_recovery import battle, clean, ok, players  # noqa: F401 (clean is a fixture)
from tests.test_combat_v2_hardening import _hero, _user
from tests.test_equipment_physical_integrity import headers
from tests.test_mvp_physical_trading import setup

BIDS, LOTS, BETS = "PLAYER_BIDS_PER_WINDOW", "PLAYER_LOT_ACTIONS_PER_WINDOW", "PLAYER_COIN_BETS_PER_WINDOW"
TICKET = dict(offer_id=999999, outcome="a", stake=1, expected_odds="1.5", odds_version="v", request_key="k" * 16)
# Every request by which a player bids, bets, creates, buys out, closes or cancels a lot.
ACTIONS = {
    ("POST", "/bids/"): (BIDS, {"lot_id": 999999, "amount": "5.00"}),
    ("DELETE", "/bids/{bid_id}"): (BIDS, None),
    ("POST", "/auctions/autobid"): (BIDS, {"lot_id": 999999, "max_amount": "5.00"}),
    ("POST", "/auctions/"): (LOTS, {"item_instance_id": 999999, "expected_version": 1, "start_price": "5.00", "duration": 1}),
    ("POST", "/auctions/{auction_id}/buyout"): (LOTS, {}),
    ("POST", "/auctions/{auction_id}/cancel"): (LOTS, {}),
    ("POST", "/auctions/{auction_id}/close"): (LOTS, {}),
    ("POST", "/auctions/lots"): (LOTS, {"hero_id": 999999, "starting_price": "5.00", "duration": 1}),
    ("POST", "/auctions/lots/{lot_id}/buyout"): (LOTS, {}),
    ("POST", "/auctions/lots/{lot_id}/close"): (LOTS, {}),
    ("POST", "/auctions/lots/{lot_id}/delete"): (LOTS, {}),
    ("POST", "/betting/fixed/tickets"): (BETS, TICKET),
}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Empty counters, and time that moves only when a test says so."""
    value = Clock()
    monkeypatch.setattr(action_limits, "player_actions", ActionLimiter(value))
    return value


def send(client, method, path, user, body=None, key=None):
    for name in ("{bid_id}", "{auction_id}", "{lot_id}"):
        path = path.replace(name, "999999")
    extra = {"Idempotency-Key": key} if key else {}
    return client.request(method, path, headers={**headers(user), **extra}, json=body)


def refused(response):
    if response.status_code != 429:
        return False
    detail = response.json()["detail"]
    assert detail["code"] == "TOO_MANY_ACTIONS" and detail["message"]
    assert 1 <= detail["retry_after_seconds"] <= settings.PLAYER_ACTION_WINDOW_SECONDS
    return True


async def money():
    """Everything a refused request must leave alone."""
    async with AsyncSessionLocal() as db:
        out = {}
        for table in ("users", "bids", "auto_bids", "auctions", "auction_lots", "auction_settlements", "item_ownership",
                      "currency_transactions", "wallet_postings", "fixed_bet_tickets", "fixed_bet_receipts"):
            out[table] = await db.scalar(text(f"SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) FROM {table} t"))
        out["heroes"] = [tuple(row) for row in await db.execute(text("SELECT id, owner_id, is_on_auction FROM heroes ORDER BY id"))]
        return out


@pytest_asyncio.fixture
async def two(async_session):
    people = [await _user(async_session, name) for name in ("flooder", "neighbour")]
    ids = [user.id for user in people]
    await async_session.commit()
    return ids


@pytest.mark.parametrize("method,path", ACTIONS, ids=" ".join)
async def test_flood_is_refused_for_that_player_only(test_client, two, method, path):
    flooder, neighbour = two
    body = ACTIONS[method, path][1]
    answers = [await send(test_client, method, path, flooder, body) for _ in range(40)]
    assert not refused(answers[0]), answers[0].text
    assert refused(answers[-1]), (answers[-1].status_code, answers[-1].text)
    assert not refused(await send(test_client, method, path, neighbour, body))


def test_no_player_action_is_left_without_a_limit():
    """A new write route under these addresses needs a limit or a line here."""
    found = {}
    for route in app.routes:
        if getattr(route, "methods", None) and route.path.startswith(("/bids", "/auctions", "/betting/fixed")):
            for method in route.methods - {"GET", "HEAD", "OPTIONS"}:
                found[method, route.path] = [d.dependency.limit_setting for d in route.dependencies
                                             if hasattr(d.dependency, "limit_setting")]
    assert found == {action: [setting] for action, (setting, _) in ACTIONS.items()}


CASES = {
    "bid_item": ("POST", "/bids/", BIDS, "buyer"), "bid_hero": ("POST", "/bids/", BIDS, "buyer"),
    "autobid": ("POST", "/auctions/autobid", BIDS, "buyer"),
    "list_item": ("POST", "/auctions/", LOTS, "seller"), "list_hero": ("POST", "/auctions/lots", LOTS, "seller"),
    "buyout_item": ("POST", "/auctions/{item}/buyout", LOTS, "buyer"),
    "buyout_hero": ("POST", "/auctions/lots/{hero}/buyout", LOTS, "buyer"),
    "cancel_item": ("POST", "/auctions/{item}/cancel", LOTS, "seller"),
    "cancel_hero": ("POST", "/auctions/lots/{hero}/delete", LOTS, "seller"),
}


@pytest.mark.parametrize("name", CASES)
async def test_refused_action_changes_nothing_and_later_works_once(async_session, test_client, clock, name):
    method, path, setting, actor = CASES[name]
    ids = await setup(async_session, listed=name != "list_item")
    hero = (await _hero(async_session, owner_id=ids["seller"], name="For sale")).id
    await async_session.commit()
    lot = None
    if name != "list_hero":
        lot = (await ok(send(test_client, "POST", "/auctions/lots", ids["seller"],
                             dict(hero_id=hero, starting_price="10.00", buyout_price="25.00", duration=1))))["id"]
    key = str(uuid4())
    body = {"bid_item": dict(auction_id=ids.get("auction"), amount="12.00", request_id=key),
            "bid_hero": dict(lot_id=lot, amount="12.00", request_id=key),
            "autobid": dict(lot_id=lot, max_amount="20.00"),
            "list_item": dict(item_instance_id=ids["instance"], expected_version=1, start_price="10.00", duration=1),
            "list_hero": dict(hero_id=hero, starting_price="10.00", duration=1)}.get(name, {})
    path = path.format(item=ids.get("auction"), hero=lot)
    act = lambda: send(test_client, method, path, ids[actor], body, key)  # noqa: E731

    clock.now += 60
    while not action_limits.player_actions.admit(setting, ids[actor], getattr(settings, setting), 10):
        pass
    before = await money()
    for _ in range(3):
        assert refused(await act())
    assert await money() == before
    clock.now += 10
    await ok(act())
    done = await money()
    assert done != before
    await ok(act())  # The same command again, as after a lost answer.
    assert await money() == done


async def test_refused_coin_bet_changes_nothing_and_later_works_once(async_session, test_client, clock):
    people = await players(async_session, 1)
    fan = people[-1]
    _, job = await battle(test_client, people, "one_v_one", bet=False)
    [offer] = [o for o in (await ok(test_client.get(f"/betting/fixed/jobs/{job}", headers=fan)))["offers"]
               if o["market_type"] == "pvp_outcome"]
    ticket = dict(offer_id=offer["id"], outcome="a", stake=100, expected_odds=offer["odds"]["a"],
                  odds_version=offer["odds_version"], request_key=str(uuid4()))
    act = lambda **change: test_client.post("/betting/fixed/tickets", headers=fan, json={**ticket, **change})  # noqa: E731
    before = await money()
    for _ in range(settings.PLAYER_COIN_BETS_PER_WINDOW):
        assert (await act(offer_id=999999)).status_code == 404
    assert refused(await act())
    assert await money() == before
    clock.now += 10
    first = await ok(act())
    done = await money()
    assert done != before
    assert (await ok(act()))["id"] == first["id"]
    assert await money() == done


async def test_burst_at_the_same_moment_admits_exactly_the_limit(test_client, two):
    method, path = "POST", "/bids/"
    answers = await asyncio.gather(*(send(test_client, method, path, two[0], ACTIONS[method, path][1]) for _ in range(25)))
    assert sum(not refused(answer) for answer in answers) == settings.PLAYER_BIDS_PER_WINDOW


async def test_bids_lots_and_reads_do_not_use_up_each_other(test_client, two):
    player = two[0]
    while not refused(await send(test_client, "POST", "/bids/", player, ACTIONS["POST", "/bids/"][1])):
        pass
    assert (await send(test_client, "POST", "/auctions/lots/{lot_id}/buyout", player, {})).status_code == 404
    for _ in range(30):
        await ok(send(test_client, "GET", "/auctions/lots", player))


async def test_missing_or_foreign_login_is_still_answered_401(test_client):
    for extra in ({}, {"Authorization": "Bearer nonsense"}):
        for _ in range(settings.PLAYER_BIDS_PER_WINDOW + 2):
            answer = await test_client.post("/bids/", headers=extra, json={"lot_id": 1, "amount": "5.00"})
            assert answer.status_code == 401


def test_steady_play_is_never_limited_and_refusals_do_not_extend_the_wait():
    clock = Clock()
    limiter = ActionLimiter(clock)
    for _ in range(600):  # Ten minutes at one action a second, faster than the game allows.
        assert limiter.admit(BIDS, 1, 10, 10) == 0
        clock.now += 1
    clock.now += 10
    assert [limiter.admit(BIDS, 1, 10, 10) for _ in range(11)] == [0] * 10 + [10]
    for _ in range(9):
        clock.now += 1
        assert limiter.admit(BIDS, 1, 10, 10) > 0
    clock.now += 1
    assert limiter.admit(BIDS, 1, 10, 10) == 0


def test_players_who_left_are_forgotten():
    clock = Clock()
    limiter = ActionLimiter(clock)
    for player in range(1000):
        limiter.admit(BIDS, player, 10, 10)
    clock.now += 11
    limiter.admit(BIDS, 5000, 10, 10)
    assert len(limiter._admitted) == 1


@pytest.mark.parametrize("value", ["0", "-1", "many", ""])
def test_mistyped_limit_stops_the_start(monkeypatch, value):
    from app.core.config import _env_positive
    monkeypatch.setenv(BIDS, value)
    with pytest.raises(ValueError, match=BIDS):
        _env_positive(BIDS, 10)
