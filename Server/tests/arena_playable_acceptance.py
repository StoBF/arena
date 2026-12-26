"""Independent acceptance of published Arena jobs. Not a game or worker launcher.

Read-only proof works with a list of existing room IDs. Stress mode authenticates
ordinary local test accounts; it has no production endpoint or DB override.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Server/scripts"))
sys.path.insert(0, str(ROOT / "Server"))
TACTIC = "arena_tactics_v1"


def sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, separators=(",", ":"),
                                     allow_nan=False, sort_keys=True).encode()).hexdigest()


def validate_public(package, *, require_policy=True):
    """Treat every server envelope as untrusted; no direct replay acceptance on UUID alone."""
    manifest, events, checkpoints = (package[k] for k in ("manifest", "events", "checkpoints"))
    battle, room = package["battle_uuid"], package["room_id"]
    initial, summary = manifest["initial_state"], manifest["summary"]
    assert summary["status"] == "completed" and battle and int(room) > 0
    assert all(a["battle_uuid"] == battle for a in (manifest, initial, summary))
    assert room == manifest["room_id"] == initial["room_id"]
    n = {"one_v_one": 1, "five_v_five": 5}[initial["mode"]]
    players = initial["participants"]
    assert Counter(p["team_id"] for p in players) == {"a": n, "b": n}
    sides = {p["combatant_id"]: p["team_id"] for p in players}
    assert len(set(p["hero_id"] for p in players)) == len(sides) == 2 * n
    assert all(p["user_id"] in initial["team_" + p["team_id"] + "_user_ids"] for p in players)
    assert events and len(events) == summary["total_events"] == manifest["event_count"]
    assert events[0]["event_type"] == "BATTLE_STARTED" and events[-1]["event_type"] == "BATTLE_ENDED"
    labels, examples = Counter(), {}
    last = -1
    for i, event in enumerate(events):
        assert event["seq"] == i and event["battle_uuid"] == battle and event["tick"] >= last
        last = event["tick"]
        payload = event["payload"]
        tag = payload.get("arena_tactic")
        if tag is not None:
            assert tag["version"] == TACTIC
            actor = event["actor_combatant_id"]
            side = sides[actor]
            key = (side, tag["reason"], event["event_type"])
            labels[key] += 1
            if key not in examples:
                examples[key] = dict(side=side, reason=tag["reason"], action=key[2],
                    tick=last, seq=i, actor=actor, targets=event["target_ids"],
                    amount=payload.get("amount"), attack_seq=payload.get("attack_seq"),
                    outcome=payload.get("outcome"))
    if require_policy:
        assert {k[0] for k in labels} == {"a", "b"}, "missing recorded tactics for one or both teams"
    end = events[-1]["payload"]
    assert last == summary["total_ticks"] == end["total_ticks"]
    assert summary["winner_team"] == end["winner_team"]
    assert end["total_events"] == len(events)
    assert checkpoints and [c["tick"] for c in checkpoints] == manifest["checkpoint_ticks"]
    assert checkpoints[0]["tick"] == 0 and checkpoints[-1]["tick"] == last
    assert all(c["battle_uuid"] == battle and 0 <= c["seq_after"] <= len(events) for c in checkpoints)
    assert checkpoints[-1]["seq_after"] == len(events)
    for cp in checkpoints:
        assert {x["combatant_id"] for x in cp["combatant_states"]} == set(sides)
    assert {x["combatant_id"]: x["hp"] for x in checkpoints[-1]["combatant_states"]} == end["final_hp_by_combatant"]
    for field in ('"duel_learning"', '"profile_pin"', '"dodge_counters"', '"secret_hash"', '"source_identity"'):
        assert field not in json.dumps(manifest)
    return dict(room=room, battle=battle, mode=initial["mode"], winner=summary["winner_team"],
                end_reason=end.get("end_reason"), events=len(events), event_sha256=sha(events),
                checkpoint_sha256=sha(checkpoints), checkpoint_ticks=manifest["checkpoint_ticks"],
                roster=[{k: p.get(k) for k in ("combatant_id", "team_id", "hero_id", "user_id",
                                              "order_stance", "primary_role")} for p in players],
                first_damage_tick=end.get("first_damage_tick"), ticks=last,
                cues=[dict(**row, count=labels[k]) for k,row in examples.items()])


def one(q, statement, params=()):
    q.execute(statement, params)
    records = q.fetchall()
    if len(records) != 1:
        raise AssertionError(f"expected exactly one row, got {len(records)}")
    return records[0]


def check_context(f):
    if not __debug__ or f.instance == "player" or not f.instance.startswith("qa"):
        raise RuntimeError("The live tests require an explicitly scoped local QA instance")
    identity = f.verify("play")
    assert identity["database"] == f.dbs["play"] and identity["rev"] == f.head
    return identity


@contextmanager
def reading(f):
    check_context(f)
    with f.sql_session("play") as (q,a):
        assert a["rev"] == f.head
        q.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        try:
            yield q
        finally:
            q.execute("ROLLBACK")


def effect_snapshot(q, room):
    """No personal information. Scope recurring effects to the exact operation."""
    job, bid, battle, generation, state, checksum = one(q, """
        SELECT job_id,battle_id,battle_uuid,generation,state,input_checksum
        FROM combat_execution_jobs WHERE room_id=%s""", (room,))
    assert state == "COMPLETED"
    winner, rewards = one(q, "SELECT winner_team,rewards FROM battle_results WHERE room_id=%s", (room,))
    (outbox,) = one(q, "SELECT count(*) FROM combat_execution_outbox WHERE job_id=%s", (job,))
    (claims,) = one(q, """SELECT count(*) FROM hero_activity_claims
                         WHERE kind='room' AND operation_id=%s""", (str(room),))
    fulfilled = one(q, """SELECT generation,body_checksum FROM combat_execution_artifacts
                          WHERE job_id=%s""", (job,))
    assert fulfilled[0] == generation and outbox == 1 and claims == 0
    assert one(q, "SELECT count(*) FROM wallet_reconciliation") == (0,)
    assert one(q, "SELECT count(*) FROM hero_activity_reconciliation") == (0,)
    q.execute("""SELECT f.state, t.state, count(*) FROM fixed_bet_offers f LEFT JOIN
                 fixed_bet_tickets t ON f.id=t.offer_id WHERE f.job_id=%s GROUP BY 1,2 ORDER BY 1,2""",(job,))
    bets=q.fetchall()
    assert not any(state == "RESERVED" for _,state,_ in bets)
    credits={}
    for uid, award in (rewards or {}).items():
        if isinstance(award,dict) and award.get("currency"):
            effect=sha(["posting",int(uid),"credit",["battle_reward","room:"+str(room)]])
            amount, to = one(q, """SELECT amount_cents,credit_account FROM wallet_postings
                                    WHERE effect=%s AND debit_account='system:battle_reward'""",(effect,))
            assert amount==int(award["currency"])*100 and to=="user:"+str(uid)
            credits[str(uid)]=amount
    return dict(job=job, db_battle_id=bid,battle=battle,input=checksum,generation=generation,
                winner=winner,receipt=sha(rewards),credits_cents=credits,bets=bets,unique_outbox=outbox,
                artifact=fulfilled[1],activity_claims=claims,wallet_mismatches=0,activity_mismatches=0)


def post_proof(room_id, *, legacy=False):
    """Read-only SQL acceptance against the project's marked, local play fixture."""
    import arena_local_fixture as f
    from app.services.arena_policy import validate_binding
    with reading(f) as q:
        row=effect_snapshot(q,room_id)
        payload,source,prefix,prefix_hash,arena,started,finished=one(q,"""
            SELECT payload,source_sha256,prefix_json,prefix_checksum,arena_key,started_at,finished_at
            FROM combat_execution_jobs WHERE job_id=%s""",(row["job"],))
        assert sha(payload)==row["input"] and payload["battle_uuid"]==row["battle"]
        assert payload["source_identity"]["sha256"]==source
        assert payload["reservation"]["room_id"]==room_id and "duel_learning" not in payload
        initial=payload["initial_state"]
        if legacy:
            assert "arena_policy" not in payload
        else:
            validate_binding(payload["arena_policy"],initial,initial["mode"])
        assert arena==initial["arena_id"]
        binding=one(q,"SELECT job_id,epoch FROM combat_execution_room_bindings WHERE room_id=%s",(room_id,))
        assert binding==(row["job"],payload["reservation"]["epoch"])
        manifest,=one(q,"SELECT manifest_json FROM combat_v2_replay_manifests WHERE battle_id=%s",(row["db_battle_id"],))
        assert manifest["initial_state"]==initial and manifest["battle_uuid"]==row["battle"]
        assert row["winner"]==manifest["summary"]["winner_team"]
        assert len({p["hero_id"] for p in initial["participants"]})==len(payload["reservation"]["hero_ids"])
        assert set(payload["reservation"]["hero_ids"])=={p["hero_id"] for p in initial["participants"]}
        cnt,uniq,lo,hi=one(q,"""SELECT count(*),count(DISTINCT seq),min(seq),max(seq)
             FROM combat_v2_battle_events WHERE battle_id=%s""",(row["db_battle_id"],))
        assert lo==0 and hi+1==cnt==uniq==manifest["event_count"]
        assert sha(prefix)==prefix_hash
        q.execute("""SELECT generation,state FROM combat_execution_attempts
                     WHERE job_id=%s ORDER BY generation""",(row["job"],))
        attempts=q.fetchall()
        assert attempts[-1][0]==row["generation"]
        q.execute("""SELECT seq,tick,event_type,actor_combatant_id,payload_json->'arena_tactic'
                     FROM combat_v2_battle_events WHERE battle_id=%s AND payload_json->'arena_tactic' IS NOT NULL
                     ORDER BY seq""",(row["db_battle_id"],))
        cues=q.fetchall()
        roles={p["combatant_id"]:p["team_id"] for p in initial["participants"]}
        seen=Counter(roles.get(c[3]) for c in cues)
        if not legacy:assert seen['a'] and seen['b']
        return dict(**row, arena=arena, started=started.isoformat(),finished=finished.isoformat(),
                    events=cnt,policy=payload.get("arena_policy"),mode=initial['mode'],source=source,
                    prefix_count=len(prefix),prefix_checksum=prefix_hash,attempts=attempts,
                    team_cues=dict(seen),first_cues=cues[:6],
                    actors=[{k:p.get(k) for k in ('hero_id','combatant_id','user_id','team_id','order_stance','primary_role')} for p in initial["participants"]])

