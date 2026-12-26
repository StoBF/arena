"""0053 -> current Alembic regression using the guarded PG bootstrap fixture.

No service or ORM creates missing objects. The fixture uses a fresh UUID database
and an outer transaction per variant. Use the same admin as test_postgres_bootstrap.
"""
from uuid import uuid4, uuid5
from decimal import Decimal

import pytest
from psycopg2.extras import Json
from sqlalchemy import text

from app.services.battle_execution.contract import ExecutionPolicy, checksum
from migrations.legacy_finality import reconcile
from tests.migration_assertions import current_source_head
from tests.test_combat_v2_phase1 import _initial_state, _manifest
from tests.test_postgres_bootstrap import databases
from tests.test_stage1_lobby_upgrade import legacy, upgrade, variant


def admitted(conn, *, active=False, conflict=False):
    """The original room binding, two owners and a prepared (not published) replay."""
    epoch = uuid4()
    job = str(uuid5(epoch, "battle-execution"))
    initial = _initial_state(battle_uuid=str(uuid4()))
    manifest = _manifest(initial).model_dump(mode="json")
    state = manifest["initial_state"]
    policy = ExecutionPolicy(enabled=True).as_dict()
    source = checksum({"fixture": "historical"})
    payload = dict(contract="arena.battle_execution.v1", battle_uuid=initial.battle_uuid,
                   source_identity={"sha256": source}, initial_state=state, manifest=manifest,
                   reservation=dict(room_id=1, epoch=str(epoch), hero_ids=[101, 102]))
    with conn.connection.driver_connection.cursor() as cur:
        for uid in (201, 202, 203):
            cur.execute("""INSERT INTO users(id,username,nickname,email,balance,reserved,role,is_active,is_google_account)
                VALUES (%s,%s,%s,%s,100,0,'user',true,false)""",
                        (uid, f"actor{uid}", f"actor{uid}", f"actor{uid}@example.invalid"))
        cur.execute("""INSERT INTO heroes(id,owner_id,name,primary_role,locale,hero_generation_level,generation_version,
            hero_coherence,stability,control_susceptibility,transfer_conductivity,execution_resonance,affinity_bias,
            current_hp,condition,resurrection_count,is_dead,is_permadead,total_kills,total_deaths,total_absorbed,
            is_on_auction,is_deleted,created_at,updated_at)
            SELECT n-100,n,'hero'||n,'STRIKER','en',1,1,1,1,1,1,1,0,100,'HEALTHY',0,false,false,0,0,0,
                   false,false,now(),now() FROM generate_series(201,202) n""")
        cur.execute("""INSERT INTO battle_rooms(id,creator_id,mode,status,team_a_ids,team_b_ids,team_a_hero_ids,
            team_b_hero_ids,team_a_directives,team_b_directives,team_a_captain_user_id,team_b_captain_user_id,
            team_a_plan_version,team_b_plan_version,ready_a,ready_b,created_at,started_at,state_version)
            VALUES (1,201,'one_v_one','simulating','[201]','[202]','[101]','[102]','{}','{}',201,202,
                    1,1,'[201]','[202]',now(),now(),5)""")
        cur.execute("""INSERT INTO combat_v2_battles(battle_uuid,room_id,mode,arena_id,status,sim_version,
            engine_version,event_schema_version,replay_schema_version,checkpoint_schema_version,
            arena_schema_version,arena_checksum,tick_rate,seed_fingerprint,snapshot_checksum,
            total_ticks,total_events,created_at,summary_json)
            VALUES (%s,1,'one_v_one',%s,'prepared',%s,%s,1,1,1,1,%s,10,%s,%s,0,0,now(),%s) RETURNING id""",
                    (initial.battle_uuid,initial.arena_id,initial.sim_version,initial.engine_version,
                     initial.arena_checksum,initial.seed_fingerprint,initial.snapshot_checksum,Json(manifest["summary"])))
        battle = cur.fetchone()[0]
        cur.execute("""INSERT INTO combat_v2_replay_manifests(battle_id,battle_uuid,room_id,schema_version,
            engine_version,event_schema_version,replay_schema_version,checkpoint_schema_version,
            arena_schema_version,arena_checksum,initial_state_json,manifest_json,presentation_defaults_json,
            created_at,updated_at) VALUES (%s,%s,1,1,%s,1,1,1,1,%s,%s,%s,'{}',now(),now())""",
                    (battle,initial.battle_uuid,initial.engine_version,initial.arena_checksum,Json(state),Json(manifest)))
        cur.execute("""INSERT INTO combat_execution_jobs(job_id,battle_id,battle_uuid,room_id,room_epoch,
            input_checksum,source_sha256,payload,policy_checksum,policy_json,cost_class,state,prefix_json,
            prefix_checksum,lease_expires_at)
            VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,'light',%s,'[]',%s,
                    CASE WHEN %s THEN now()+interval '10 minutes' END)""",
                    (job,battle,initial.battle_uuid,str(epoch),checksum(payload),source,Json(payload),
                     checksum(policy),Json(policy),"RUNNING" if active else "QUEUED",checksum([]),active))
        cur.execute("""INSERT INTO combat_execution_room_bindings(room_id,epoch,policy_checksum,job_id)
                       VALUES (1,%s,%s,%s)""",(str(uuid4() if conflict else epoch),checksum(policy),job))
    return job


