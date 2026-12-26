"""Behavioral PostgreSQL gate for persistent hero commitments and contention."""
import asyncio
from datetime import datetime, timedelta
from uuid import uuid4
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import select
from app.database.models.user import User
from app.database.models.hero import Hero
from app.database.models.battle_room import BattleRoom, BattleRoomStatus
from app.utils.jwt import create_access_token

@pytest.fixture
async def duel_players(async_session, monkeypatch):
    import app.routers.battle_room as router
    simulation = AsyncMock()
    monkeypatch.setattr(router, "_simulate_and_persist", simulation)
    rows = []
    for index in range(3):
        name = "duel" + uuid4().hex[:12]
        user = User(username=name, email=name+"@example.com", nickname=name, role="user", balance=1000, reserved=0)
        async_session.add(user)
        await async_session.flush()
        heroes = [Hero(name=f"{name}-{slot}", owner_id=user.id, primary_role="STRIKER", locale="en") for slot in range(2)]
        async_session.add_all(heroes)
        await async_session.flush()
        rows.append((user.id, {"Authorization": "Bearer "+create_access_token({"sub":str(user.id), "role":"user"})}, [h.id for h in heroes]))
    await async_session.commit()
    return rows, simulation

async def create(client, auth):
    response = await client.post("/battle/room/create", headers=auth, json={"mode":"one_v_one"})
    assert response.status_code == 200, response.text
    return response.json()

async def commit(client, auth, room_id, hero_id):
    return await client.post(f"/battle/room/{room_id}/heroes", headers=auth, json={"hero_ids":[hero_id]})

@pytest.mark.asyncio
async def test_creator_commits_while_alone_and_keeps_multiple_rooms(test_client, duel_players):
    players, _ = duel_players
    uid, auth, heroes = players[0]
    rooms = [await create(test_client,auth), await create(test_client,auth)]
    public = await test_client.get("/battle/room/?mode=one_v_one",headers=auth)
    # A fresh draft is public: a guest may enter and commit before the creator.
    assert {r["id"] for r in rooms} <= {r["id"] for r in public.json()["items"]}
    for room, hero in zip(rooms,heroes):
        response = await commit(test_client,auth,room["id"],hero)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "waiting" and body["team_a_hero_ids"] == [hero]
        assert body["team_a_heroes"][0]["id"] == hero and body["team_a_heroes"][0]["name"]
        assert body["planning_ends_at"] is None and body["state_version"] > room["state_version"]
    participation = await test_client.get("/battle/room/participations",headers=auth)
    assert {r["id"] for r in rooms} <= {r["id"] for r in participation.json()["items"]}
    repeat = await commit(test_client,auth,rooms[0]["id"],heroes[0])
    assert repeat.status_code == 200

@pytest.mark.asyncio
async def test_same_hero_parallel_commit_has_one_winner(test_client, duel_players):
    players, _ = duel_players
    _, auth, heroes = players[0]
    rooms = [await create(test_client,auth), await create(test_client,auth)]
    responses = await asyncio.gather(*(commit(test_client,auth,r["id"],heroes[0]) for r in rooms))
    assert sorted(r.status_code for r in responses) == [200,400], [r.text for r in responses]

@pytest.mark.asyncio
async def test_parallel_joiners_and_second_commit_start_once(test_client, duel_players):
    players, simulation = duel_players
    _, a, ah = players[0]
    _, b, bh = players[1]
    _, c, ch = players[2]
    room = await create(test_client,a)
    assert (await commit(test_client,a,room["id"],ah[0])).status_code == 200
    joined = await asyncio.gather(test_client.post(f"/battle/room/{room['id']}/join",headers=b,json={}), test_client.post(f"/battle/room/{room['id']}/join",headers=c,json={}))
    assert sorted(r.status_code for r in joined) == [200,409]
    winner_auth, winner_hero = (b,bh[0]) if joined[0].status_code == 200 else (c,ch[0])
    response = await commit(test_client,winner_auth,room["id"],winner_hero)
    assert response.status_code == 200, response.text
    assert response.json()["commitment_state"] == "queued"
    assert response.json()["planning_ends_at"] is None
    await asyncio.sleep(0)
    assert simulation.call_count == 1
    assert (await commit(test_client,winner_auth,room["id"],winner_hero)).status_code == 200
    assert simulation.call_count == 1
    ready = await test_client.post(f"/battle/room/{room['id']}/ready",headers=a,json={})
    assert ready.status_code == 409