def simultaneous(*calls):
    barrier=threading.Barrier(len(calls))
    def run(call):
        barrier.wait(timeout=10)
        return call()
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run,calls))


def expect_rejection(call,status,code=None):
    from arena_local_player import Refused
    try:
        call()
    except Refused as e:
        assert e.status==status and (not code or e.reason==code),(e.status,e.reason)
        return status
    raise AssertionError("request should have been rejected")


def proof_http(rid,a,b,stranger):
    import arena_local_fixture as f
    checked=post_proof(rid)
    battle=checked["battle"]
    path=f"/battle/room/{rid}"
    manifest=a.request(path+"/replay-manifest")
    for kind in ("events","checkpoints"):
        data=a.request(f"/combat-replays/{battle}/{kind}")
        assert data["room_id"]==rid and data["battle_uuid"]==battle
        manifest[kind]=data[kind]
    public=validate_public(manifest)
    assert public["winner"]==checked["winner"] and public["events"]==checked["events"]
    private=["/battle/room/"+str(rid)+"/"+k for k in ("execution","result","replay-manifest")]
    private.extend(f"/combat-replays/{battle}/{k}" for k in ("events","checkpoints"))
    denied={url:expect_rejection(lambda:stranger.request(url),403) for url in private}
    replay_times=[]
    for viewer in (a,b):
        for i in range(2):
            t=time.monotonic()
            result=viewer.request(path+"/result")
            assert result["execution"]["state"]=="COMPLETED" and result["execution"]["battle_uuid"]==battle
            assert result["winner_team"]==checked["winner"] and sha(result["rewards"])==checked["receipt"]
            assert viewer.request(path+"/replay-manifest")["manifest"]==manifest["manifest"]
            if i==1:
                assert public["event_sha256"]==sha(viewer.request(f"/combat-replays/{battle}/events")["events"])
            replay_times.append(round(time.monotonic()-t,4))
    with reading(f) as q:
        after=effect_snapshot(q,rid)
        assert all(checked[k]==value for k,value in after.items())
    return dict(sql=checked,public=public,denied=denied,unchanged_after_reopen=after,reopen_seconds=replay_times)


