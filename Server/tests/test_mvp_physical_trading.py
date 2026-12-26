"""Real PostgreSQL checks of current physical marketplace commands and escrow.

Fixture templates/accounts are disposable starting state; listing/purchase and
ownership transitions use the actual production services or authenticated API.
"""
import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.database.models.hero import Hero, HeroStats
from app.database.models.models import Auction, AuctionSettlement, AuctionLedgerEntry, Item, ItemInstance, ItemOwnership, InventorySlot
from app.database.models.currency_transaction import CurrencyTransaction
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services.auction import AuctionService
from app.services.item_ownership import ItemOwnershipService
from app.services.auction_settlement import AuctionSettlementService
from app.services.bid import BidService
from app.services.equipment import EquipmentService
from app.utils.jwt import create_access_token


def headers(user_id):
    return {"Authorization": "Bearer " + create_access_token({"sub": str(user_id), "role": "user"})}


async def setup(session, *, item_type="equipment", slot="helmet", buyout=Decimal("25.00"), listed=True):
    suffix = uuid4().hex
    seller = User(username="phy_s_"+suffix, email="phy_s_"+suffix+"@example.com", balance=Decimal("1000.00"), reserved=Decimal("0.00"))
    buyer = User(username="phy_b_"+suffix, email="phy_b_"+suffix+"@example.com", balance=Decimal("1000.00"), reserved=Decimal("0.00"))
    item = Item(name="Physical fixture "+suffix, description="test only", type=item_type, slot_type=slot,
        bonus_defense=3 if slot == "helmet" else 0, bonus_luck=1 if slot == "artifact" else 0)
    session.add_all([seller, buyer, item])
    await session.flush()
    grant = await ItemOwnershipService(session).create_reward_item(seller.id, item.id, provenance={"test": suffix})
    await session.commit()
    ids = dict(seller=seller.id, buyer=buyer.id, item=item.id, instance=grant.item_instance_id)
    if not listed:
        return ids
    lot = await AuctionService(session).create_auction(seller_id=ids["seller"], item_instance_id=ids["instance"],
        expected_version=1, start_price=Decimal("10.00"), duration=1, quantity=1, buyout_price=buyout,
        idempotency_key="physical-list-"+suffix)
    ids["auction"] = lot.id
    # The fixture caller owns any transaction opened while loading identities.
    await session.commit()
    return ids


async def state(ids):
    async with AsyncSessionLocal() as session:
        item = await session.get(ItemInstance, ids["instance"])
        owner = await session.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == ids["instance"]))
        seller, buyer = await session.get(User, ids["seller"]), await session.get(User, ids["buyer"])
        auction = await session.get(Auction, ids["auction"])
        settlements = list((await session.scalars(select(AuctionSettlement).where(AuctionSettlement.auction_id == auction.id))).all())
        ledger = list((await session.scalars(select(AuctionLedgerEntry).where(AuctionLedgerEntry.auction_id == auction.id).order_by(AuctionLedgerEntry.id))).all())
        transactions = list((await session.scalars(select(CurrencyTransaction).where(CurrencyTransaction.reference_id == auction.id,
            CurrencyTransaction.user_id.in_([ids["seller"], ids["buyer"]])).order_by(CurrencyTransaction.id))).all())
        return dict(instance=(item.id, item.owner_user_id, item.template_item_id, item.stack_qty),
            ownership=(owner.owner_user_id, owner.location_type, owner.version, owner.auction_id, owner.warehouse_x, owner.warehouse_y, owner.provenance_snapshot),
            seller=(seller.balance, seller.reserved), buyer=(buyer.balance, buyer.reserved),
            auction=(auction.status, auction.winner_id, auction.current_price),
            settlements=[(row.id,row.status,row.buyer_id,row.gross_amount,row.fee_amount,row.seller_net_amount,row.attempt_count) for row in settlements],
            ledger=[(row.id,row.effect_key,row.amount) for row in ledger], transactions=[(row.id,row.type,row.amount) for row in transactions])


async def hero(session, owner):
    value = Hero(name="Physical buyer fixture", owner_id=owner, primary_role="STRIKER", locale="en", current_hp=100)
    value.stats = HeroStats(health=100, stamina=100, defense=10, vision=10, speed=10, agility=10, luck=10, willpower=10)
    session.add(value)
    await session.commit()
    return value.id


