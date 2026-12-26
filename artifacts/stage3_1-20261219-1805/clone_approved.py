"""One isolated snapshot of our approved Stage 3 H1 fixture. No alterations to source."""
from pg import OUT as d,fixture as f,run,target
from contextlib import closing
from pathlib import Path
from psycopg2 import sql
import datetime,json
def load(p): return json.loads(p.read_bytes())
label='market2'
dst=target(label)
marker=d/(label+'.owned.json')
prior=d.parent/'stage3-20261219'
origin=load(prior/'learn.owned.json')
src=origin['database']
assert src=='arena_stage3_1219_learn_test' and origin['cluster']=='7718713905942285576'
assert not marker.exists() and dst=='arena_stage31_1219_market2_test'
f.checked_root()
def identify(q,name):
    q.execute("""select current_database(),inet_server_port(),current_user,system_identifier::text,current_setting('data_directory'),
           inet_server_addr()::text from pg_control_system()""")
    identity=q.fetchone()
    assert identity[:4]==(name,52783,f.ROLE,origin['cluster']) and Path(identity[4]).resolve()==f.DATA.resolve()
    assert identity[-1].startswith('127.0.0.1')
def check(name):
    with closing(f.connect(name,readonly=True)) as c,c.cursor() as q:
        q.execute('begin transaction isolation level repeatable read read only')
        identify(q,name)
        q.execute('select version_num from alembic_version')
        assert q.fetchall()==[('0062_dodge_lesson',)]
        q.execute("""select h.owner_id,h.owner_epoch,p.policy_revision,p.battle_xp,p.mastery,p.samples,p.last_applied,
               v.artifact->>'checksum' from heroes h join hero_progress p on p.hero_id=h.id join hero_policy_versions v
               on v.hero_id=h.id and v.revision=p.policy_revision and v.approved where h.id=1""")
        hero=q.fetchone()
        assert hero==(1,3,1,3,1,47,6,load(prior/'learning-evaluation-1/candidate.json')['sha256'])
        q.execute('select battle_uuid,input_checksum from combat_execution_jobs order by room_id')
        jobs=q.fetchall()
        assert jobs==[(x["battle_uuid"],x['input_checksum']) for x in [load(d/('original-job-%d.json'%i)) for i in range(1,4)]]
        q.execute("select state, count(*) from training_sessions group by state")
        assert q.fetchall()==[('COMPLETED',1)]
        return dict(hero=hero,jobs=jobs)
before=check(src)
with closing(f.connect(f.ADMIN_DB)) as c,c.cursor() as q:
    identify(q,f.ADMIN_DB)
    q.execute("select datname from pg_database where datname in (%s,%s)",(src,dst))
    assert q.fetchall()==[(src,)]
    q.execute("select 1 from pg_stat_activity where datname=%s",(src,))
    assert not q.fetchall()
    q.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(dst),sql.Identifier(src)))
assert check(src)==before==check(dst)
marker.write_text(json.dumps(dict(database=dst,cluster=origin['cluster'],utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
      readonly_origin=src,snapshot=before),indent=2))
run(label,'inspect',[])
print('Verified clone of approved player, original rechecked')
