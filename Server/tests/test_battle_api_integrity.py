import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.database.models.battle import BattleBet, BattleQueueEntry
from app.database.models.battle_room import (
    BattleRoom,
    BattleResult,
    HeroOrder,
    HeroPairTrust,
    TeamPlanningChatMessage,
)
from app.database.models.hero import Hero
from app.database.models.user import User
from app.utils.jwt import create_access_token


def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _create_hero(async_session, owner_id: int, name: str) -> Hero:
    hero = Hero(
        name=name,
        owner_id=owner_id,
        primary_role="STRIKER",
        locale="en",
    )
    async_session.add(hero)
    await async_session.commit()
    await async_session.refresh(hero)
    return hero


async def _get_fresh_user(async_session, user_id: int) -> User:
    async_session.expire_all()
    result = await async_session.execute(select(User).where(User.id == user_id))
    return result.scalars().first()


async def _count_bets(async_session, bettor_id: int, hero_id: int) -> int:
    async_session.expire_all()
    result = await async_session.execute(
        select(BattleBet).where(BattleBet.bettor_id == bettor_id, BattleBet.hero_id == hero_id)
    )
    return len(result.scalars().all())


@pytest.fixture
async def clean_battle_state(async_session):
    await async_session.execute(delete(HeroOrder))
    await async_session.execute(delete(BattleResult))
    await async_session.execute(delete(TeamPlanningChatMessage))
    await async_session.execute(delete(HeroPairTrust))
    await async_session.execute(delete(BattleRoom))
    await async_session.execute(delete(BattleBet))
    await async_session.execute(delete(BattleQueueEntry))
    await async_session.commit()


@pytest.fixture
async def second_user_and_token(async_session):
    suffix = uuid4().hex[:8]
    user = User(
        username=f"battle_other_{suffix}",
        email=f"battle_other_{suffix}@example.com",
        balance=Decimal("1000.00"),
        reserved=Decimal("0.00"),
    )
    async_session.add(user)
    await async_session.commit()
    await async_session.refresh(user)
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return user, token


@pytest.mark.asyncio
async def test_queue_submit_success(test_client: AsyncClient, test_user, test_user_token, async_session, clean_battle_state):
    hero = await _create_hero(async_session, test_user.id, "QueueHeroA")

    response = await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero.id},
        headers=_auth_headers(test_user_token),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["hero_id"] == hero.id


@pytest.mark.asyncio
async def test_duplicate_submit_prevention(test_client: AsyncClient, test_user, test_user_token, async_session, clean_battle_state):
    hero = await _create_hero(async_session, test_user.id, "QueueHeroDup")

    first = await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero.id},
        headers=_auth_headers(test_user_token),
    )
    second = await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero.id},
        headers=_auth_headers(test_user_token),
    )

    assert first.status_code == 200
    assert second.status_code == 400


@pytest.mark.asyncio
async def test_concurrent_submit_same_hero_single_winner(test_client: AsyncClient, test_user, test_user_token, async_session, clean_battle_state):
    hero = await _create_hero(async_session, test_user.id, "QueueHeroConcurrent")

    async def submit_once():
        return await test_client.post(
            "/battle/queue/submit",
            json={"hero_id": hero.id},
            headers=_auth_headers(test_user_token),
        )

    resp1, resp2 = await asyncio.gather(submit_once(), submit_once())

    statuses = sorted([resp1.status_code, resp2.status_code])
    assert statuses == [200, 400]


@pytest.mark.asyncio
async def test_bet_placement_atomicity_updates_reserved_once(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    second_user_and_token,
    async_session,
    clean_battle_state,
):
    other_user, other_token = second_user_and_token
    test_user_id = test_user.id
    hero = await _create_hero(async_session, other_user.id, "BetTargetAtomic")
    hero_id = hero.id

    await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero.id},
        headers=_auth_headers(other_token),
    )

    response = await test_client.post(
        "/battle/bet",
        json={"hero_id": hero.id, "amount": "123.45"},
        headers=_auth_headers(test_user_token),
    )

    assert response.status_code == 410
    assert "/betting/markets" in response.json()["detail"]
    fresh_user = await _get_fresh_user(async_session, test_user_id)
    assert Decimal(fresh_user.reserved) == Decimal("0.00")
    assert await _count_bets(async_session, test_user_id, hero_id) == 0