async def asset_state(instance_id):
    async with AsyncSessionLocal() as session:
        instance=await session.get(ItemInstance,instance_id)
        row=await session.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id==instance_id))
        slots=list((await session.scalars(select(InventorySlot).where(InventorySlot.item_instance_id==instance_id))).all())
        return dict(owner=instance.owner_user_id,template=instance.template_item_id,quantity=instance.stack_qty,
            location=row.location_type,version=row.version,hero=row.hero_id,auction=row.auction_id,craft=row.craft_job_id,
            coords=(row.warehouse_x,row.warehouse_y),provenance=row.provenance_snapshot,grid=[(s.user_id,s.slot_index) for s in slots])


def advance_expiry(monkeypatch):
    class ExpiredClock(datetime):
        @classmethod
        def utcnow(cls):
            return datetime.utcnow() + timedelta(hours=2)
    monkeypatch.setattr("app.services.auction_settlement.datetime", ExpiredClock)
    monkeypatch.setattr("app.services.auction.datetime", ExpiredClock)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["missing_price", "expired"])
async def test_buyout_requires_live_listing_and_configured_price(async_session, test_client, monkeypatch, case):
    ids = await setup(async_session, buyout=None if case == "missing_price" else Decimal("25.00"))
    before = await state(ids)
    if case == "expired":
        advance_expiry(monkeypatch)
    response = await test_client.post(f"/auctions/{ids['auction']}/buyout", headers=headers(ids["buyer"]), json={})
    assert response.status_code in {400, 409}, response.text
    assert await state(ids) == before, "Rejected buyout must leave money, instance, escrow and settlement unchanged"


