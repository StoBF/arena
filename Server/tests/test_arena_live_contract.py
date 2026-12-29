"""Offline contract controls; no application lifespan, DB, worker or outcome synthesis."""
import asyncio
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError

from app.database.models.battle_room import BattleRoom, BattleRoomMode, BattleRoomStatus, HeroOrder
from app.services import arena_approach as approach, arena_policy
from app.services.battle_execution import contract, planning


@pytest.mark.parametrize("value", ("rush", "speed=999", {"weight": 100}, 2, True))
def test_no_arbitrary_weights_or_invented_orders(value):
    with pytest.raises(ValidationError):
        TypeAdapter(approach.ArenaApproach).validate_python(value)


def test_rollout_must_be_available_and_durable(monkeypatch):
    monkeypatch.setattr(arena_policy, "is_selected", lambda:False)
    approach.require_supported(None, False)
    with pytest.raises(HTTPException):
        approach.require_supported("protect", True)
    monkeypatch.setattr(arena_policy, "is_selected", lambda:True)
    with pytest.raises(HTTPException):
        approach.require_supported("protect", False)
    approach.require_supported("pressure", True)


def test_order_occupies_its_exact_ticket_and_actor():
    orders=[]
    db=SimpleNamespace(add=orders.append)
    a=SimpleNamespace(id=6,hero_id=1,created_at=datetime(2026,1,1))
    b=SimpleNamespace(id=7,hero_id=1,created_at=a.created_at)
    assert approach.ticket_key(a)!=approach.ticket_key(b)
    assert asyncio.run(approach.apply_approach(db,8,7,[1,3],"protect"))
    assert [(o.hero_id,o.stance.value,o.primary_action) for o in orders]==[(1,"defense","basic_attack"),(3,"defense","basic_attack")]
    db.scalars=AsyncMock(return_value=orders)
    assert not asyncio.run(approach.apply_approach(db,8,7,[1,3],"protect",replace=True))
    assert asyncio.run(approach.apply_approach(db,8,7,[1],"pressure",replace=True))
    assert [o.stance.value for o in orders]==["attack","defense"]
    with pytest.raises(HTTPException):
        asyncio.run(approach.apply_approach(db,8,9,[1],"protect",replace=True))


def test_duel_auto_starts_only_after_both_rosters(monkeypatch):
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def savepoint():
        yield
    db=SimpleNamespace(begin_nested=savepoint)
    room=BattleRoom(id=31,mode=BattleRoomMode.one_v_one,status=BattleRoomStatus.waiting,
        team_a_ids=[1],team_b_ids=[2],team_a_hero_ids=[101],team_b_hero_ids=[])
    policy=contract.ExecutionPolicy(enabled=True)
    for name in ("binding_for_room","bind_room","submit_locked_room"):
        monkeypatch.setattr(planning,name,AsyncMock())
    assert not asyncio.run(planning.admit_automatic_duel(db,room,policy))
    planning.submit_locked_room.assert_not_awaited()
    room.team_b_hero_ids=[102]
    assert not asyncio.run(planning.admit_automatic_duel(db,room,policy))
    assert room.planning_ends_at is None and planning.full_and_ready(room)
    planning.submit_locked_room.assert_awaited_once_with(db,room,policy)
    room.mode=BattleRoomMode.five_v_five
    room.ready_a=[];room.ready_b=[]
    assert not asyncio.run(planning.admit_automatic_duel(db,room,policy))
    assert not room.ready_a and not room.ready_b
    planning.submit_locked_room.assert_awaited_once()


def test_job_version_and_accepted_order_are_immutable(monkeypatch):
    from tests.test_combat_v2_damage_resolution import _basic_duel_state
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    source={"runtime":{},"files":{}}
    identity=dict(source,version="deployed_application_v1",sha256=contract.checksum(source),kernel_sha256="a"*64)
    monkeypatch.setattr(contract, "source_identity",lambda:identity)
    state=_basic_duel_state("arena-binding")
    manifest=CombatV2RoomBridge(None)._build_prepared_manifest(state)
    monkeypatch.setattr(arena_policy,"is_selected",lambda:True)
    pinned=arena_policy.bind(state,state.mode)
    payload=contract.build_contract(state,manifest,arena_policy=pinned)
    legacy=contract.build_contract(state,manifest)
    assert "arena_policy" not in legacy and "arena_policy" not in payload["manifest"]
    assert legacy=={k:v for k,v in payload.items() if k!="arena_policy"}
    monkeypatch.setattr(arena_policy,"is_selected",lambda:False)
    assert arena_policy.bind(state,state.mode) is None
    contract.validate_contract(payload)
    contract.validate_contract(legacy)
    for key in pinned:
        invalid=deepcopy(payload)
        invalid["arena_policy"][key]="tampered"
        with pytest.raises(contract.ExecutionError):
            contract.validate_contract(invalid)
    tampered=deepcopy(payload)
    for target in (tampered,tampered["manifest"]):
        target["initial_state"]["participants"][0]["order_stance"]="defense"
    with pytest.raises(contract.ExecutionError):
        contract.validate_contract(tampered)