@pytest.mark.asyncio
async def test_guest_may_enter_draft_and_commit_first(test_client, async_session, duel_players):
    players, simulation = duel_players
    a_id, a, ah = players[0]
    b_id, b, bh = players[1]
    _, c, ch = players[2]
    room = await create(test_client,a)
    path = f"/battle/room/{room['id']}"
    listed = (await test_client.get("/battle/room/?mode=one_v_one",headers=b)).json()["items"]
    assert room["id"] in {r["id"] for r in listed}
    assert (await test_client.post(path+"/join",headers=b,json={"hero_ids":[ah[0]]})).status_code == 400
    joined = await test_client.post(path+"/join",headers=b,json={})
    assert joined.status_code == 200, joined.text
    assert joined.json()["team_b_ids"] == [b_id] and joined.json()["status"] == "waiting"
    # Somebody else's, foreign-room and outsider commitments stay refused.
    assert (await commit(test_client,b,room["id"],ah[0])).status_code == 400
    assert (await commit(test_client,c,room["id"],ch[0])).status_code == 403
    other = await create(test_client,b)
    assert (await commit(test_client,b,other["id"],bh[1])).status_code == 200
    assert (await commit(test_client,b,room["id"],bh[1])).status_code == 400
    first = await commit(test_client,b,room["id"],bh[0])
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "waiting" and first.json()["commitment_state"] == "waiting"
    assert simulation.call_count == 0
    second = await commit(test_client,a,room["id"],ah[0])
    assert second.status_code == 200, second.text
    assert second.json()["team_a_hero_ids"] == [ah[0]] and second.json()["team_b_hero_ids"] == [bh[0]]
    assert second.json()["commitment_state"] == "queued"
    await asyncio.sleep(0)
    assert simulation.call_count == 1

@pytest.mark.asyncio
async def test_abandoned_draft_leaves_the_public_list(test_client, async_session, duel_players):
    players, _ = duel_players
    _, a, ah = players[0]
    _, b, _ = players[1]
    old_draft, old_committed = await create(test_client,a), await create(test_client,a)
    assert (await commit(test_client,a,old_committed["id"],ah[0])).status_code == 200
    for room in (old_draft, old_committed):
        saved = await async_session.get(BattleRoom,room["id"],populate_existing=True)
        saved.created_at = datetime.utcnow()-timedelta(hours=2)
    await async_session.commit()
    listed = {r["id"] for r in (await test_client.get("/battle/room/?mode=one_v_one",headers=b)).json()["items"]}
    assert old_committed["id"] in listed and old_draft["id"] not in listed

@pytest.mark.asyncio
async def test_timeout_preserves_committed_duel_and_explicit_cancel_releases(test_client, async_session, duel_players):
    from app.services.tactical_room_cleanup import cleanup_stale_tactical_rooms
    players, _ = duel_players
    _, auth, heroes = players[0]
    room = await create(test_client,auth)
    await commit(test_client,auth,room["id"],heroes[0])
    saved = await async_session.get(BattleRoom,room["id"],populate_existing=True)
    saved.status = BattleRoomStatus.planning
    saved.planning_ends_at = datetime.utcnow()-timedelta(hours=2)
    await async_session.commit()
    await cleanup_stale_tactical_rooms(async_session,stale_minutes=1)
    await async_session.commit()
    await async_session.refresh(saved)
    assert saved.status == BattleRoomStatus.planning and saved.team_a_hero_ids == [heroes[0]]
    cancelled = await test_client.post(f"/battle/room/{room['id']}/cancel",headers=auth,json={})
    assert cancelled.status_code == 200
    assert (await test_client.get("/battle/room/participations",headers=auth)).json()["items"] == []
    another = await create(test_client,auth)
    assert (await commit(test_client,auth,another["id"],heroes[0])).status_code == 200

@pytest.mark.asyncio
async def test_five_v_five_retains_planning_and_readiness(test_client, duel_players):
    players,_ = duel_players
    _,a,ah=players[0]
    _,b,bh=players[1]
    created=await test_client.post("/battle/room/create",headers=a,json={"mode":"five_v_five","hero_ids":[ah[0]]})
    assert created.status_code==200,created.text
    room_id=created.json()["id"]
    joined=await test_client.post(f"/battle/room/{room_id}/join",headers=b,json={"hero_ids":[bh[0]]})
    assert joined.status_code==200,joined.text
    assert joined.json()["status"]=="planning" and joined.json()["planning_ends_at"]
    assert (await test_client.post(f"/battle/room/{room_id}/ready",headers=a,json={})).status_code==400
    order=await test_client.post(f"/battle/room/{room_id}/order",headers=a,json={
        "hero_id":ah[0],"stance":"attack","primary_action":"basic_attack","primary_target":str(bh[0])})
    assert order.status_code==200,order.text
    snapshot=(await test_client.get(f"/battle/room/{room_id}",headers=a)).json()
    assert snapshot["status"]=="planning" and snapshot["planning_ends_at"]
    assert snapshot["ready_a"]==[] and snapshot["ready_b"]==[]