@pytest.mark.asyncio
@pytest.mark.parametrize("item_type,slot,bonus", [("equipment","helmet",{"defense":3}), ("artifact","artifact",{"luck":1})])
async def test_public_same_instance_sale_retries_buyer_use_and_seller_denial(async_session, test_client, item_type, slot, bonus):
    ids = await setup(async_session,item_type=item_type,slot=slot,listed=False)
    buyer_hero, seller_hero = await hero(async_session,ids["buyer"]), await hero(async_session,ids["seller"])
    key = "physical-http-"+uuid4().hex
    body = dict(item_instance_id=ids["instance"],expected_version=1,start_price="10.00",buyout_price="25.00",duration=1,quantity=1,idempotency_key=key)
    listing = await test_client.post("/auctions/",headers=headers(ids["seller"]),json=body)
    assert listing.status_code == 200, listing.text
    ids["auction"] = listing.json()["id"]
    assert (listing.json()["item_instance"]["location_type"],listing.json()["item_instance"]["version"]) == ("AUCTION_ESCROW",2),"Market nested physical projection must use canonical ownership, not schema defaults"
    listed = await state(ids)
    assert listed["ownership"][1:4] == ("AUCTION_ESCROW",2,ids["auction"])
    repeat = await test_client.post("/auctions/",headers=headers(ids["seller"]),json=body)
    assert repeat.status_code == 200 and repeat.json()["id"] == ids["auction"]
    bought = await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=headers(ids["buyer"]),json={})
    assert bought.status_code == 200 and bought.json()["status"] == "sold", bought.text
    assert (bought.json()["item_instance"]["location_type"],bought.json()["item_instance"]["version"]) == ("WAREHOUSE",3)
    sold = await state(ids)
    assert sold["instance"] == (ids["instance"],ids["buyer"],ids["item"],1)
    assert sold["ownership"][0:3] == (ids["buyer"],"WAREHOUSE",3)
    assert sold["ownership"][6] == listed["ownership"][6]
    assert sold["seller"] == (Decimal("1025.00"),Decimal("0.00")) and sold["buyer"] == (Decimal("975.00"),Decimal("0.00"))
    assert len(sold["settlements"]) == 1 and sold["settlements"][0][2:6] == (ids["buyer"],Decimal("25.00"),Decimal("0.00"),Decimal("25.00"))
    for _ in range(2):
        result = await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=headers(ids["buyer"]),json={})
        assert result.status_code == 200 and result.json()["winner_id"] == ids["buyer"]
        assert (await test_client.get(f"/auctions/{ids['auction']}",headers=headers(ids["seller"]))).status_code == 200
        assert (await test_client.get(f"/auctions/{ids['auction']}/settlement",headers=headers(ids["buyer"]))).status_code == 200
    assert await state(ids) == sold
    old_equip = await test_client.post("/equipment/",headers=headers(ids["seller"]),json=dict(hero_id=seller_hero,item_instance_id=ids["instance"],expected_version=3,slot=slot))
    assert old_equip.status_code == 403, old_equip.text
    old_listing = await test_client.post("/auctions/",headers=headers(ids["seller"]),json=dict(body,idempotency_key=key+"-foreign",expected_version=3))
    assert old_listing.status_code in {400,403}, old_listing.text
    sold_asset = await asset_state(ids["instance"])
    old_craft = await test_client.post("/craft/disenchant",headers=headers(ids["seller"]),json=dict(item_instance_id=ids["instance"],expected_version=3,operation_key=f"physical-sold-disenchant-{ids['instance']}-{ids['seller']}"))
    assert old_craft.status_code == 403 and old_craft.json()["detail"]["code"] == "ITEM_NOT_OWNED", old_craft.text
    assert await asset_state(ids["instance"]) == sold_asset
    assert await state(ids) == sold
    equip = await test_client.post("/equipment/",headers=headers(ids["buyer"]),json=dict(hero_id=buyer_hero,item_instance_id=ids["instance"],expected_version=3,slot=slot))
    assert equip.status_code == 200, equip.text
    async with AsyncSessionLocal() as observer:
        ownership = await observer.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == ids["instance"]))
        assert ownership.owner_user_id == ids["buyer"] and ownership.hero_id == buyer_hero and ownership.location_type == "EQUIPPED" and ownership.version == 4
        from app.services.hero import HeroService
        profile = await HeroService(observer).get_hero_full(buyer_hero)
        value = profile.model_dump() if hasattr(profile,"model_dump") else profile
        assert value["equipment_stats"]["equipment"] == bonus


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["buyout","cancelled","expired"])
async def test_full_warehouse_delivery_and_return_keep_same_overflow_instance(async_session, test_client, monkeypatch, action):
    ids = await setup(async_session)
    target = ids["buyer"] if action == "buyout" else ids["seller"]
    target_hero = await hero(async_session,target)
    fillers=[]
    for _ in range(100):
        grant = await ItemOwnershipService(async_session).create_reward_item(target,ids["item"],provenance={"test":"full physical market"})
        fillers.append(grant.item_instance_id)
    await async_session.commit()
    if action == "buyout":
        response = await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=headers(target),json={})
        assert response.status_code == 200,response.text
    elif action == "cancelled":
        response = await test_client.post(f"/auctions/{ids['auction']}/cancel",headers=headers(target),json={})
        assert response.status_code == 200,response.text
    else:
        advance_expiry(monkeypatch)
        async with AsyncSessionLocal() as session:
            await AuctionSettlementService(session).settle(ids["auction"],reason="expired")
    final = await state(ids)
    assert final["instance"][1] == target and final["ownership"][0:3] == (target,"WAREHOUSE",3)
    assert final["ownership"][4:6] == (None,None)
    if action != "buyout":
        assert final["seller"] == final["buyer"] == (Decimal("1000.00"),Decimal("0.00"))
    for _ in range(2):
        response = await test_client.get("/inventory/overflow",headers=headers(target))
        assert response.status_code == 200,response.text
        assert [row["item_instance_id"] for row in response.json()] == [ids["instance"]]
    assert await state(ids) == final
    async with AsyncSessionLocal() as session:
        await EquipmentService(session).equip_item_instance(target_hero,target,fillers[0],"helmet",1)
        await session.commit()
    movement = dict(item_instance_id=ids["instance"],expected_version=3,warehouse_x=0,warehouse_y=0)
    response = await test_client.post("/inventory/move",headers=headers(target),json=movement)
    assert response.status_code == 200,response.text
    repeated = await test_client.post("/inventory/move",headers=headers(target),json=movement)
    assert repeated.status_code == 409,repeated.text
    async with AsyncSessionLocal() as observer:
        row = await observer.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == ids["instance"]))
        assert (row.owner_user_id,row.location_type,row.version,row.warehouse_x,row.warehouse_y) == (target,"WAREHOUSE",4,0,0)
        copies = list((await observer.scalars(select(ItemInstance).where(ItemInstance.owner_user_id == target))).all())
        assert len(copies) == 101 and len({item.id for item in copies}) == 101


