from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.database.models.craft import CraftQueue, CraftRecipe
from app.database.models.models import Item, ItemType, ItemInstance, InventorySlot, Stash
from app.database.models.user import User
from app.services.auction import AuctionService
from app.utils.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_auction_filters_invalid_params_do_not_500(
    test_client: AsyncClient,
    async_session,
    test_user,
    test_user_token,
):
    # Create one stash-backed auction so the endpoint has data.
    item = Item(name="FilterItem", description="", type=ItemType.resource, slot_type="gadget")
    async_session.add(item)
    await async_session.commit()
    await async_session.refresh(item)
    async_session.add(Stash(user_id=test_user.id, item_id=item.id, quantity=1))
    await async_session.commit()
    await AuctionService(async_session).create_auction(
        seller_id=test_user.id,
        item_id=item.id,
        start_price=Decimal("10.00"),
        duration=1,
        quantity=1,
    )

    ok = await test_client.get("/auctions/", headers=_auth(test_user_token))
    assert ok.status_code == 200

    # Invalid filter params should reject predictably (400) and must not crash (500).
    bad = await test_client.get(
        "/auctions/",
        params={"stash_item_type": "not-a-real-type"},
        headers=_auth(test_user_token),
    )
    assert bad.status_code in (200, 400)
    assert bad.status_code != 500


@pytest.mark.asyncio
async def test_craft_finish_requires_ownership(
    test_client: AsyncClient,
    async_session,
    test_user,
    test_user_token,
):
    # Create a second user who owns the craft queue entry.
    suffix = uuid4().hex[:8]
    other = User(
        username=f"craft_other_{suffix}",
        email=f"craft_other_{suffix}@example.com",
        balance=Decimal("1000.00"),
        reserved=Decimal("0.00"),
    )
    async_session.add(other)
    await async_session.commit()
    await async_session.refresh(other)
    other_token = create_access_token({"sub": str(other.id), "role": other.role})

    # Minimal craft setup: recipe + result item + empty inventory slot.
    result_item = Item(name="CraftedThing", description="", type=ItemType.material, slot_type="gadget")
    async_session.add(result_item)
    await async_session.commit()
    await async_session.refresh(result_item)

    recipe = CraftRecipe(
        name="TestRecipe",
        item_type="material",
        grade=1,
        drop_chance=1.0,
        craft_time_sec=0,
        result_item_id=result_item.id,
    )
    async_session.add(recipe)
    await async_session.commit()
    await async_session.refresh(recipe)

    inst = ItemInstance(owner_user_id=other.id, template_item_id=result_item.id, stack_qty=1)
    async_session.add(inst)
    await async_session.commit()
    await async_session.refresh(inst)

    slot = InventorySlot(user_id=other.id, slot_index=0, item_instance_id=None)
    async_session.add(slot)
    await async_session.commit()

    q = CraftQueue(user_id=other.id, recipe_id=recipe.id, ready_at=datetime.utcnow() - timedelta(seconds=5))
    async_session.add(q)
    await async_session.commit()
    await async_session.refresh(q)

    # Non-owner must not be able to finish it.
    denied = await test_client.post("/craft/finish", json={"queue_id": q.id}, headers=_auth(test_user_token))
    assert denied.status_code == 400

    # Owner can finish it.
    ok = await test_client.post("/craft/finish", json={"queue_id": q.id}, headers=_auth(other_token))
    assert ok.status_code == 200

    # Result should occupy a slot (at least one slot for the owner has an instance).
    res = await async_session.execute(
        select(InventorySlot).where(InventorySlot.user_id == other.id, InventorySlot.item_instance_id.is_not(None))
    )
    assert res.scalars().first() is not None


@pytest.mark.asyncio
async def test_battle_read_endpoints_require_jwt_and_ownership(
    test_client: AsyncClient,
    async_session,
    test_user,
    test_user_token,
):
    noauth_queue = await test_client.get("/battle/queue")
    assert noauth_queue.status_code in (401, 403)

    noauth_predict = await test_client.get("/battle/predict")
    assert noauth_predict.status_code in (401, 403)

    # Create another user + hero and ensure non-owner can't read stats.
    suffix = uuid4().hex[:8]
    other = User(
        username=f"hero_other_{suffix}",
        email=f"hero_other_{suffix}@example.com",
        balance=Decimal("1000.00"),
        reserved=Decimal("0.00"),
    )
    async_session.add(other)
    await async_session.commit()
    await async_session.refresh(other)

    from app.database.models.hero import Hero

    hero = Hero(name="PrivateHero", owner_id=other.id, primary_role="STRIKER", locale="en")
    async_session.add(hero)
    await async_session.commit()
    await async_session.refresh(hero)

    other_token = create_access_token({"sub": str(other.id), "role": other.role})

    mine = await test_client.get(f"/battle/hero/{hero.id}", headers=_auth(other_token))
    assert mine.status_code == 200

    not_mine = await test_client.get(f"/battle/hero/{hero.id}", headers=_auth(test_user_token))
    assert not_mine.status_code == 404


@pytest.mark.asyncio
async def test_live_battle_requires_auth_and_admin_for_mutations(
    test_client: AsyncClient,
    test_user,
    test_user_token,
    async_session,
):
    noauth_list = await test_client.get("/live-battles/")
    assert noauth_list.status_code in (401, 403)

    authed_list = await test_client.get("/live-battles/", headers=_auth(test_user_token))
    assert authed_list.status_code == 200

    non_admin = test_user_token

    # Create battle requires admin.
    denied = await test_client.post(
        "/live-battles/create",
        json={"heroes_a": [{"id": 1, "user_id": test_user.id}], "heroes_b": [{"id": 2, "user_id": test_user.id}]},
        headers=_auth(non_admin),
    )
    assert denied.status_code in (401, 403)

    test_user.role = "admin"
    await async_session.commit()
    admin = create_access_token({"sub": str(test_user.id), "role": "admin"})
    admin_resp = await test_client.post(
        "/live-battles/create",
        json={"heroes_a": [{"id": 1, "user_id": test_user.id}], "heroes_b": [{"id": 2, "user_id": test_user.id}]},
        headers=_auth(admin),
    )
    assert admin_resp.status_code == 410
    test_user.role = "user"
    await async_session.commit()
    for path in ("/live-battles/create", "/live-battles/create?required_role=user"):
        denied = await test_client.post(path, headers=_auth(admin), json={"heroes_a": [], "heroes_b": []})
        assert denied.status_code == 403


@pytest.mark.asyncio
async def test_demoted_operator_cannot_mutate_markets(test_client, test_user, async_session):
    test_user.role = "admin"
    await async_session.commit()
    admin = create_access_token({"sub": str(test_user.id), "role": "admin"})
    test_user.role = "user"
    await async_session.commit()
    denied = await test_client.post("/betting/markets", headers=_auth(admin),
                                    json={"match_type": "pvp", "match_id": "demoted"})
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "CURRENT_OPERATOR_REQUIRED"
