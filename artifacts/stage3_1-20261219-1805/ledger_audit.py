"""Final read-only checks on the two owned learner databases, never issue services."""
import sys,json,time,hashlib
from pg import run,target,fixture as f,OUT
from contextlib import closing

def load(p): return json.loads((OUT/p).read_text(encoding="utf-8-sig"))
def digest(v):
    return hashlib.sha256(json.dumps(v,allow_nan=False,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

label=sys.argv[1]
assert label in ('market2','fresh')
run(label,'inspect',[])
name=target(label)
with closing(f.connect(name,readonly=True)) as c,c.cursor() as q:
    q.execute("begin transaction isolation level repeatable read read only")
    q.execute("""select t.id,t.state,t.fingerprint,t.input_json,t.report,t.generation,t.block_index,
        extract(epoch from t.first_started_at-t.created_at),extract(epoch from t.finished_at-t.created_at),
        i.state,d.state,(select count(*) from service_outbox where operation_id=t.operation_id and event_type='DELIVERED'),
        (select count(*) from hero_activity_claims where hero_id=t.hero_id)
        from training_sessions t join introductory_claims i on i.operation_id=t.operation_id
        join service_deliveries d on d.id=t.operation_id where t.hero_id=1 and t.owner_id=1""")
    [(sid,state,fp,data,report,generation,count,queue,wall,quota,receipt,outbox,claims)]=q.fetchall()
    assert digest(data)==fp and not data['sources'] and not data['snapshot']['skills']
    if label=="market2":
        assert data["exercise"]=="visible_dodge_1v1_v1"
    else:
        assert data["exercise"]=="visible_dodge_1v1_v2"
        assert data["protocol"]["scope"]==digest([data["exercise"],data["snapshot"]])
    assert (state,quota,receipt,outbox,claims)==('COMPLETED','CONSUMED','DELIVERED',1,0)
    q.execute("""select block_index,generation,output_digest,result,pg_column_size(result) from training_blocks
              where session_id=%s order by block_index""",(sid,))
    blocks=q.fetchall()
    assert count==len(blocks)==data["protocol"]["blocks"]
    rows=[]; seal=None; total_bytes=0
    for i,(index,gen,wire,result,size) in enumerate(blocks):
        assert i==index and gen<=generation and result["next_block"]==i+1
        assert rows==result['rows'][:len(rows)]
        rows=result['rows']
        assert len(rows)==(index+1)*data['protocol']['block_size']
        assert hashlib.sha256(json.dumps(result,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()).hexdigest()==wire
        total_bytes+=size
        if result.get("candidate"):
            if seal is None:
                assert len(rows)==data["protocol"]["train"]+data["protocol"]["selection"]
                seal=result['seal']
            assert seal==result['seal']==result['candidate']['checksum']
    assert result["complete"] and digest(rows)==report["evidence_digest"]
    q.execute("select revision,approved,artifact,checksum,measurements from hero_policy_versions where session_id=%s",(sid,))
    [(revision,approved,policy,check,measurement)]=q.fetchall()
    assert policy==result['candidate'] and check==digest(policy) and approved==report['promoted']
    q.execute("""select h.owner_id,h.owner_epoch,p.policy_revision,p.battle_xp,p.mastery,p.samples,p.last_applied
                 from hero_progress p join heroes h on h.id=p.hero_id where p.hero_id=1""")
    holder=q.fetchone()
    q.execute("""select seq,kind,owner_epoch,battle_xp,mastery,samples,revision,evidence->>'decision',
             evidence->>'revision_used' from hero_progress_events where hero_id=1 order by seq""")
    effects=q.fetchall()
    assert holder[-1]==len(effects) and holder[2]==(revision if approved else 0)
    q.execute("select count(*) from hero_progress_events where kind='duel'")
    duels=q.fetchone()[0]
    if label=="market2":
        reference=load("../stage3-20261219/learning-evaluation-1/result.json")
        assert reference["rows"]==rows and reference["candidate"]==policy and reference["report"]==measurement
        assert holder==(1,5,1,5,1,47,12) and duels==14
        assert [r[3] for r in effects if r[1]=='duel']==[1,1,1,1,1,0,0]
        assert all(r[7]=="retain_no_paired_control" and r[8]=='1' for r in effects if r[1]=='duel')
        q.execute("""select battle_uuid,j.input_checksum, j.generation, j.attempt_count,
               j.payload->'duel_learning'->'actors'->'1'->>'epoch', j.state,
               (select count(*) from hero_progress_events where kind='duel' and effect_id=j.battle_uuid) as awards,
               extract(epoch from j.eligible_at-j.queued_at)::float8,
               extract(epoch from j.started_at-j.eligible_at)::float8,
               extract(epoch from j.finished_at-j.queued_at)::float8
            from combat_execution_jobs j order by room_id""")
        jobs=q.fetchall()
        assert len(jobs)==7 and [r[4] for r in jobs]==['1','1','2','3','3','4','4']
        assert all(r[5:7]==('COMPLETED',2) for r in jobs)
    else:
        jobs=[]
        assert duels==0 and holder[3]==0
        q.execute('select balance,reserved from users where id=1')
        assert q.fetchone()==(0,0)
        assert load("fresh-intro-before.json")==load("fresh-intro-after.json")
        assert len(load("fresh-intro-before.json"))>=190
        raw=json.dumps(dict(candidate=policy,report=report,rows=rows,profile=digest(data['snapshot']),
                  protocol=digest(data["protocol"])),separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
        evidence=OUT/"fresh-paired.json"
        if evidence.exists(): assert evidence.read_bytes()==raw
        else:evidence.write_bytes(raw)
    q.execute("""select (select count(*) from hero_progress_events),(select count(*) from wallet_postings),
            (select count(*) from service_outbox),(select count(*) from combat_execution_jobs),
            (select count(*) from battle_results),(select count(*) from hero_activity_claims),
            (select count(*) from training_sessions),(select count(*) from combat_execution_outbox)""")
    counts=q.fetchone()
    out=dict(database=name,profile=digest(data['snapshot']),protocol=digest(data["protocol"]),binding=fp,
            state=state,generation=generation,blocks=count,compressed_result_bytes=total_bytes,queue_s=float(queue),
            completion_s=float(wall),quota=quota,receipt=receipt,delivered_outbox=outbox,claims=claims,
            row_digest=digest(rows),sealed_after=128,policy=seal,approved=approved,report=report,hero=holder,
            hero_columns=['account','epoch','active','xp','mastery','samples','applied'],events=effects,
            event_columns=['seq','kind','epoch','xp','mastery','samples','revision','decision','used'],
            duel_effects_all_heroes=duels,study='3.1',before_after_counts=counts,jobs=jobs,
            job_columns=['battle','input','generation','attempts','epoch','state','awards','match_window_s','eligible_to_start_s','queue_to_finish_s'])
path=OUT/(label+'-ledger-'+str(time.time_ns())+'.json')
path.write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding='utf-8')
print(path.name,holder,report['reason'],float(wall),total_bytes)