@pytest.mark.asyncio
async def test_public_expired_close_commits_after_request_session_closes(async_session,test_client,monkeypatch):
    ids=await setup(async_session)
    advance_expiry(monkeypatch)
    response=await test_client.post(f"/auctions/{ids['auction']}/close",headers=headers(ids["seller"]),json={})
    assert response.status_code == 200,response.text
    assert response.json()["status"] == "expired_no_bids"
    final=await state(ids)
    assert final["auction"][0] == "expired_no_bids", "HTTP success must persist after request session close"
    assert final["ownership"][0:3] == (ids["seller"],"WAREHOUSE",3)


@pytest.mark.asyncio
async def test_existing_seller_early_close_with_bid_settles_canonical_physical_trade(async_session,test_client):
    """Preserve existing seller close-before-deadline; do not invent expiry-only trading."""
    ids=await setup(async_session)
    await BidService(async_session).place_bid(ids["buyer"],ids["auction"],Decimal("20.00"),request_id="early-close-"+uuid4().hex)
    await async_session.commit()
    before=await state(ids)
    assert before["buyer"]==(Decimal("1000.00"),Decimal("20.00"))
    async with AsyncSessionLocal() as observer:
        assert (await observer.get(Auction,ids["auction"])).end_time>datetime.utcnow()
    response=await test_client.post(f"/auctions/{ids['auction']}/close",headers=headers(ids["seller"]),json={})
    assert response.status_code==200 and response.json()["status"]=="sold",response.text
    sold=await state(ids)
    assert sold["auction"]==("sold",ids["buyer"],Decimal("20.00"))
    assert sold["instance"]==(ids["instance"],ids["buyer"],ids["item"],1)
    assert sold["ownership"][0:3]==(ids["buyer"],"WAREHOUSE",3)
    assert sold["seller"]==(Decimal("1020.00"),Decimal("0.00")) and sold["buyer"]==(Decimal("980.00"),Decimal("0.00"))
    assert len(sold["settlements"])==1 and sold["settlements"][0][1:6]==("succeeded",ids["buyer"],Decimal("20.00"),Decimal("0.00"),Decimal("20.00"))
    repeated=await test_client.post(f"/auctions/{ids['auction']}/close",headers=headers(ids["seller"]),json={})
    assert repeated.status_code==200 and await state(ids)==sold


@pytest.mark.asyncio
async def test_failed_expiry_recovers_via_actual_sweep_and_preserves_receipt_identity(async_session,test_client,monkeypatch):
    ids=await setup(async_session)
    await BidService(async_session).place_bid(ids["buyer"],ids["auction"],Decimal("20.00"),request_id="physical-recovery-"+uuid4().hex)
    await async_session.commit()
    advance_expiry(monkeypatch)
    original=AuctionSettlementService._move_escrow_item
    async def fail(*args,**kwargs):
        raise RuntimeError("test-only precommit failure")
    monkeypatch.setattr(AuctionSettlementService,"_move_escrow_item",fail)
    async with AsyncSessionLocal() as session:
        with pytest.raises(RuntimeError):
            await AuctionSettlementService(session).settle(ids["auction"],reason="expired",buyer_id=ids["buyer"])
    failed=await state(ids)
    assert failed["auction"][0] == "settlement_failed" and failed["ownership"][1:4] == ("AUCTION_ESCROW",2,ids["auction"])
    assert failed["seller"] == (Decimal("1000.00"),Decimal("0.00")) and failed["buyer"] == (Decimal("1000.00"),Decimal("20.00"))
    assert not failed["ledger"] or all(amount == Decimal("20.00") for _,_,amount in failed["ledger"])
    async with AsyncSessionLocal() as observer:
        expiry_key=(await observer.get(AuctionSettlement,failed["settlements"][0][0])).idempotency_key
    request_headers=dict(headers(ids["buyer"]),**{"Idempotency-Key":expiry_key})
    checked=await test_client.get(f"/auctions/{ids['auction']}/settlement",headers=request_headers)
    assert checked.status_code==200 and checked.json()["reason"]=="expired"
    assert checked.json()["intent_matches"] is False and checked.json()["retry_allowed"] is False
    wrong_action=await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=request_headers,json={})
    assert wrong_action.status_code==409 and await state(ids)==failed
    monkeypatch.setattr(AuctionSettlementService,"_move_escrow_item",original)
    from app.tasks.auctions import run_auction_sweep_once
    async with AsyncSessionLocal() as session:
        async with session.begin():
            assert await run_auction_sweep_once(session)
    recovered=await state(ids)
    assert recovered["auction"][0] == "sold", "The existing restart sweep must retry a durable failed expiry"
    assert recovered["instance"][1] == ids["buyer"] and recovered["buyer"] == (Decimal("980.00"),Decimal("0.00"))
    assert recovered["seller"] == (Decimal("1020.00"),Decimal("0.00"))
    assert len(recovered["settlements"]) == 1 and recovered["settlements"][0][0] == failed["settlements"][0][0]
    assert recovered["settlements"][0][1:6] == ("succeeded",ids["buyer"],Decimal("20.00"),Decimal("0.00"),Decimal("20.00"))
    async with AsyncSessionLocal() as session:
        async with session.begin():
            assert await run_auction_sweep_once(session)
    assert await state(ids) == recovered


