"""Only read confirmed committed work in the marked disposable fixtures, without keys."""
from pg import OUT as d,fixture as f,SERVER,target
from contextlib import closing
from pathlib import Path
import hashlib,json,sys,os,gzip
def load(p):return json.loads(Path(p).read_bytes())
def sha(v):return hashlib.sha256(json.dumps(v,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
label=sys.argv[1]
assert label in ('original','new')
prev=d.parent/'stage3-20261219'
origin=prev if label=='original' else d
name='arena_stage3_1219_learn_test' if label=='original' else target('market2')
marker=load(origin/'learn.owned.json' if label=='original' else origin/'market2.owned.json')
assert marker['database']==name and marker['cluster']=='7718713905942285576'
f.checked_root()
with closing(f.connect(name,readonly=True)) as c,c.cursor() as q:
    q.execute('begin transaction isolation level repeatable read read only')
    q.execute("""select current_database(),inet_server_port(),current_user,system_identifier::text,current_setting('data_directory'),
           current_setting('transaction_read_only'),(select version_num from alembic_version),inet_server_addr()::text from pg_control_system()""")
    identity=q.fetchone()
    assert identity[:4]==(name,52783,f.ROLE,marker['cluster']) and Path(identity[4]).resolve()==f.DATA.resolve()
    assert identity[5:7]==('on','0062_dodge_lesson') and identity[7].startswith('127.0.0.1')
    q.execute("""select j.job_id,j.generation,j.room_id,j.battle_uuid,j.input_checksum,j.source_sha256,j.payload,
        j.artifact_checksum,a.artifact_bytes,j.prefix_json,j.prefix_checksum,j.queued_at,j.eligible_at,j.started_at,j.finished_at
        from combat_execution_jobs j join combat_execution_artifacts a on a.job_id=j.job_id and a.generation=j.generation
        where j.state='COMPLETED' order by j.room_id""")
    rows=q.fetchall()
    if label=='original':assert len(rows)==3
    else:
        assert [(bid,ck) for _,_,_,bid,ck,*_ in rows[:3]]==[tuple(x) for x in marker['snapshot']['jobs']]
        rows=rows[3:]
        assert len(rows)==4
    for i,(job,g,room,bid,ck,src,payload,ac,b,prefix,pc,queued,eligible,started,finished) in enumerate(rows,1):
        art=json.loads(gzip.decompress(bytes(b)))['body']
        sim=art['simulation_result']
        assert hashlib.sha256(json.dumps(payload,ensure_ascii=True,allow_nan=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()==ck==art['input_checksum']
        assert bid==payload['battle_uuid'] and src==payload['source_identity']['sha256']
        digest=sha(sim['events'])
        if label=='original':
            duel=load(prev/('duel-%d.json'%(i-1)))
            replay=load(prev/('battle-%d.json'%i))
            assert sha(replay)==duel['replay'] and duel['battle']==bid and duel['generation']==g
            assert sha(replay['events'])==digest and duel['decision']==art['dodge_counters']['1']
            assert payload['duel_learning']['actors']['1']['artifact']==load(prev/'learning-evaluation-1/candidate.json')['candidate']
        else:
            duel=load(d/('duel-%d.json'%(i-1)))
            replay=load(d/('battle-%d.json'%room))
            assert sha(replay)==duel['replay'] and duel['battle']==bid and duel['generation']==g
            assert sha(replay['events'])==digest and duel['decision']==art['dodge_counters']['1']
            assert payload['duel_learning']['actors']['1']['artifact']==load(prev/'learning-evaluation-1/candidate.json')['candidate']
        out=dict(run=label,job_id=job,room_id=room,battle_uuid=bid,input_checksum=ck,generation=g,source_sha256=src,
            payload=payload,artifact={'body':art},artifact_checksum=ac,events_sha256=digest,terminal_sha256=sha(sim['final_combatant_states']),
            prefix=prefix,prefix_checksum=pc,queued_at=queued,eligible_at=eligible,started_at=started,finished_at=finished,
            origin=list(identity),scope='read only; authentication fields and signature omitted')
        dest=d/(label+'-job-'+str(i)+'.json')
        raw=json.dumps(out,ensure_ascii=False,default=str,separators=(',',':')).encode()
        if dest.exists():assert raw==dest.read_bytes()
        else:dest.write_bytes(raw)
        print(dest.name,g,bid,len(sim['events']),digest)
