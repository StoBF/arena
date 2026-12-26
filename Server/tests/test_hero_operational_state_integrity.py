"""
Integration tests for hero operational state invariants (auction vs queue vs tactical room vs delete).

Server rules are centralized in ``app.services.hero_operational_state``.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.database.models.battle import BattleQueueEntry
from app.database.models.battle_room import BattleRoom, BattleRoomStatus
from app.database.models.hero import Hero, HeroStats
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
        stats=HeroStats(),
    )
    async_session.add(hero)
    await async_session.commit()
    await async_session.refresh(hero)
    return hero


@pytest.fixture
async def clean_operational_state(async_session):
    """Isolate matchmaking only. Each test creates its own account and hero.

    Deleting unrelated lots or bids would orphan other accounts' active holds.
    """
    await async_session.execute(delete(BattleQueueEntry))
    await async_session.execute(delete(BattleRoom))
    await async_session.commit()


@pytest.mark.asyncio
async def test_queued_hero_cannot_be_listed_on_auction(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    async_session,
    clean_operational_state,
):
    hero = await _create_hero(async_session, test_user.id, f"AuctionBlock_{uuid4().hex[:6]}")

    q = await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero.id},
        headers=_auth_headers(test_user_token),
    )
    assert q.status_code == 200

    resp = await test_client.post(
        "/auctions/lots",
        json={
            "hero_id": hero.id,
            "starting_price": "10.00",
            "duration": 2,
        },
        headers=_auth_headers(test_user_token),
    )
    assert resp.status_code == 400
    assert "queue" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_auction_hero_cannot_join_queue(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    async_session,
    clean_operational_state,
):
    hero = await _create_hero(async_session, test_user.id, f"QueueBlock_{uuid4().hex[:6]}")

    lot = await test_client.post(
        "/auctions/lots",
        json={
            "hero_id": hero.id,
            "starting_price": "10.00",
            "duration": 2,
        },
        headers=_auth_headers(test_user_token),
    )
    assert lot.status_code == 200

    resp = await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero.id},
        headers=_auth_headers(test_user_token),
    )
    assert resp.status_code == 400
    assert "auction" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_delete_blocked_while_in_queue(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    async_session,
    clean_operational_state,
):
    hero = await _create_hero(async_session, test_user.id, f"DelQ_{uuid4().hex[:6]}")

    await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": hero.id},
        headers=_auth_headers(test_user_token),
    )

    resp = await test_client.delete(f"/heroes/{hero.id}", headers=_auth_headers(test_user_token))
    assert resp.status_code == 400
    assert "queue" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_delete_blocked_while_in_tactical_room(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    async_session,
    clean_operational_state,
):
    hero = await _create_hero(async_session, test_user.id, f"DelRoom_{uuid4().hex[:6]}")

    room = BattleRoom(
        creator_id=test_user.id,
        status=BattleRoomStatus.waiting,
        team_a_ids=[test_user.id],
        team_b_ids=[],
        team_a_hero_ids=[hero.id],
        team_b_hero_ids=[],
    )
    async_session.add(room)
    await async_session.commit()

    resp = await test_client.delete(f"/heroes/{hero.id}", headers=_auth_headers(test_user_token))
    assert resp.status_code == 400
    assert "tactical" in resp.json()["detail"].lower() or "battle" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_delete_blocked_while_listed_on_auction(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    async_session,
    clean_operational_state,
):
    hero = await _create_hero(async_session, test_user.id, f"DelAuc_{uuid4().hex[:6]}")

    lot = await test_client.post(
        "/auctions/lots",
        json={
            "hero_id": hero.id,
            "starting_price": "10.00",
            "duration": 2,
        },
        headers=_auth_headers(test_user_token),
    )
    assert lot.status_code == 200

    resp = await test_client.delete(f"/heroes/{hero.id}", headers=_auth_headers(test_user_token))
    assert resp.status_code == 400
    assert "auction" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_queue_rejects_deleted_hero_and_restore_remains_available(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    async_session,
    clean_operational_state,
):
    hero = await _create_hero(async_session, test_user.id, f"Restore_{uuid4().hex[:6]}")
    hero.is_deleted = True
    hero.deleted_at = datetime.utcnow()
    await async_session.commit()
    await async_session.refresh(hero)

    from sqlalchemy.exc import IntegrityError
    # A queue entry must not be manufactured for a deleted hero. A failed
    # insert is isolated to its own savepoint and does not erase the hero.
    with pytest.raises(IntegrityError, match="HERO_ACTIVITY_UNAVAILABLE"):
        async with async_session.begin_nested():
            async_session.add(BattleQueueEntry(hero_id=hero.id, player_id=test_user.id))
            await async_session.flush()
    await async_session.commit()

    resp = await test_client.post(
        f"/heroes/{hero.id}/restore",
        headers=_auth_headers(test_user_token),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["is_deleted"] is False
    q = await async_session.execute(
        select(BattleQueueEntry).where(BattleQueueEntry.hero_id == hero.id)
    )
    assert q.scalars().first() is None


@pytest.mark.asyncio
async def test_team_battle_rejects_hero_in_queue(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    second_user_and_token,
    async_session,
    clean_operational_state,
):
    """A supplied enemy ID cannot authorize a mutating legacy combat, even for an idle opponent."""
    other_user, other_token = second_user_and_token
    my_hero = await _create_hero(async_session, test_user.id, f"TeamQ_{uuid4().hex[:6]}")
    enemy = await _create_hero(async_session, other_user.id, f"Enemy_{uuid4().hex[:6]}")

    await test_client.post(
        "/battle/queue/submit",
        json={"hero_id": my_hero.id},
        headers=_auth_headers(test_user_token),
    )

    resp = await test_client.post(
        "/battle/team",
        json={"hero_ids": [my_hero.id], "enemy_ids": [enemy.id]},
        headers=_auth_headers(test_user_token),
    )
    assert resp.status_code == 410
    assert resp.json()["detail"]["code"] == "UNVERIFIED_BATTLE_MUTATION_RETIRED"


@pytest.fixture
async def second_user_and_token(async_session):
    suffix = uuid4().hex[:8]
    user = User(
        username=f"ops_other_{suffix}",
        email=f"ops_other_{suffix}@example.com",
        balance=Decimal("1000.00"),
        reserved=Decimal("0.00"),
    )
    async_session.add(user)
    await async_session.commit()
    await async_session.refresh(user)
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return user, token