@pytest.mark.asyncio
async def test_failed_buyout_freezes_original_intent_and_public_retry_is_exactly_once(async_session,test_client,monkeypatch):
    import json
    import os
    from pathlib import Path
    def evidence(phase, value):
        directory = os.environ.get("MVP04_R1_EVIDENCE_DIR")
        if directory:
            destination = Path(directory).resolve()
            assert destination.is_relative_to(Path(__file__).resolve().parents[2] / "artifacts/mvp-release/MVP-04-R1/logs")
            destination.mkdir(parents=True,exist_ok=True)
            with (destination / (phase+".json")).open("x",encoding="utf-8") as stream:
                json.dump(value,stream,ensure_ascii=False,indent=2,default=str)
                stream.write("\n")
    ids=await setup(async_session)
    other=User(username="phy_intent_"+uuid4().hex,email=uuid4().hex+"@example.com",balance=Decimal("1000.00"),reserved=Decimal("0.00"))
    async_session.add(other)
    await async_session.commit()
    other_id=other.id
    key=str(uuid4())
    before=await state(ids)
    evidence("before",dict(ids=ids,operation_id=key,state=before))
    original=AuctionSettlementService._move_escrow_item
    async def fail(*args,**kwargs):
        raise RuntimeError("test-only buyout precommit failure")
    monkeypatch.setattr(AuctionSettlementService,"_move_escrow_item",fail)
    request_headers=dict(headers(ids["buyer"]),**{"Idempotency-Key":key})
    with pytest.raises(RuntimeError):
        await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=request_headers,json={})
    failed=await state(ids)
    assert failed["instance"]==before["instance"] and failed["ownership"]==before["ownership"]
    assert failed["seller"]==before["seller"] and failed["buyer"]==before["buyer"]
    assert failed["ledger"]==before["ledger"] and failed["transactions"]==before["transactions"]
    assert failed["auction"][0]=="settlement_failed" and len(failed["settlements"])==1
    assert failed["settlements"][0][2:6]==(ids["buyer"],Decimal("25.00"),Decimal("0.00"),Decimal("25.00")),"Durable failure must retain original buyer and quoted amount"
    async with AsyncSessionLocal() as observer:
        receipt=await observer.get(AuctionSettlement,failed["settlements"][0][0])
        assert receipt.idempotency_key==key and receipt.reason=="buyout"
        original_journal=dict(id=receipt.id,auction_id=receipt.auction_id,status=receipt.status,reason=receipt.reason,buyer_id=receipt.buyer_id,idempotency_key=receipt.idempotency_key,gross_amount=receipt.gross_amount,fee_amount=receipt.fee_amount,seller_net_amount=receipt.seller_net_amount,attempt_count=receipt.attempt_count)
    failed_detail=await test_client.get(f"/auctions/{ids['auction']}",headers=request_headers)
    failed_receipt=await test_client.get(f"/auctions/{ids['auction']}/settlement",headers=request_headers)
    assert failed_detail.status_code==failed_receipt.status_code==200
    evidence("failed",dict(ids=ids,operation_id=key,state=failed,journal=original_journal,authenticated_auction=dict(failed_detail.json(),ok=True,_status_code=200),authenticated_settlement=dict(failed_receipt.json(),ok=True,_status_code=200)))
    assert failed_receipt.json()["settlement_id"]==original_journal["id"] and failed_receipt.json()["item_instance_id"]==ids["instance"]
    assert failed_receipt.json()["intent_matches"] is True and failed_receipt.json()["retry_allowed"] is True
    for actor, supplied_key in [(ids["buyer"],None),(ids["buyer"],str(uuid4())),(ids["seller"],key)]:
        read_headers=headers(actor)
        if supplied_key is not None:
            read_headers["Idempotency-Key"]=supplied_key
        checked=await test_client.get(f"/auctions/{ids['auction']}/settlement",headers=read_headers)
        assert checked.status_code==200 and checked.json()["intent_matches"] is False and checked.json()["retry_allowed"] is False
        assert key not in checked.text and "idempotency_key" not in checked.text
    private=await test_client.get(f"/auctions/{ids['auction']}/settlement",headers=dict(headers(other_id),**{"Idempotency-Key":key}))
    assert private.status_code==403 and key not in private.text
    assert await state(ids)==failed,"Settlement GETs must be read-only"
    monkeypatch.setattr(AuctionSettlementService,"_move_escrow_item",original)
    advance_expiry(monkeypatch)  # Retry the admitted intent after a later process/clock boundary.
    foreign=await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=dict(headers(other_id),**{"Idempotency-Key":key}),json={})
    assert foreign.status_code==409,foreign.text
    wrong_key=await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=dict(headers(ids["buyer"]),**{"Idempotency-Key":str(uuid4())}),json={})
    assert wrong_key.status_code==409,wrong_key.text
    assert await state(ids)==failed
    completed=await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=request_headers,json={})
    assert completed.status_code==200 and completed.json()["winner_id"]==ids["buyer"],completed.text
    sold=await state(ids)
    assert sold["settlements"][0][0]==failed["settlements"][0][0] and sold["settlements"][0][1]=="succeeded"
    assert sold["buyer"]==(Decimal("975.00"),Decimal("0.00")) and sold["seller"]==(Decimal("1025.00"),Decimal("0.00"))
    success_receipt=await test_client.get(f"/auctions/{ids['auction']}/settlement",headers=request_headers)
    assert success_receipt.status_code==200 and success_receipt.json()["settlement_id"]==original_journal["id"]
    assert success_receipt.json()["intent_matches"] is True and success_receipt.json()["retry_allowed"] is False
    assert key not in success_receipt.text and "idempotency_key" not in success_receipt.text
    evidence("retried",dict(ids=ids,operation_id=key,state=sold,authenticated_settlement=dict(success_receipt.json(),ok=True,_status_code=200)))
    repeated=await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=request_headers,json={})
    assert repeated.status_code==200 and await state(ids)==sold
    evidence("duplicate",dict(ids=ids,operation_id=key,state=await state(ids)))
    async with AsyncSessionLocal() as observer:
        assert (await observer.get(User,other_id)).balance==Decimal("1000.00")