def test_cancellation_releases_only_bound_claims_and_is_idempotent(legacy):
    with variant(legacy) as conn:
        job = admitted(conn)
        upgrade(conn, current_source_head())
        assert conn.execute(text("SELECT state, last_error FROM combat_execution_jobs WHERE job_id=:job"),
                            {"job":job}).one() == ("TECHNICAL_CANCELLED","LEGACY_EXECUTION_AUTHORITY_MISSING")
        assert conn.scalar(text("SELECT count(*) FROM hero_activity_claims")) == 0
        assert conn.scalar(text("SELECT status FROM battle_rooms WHERE id=1")) == "cancelled"
        assert conn.scalar(text("SELECT count(*) FROM combat_v2_battle_events")) == 0
        assert conn.scalar(text("SELECT count(*) FROM combat_execution_outbox")) == 1
        assert conn.execute(text("SELECT winner_team,rewards FROM battle_results")).one() == (None,{})
        reconcile(conn, lambda _: None)
        assert conn.scalar(text("SELECT count(*) FROM battle_results")) == 1
        assert conn.scalar(text("SELECT count(*) FROM combat_execution_outbox")) == 1


@pytest.mark.parametrize("reason,flags", [
    ("LEGACY_WORKER_ACTIVE", dict(active=True)),
    ("LEGACY_EXECUTION_UNVERIFIABLE", dict(conflict=True)),
])
def test_unprovable_execution_is_not_published(legacy,reason,flags):
    with variant(legacy) as conn:
        job=admitted(conn,**flags)
        with pytest.raises(RuntimeError,match=reason) as error:
            upgrade(conn,current_source_head())
        assert job in str(error.value)
        assert conn.scalar(text("SELECT count(*) FROM battle_results"))==0
        assert conn.scalar(text("SELECT count(*) FROM combat_execution_outbox"))==0


@pytest.mark.parametrize("status", ["completed", "cancelled"])
def test_pre_job_pool_uses_existing_receipt_without_reissuing_rewards(legacy, status):
    with variant(legacy) as conn:
        conn.exec_driver_sql("""
            INSERT INTO users(id,username,nickname,email,balance,reserved,role,is_active,is_google_account)
            SELECT uid,'member'||uid,'member'||uid,uid||'@example.invalid',balance,0,'user',true,false
            FROM (VALUES (201,250),(202,125),(203,80),(204,90)) seed(uid,balance)
        """)
        conn.execute(text("""
            INSERT INTO battle_rooms(id,creator_id,mode,status,team_a_ids,team_b_ids,team_a_hero_ids,
                team_b_hero_ids,team_a_directives,team_b_directives,team_a_captain_user_id,team_b_captain_user_id,
                team_a_plan_version,team_b_plan_version,ready_a,ready_b,created_at,finished_at,state_version)
            VALUES (1,201,'one_v_one',:status,'[201]','[202]','[]','[]','{}','{}',201,202,
                    1,1,'[]','[]',now(),now(),5)
        """), {"status":status})
        if status=="completed":
            conn.exec_driver_sql("""INSERT INTO battle_results(room_id,winner_team,battle_log,tactical_recap,rewards,created_at)
                VALUES (1,'a','[]','{}','{"201":{"currency":150},"202":{"currency":25}}',now())""")
        conn.exec_driver_sql("""
            INSERT INTO betting_markets(id,match_type,match_id,status,opens_at,locks_at,house_edge_pct,
                                       total_pool,side_a_pool,side_b_pool)
            VALUES (1,'tactical_room','1','locked',now(),now(),0.05,30,20,10)
        """)
        conn.exec_driver_sql("""INSERT INTO match_bets(market_id,bettor_id,side,amount,placed_at)
                                VALUES (1,203,'A',20,now()),(1,204,'B',10,now())""")
        upgrade(conn,current_source_head())
        reconcile(conn,lambda _: None)
        expected = [Decimal("109.50"),90] if status=="completed" else [100,100]
        assert conn.scalars(text("SELECT balance FROM users ORDER BY id")).all()==[250,125,*expected]
        assert conn.scalar(text("SELECT count(*) FROM wallet_reconciliation"))==0
        assert conn.scalar(text("SELECT count(*) FROM match_bets WHERE settled_at IS NOT NULL"))==2
        assert conn.scalar(text("SELECT count(*) FROM battle_results"))==int(status=="completed")