def test_automatic_execution_policy_is_scoped_to_duels():
    from types import SimpleNamespace
    from app.services.battle_execution.planning import policy_from_request
    from app.services.battle_execution.contract import ExecutionPolicy
    from app.database.models.battle_room import BattleRoomMode
    policy=ExecutionPolicy(enabled=True,max_running=1,max_heavy=1)
    request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        battle_execution_policy=policy,battle_execution_automatic_duels_only=True)))
    assert policy_from_request(request,BattleRoomMode.one_v_one).enabled
    assert not policy_from_request(request,BattleRoomMode.five_v_five).enabled
    assert not policy_from_request(request).enabled

@pytest.mark.asyncio
async def test_automatic_duel_keeps_existing_authority_gate(async_session,duel_players,monkeypatch):
    from app.core.config import settings
    from app.database.models.battle_room import BattleRoomMode
    from app.services.battle_execution.planning import submit_locked_room
    from app.services.battle_execution.contract import ExecutionPolicy,ExecutionError
    players,_=duel_players
    a,_,ah=players[0]; b,_,bh=players[1]
    room=BattleRoom(creator_id=a,mode=BattleRoomMode.one_v_one,status=BattleRoomStatus.planning,
        team_a_ids=[a],team_b_ids=[b],team_a_hero_ids=[ah[0]],team_b_hero_ids=[bh[0]],ready_a=[a],ready_b=[b])
    async_session.add(room);await async_session.flush()
    monkeypatch.setattr(settings,"COMBAT_V2_AUTHORITY_MODE","disabled")
    with pytest.raises(ExecutionError) as failure:
        await submit_locked_room(async_session,room,ExecutionPolicy(enabled=True,max_running=1,max_heavy=1))
    assert failure.value.code=="EXECUTION_AUTHORITY_DISABLED"

@pytest.mark.asyncio
async def test_configuration_blocked_committed_duel_recovers_once(async_session,duel_players,monkeypatch):
    from app.core.config import settings
    from app.services.hero import HeroService
    from app.schemas.hero import HeroGenerateRequest
    from app.database.models.battle_room import BattleRoomMode
    from app.database.models.combat_execution import ExecutionRoomBinding,CombatExecutionJob
    from app.services.battle_execution.planning import submit_locked_room,sweep_due_planning
    from app.services.battle_execution.contract import ExecutionPolicy,ExecutionError
    from sqlalchemy import func
    players,_=duel_players
    a=players[0][0]; b=players[1][0]
    ah=await HeroService(async_session).generate_and_store(a,HeroGenerateRequest(locale="en",boost_amount=0))
    bh=await HeroService(async_session).generate_and_store(b,HeroGenerateRequest(locale="en",boost_amount=0))
    room=BattleRoom(creator_id=a,mode=BattleRoomMode.one_v_one,status=BattleRoomStatus.planning,
        team_a_ids=[a],team_b_ids=[b],team_a_hero_ids=[ah.id],team_b_hero_ids=[bh.id],ready_a=[a],ready_b=[b])
    async_session.add(room);await async_session.flush()
    rid=room.id
    policy=ExecutionPolicy(enabled=True,max_running=1,max_heavy=1,lease_seconds=60,heartbeat_seconds=5)
    monkeypatch.setattr(settings,"COMBAT_V2_AUTHORITY_MODE","disabled")
    await sweep_due_planning(async_session,policy)
    binding=await async_session.get(ExecutionRoomBinding,rid,populate_existing=True)
    assert binding and binding.job_id is None and binding.admission_error_code=="EXECUTION_AUTHORITY_DISABLED"
    assert room.status==BattleRoomStatus.planning
    monkeypatch.setattr(settings,"COMBAT_V2_AUTHORITY_MODE","full_authority")
    monkeypatch.setattr(settings,"COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY",False)
    await sweep_due_planning(async_session,policy)
    await sweep_due_planning(async_session,policy)
    await async_session.commit()
    binding=await async_session.get(ExecutionRoomBinding,rid,populate_existing=True)
    assert binding.job_id and binding.admission_error_code is None
    assert await async_session.scalar(select(func.count()).select_from(CombatExecutionJob).where(CombatExecutionJob.room_id==rid))==1