def test_authenticated_projection_and_ten_seat_query_bound():
    """Run actual ORM SQL against an in-memory projection, no engine lifecycle."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.database.models.hero import HeroTag
    from app.routers.battle import _arena_roster
    from app.routers.battle_room import _room_previews

    class Reads:
        def __init__(self, session):
            self.session = session
            self.count = 0

        async def execute(self, query):
            self.count += 1
            return self.session.execute(query)

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        for ddl in (
            "heroes (id, name, owner_id, owner_epoch, primary_role, hero_generation_level, current_hp, "
            "condition, is_dead, is_permadead, is_on_auction, is_deleted)",
            "hero_stats (hero_id, health, stamina, defense, vision, speed, agility, willpower, luck)",
            "hero_activity_claims (hero_id, kind, operation_id)",
            "hero_heal_orders (hero_id, status, completes_at)",
            "hero_skills (hero_id, skill_code, power_value, cooldown_value, stamina_cost_value, slot_index)",
            f"{HeroTag.__tablename__} (hero_id, tag_code)",
            "equipment (hero_id, slot, item_id)", "items (id, name)",
        ):
            conn.exec_driver_sql("CREATE TABLE " + ddl)
        for i in range(1, 11):
            conn.exec_driver_sql("INSERT INTO heroes VALUES (?, 'Alias', ?, 7, 'STRIKER', 1, 100, 'HEALTHY', 0, 0, ?, 0)",
                                 (i, 1 if i <= 5 else 2, int(i == 3)))
            conn.exec_driver_sql("INSERT INTO hero_stats VALUES (?, 100, 100, 12, 14, 17, 18, 19, 20)", (i,))
        conn.exec_driver_sql("INSERT INTO hero_activity_claims VALUES (2,'room','81'),(4,'practice','private-op')")
        conn.exec_driver_sql("INSERT INTO hero_skills VALUES (1,'strike',10,1,7,0),(7,'guard',5,1,0,0)")
        with Session(bind=conn) as session:
            db = Reads(session)
            rows = asyncio.run(_arena_roster(db, 1))
            assert db.count == 2 and [r["id"] for r in rows] == [1,2,3,4,5]
            assert [r["available_for_gameplay"] for r in rows] == [True,False,False,False,True]
            assert rows[0]["owner_epoch"] == 7 and rows[1]["activity_room_id"] == 81
            assert rows[0]["stats"]["vision"] == 14 and rows[0]["skills"][0]["skill_code"] == "strike"
            assert "private-op" not in repr(rows) and "guard" not in repr(rows)
            room = SimpleNamespace(team_a_hero_ids=[5,4,3,2,1], team_b_hero_ids=[6,7,8,9,10])
            a,b = asyncio.run(_room_previews(db, room, list(range(1,11))))
            assert db.count == 6 and [r["id"] for r in a+b] == room.team_a_hero_ids + room.team_b_hero_ids
            assert b[1]["skill_codes"] == ["guard"] and a[-1]["skill_codes"] == ["strike"]
    engine.dispose()


def test_operation_view_cannot_confuse_same_hero_in_successive_rooms():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.services.battle_queue_matchmaking import _record_assignment, queue_operation
    from app.services.wallet import Wallet

    class Commands:
        def __init__(self, session):
            self.session = session
            self.reads = 0

        async def execute(self, query):
            self.reads += 1
            return self.session.execute(query)

        async def get(self, *args, **kwargs):
            return self.session.get(*args, **kwargs)

        def add(self, obj):
            self.session.add(obj)

        async def flush(self):
            self.session.flush()

    engine = create_engine("sqlite://")
    with engine.begin() as conn, Session(bind=conn) as session:
        conn.exec_driver_sql("CREATE TABLE battle_queue (id INTEGER PRIMARY KEY, player_id, hero_id)")
        conn.exec_driver_sql("CREATE TABLE wallet_receipts (actor_id, command, action, intent_id TEXT, fingerprint, "
                             "result JSON, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
                             "PRIMARY KEY(actor_id,command,action,intent_id))")
        db = Commands(session)
        journal = Wallet(db)
        def save(action, actor, key, result):
            _, rec = asyncio.run(journal.receipt(actor,"hero_activity",action,key))
            asyncio.run(journal.save(rec,result))
        def lookup(actor, key):
            count = db.reads
            status = asyncio.run(queue_operation(db,actor,key))
            assert db.reads == count+1
            return status
        save("queue_submit",1,"abc",{"queue_id":7,"hero_id":28})
        assert lookup(2,"abc")=={"state":"PENDING","hero_id":None,"queue_id":None}
        assert lookup(1,"abc")["state"]=="PENDING"
        conn.exec_driver_sql("INSERT INTO battle_queue VALUES (7,1,28)")
        assert lookup(1,"abc")=={"state":"WAITING","hero_id":28,"queue_id":7}
        conn.exec_driver_sql("DELETE FROM battle_queue WHERE id=7")
        ticket = SimpleNamespace(id=7,player_id=1,hero_id=28)
        for _ in range(2):
            asyncio.run(_record_assignment(db,ticket,91))
        save("queue_submit",1,"next",{"queue_id":8,"hero_id":28})
        save("queue_cancel",1,"8",{"cancelled_count":1})
        save("queue_submit",2,"abc",{"queue_id":9,"hero_id":42,"matched_room_id":100})
        assert lookup(1,"abc")=={"state":"ASSIGNED","room_id":91,"hero_id":28,"queue_id":7}
        assert lookup(1,"next")=={"state":"CANCELLED","hero_id":28,"queue_id":8}
        assert lookup(2,"abc")=={"state":"ASSIGNED","room_id":100,"hero_id":42,"queue_id":9}
        assert conn.exec_driver_sql("SELECT count(*) FROM wallet_receipts WHERE action='queue_assign'").scalar()==1
    engine.dispose()
