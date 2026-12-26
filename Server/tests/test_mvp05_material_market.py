"""Bounded real-PG material trading with existing physical/craft authorities.

UNIT fixtures are explicit copies of the existing two-unit material recipe;
they are not claims of battle-earned provenance or graphical acceptance.
"""
import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.database.models.battle_room import PlayerResourceInventory
from app.database.models.craft import CraftInputReservation, CraftQueue
from app.database.models.models import Auction, AuctionSettlement, ItemInstance, ItemOwnership, InventorySlot, Stash
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services.auction import AuctionService
from app.services.craft import CraftService
from app.services.crafting_completion import CanonicalCraftingService
from app.services.item_ownership import ItemOwnershipService
from tests.test_combat_v2_phase1 import _hero_with_stats, _user
from tests.test_equipment_physical_integrity import headers
from tests.test_mvp05_craft_loop import craft_case
from tests.test_mvp_physical_trading import advance_expiry


async def setup(session, user):
    case = await craft_case(session, user, duration=100)
    buyer = await _user(session, "mvp05_material_buyer")
    buyer_hero = await _hero_with_stats(session, owner_id=buyer.id, name="Controlled material buyer")
    case.update(buyer=buyer.id, buyer_hero=buyer_hero.id)
    await session.commit()
    return case


async def state(case):
    ids = [row["item_instance_id"] for row in case["inputs"]]
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(ItemInstance, ItemOwnership).join(ItemOwnership,
            ItemOwnership.item_instance_id == ItemInstance.id).where(ItemInstance.id.in_(ids)).order_by(ItemInstance.id))).all()
        accounts = list((await session.scalars(select(User).where(User.id.in_([case["user"],case["buyer"]])).order_by(User.id))).all())
        return dict(inputs=[dict(id=i.id,template=i.template_item_id,quantity=i.stack_qty,owner=i.owner_user_id,
            location=o.location_type,version=o.version,coords=(o.warehouse_x,o.warehouse_y),
            auction=o.auction_id,craft=o.craft_job_id,provenance=o.provenance_snapshot) for i,o in rows],
            accounts={u.id:(u.balance,u.reserved) for u in accounts},
            aggregates=int(await session.scalar(select(func.count()).select_from(PlayerResourceInventory).where(PlayerResourceInventory.user_id.in_([case["user"],case["buyer"]])))),
            legacy_stash=int(await session.scalar(select(func.count()).select_from(Stash).where(Stash.user_id.in_([case["user"],case["buyer"]])))))


async def list_input(client, case, index=0):
    key = str(uuid4())
    body = dict(item_instance_id=case["inputs"][index]["item_instance_id"],expected_version=1,quantity=1,
        start_price="10.00",buyout_price="10.00",duration=1,idempotency_key=key)
    response = await client.post("/auctions/",headers=dict(headers(case["user"]),**{"Idempotency-Key":key}),json=body)
    assert response.status_code == 200,response.text
    return response.json(),body,key