def bring_down_lease(q,rid,uid_pair,api,started):
    """Single deliberately interrupted worker only. Refuse ambiguous PID attribution."""
    import psutil
    import arena_local_fixture as f
    api.check_peer()
    rows="""SELECT job_id,room_id,battle_uuid,generation,attempt_id,input_checksum,
                    payload->'initial_state'->'team_a_user_ids',payload->'initial_state'->'team_b_user_ids',
                    prefix_checksum,jsonb_array_length(prefix_json),EXTRACT(epoch from created_at)
              FROM combat_execution_jobs WHERE state IN ('LEASED','RUNNING','RESULT_READY')
              AND lease_expires_at>clock_timestamp()"""
    first=one(q,rows)
    assert first[1]==rid and first[3]==1 and first[9]>0
    assert (first[6],first[7])==([uid_pair[0]],[uid_pair[1]])
    assert float(first[10])>=started-2
    candidates=[]
    for proc in api.process.children(recursive=False):
        try:
            args=proc.cmdline()
            if (len(args)==5 and args[1:3]==["-S","-c"] and Path(args[-1]).resolve()==f.server/'app'
                and 'app.services.battle_execution.worker' in args[3] and 'source manifest required' in args[3]
                and proc.ppid()==api.pid and Path(proc.exe()).resolve()==Path(sys._base_executable).resolve()
                and Path(proc.cwd()).resolve()==f.server and proc.create_time()>=float(first[10])-1):
                candidates.append(proc)
        except psutil.NoSuchProcess:
            continue
    if len(candidates)!=1:
        return None
    proc=candidates[0]
    # Associate the worker's local TCP connection to THIS dedicated database
    # and role. A matching filename/PID alone never authorizes interruption.
    client_ports=[c.laddr.port for c in proc.net_connections('tcp')
                  if c.status=='ESTABLISHED' and c.raddr.ip=='127.0.0.1' and c.raddr.port==f.owned()['port']]
    if not client_ports:
        return None
    q.execute("""SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND
              usename=current_user AND client_port=any(%s) AND client_addr='127.0.0.1'::inet""",(client_ports,))
    if q.fetchone()[0]==0:return None
    again=one(q,rows)
    assert again[:8]==first[:8] and again[9]>=first[9]
    check=psutil.Process(proc.pid)
    assert check.create_time()==proc.create_time() and check.ppid()==api.pid and proc.is_running()
    prefix,=one(q,"SELECT prefix_json FROM combat_execution_jobs WHERE job_id=%s AND generation=1 AND state='RUNNING' AND lease_expires_at>clock_timestamp()",(first[0],))
    receipt=dict(room=rid,battle=first[2],job=first[0],generation=1,worker_pid=proc.pid,worker_created=proc.create_time(),
                 prefix_events=len(prefix),prefix_sha=sha(prefix),input_checksum=first[5],
                 guard="only active isolated attempt, matching roster + parent + process creation + fenced command + database socket")
    proc.terminate()
    proc.wait(12)
    receipt["exit_confirmed"]=not proc.is_running()
    return receipt