@pytest.mark.asyncio
@pytest.mark.parametrize("unavailable",["EQUIPPED","AUCTION_ESCROW","CRAFT_RESERVED","CONSUMED","QUARANTINED"])
async def test_listing_cannot_escape_canonical_unavailable_state(async_session,unavailable):
    ids=await setup(async_session,listed=False)
    seller_hero=await hero(async_session,ids["seller"])
    from tests.test_equipment_physical_integrity import make_unavailable
    await make_unavailable(async_session,ids["seller"],seller_hero,ids["item"],ids["instance"],unavailable)
    before=await asset_state(ids["instance"])
    with pytest.raises(HTTPException):
        async with AsyncSessionLocal() as session:
            await AuctionService(session).create_auction(seller_id=ids["seller"],item_instance_id=ids["instance"],
                expected_version=before["version"],start_price=Decimal("10.00"),duration=1,buyout_price=Decimal("25.00"),idempotency_key="blocked-"+uuid4().hex)
    assert await asset_state(ids["instance"])==before


@pytest.mark.asyncio
async def test_foreign_listing_and_self_buyout_preserve_asset_and_money(async_session,test_client):
    ids=await setup(async_session,listed=False)
    before=await asset_state(ids["instance"])
    body=dict(item_instance_id=ids["instance"],expected_version=1,start_price="10.00",buyout_price="25.00",duration=1)
    response=await test_client.post("/auctions/",headers=headers(ids["buyer"]),json=body)
    assert response.status_code in {400,403},response.text
    assert await asset_state(ids["instance"])==before
    listing=await test_client.post("/auctions/",headers=headers(ids["seller"]),json=body)
    assert listing.status_code==200,listing.text
    ids["auction"]=listing.json()["id"]
    before=await state(ids)
    response=await test_client.post(f"/auctions/{ids['auction']}/buyout",headers=headers(ids["seller"]),json={})
    assert response.status_code in {400,409},response.text
    assert await state(ids)==before


