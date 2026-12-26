"""Normal authenticated HTTP entry -> actual fenced child worker -> replay/coins.

Disposable synthetic accounts. These are API integration clients, not claims of
a manual three-window Godot playtest. No kernel/tick/authority result doubles.
"""
import asyncio
import json
from pathlib import Path
import time
from uuid import uuid4
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from app.core.config import settings
from app.database.session import AsyncSessionLocal
from app.database.models.combat_execution import CombatExecutionJob
from app.database.models.fixed_betting import FixedBetOffer, FixedBetTicket
from app.main import app
from app.services.battle_execution.contract import ExecutionPolicy
from app.services.battle_execution.database import DatabaseTarget
from app.services.battle_execution.dispatcher import Dispatcher
from tests.test_navigation_persisted_room_e2e import _player

OUT = Path(__file__).resolve().parents[2] / "artifacts/closed-upgrade/journey"
POLICY = ExecutionPolicy(enabled=True, max_queued=8, max_running=2, max_heavy=1,
    lease_seconds=120, heartbeat_seconds=5, max_runtime_seconds=1800,
    max_job_age_seconds=7200, max_queue_age_seconds=3600,prefix_interval_ticks=100)


@pytest_asyncio.fixture(autouse=True)
async def setup(async_session, monkeypatch):
    monkeypatch.setenv("FIXED_BETTING_ENABLED", "true")
    monkeypatch.setenv("FIXED_BETTING_WINDOW_SECONDS", "20")
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_PROFILE", "", raising=False)
    monkeypatch.setattr(app.state, "battle_execution_policy", POLICY, raising=False)
    monkeypatch.setattr(app.state, "battle_execution_automatic_duels_only", False, raising=False)
    await async_session.execute(text("TRUNCATE combat_execution_jobs CASCADE"))
    await async_session.execute(text("UPDATE combat_execution_budget SET policy_checksum=NULL,policy_json=NULL"))
    await async_session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,count", [("one_v_one",1),("five_v_five",5)])
async def test_normal_room_bet_worker_replay(async_session,test_client,monkeypatch,mode,count):
    a, heroes_a = await _player(async_session,"a",count)
    b, heroes_b = await _player(async_session,"b",count)
    spectator, _ = await _player(async_session,"spectator",0)
    # The older navigation helper used a domain EmailStr now rejects.
    await async_session.execute(text("UPDATE users SET email=replace(email,'@example.invalid','@example.com') WHERE username LIKE 'nav_e2e_%'"))
    await async_session.commit()
    created = await test_client.post("/battle/room/create",headers=a,json={"mode":mode,"hero_ids":heroes_a})
    assert created.status_code == 200,created.text
    room_id = created.json()["id"]
    joined = await test_client.post(f"/battle/room/{room_id}/join",headers=b,json={"hero_ids":heroes_b})
    assert joined.status_code == 200,joined.text
    if count == 5:
        async def confirm(auth):
            room = (await test_client.get(f"/battle/room/{room_id}", headers=auth)).json()
            return await test_client.post(f"/battle/room/{room_id}/ready", headers={**auth, "Idempotency-Key": str(uuid4())},
                                          json={"consent_token": room["consent_token"]})
        ready = await asyncio.gather(*(confirm(h) for h in (a,b)))
        assert all(r.status_code == 200 for r in ready),[r.text for r in ready]
    room = (await test_client.get(f"/battle/room/{room_id}",headers=spectator)).json()
    assert room["spectator"] and len(room["team_a_heroes"]) == count
    assert "orders" not in room and "team_a_directives" not in room and "team_b_directives" not in room
    job_id = room["execution"]["job_id"]
    response = await test_client.get(f"/betting/fixed/jobs/{job_id}",headers=spectator)
    assert response.status_code == 200,response.text
    offer = next(o for o in response.json()["offers"] if o["market_type"] == "pvp_outcome")
    body = {"offer_id":offer["id"],"outcome":"a","stake":100,"expected_odds":offer["odds"]["a"],
        "odds_version":offer["odds_version"],"request_key":str(uuid4())}
    banned = await test_client.post("/betting/fixed/tickets",headers=a,json=body)
    assert banned.status_code == 403,banned.text
    accepted = await test_client.post("/betting/fixed/tickets",headers=spectator,json=body)
    assert accepted.status_code == 200,accepted.text
    assert accepted.json()["total_return"] == 180
    from demo_owned import DATA,HOST,PORT,USER,url_for
    dispatcher = Dispatcher(database_url=url_for("arena_gate2ec_unit_test"),
        database_target=DatabaseTarget(HOST,PORT,"arena_gate2ec_unit_test",USER),policy=POLICY,
        expected_data_directory=str(DATA))
    durations=[]
    room_chat_durations=[]
    iterations=0
    start=time.monotonic()
    try:
        await dispatcher.verify()
        while time.monotonic()-start < 1800:
            await dispatcher.tick()
            before=time.monotonic()
            response=await test_client.get("/auth/me",headers=spectator)
            durations.append(time.monotonic()-before)
            assert response.status_code==200
            iterations+=1
            if iterations%30==1:
                before=time.monotonic()
                state=await test_client.get(f"/battle/room/{room_id}",headers=b)
                chat=await test_client.post(f"/battle/room/{room_id}/chat/message",headers=a,json={"text":"Queue responsiveness check"})
                assert state.status_code==chat.status_code==200,(state.text,chat.text)
                room_chat_durations.append(time.monotonic()-before)
            async with AsyncSessionLocal() as db:
                job=await db.get(CombatExecutionJob,job_id)
                if job.state in {"COMPLETED","TECHNICAL_CANCELLED","RECOVERY_BLOCKED"}: break
            await asyncio.sleep(0.1)
        assert job.state=="COMPLETED",(job.state,job.last_error,dispatcher.history)
        assert max(durations)<10 and max(room_chat_durations)<10
    finally:
        await dispatcher.shutdown()
    replay=await test_client.get(f"/battle/room/{room_id}/replay-manifest",headers=a)
    assert replay.status_code==200,replay.text
    manifest=replay.json()["manifest"]
    event_response=await test_client.get(f"/combat-replays/{job.battle_uuid}/events",headers=a)
    checkpoint_response=await test_client.get(f"/combat-replays/{job.battle_uuid}/checkpoints",headers=b)
    assert event_response.status_code==checkpoint_response.status_code==200
    history=(await test_client.get("/betting/fixed/tickets",headers=spectator)).json()["tickets"]
    ticket=next(t for t in history if t["id"]==accepted.json()["id"])
    assert ticket["state"] in {"WON","LOST"}
    if count==5:
        result_response=await test_client.get(f"/battle/room/{room_id}/result",headers=a)
        assert result_response.status_code==200,result_response.text
        result_payload=result_response.json().get("result",result_response.json())
        assert result_payload["rewards"],"Existing 5v5 rewards must survive durable publication"
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/(mode+".json")).write_text(json.dumps({"room_id":room_id,"job_id":job_id,
        "state":job.state,"seconds":time.monotonic()-start,"policy":POLICY.as_dict(),
        "max_me_latency_seconds":max(durations),"max_room_and_chat_latency_seconds":max(room_chat_durations),"ticket":ticket,"worker_history":dispatcher.history,
        "manifest":manifest,"events":event_response.json(),"checkpoints":checkpoint_response.json()},default=str),encoding="utf8")