def track(f,rooms,actor,log,*,crash=None,pair=None,started=None):
    deadline=time.monotonic()+1800
    transitions=[]
    history={}
    interrupt=None
    samples=[]
    peak=0
    with f.sql_session('play') as (q,a):
        assert a["rev"]==f.head
        while time.monotonic()<deadline:
            q.execute("""select room_id,job_id,state,generation,attempt_count,status_version,arena_key,
                        jsonb_array_length(prefix_json),last_error,started_at,finished_at
                        from combat_execution_jobs where room_id=any(%s) order by room_id""",(rooms,))
            jobs=q.fetchall()
            assert len(jobs)==len(rooms)
            active=[row[6] for row in jobs if row[2] in ('LEASED','RUNNING','RESULT_READY')]
            assert len(active)==len(set(active))
            for rid,jid,state,gen,count,rev,arena,length,err,start,finish in jobs:
                signature=(state,gen,rev)
                last=history.get(rid)
                if last!=signature:
                    if last is not None:assert rev>=last[-1]
                    history[rid]=signature
                    transitions.append(dict(room=rid,job=jid,state=state,generation=gen,attempts=count,revision=rev,
                        at=time.time(),prefix=length,arena=arena,error=err))
                    log("transition",transitions[-1])
                assert state not in ("RECOVERY_BLOCKED","TECHNICAL_CANCELLED")
                if rid==crash and state=="RUNNING" and gen==1 and length and interrupt is None:
                    interrupt=bring_down_lease(q,rid,pair,actor,started)
                    if interrupt:log("interruption",interrupt)
            if all(row[2]=='COMPLETED' for row in jobs):break
            if not samples or time.monotonic()-samples[-1][0]>10:
                t=time.monotonic()
                response=actor.request('/health/ready')
                samples.append((t,round(time.monotonic()-t,3),response.get("code")))
                assert response['ready'] is True
            time.sleep(.8 if crash and not interrupt else 2)
        else:raise TimeoutError("bounded execution did not complete")
        if crash:
            if interrupt:
                saved,gen,ck=one(q,"""select prefix_json,generation,input_checksum from combat_execution_jobs
                                     where room_id=%s and state='COMPLETED'""",(crash,))
                assert gen>=2 and ck==interrupt["input_checksum"]
                assert sha(saved[:interrupt["prefix_events"]])==interrupt["prefix_sha"]
                interrupt["recovered_generation"]=gen
                interrupt["committed_prefix_identical"]=True
            else:interrupt=dict(status="NOT RUN",reason="No unique eligible live worker with persisted prefix was attributable.")
        if len(rooms)==2:
            assert jobs[0][6]==jobs[1][6]
            assert jobs[0][10]<=jobs[1][9] or jobs[1][10]<=jobs[0][9]
            assert any(r["state"]=="QUEUED" for r in transitions)
    return dict(transitions=transitions,health=samples,interruption=interrupt)


