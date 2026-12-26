"""Preserve original 0062 pressure controls and freeze thresholds BEFORE edits."""
from contextlib import closing
from pg import run,OUT,fixture as f,target
from datetime import datetime,timezone
import hashlib,json,platform,statistics,sys

run("queue","inspect",[])
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
prior=OUT.parent/'stage3-20261219'
prev=[json.loads(path.read_text()) for path in sorted(prior.glob('worker-mixed-*.json'))]
name=target('queue')
with closing(f.connect(name,readonly=True)) as cn,cn.cursor() as q:
    q.execute("""select j.state,j.attempt_count,j.generation,j.source_sha256,
        EXTRACT(epoch FROM j.eligible_at-j.queued_at)::float8 as match_window_s,
        EXTRACT(epoch FROM a.started_at-j.eligible_at)::float8 as lease_wait_s,
        EXTRACT(epoch FROM j.started_at-a.started_at)::float8 as lease_to_start_s,
        EXTRACT(epoch FROM j.started_at-j.eligible_at)::float8 as eligible_to_start_s,
        EXTRACT(epoch FROM j.finished_at-j.queued_at)::float8 as queue_to_cancel_s,
        j.queued_at,j.eligible_at,a.started_at as lease,j.started_at,j.finished_at
        from combat_execution_jobs j join combat_execution_attempts a using(job_id) order by j.queued_at""")
    cols=[c.name for c in q.description]
    jobs=[dict(zip(cols,row))for row in q.fetchall()]
    print(jobs)
    assert len(jobs)==2 and all(r['state']=='TECHNICAL_CANCELLED' and r['attempt_count']==1 for r in jobs)
    q.execute("""select t.state,t.block_index,t.first_started_at,b.finished_at,
        EXTRACT(epoch FROM b.finished_at-t.first_started_at)::float8,pg_column_size(b.result),i.state
        from training_sessions t join training_blocks b on b.session_id=t.id join introductory_claims i on i.operation_id=t.operation_id""")
    [(state,blocks,started,finished,block_s,size,quota)]=q.fetchall()
    print(state,blocks,started,finished,block_s,size,quota)
    assert (state,blocks,quota)==('FAILED',1,'RELEASED')
    q.execute("""select (select count(*) from hero_progress_events),(select count(*) from hero_activity_claims),
        (select count(*) from wallet_postings where debit_account!='system:opening')""")
    # Two pre-existing opening balances belong to the duel actors, not practice.
    effects=q.fetchone()
    assert effects==(0,0,0)
    views={}
    for view in ('training_reconciliation','hero_progress_reconciliation','wallet_reconciliation','service_delivery_reconciliation','hero_activity_reconciliation','fatal_case_reconciliation'):
        q.execute("select count(*) from "+view)
        views[view]=q.fetchone()[0]
    assert not any(views.values())
base=json.loads((OUT/'baseline.json').read_text())
paths=['Server/app/services/battle_execution/'+k+'.py' for k in ('training_worker','training_compute','dispatcher','store')]+['Server/tests/test_stage3_worker.py']
assert all(base['source_sha256'][k]==sha(OUT.parents[1]/k) for k in paths)
limits=dict(scope="Matched ready-to-committed-START on the real ExecutionStore, excluding native combat worker boot; independently report end-to-end child elapsed, do not mix cohorts.",
    rationale="The previous two controls were 5.11/5.75 seconds with four profile requests. Provisional two-second marginal allowance (about one warm block) and ratio <=1.40, absolute median <=9s near 1.5x previous slow control; no sample above 13s. Native boot is measured separately; same paired +2s/40% regression gate, absolute median <=35s including signed interpreter bootstrap. A failed bound remains visible.",
    paired_statistic="median of mixed, median of idle, separately cold and warm; no tail percentile; one match per cell per repetition",
    count_per_cell=2,order=["idle-cold","mixed-cold","mixed-warm","idle-warm","idle-warm","mixed-warm","mixed-cold","idle-cold"],
    gate=dict(direct_median_s=9,direct_max_s=13,delta_s=2,ratio=1.4,native_median_s=35),
    fairness="No new practice block while a match is ready except existing priority after 30s and 3 starts. One heavy process.",
    prior=[{k:x[k]['eligible_to_start_commit_ms'] for k in ('baseline','mixed')} for x in prev])
receipt=dict(host=platform.platform(),utc=datetime.now(timezone.utc).isoformat(),db=name,probe="Stage 3 exact unmodified test; first idle then cold; SQL times; controlled cancellation after heartbeat",flows=jobs,
    first_practice=dict(start=started,checkpoint=finished,duration_s=block_s,compressed=size,outcome=state,quota=quota),
    zero_effects=effects,checks=views,limits=limits,files={k:sha(OUT.parents[1]/k) for k in paths})
path=OUT/'queue-protocol.json'
with path.open('x',encoding='utf-8') as out:json.dump(receipt,out,default=str,indent=2)
(OUT/'queue-protocol.sha256').write_text(sha(path)+'  '+path.name+'\n')
print(sha(path))