@pytest.mark.asyncio
async def test_bet_exceeding_balance_rejected(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    second_user_and_token,
    async_session,
    clean_battle_state,
):
    other_user, other_token = second_user_and_token
    test_user_id = test_user.id
    hero = await _create_hero(async_session, other_user.id, "BetTargetLowBalance")

    from app.services.wallet import Wallet
    await Wallet(async_session).spend(test_user_id, "fixture", "low_balance", 95000)
    await async_session.commit()

    await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero.id},
        headers=_auth_headers(other_token),
    )

    response = await test_client.post(
        "/battle/bet",
        json={"hero_id": hero.id, "amount": "60.00"},
        headers=_auth_headers(test_user_token),
    )

    assert response.status_code == 410
    assert "/betting/markets" in response.json()["detail"]

    fresh_user = await _get_fresh_user(async_session, test_user_id)
    assert Decimal(fresh_user.reserved) == Decimal("0.00")


@pytest.mark.asyncio
async def test_queue_polling_consistency_single_player(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    async_session,
    clean_battle_state,
):
    """Two GETs on /battle/queue must agree; use one queued player (no auto-match)."""
    hero1 = await _create_hero(async_session, test_user.id, "QueuePollA")

    await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero1.id},
        headers=_auth_headers(test_user_token),
    )

    first = await test_client.get("/battle/queue", headers=_auth_headers(test_user_token))
    second = await test_client.get("/battle/queue", headers=_auth_headers(test_user_token))

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()
    assert len(first.json()) == 1
    assert first.json()[0]["hero_id"] == hero1.id


@pytest.mark.asyncio
async def test_queue_matchmaking_creates_room_and_pending_endpoint(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    second_user_and_token,
    async_session,
    clean_battle_state,
):
    other_user, other_token = second_user_and_token
    hero1 = await _create_hero(async_session, test_user.id, "QueueMatchA")
    hero2 = await _create_hero(async_session, other_user.id, "QueueMatchB")

    r1 = await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero1.id},
        headers=_auth_headers(test_user_token),
    )
    assert r1.status_code == 200
    assert r1.json().get("matched_room_id") in (None, 0)

    r2 = await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero2.id},
        headers=_auth_headers(other_token),
    )
    assert r2.status_code == 200
    body = r2.json()
    assert body.get("matched_room_id")
    room_id = int(body["matched_room_id"])

    empty = await test_client.get("/battle/queue", headers=_auth_headers(test_user_token))
    assert empty.status_code == 200
    assert empty.json() == []

    p1 = await test_client.get("/battle/room/pending-for-me", headers=_auth_headers(test_user_token))
    assert p1.status_code == 200
    pr1 = p1.json()
    assert pr1["id"] == room_id
    assert pr1["status"] == "planning"
    assert hero1.id in pr1["team_a_hero_ids"]
    assert hero2.id in pr1["team_b_hero_ids"]

    p2 = await test_client.get("/battle/room/pending-for-me", headers=_auth_headers(other_token))
    assert p2.status_code == 200
    assert p2.json()["id"] == room_id


@pytest.mark.asyncio
async def test_concurrent_double_bet_prevented(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    second_user_and_token,
    async_session,
    clean_battle_state,
):
    other_user, other_token = second_user_and_token
    hero = await _create_hero(async_session, other_user.id, "BetTargetConcurrent")

    await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero.id},
        headers=_auth_headers(other_token),
    )

    async def place_bet_once():
        return await test_client.post(
            "/battle/bet",
            json={"hero_id": hero.id, "amount": "10.00"},
            headers=_auth_headers(test_user_token),
        )

    resp1, resp2 = await asyncio.gather(place_bet_once(), place_bet_once())

    statuses = sorted([resp1.status_code, resp2.status_code])
    assert statuses == [410, 410]
    assert await _count_bets(async_session, test_user.id, hero.id) == 0


@pytest.mark.asyncio
async def test_bet_amount_db_check_constraint(async_session, test_user, clean_battle_state):
    hero = await _create_hero(async_session, test_user.id, "BetConstraintHero")
    invalid_bet = BattleBet(bettor_id=test_user.id, hero_id=hero.id, amount=Decimal("-1.00"))
    async_session.add(invalid_bet)

    with pytest.raises(IntegrityError):
        await async_session.commit()

    await async_session.rollback()
