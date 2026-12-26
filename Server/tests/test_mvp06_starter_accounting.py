"""Actual zero-available starter boundaries on guarded disposable UNIT PostgreSQL."""
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
import json
import os

import pytest
from sqlalchemy import select,text
from app.database.session import AsyncSessionLocal
from app.database.models.hero_generation import HeroGenerationOperation
from app.services.mvp_pulse_catalogue import install_mvp_pulses
from tests.test_hero_generation_integrity import account,state as generation_state
from tests.test_mvp_physical_trading import setup as physical_fixture,state as physical_state


async def state(uid):
    generated=await generation_state(uid)
    async with AsyncSessionLocal() as session:
        counts={}
        for table,clause in [('hero_generation_operations','user_id=:uid'),('item_instances','owner_user_id=:uid'),('item_ownership','owner_user_id=:uid'),('craft_queue','user_id=:uid'),('crafted_items','user_id=:uid'),('player_resource_inventory','user_id=:uid'),('stash','user_id=:uid'),('battle_results',"rewards::jsonb ? CAST(:uid AS text)")]:
            counts[table]=await session.scalar(text(f"SELECT count(*) FROM {table} WHERE {clause}"),dict(uid=str(uid) if table=="battle_results" else uid))
        return dict(balance=generated[0],reserved=generated[1],hero_children=generated[2],currency_ledger=generated[3],other_receipts_and_assets=counts)


@pytest.mark.asyncio
@pytest.mark.parametrize('balance,reserved',[('0.00','0.00'),('100.00','100.00')])
async def test_zero_available_keeps_free_generation_and_queue_free_without_hidden_grants(async_session,test_client,monkeypatch,balance,reserved):
    # These are controlled UNIT balances, never edits to the real demonstration accounts.
    from app.main import app
    from app.services.battle_execution.contract import ExecutionPolicy
    # httpx does not run launcher lifespan; match the accepted normal local policy.
    monkeypatch.setattr(app.state,"battle_execution_policy",ExecutionPolicy(enabled=True),raising=False)
    await install_mvp_pulses(async_session); await async_session.commit()
    uid,auth=await account(async_session,balance=balance,reserved=reserved)
    fixture=await physical_fixture(async_session,item_type='material',slot='artifact')
    before=await state(uid); listed=await physical_state(fixture)
    assert before['balance']-before['reserved']==0
    rejected=await test_client.post('/heroes/generate',headers=dict(auth,**{'Idempotency-Key':str(uuid4())}),json={'locale':'en','boost_amount':100})
    assert rejected.status_code==400,rejected.text
    assert await state(uid)==before
    purchase=await test_client.post(f"/auctions/{fixture['auction']}/buyout",headers=dict(auth,**{'Idempotency-Key':str(uuid4())}),json={})
    assert purchase.status_code==400 and purchase.json()['detail']['code']=='INSUFFICIENT_AVAILABLE_BALANCE',purchase.text
    assert await state(uid)==before and await physical_state(fixture)==listed
    operation=str(uuid4()); request={'locale':'en','boost_amount':0}
    free=await test_client.post('/heroes/generate',headers=dict(auth,**{'Idempotency-Key':operation}),json=request)
    assert free.status_code==200,free.text
    hero=free.json(); hero_id=hero['id']
    assert hero['skills'] and hero['available_for_gameplay'] is True
    created=await state(uid)
    assert created['balance']==Decimal(balance) and created['reserved']==Decimal(reserved) and created['currency_ledger']==[]
    assert created['hero_children']['heroes']==1 and created['other_receipts_and_assets']['hero_generation_operations']==1
    assert all(n==0 for table,n in created['other_receipts_and_assets'].items() if table!='hero_generation_operations')
    async with AsyncSessionLocal() as observer:
        receipt=await observer.scalar(select(HeroGenerationOperation).where(HeroGenerationOperation.user_id==uid,HeroGenerationOperation.operation_id==operation))
        assert receipt.amount==0 and receipt.currency_transaction_id is None and receipt.hero_id==hero_id
    repeated=await test_client.post('/heroes/generate',headers=dict(auth,**{'Idempotency-Key':operation}),json=request)
    assert repeated.status_code==200 and repeated.json()['id']==hero_id and await state(uid)==created
    admitted=await test_client.post('/battle/queue/submit',headers=auth,json={'hero_id':hero_id})
    assert admitted.status_code==200 and admitted.json()['player_id']==uid and admitted.json()['hero_id']==hero_id,admitted.text
    assert await state(uid)==created,'Normal queue admission has no entry payment or item grant'
    cancelled=await test_client.post('/battle/queue/cancel',headers=auth,json={'queue_id':admitted.json()['queue_id']})
    assert cancelled.status_code==200 and cancelled.json()['cancelled_count']==1,cancelled.text
    assert await state(uid)==created
    proof_dir=os.environ.get('MVP06_STARTER_EVIDENCE_DIR')
    if proof_dir:
        destination=Path(proof_dir).resolve()
        assert destination.is_relative_to(Path(__file__).resolve().parents[2]/'artifacts/mvp-release/MVP-06/logs')
        destination.mkdir(parents=True,exist_ok=True)
        proof=dict(user_id=uid,controlled_fixture=True,opening=before,paid_boost_status=rejected.status_code,paid_purchase_status=purchase.status_code,free_operation_id=operation,free_hero_id=hero_id,after_free_and_queue=created,queue_response=admitted.json(),cancel_response=cancelled.json(),no_hidden_grants=True)
        with (destination/('zero-'+balance.replace('.','-')+'.json')).open('x',encoding='utf-8') as stream: json.dump(proof,stream,indent=2,default=str); stream.write('\n')