@pytest.mark.asyncio
async def test_normal_cancellation_refunds_ticket_once(async_session,test_client):
    a,heroes_a=await _player(async_session,"cancel-a",1)
    b,heroes_b=await _player(async_session,"cancel-b",1)
    spectator,_=await _player(async_session,"cancel-spectator",0)
    created=await test_client.post("/battle/room/create",headers=a,json={"mode":"one_v_one","hero_ids":heroes_a})
    assert created.status_code==200,created.text
    room_id=created.json()["id"]
    assert (await test_client.post(f"/battle/room/{room_id}/join",headers=b,json={"hero_ids":heroes_b})).status_code==200
    room=(await test_client.get(f"/battle/room/{room_id}",headers=spectator)).json()
    assert "orders" not in room and "team_a_directives" not in room and "team_b_directives" not in room
    quote=(await test_client.get(f"/betting/fixed/jobs/{room['execution']['job_id']}",headers=spectator)).json()
    offer=quote["offers"][0]
    bet=await test_client.post("/betting/fixed/tickets",headers=spectator,json=dict(offer_id=offer["id"],outcome="a",stake=100,
        expected_odds=offer["odds"]["a"],odds_version=offer["odds_version"],request_key=str(uuid4())))
    assert bet.status_code==200,bet.text
    path=f"/battle/room/{room_id}/cancel-execution"
    assert (await test_client.post(path,headers=spectator)).status_code==403
    assert (await test_client.post(path,headers=a)).status_code==200
    assert (await test_client.post(path,headers=a)).status_code==200
    history=(await test_client.get("/betting/fixed/tickets",headers=spectator)).json()["tickets"]
    ticket=next(t for t in history if t["id"]==bet.json()["id"])
    assert (ticket["state"],ticket["payout"])==("REFUNDED",100)
    quote=(await test_client.get(f"/betting/fixed/jobs/{room['execution']['job_id']}",headers=spectator)).json()
    assert str(quote["available_balance"]) in {"1000","1000.00"}
    assert all(o["state"]=="VOID" for o in quote["offers"])
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"refund.json").write_text(json.dumps(dict(room_id=room_id,ticket=ticket,offers=quote["offers"]),default=str),encoding="utf8")
