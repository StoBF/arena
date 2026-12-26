"""HTTP login, chat and rooms remain available behind explicit queue pressure."""
import time
from dataclasses import replace
import pytest
from sqlalchemy import text,select
from app.main import app
from app.database.models.user import User
from app.services.battle_execution.store import ExecutionStore
from tests.test_closed_upgrade_journey import setup,POLICY,OUT
from tests.test_navigation_persisted_room_e2e import _player
from tests.test_closed_upgrade_scheduling import enqueue

@pytest.mark.asyncio
async def test_queue_backpressure_does_not_block_login_chat_rooms(async_session,test_client,monkeypatch):
    policy=replace(POLICY,max_queued=1)
    monkeypatch.setattr(app.state,"battle_execution_policy",policy)
    await enqueue(async_session,policy=policy)
    a,heroes_a=await _player(async_session,"pressure-a",1)
    b,heroes_b=await _player(async_session,"pressure-b",1)
    await async_session.execute(text("UPDATE users SET email=replace(email,'@example.invalid','@example.com'),hashed_password='hashed-fixture-password' WHERE username LIKE 'nav_e2e_%'"))
    await async_session.commit()
    created=await test_client.post("/battle/room/create",headers=a,json={"mode":"one_v_one","hero_ids":heroes_a})
    assert created.status_code==200,created.text
    room_id=created.json()["id"]
    joined=await test_client.post(f"/battle/room/{room_id}/join",headers=b,json={"hero_ids":heroes_b})
    # The room survives backpressure; it has no second durable execution.
    assert joined.status_code in {200,409,503},joined.text
    async with async_session.begin_nested():
        report=await ExecutionStore(async_session,policy).queue()
        assert report["queued"]==1
    state=await test_client.get(f"/battle/room/{room_id}",headers=a)
    assert state.status_code==200,state.text
    payload=state.json()
    assert not payload.get("execution"),payload
    assert "EXECUTION_QUEUE_FULL" in (joined.text+str(payload)),(joined.text,payload)
    user=await async_session.scalar(select(User).where(User.username.like("nav_e2e_pressure-a_%")))
    samples=[]
    for path,body in [("/auth/login",{"login":user.email,"password":"fixture-password"}),
            (f"/battle/room/{room_id}/chat/message",{"text":"Queue full; room chat remains available"})]:
        before=time.monotonic()
        response=await test_client.post(path,headers=a,json=body)
        samples.append(time.monotonic()-before)
        assert response.status_code==200,response.text
    assert max(samples)<10
    import json
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"overload.json").write_text(json.dumps(dict(max_queued=1,queued=1,second_admission=joined.status_code,
        room_survived=True,max_login_chat_seconds=max(samples)),indent=2),encoding="utf8")