def queue_pair(a,b):
    url='/battle/queue/submit'
    def body(hero,approach):
        return dict(hero_id=hero["id"],expected_owner_epoch=hero['owner_epoch'],operation_key=str(uuid4()),arena_approach=approach)
    first,second=body(a.roster()[0],"protect"),body(b.roster()[0],"pressure")
    vote=a.request(url,first)
    assert vote==a.request(url,first)
    cancel=lambda:a.request('/battle/queue/cancel',dict(queue_id=vote["queue_id"]))
    drop,join=simultaneous(cancel,lambda:b.request(url,second))
    if drop["cancelled_count"]==1:
        assert not join.get('matched_room_id')
        first["operation_key"]=str(uuid4())
        join2=a.request(url,first)
        rid=join2["matched_room_id"]
        assert join2==a.request(url,first)
    else:
        rid=join["matched_room_id"]
        assert join==b.request(url,second)
    assert drop==cancel()
    pending=a.request('/battle/room/pending-for-me')
    assert pending["id"]==rid
    assert not [r for r in b.request('/battle/queue') if r["player_id"] in (a.uid,b.uid)]
    return dict(room=rid,ticket=vote['queue_id'],cancelled=drop['cancelled_count'],assignment=join.get('matched_room_id'),
                duplicate_exact=True,reconnected_room=pending["id"])


def team_room(a,b):
    first,second=a.team('five_v_five','protect'),b.team('five_v_five','pressure')
    rid=a.request("/battle/room/create",dict(first,mode="five_v_five"))["id"]
    path=f"/battle/room/{rid}"
    b.request(path+"/join",second)
    def snapshot(actor):
        view=actor.request(path+"/planning")
        assert view["consent_token"]
        return view["consent_token"]
    def vote(actor,token,key,ready=True):
        return actor.request(path+("/ready" if ready else "/unready"),dict(consent_token=token),key)
    old=snapshot(a)
    reply=vote(a,old,uuid4())
    assert a.uid in reply["ready_a"]
    first_yes=snapshot(a)
    withdrawn=vote(a,first_yes,uuid4(),False)
    assert not withdrawn["ready_a"]
    expect_rejection(lambda:vote(a,first_yes,uuid4()),409,'READINESS_STALE')
    expect_rejection(lambda:vote(a,old,uuid4()),409,'READINESS_STALE')
    fresh_a,fresh_b=snapshot(a),snapshot(b)
    assert fresh_a not in (old,first_yes)
    key_a,key_b=uuid4(),uuid4()
    responses=simultaneous(lambda:vote(a,fresh_a,key_a),lambda:vote(b,fresh_b,key_b))
    execution=a.request(path+"/execution")
    duplicates=[vote(a,fresh_a,key_a),vote(b,fresh_b,key_b)]
    assert all(r["execution"]["job_id"]==execution["job_id"] for r in duplicates)
    return dict(room=rid,hero_ids=[first['hero_ids'],second['hero_ids']],ready=True,withdrawn=True,
                stale=[409,409],both_reconfirmed=True,concurrent=[r.get('execution',{}).get('job_id') for r in responses],
                duplicate_job=execution["job_id"])