@pytest.mark.asyncio
async def test_two_physical_material_sales_keep_exact_units_money_provenance_and_no_aggregate(async_session,test_user,test_client):
    case = await setup(async_session,test_user)
    before = await state(case)
    for index in range(2):
        lot,body,key = await list_input(test_client,case,index)
        assert lot["quantity"] == lot["item_instance"]["stack_qty"] == 1
        assert lot["item"]["type"] == "material" and lot["item_instance"]["location_type"] == "AUCTION_ESCROW" and lot["item_instance"]["version"] == 2
        same = await test_client.post("/auctions/",headers=dict(headers(case["user"]),**{"Idempotency-Key":key}),json=body)
        assert same.status_code == 200 and same.json()["id"] == lot["id"]
        visible = await test_client.get("/auctions/?lot_kind=unique_instance&item_template_type=material",headers=headers(case["buyer"]))
        assert visible.status_code == 200 and lot["id"] in [row["id"] for row in visible.json()["items"]]
        buy_key = str(uuid4());auth = dict(headers(case["buyer"]),**{"Idempotency-Key":buy_key})
        result = await test_client.post(f"/auctions/{lot['id']}/buyout",headers=auth,json={})
        assert result.status_code == 200 and result.json()["winner_id"] == case["buyer"]
        sold = await state(case)
        receipt = await test_client.get(f"/auctions/{lot['id']}/settlement",headers=auth)
        assert receipt.status_code == 200 and receipt.json()["intent_matches"] and receipt.json()["status"] == "succeeded"
        for _ in range(2):
            repeated = await test_client.post(f"/auctions/{lot['id']}/buyout",headers=auth,json={})
            assert repeated.status_code == 200 and await state(case) == sold
            again = await test_client.get(f"/auctions/{lot['id']}/settlement",headers=auth)
            assert again.json()["settlement_id"] == receipt.json()["settlement_id"]
        foreign = await test_client.post("/auctions/",headers=headers(case["user"]),json=dict(body,expected_version=3,idempotency_key=str(uuid4())))
        assert foreign.status_code in {400,403,409} and await state(case) == sold
    after = await state(case)
    assert after["accounts"][case["user"]] == (Decimal("1020.00"),Decimal("0.00"))
    assert after["accounts"][case["buyer"]] == (Decimal("980.00"),Decimal("0.00"))
    assert after["aggregates"] == after["legacy_stash"] == 0
    for old,new in zip(before["inputs"],after["inputs"],strict=True):
        assert (new["id"],new["template"],new["quantity"],new["provenance"]) == (old["id"],old["template"],1,old["provenance"])
        assert (new["owner"],new["location"],new["version"]) == (case["buyer"],"WAREHOUSE",3)
    async with AsyncSessionLocal() as session:
        assert await CraftService(session).can_craft(case["buyer"],case["recipe"])
        assert not await CraftService(session).can_craft(case["user"],case["recipe"])
        assert await session.scalar(select(func.count()).select_from(Auction).where(Auction.item_instance_id.in_([r["id"] for r in after["inputs"]]))) == 2
        assert await session.scalar(select(func.count()).select_from(AuctionSettlement).where(AuctionSettlement.item_instance_id.in_([r["id"] for r in after["inputs"]]))) == 2
    denied = await test_client.post("/equipment/",headers=headers(case["buyer"]),json=dict(hero_id=case["buyer_hero"],
        item_instance_id=case["inputs"][0]["item_instance_id"],expected_version=3,slot="artifact"))
    assert denied.status_code == 422 and denied.json()["detail"]["code"] == "ITEM_TYPE_NOT_EQUIPPABLE"
    assert await state(case) == after


@pytest.mark.asyncio
@pytest.mark.parametrize("finish",["cancel","expiry"])
async def test_no_sale_returns_same_material_and_recipe_availability(async_session,test_user,test_client,monkeypatch,finish):
    case = await setup(async_session,test_user)
    before = await state(case)
    lot,_,_ = await list_input(test_client,case)
    async with AsyncSessionLocal() as session:
        assert not await CraftService(session).can_craft(case["user"],case["recipe"])
    if finish == "expiry":
        advance_expiry(monkeypatch)
    response = await test_client.post(f"/auctions/{lot['id']}/" + ("cancel" if finish == "cancel" else "close"),headers=headers(case["user"]),json={})
    assert response.status_code == 200,response.text
    after = await state(case)
    assert after["accounts"] == before["accounts"]
    assert after["inputs"][0]["owner"] == case["user"] and after["inputs"][0]["location"] == "WAREHOUSE" and after["inputs"][0]["version"] == 3
    assert after["inputs"][0]["provenance"] == before["inputs"][0]["provenance"]
    assert after["inputs"][0]["quantity"] == 1 and after["inputs"][1] == before["inputs"][1]
    async with AsyncSessionLocal() as session:
        assert await CraftService(session).can_craft(case["user"],case["recipe"])


@pytest.mark.asyncio
async def test_unsupported_material_stack_is_rejected_without_partial_sale(async_session,test_user,test_client):
    case = await setup(async_session,test_user)
    async with AsyncSessionLocal() as session:
        (await session.get(ItemInstance,case["inputs"][0]["item_instance_id"])).stack_qty = 2  # Explicit UNIT stack fixture.
        await session.commit()
    before = await state(case)
    for quantity in (1,2):
        response = await test_client.post("/auctions/",headers=headers(case["user"]),json=dict(
            item_instance_id=case["inputs"][0]["item_instance_id"],expected_version=1,quantity=quantity,start_price="10.00",duration=1))
        assert response.status_code in {400,422} and await state(case) == before


