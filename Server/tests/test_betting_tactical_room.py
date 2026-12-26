from decimal import Decimal

import pytest
from httpx import AsyncClient

from app.services.betting_service import BettingService
from app.database.models.hero import Hero
from tests.test_planning_room_transport import (
    clean_battle_state,
    outsider_user_token,
    planning_room_users,
)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _hero(async_session, owner_id: int, name: str) -> Hero:
    h = Hero(
        name=name,
        owner_id=owner_id,
        primary_role="STRIKER",
        locale="en",
    )
    async_session.add(h)
    await async_session.commit()
    await async_session.refresh(h)
    return h


@pytest.mark.asyncio
async def test_betting_market_created_on_planning_join_and_public_readable(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "BetA")
    hb = await _hero(async_session, ub.id, "BetB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    j = await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )
    assert j.status_code == 200

    m = await test_client.get(f"/betting/markets/by-match/tactical_room/{room_id}")
    assert m.status_code == 200
    body = m.json()
    assert body["match_type"] == "tactical_room"
    assert body["match_id"] == str(room_id)
    assert body["status"] == "open"
    assert "odds" in body


@pytest.mark.asyncio
async def test_room_participants_cannot_bet_on_own_match(
    test_client: AsyncClient,
    planning_room_users,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "SelfBetA")
    hb = await _hero(async_session, ub.id, "SelfBetB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )
    m = await test_client.get(f"/betting/markets/by-match/tactical_room/{room_id}")
    market_id = m.json()["id"]

    r = await test_client.post(
        f"/betting/markets/{market_id}/bet",
        json={"side": "A", "amount": "10"},
        headers=_auth(ta),
    )
    assert r.status_code == 400
    assert "cannot bet" in r.text.lower()


@pytest.mark.asyncio
async def test_spectator_can_bet_and_bet_retrievable(
    test_client: AsyncClient,
    planning_room_users,
    outsider_user_token,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "SpectA")
    hb = await _hero(async_session, ub.id, "SpectB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )
    m = await test_client.get(f"/betting/markets/by-match/tactical_room/{room_id}")
    market_id = m.json()["id"]

    bet = await test_client.post(
        f"/betting/markets/{market_id}/bet",
        json={"side": "B", "amount": "25"},
        headers=_auth(outsider_user_token),
    )
    assert bet.status_code == 200
    assert bet.json()["side"] == "B"

    my = await test_client.get(
        f"/betting/markets/{market_id}/my-bet",
        headers=_auth(outsider_user_token),
    )
    assert my.status_code == 200
    assert my.json()["bet"]["side"] == "B"
    assert float(my.json()["bet"]["amount"]) == 25.0


@pytest.mark.asyncio
async def test_cannot_bet_when_market_locked(
    test_client: AsyncClient,
    planning_room_users,
    outsider_user_token,
    clean_battle_state,
    async_session,
):
    ua, ta, ub, tb = planning_room_users
    ha = await _hero(async_session, ua.id, "LockA")
    hb = await _hero(async_session, ub.id, "LockB")

    c = await test_client.post(
        "/battle/room/create",
        json={"hero_ids": [ha.id]},
        headers=_auth(ta),
    )
    room_id = c.json()["id"]
    await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hb.id]},
        headers=_auth(tb),
    )
    m = await test_client.get(f"/betting/markets/by-match/tactical_room/{room_id}")
    market_id = m.json()["id"]

    svc = BettingService(async_session)
    await svc.lock_market(market_id)

    r = await test_client.post(
        f"/betting/markets/{market_id}/bet",
        json={"side": "A", "amount": "10"},
        headers=_auth(outsider_user_token),
    )
    assert r.status_code == 400
    assert "not accepting bets" in r.text.lower()
