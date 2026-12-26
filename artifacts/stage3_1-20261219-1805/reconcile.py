"""Read-only final independent SQL; no global discovery, no selection of preserved DBs."""
from pg import OUT,fixture as f,target
from contextlib import closing
from psycopg2 import sql
from pathlib import Path
import json,time,sys
out={}
for path in sorted(OUT.glob("*.owned.json")):
 label=path.name.split(".")[0]
 name=target(label)
 assert json.loads(path.read_text())["database"]==name
 with closing(f.connect(name,readonly=True)) as c,c.cursor() as q:
  q.execute("begin transaction isolation level repeatable read read only")
  q.execute("select current_database(),current_user,inet_server_port(),system_identifier::text,current_setting('data_directory'),current_setting('transaction_read_only'),to_regclass('alembic_version') from pg_control_system()")
  row=q.fetchone()
  assert row[:4]==(name,f.ROLE,f.PORT,'7718713905942285576') and row[5]=='on'
  assert Path(row[4]).resolve()==f.DATA.resolve()
  summary={'target':list(row[:6]),'views':{}}
  out[label]=summary
  if not row[6]:continue
  q.execute('select version_num from alembic_version')
  rev=q.fetchone()[0]
  summary['revision']=rev
  if rev not in ('0061_stage1_finality','0062_dodge_lesson'): continue
  for v in ['wallet_reconciliation','hero_activity_reconciliation','service_delivery_reconciliation','fatal_case_reconciliation']+(['training_reconciliation','hero_progress_reconciliation'] if rev=='0062_dodge_lesson' else []):
   q.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(v)))
   summary["views"][v]=q.fetchone()[0]
   if summary["views"][v]:
    q.execute(sql.SQL("SELECT * FROM {} limit 5").format(sql.Identifier(v)))
    summary[v+"_example"]=[list(r) for r in q.fetchall()]
  for key,query in {'claims':'select kind,count(*) from hero_activity_claims group by 1 order by 1',
      'jobs':'select state,count(*) from combat_execution_jobs group by 1 order by 1',
      'catalog':'select (select count(*) from skills_catalog),(select count(*) from perks),(select count(*) from items),(select count(*) from craft_recipes),(select count(*) from raid_boss_identities)',
      'pending_operations':"select state,count(*) from service_deliveries group by 1"}.items():
   q.execute(query)
   summary[key]=q.fetchall()
  if rev=='0062_dodge_lesson':
   q.execute("""select
      (select count(*) from training_sessions where state in ('QUEUED','LEASED','RUNNING')),
      (select count(*) from combat_execution_jobs where state not in ('COMPLETED','TECHNICAL_CANCELLED')),
      (select count(*) from hero_activity_claims where kind='practice'),
      (select count(*) from training_sessions t join introductory_claims i on i.operation_id=t.operation_id
           where t.finished_at is not null and i.state='HELD'),
      (select count(*) from (select session_id,block_index from training_blocks group by 1,2 having count(*)>1) s),
      (select count(*) from (select hero_id,kind,effect_id from hero_progress_events group by 1,2,3 having count(*)>1) e)""")
   summary["outstanding"]=dict(zip(("practice","combat","practice_claims","terminal_holds","duplicate_block","duplicate_effect"),q.fetchone()))
   # Stage 1 explicitly creates a raw claim on a second hero to prove queue
   # separation. Preserve it and report both totals; it is not a lesson.
   q.execute("""select c.hero_id,c.owner_id,c.owner_epoch,c.attempt,
          (select name from heroes where id=c.hero_id and owner_id=c.owner_id),
          (select count(*) from heroes where owner_id=c.owner_id and name='Activity fixture')
        from hero_activity_claims c where c.kind='practice'
          and not exists(select from service_deliveries where id=c.operation_id)
          and not exists(select from training_sessions where operation_id=c.operation_id)""")
   controls=q.fetchall()
   if controls:
       assert label=="final" and len(controls)==1 and controls[0][2:]==(1,1,'Unrelated fixture',1)
       q.execute("select count(*) from training_sessions")
       assert q.fetchone()==(0,)
       summary["stage1_control"]=dict(test="test_live_queue_claim_cannot_be_cleared_or_hijacked",
          raw_claims=controls,training_sessions=0,unmodified=True)
   q.execute("""select count(*) from hero_activity_claims c join training_sessions t on t.operation_id=c.operation_id
                where c.kind='practice'""")
   summary["outstanding"]["lesson_owned_claims"]=q.fetchone()[0]
   for k,cmd in {'lesson_states':"select state,count(*) from training_sessions group by 1",'quotas':"select state,count(*) from introductory_claims group by 1",'progress':"select kind,count(*),sum(mastery),sum(battle_xp) from hero_progress_events group by 1"}.items():
    q.execute(cmd);summary[k]=q.fetchall()
  print(label, list(summary['views'].values()),summary['claims'],summary['jobs'])
p=OUT/('reconciliation-'+str(time.time_ns())+'.json')
p.write_text(json.dumps(out,default=str,indent=2))
print(p.name)
if any(any(s['views'].values()) for s in out.values()):raise SystemExit(2)