@pytest.mark.asyncio
@pytest.mark.parametrize("first",["listing","equip"])
async def test_listing_and_equip_serialize_on_actual_physical_row(async_session,first):
    ids=await setup(async_session,listed=False)
    seller_hero=await hero(async_session,ids["seller"])
    held,release,second_started=asyncio.Event(),asyncio.Event(),asyncio.Event()
    second_pid={}
    async def command(session,kind):
        if kind=="listing":
            return await AuctionService(session).create_auction(seller_id=ids["seller"],item_instance_id=ids["instance"],expected_version=1,
                start_price=Decimal("10.00"),duration=1,buyout_price=Decimal("25.00"),idempotency_key="race-"+uuid4().hex)
        return await EquipmentService(session).equip_item_instance(seller_hero,ids["seller"],ids["instance"],"helmet",1)
    async def winner():
        async with AsyncSessionLocal() as session,session.begin():
            await command(session,first)
            held.set()
            await release.wait()
    async def loser():
        async with AsyncSessionLocal() as session:
            async with session.begin():
                second_pid["value"]=await session.scalar(text("SELECT pg_backend_pid()"))
                second_started.set()
                try:
                    await command(session,"equip" if first=="listing" else "listing")
                except HTTPException as exc:
                    return exc.status_code
                return 200
    winning=asyncio.create_task(winner())
    await asyncio.wait_for(held.wait(),5)
    losing=asyncio.create_task(loser())
    await asyncio.wait_for(second_started.wait(),5)
    lock_wait=False
    try:
        for _ in range(100):
            async with AsyncSessionLocal() as observer:
                lock_wait=await observer.scalar(text("SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:pid"),{"pid":second_pid["value"]})
            if lock_wait:
                break
            await asyncio.sleep(0.01)
        assert lock_wait and not losing.done(),"Competing command must wait on a real PostgreSQL row lock"
    finally:
        release.set()
    await asyncio.wait_for(winning,5)
    assert await asyncio.wait_for(losing,5) in {400,409}
    final=await asset_state(ids["instance"])
    assert final["location"]==("AUCTION_ESCROW" if first=="listing" else "EQUIPPED") and final["version"]==2
    assert final["grid"]==[] and final["owner"]==ids["seller"]


@pytest.mark.asyncio
async def test_two_concurrent_buyouts_have_one_transfer_and_payment(async_session):
    ids=await setup(async_session)
    other=User(username="phy_other_"+uuid4().hex,email=uuid4().hex+"@example.com",balance=Decimal("1000.00"),reserved=Decimal("0.00"))
    async_session.add(other)
    await async_session.commit()
    other_id=other.id
    async def buy(user_id):
        async with AsyncSessionLocal() as session:
            try:
                result=await AuctionService(session).buyout_auction(ids["auction"],user_id,idempotency_key="race-buy-"+str(user_id))
                return ("sold",result.winner_id)
            except HTTPException as exc:
                return ("conflict",exc.status_code)
    outcomes=await asyncio.gather(buy(ids["buyer"]),buy(other_id))
    assert sorted(row[0] for row in outcomes)==["conflict","sold"]
    winner=next(row[1] for row in outcomes if row[0]=="sold")
    assert next(row[1] for row in outcomes if row[0]=="conflict")==409
    async with AsyncSessionLocal() as observer:
        users={uid:await observer.get(User,uid) for uid in (ids["seller"],ids["buyer"],other_id)}
        assert users[ids["seller"]].balance==Decimal("1025.00")
        for uid in (ids["buyer"],other_id):
            assert users[uid].balance==(Decimal("975.00") if uid==winner else Decimal("1000.00")) and users[uid].reserved==Decimal("0.00")
        instance=await observer.get(ItemInstance,ids["instance"])
        canonical=await observer.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id==instance.id))
        receipts=list((await observer.scalars(select(AuctionSettlement).where(AuctionSettlement.auction_id==ids["auction"])) ).all())
        assert instance.owner_user_id==canonical.owner_user_id==winner and canonical.location_type=="WAREHOUSE" and canonical.version==3
        assert len(receipts)==1 and receipts[0].buyer_id==winner and receipts[0].gross_amount==Decimal("25.00")