@pytest.mark.asyncio
async def test_full_warehouse_material_delivery_uses_same_canonical_overflow(async_session,test_user,test_client):
    case = await setup(async_session,test_user)
    for index in range(100):
        await ItemOwnershipService(async_session).create_reward_item(case["buyer"],case["result"],provenance={"test_filler":index})
    await async_session.commit()
    lot,_,_ = await list_input(test_client,case)
    before = await state(case)
    key = str(uuid4());auth = dict(headers(case["buyer"]),**{"Idempotency-Key":key})
    sold = await test_client.post(f"/auctions/{lot['id']}/buyout",headers=auth,json={})
    assert sold.status_code == 200,sold.text
    after = await state(case);material = after["inputs"][0]
    assert (material["id"],material["quantity"],material["owner"],material["location"],material["version"],material["coords"]) == (case["inputs"][0]["item_instance_id"],1,case["buyer"],"WAREHOUSE",3,(None,None))
    assert material["provenance"] == before["inputs"][0]["provenance"]
    overflow = await test_client.get("/inventory/overflow",headers=headers(case["buyer"]))
    assert overflow.status_code == 200 and len(overflow.json()) == 1 and overflow.json()[0]["item_instance_id"] == material["id"]
    assert (await test_client.post(f"/auctions/{lot['id']}/buyout",headers=auth,json={})).status_code == 200
    assert await state(case) == after


@pytest.mark.asyncio
@pytest.mark.parametrize("first",["listing","craft"])
async def test_listing_and_craft_start_serialize_same_material_on_real_pg(async_session,test_user,first):
    case = await setup(async_session,test_user)
    held,release,started = asyncio.Event(),asyncio.Event(),asyncio.Event()
    second_pid = {}
    async def command(session,kind):
        if kind == "listing":
            return await AuctionService(session).create_auction(case["user"],Decimal("10.00"),1,
                item_instance_id=case["inputs"][0]["item_instance_id"],expected_version=1,buyout_price=Decimal("10.00"),idempotency_key=str(uuid4()))
        return await CanonicalCraftingService(session).start(case["user"],case["recipe"],case["inputs"],operation_key=str(uuid4()))
    async def winner():
        async with AsyncSessionLocal() as session,session.begin():
            await command(session,first)
            held.set()
            await release.wait()
    async def loser():
        async with AsyncSessionLocal() as session,session.begin():
            second_pid["id"] = await session.scalar(text("SELECT pg_backend_pid()"))
            started.set()
            try:
                await command(session,"craft" if first == "listing" else "listing")
            except HTTPException as error:
                return error.status_code
            return 200
    win = asyncio.create_task(winner())
    await asyncio.wait_for(held.wait(),5)
    lose = asyncio.create_task(loser())
    await asyncio.wait_for(started.wait(),5)
    lock_wait = False
    try:
        for _ in range(100):
            async with AsyncSessionLocal() as observer:
                wait = await observer.scalar(text("SELECT wait_event_type FROM pg_stat_activity WHERE pid=:pid"),dict(pid=second_pid["id"]))
            if wait == "Lock":
                lock_wait = True
                break
            await asyncio.sleep(.01)
    finally:
        release.set()
        await asyncio.wait_for(win,10)
    outcome = await asyncio.wait_for(lose,10)
    assert lock_wait and outcome in {400,409}
    after = await state(case)
    assert all(balance == (Decimal("1000.00"),Decimal("0.00")) for balance in after["accounts"].values())
    async with AsyncSessionLocal() as session:
        lots = int(await session.scalar(select(func.count()).select_from(Auction).where(Auction.item_instance_id == case["inputs"][0]["item_instance_id"])))
        jobs = int(await session.scalar(select(func.count()).select_from(CraftQueue).where(CraftQueue.user_id == case["user"])))
        reservations = int(await session.scalar(select(func.count()).select_from(CraftInputReservation).where(CraftInputReservation.owner_user_id == case["user"],CraftInputReservation.state == "RESERVED")))
    assert (lots,jobs,reservations) == ((1,0,0) if first == "listing" else (0,1,2))
    assert [r["location"] for r in after["inputs"]] == (["AUCTION_ESCROW","WAREHOUSE"] if first == "listing" else ["CRAFT_RESERVED","CRAFT_RESERVED"])