def stress(pid,log):
    import arena_local_fixture as f
    from arena_local_player import LocalPlayer
    start=time.time()
    identity=check_context(f)
    log("isolated",identity)
    a,b,c,d=[LocalPlayer(alias,pid) for alias in ("Wind","Fog","West","East")]
    assert a.request('/battle/arena-options')["enabled"]
    assert a.request("/battle/queue")==[], "test queue not empty"
    with reading(f) as q:
        assert one(q,"SELECT count(*) FROM combat_execution_jobs WHERE state NOT IN ('COMPLETED','TECHNICAL_CANCELLED')")== (0,)
    people={u.alias:dict(uid=u.uid,heroes=[p['id'] for p in u.roster(5 if u in (a,b) else 1)]) for u in (a,b,c,d)}
    log("people",people)
    team=team_room(a,b)
    log("team",team)
    state=track(f,[team["room"]],a,log,crash=team["room"],pair=(a.uid,b.uid),started=start)
    log('team_runtime',state)
    result=proof_http(team["room"],a,b,c)
    assert {p["hero_id"] for p in result["public"]["roster"]}==set(sum(team["hero_ids"],[]))
    log("team_proof",result)
    assert all(h.get('available_for_gameplay') for u in (a,b,c,d) for h in u.roster())
    extra=c.team("one_v_one","protect")
    extra2=d.team("one_v_one","pressure")
    pair=queue_pair(a,b)
    log("queue_pair",pair)
    rid=c.request("/battle/room/create",dict(extra,mode="one_v_one"))['id']
    path=f'/battle/room/{rid}/join'
    one_join=d.request(path,extra2)
    another=d.request(path,extra2)
    assert one_join["execution"]["job_id"]==another["execution"]["job_id"]
    log("duel_pair",dict(room=rid,other_room=pair['room'],duplicate_join=True))
    state=track(f,[pair["room"],rid],a,log)
    log("duels_runtime",state)
    log('queue_proof',proof_http(pair['room'],a,b,c))
    log('duel_proof',proof_http(rid,c,d,b))
    assert all(h.get("available_for_gameplay") for u in (a,b,c,d) for h in u.roster())
    log("available",True)
    if not (log.data["team_runtime"]["interruption"] or {}).get("recovered_generation"):
        raise AssertionError("No verified worker takeover")


class Journal:
    def __init__(self,path):
        self.path=path
        self.data={"start":time.time(),"status":"RUNNING","input":"ordinary authenticated HTTP and separate read-only SQL"}
        with path.open('x') as out:json.dump(self.data,out)
    def __call__(self,name,value):
        if name=="transition":self.data.setdefault("transitions",[]).append(value)
        else:self.data[name]=value
        self.path.write_text(json.dumps(self.data,indent=2,default=str),encoding="utf-8")
        print(name,str(value)[:280],flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--mode",choices=("stress","proof"),required=True)
    parser.add_argument("--pid",type=int)
    parser.add_argument("--rooms",type=str)
    args=parser.parse_args()
    import arena_local_fixture as f
    root=args.out.resolve()
    assert root.parent==(ROOT/"artifacts") and root.name.startswith("arena_playable_ai-")
    with f.lock(root/".heavy.lock"):
        log=Journal(root/f"agent-e-{args.mode}-{time.time_ns()}.json")
        try:
            if args.mode=="proof":
                assert args.rooms
                for rid in args.rooms.split(","):
                    log("room-"+rid,post_proof(int(rid)))
            else:
                assert args.pid and f.instance=="qa21a"
                stress(args.pid,log)
            log("status","PASS")
        except Exception as exc:
            import traceback
            log("error",dict(type=type(exc).__name__,cause=f.redact(str(exc))[:210],
                 frames=[(Path(x.filename).name,x.name,x.lineno) for x in traceback.extract_tb(exc.__traceback__)]))
            log("status","FAIL")
            raise SystemExit(2)
        finally:log("end",time.time())


if __name__=="__main__":
    main()
