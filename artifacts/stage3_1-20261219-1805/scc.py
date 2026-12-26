"""Exercise the existing SCC controller against one marked DB and close only its child."""
from pg import run, target, fixture as f, OUT, SERVER
import os, sys, json, time, urllib.request, hashlib
from contextlib import closing
from datetime import datetime, timezone

label=sys.argv[1]
assert label in ('market2','fresh')
name=target(label)
run(label,'inspect',[])
port=52867
if not f.is_free(port): raise SystemExit("Never adopt a foreign API")
env=f.env(name)
env.update(ARENA_TRAINING_ENABLED="true",ARENA_LEARNED_DODGE_ENABLED="true",ARENA_POSTGRES_HOME=str(f.PG.parent),ARENA_POSTGRES_DATA=str(f.DATA),PORT=str(port))
os.environ.clear()
os.environ.update(env)
launcher=SERVER.parent/'ARENA_SERVER_ONE_LUNCHER'
sys.path.insert(0,str(launcher/'scripts'))
from server_control.runtime import ControlRuntime
controller=ControlRuntime(launcher)
receipt={'argv':sys.argv[1:],'environment':'Windows, isolated existing PG15.18 test fixture, SCC controller (no UI automation)',
         'database':name,'port':port,'utc':datetime.now(timezone.utc).isoformat(),'steps':[]}
path=OUT/(label+'-scc-'+str(time.time_ns())+'.json')
def persist():
    path.write_text(json.dumps(receipt,indent=2,ensure_ascii=False),encoding='utf-8')
def verify(label,result):
    prep=result.get('preparation_state') or {}
    step={'label':label,'ok':result.get('ok'),'state':result.get('status'),'revision':prep.get('revision_after'),'backup':bool(prep.get('backup_path')),'migrations':prep.get('migrated_revisions'),'api':(result.get('fastapi_state') or {}).get('status'),'flow':prep.get('stage')}
    if not result.get('ok'):
        step['cause']=str(controller.error)[:550]
    receipt['steps'].append(step)
    persist()
    print(step,flush=True)
    assert result.get('ok'), 'see sanitized controller evidence'
    assert controller.config['port']==port and controller.config['database']['name']==name
    if label=='start1' and step['migrations']:
        assert name==target('fresh') and step['backup'] and step['migrations'][-1]=='0062_dodge_lesson'
    else: assert not step['backup'] and not step['migrations']
    if label.startswith("stop"):
        assert f.is_free(port)
        return
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:%s/health/ready'%port,timeout=10) as response:
        payload=json.load(response)
        assert response.status==200 and payload['ready'] is True and payload['status']=='ready' and payload['code']=='READY'
        step.update(http=response.status,ready=payload['ready'],code=payload['code'],checks={k:v['code'] for k,v in payload['checks'].items()})
    step['managed_pid']=controller._process.pid
    with closing(f.connect(name,readonly=True)) as c,c.cursor() as q:
        q.execute("SELECT count(*) FROM combat_execution_jobs WHERE state IN ('QUEUED','LEASED','RUNNING','RESULT_READY')")
        step['active_jobs']=q.fetchone()[0]
        for view in ['wallet_reconciliation','service_delivery_reconciliation','hero_activity_reconciliation','fatal_case_reconciliation','training_reconciliation','hero_progress_reconciliation']:
            q.execute('SELECT count(*) FROM '+view)
            step[view]=q.fetchone()[0]
            assert step[view]==0
    persist()
# Observe the real runner without suppressing an exception, faking a result or changing its budget.
import server_control.runtime as runtime
import subprocess,re
original_run=runtime._run
def timed_run(arguments,*args,**kwargs):
    if "--check-imports" not in arguments:
        return original_run(arguments,*args,**kwargs)
    phase={"budget":kwargs["timeout"],"operation":"runner --check-imports","exit":None}
    assert phase["budget"] == 40
    receipt.setdefault("import_probe",[]).append(phase)
    start=time.monotonic()
    report=""
    try:
        # Same process entry and checks; only CPython import diagnostics are added.
        phase["instrumented"]="--profile" in sys.argv
        command = [arguments[0],"-X","importtime",*arguments[1:]] if phase["instrumented"] else arguments
        ret=original_run(command,*args,**kwargs)
        report=ret.stderr
        phase["exit"]=ret.returncode
        return ret
    except subprocess.TimeoutExpired as e:
        phase["exit"]="timeout"
        report=e.stderr or ""
        raise
    finally:
        phase["elapsed_seconds"]=round(time.monotonic()-start,3)
        if isinstance(report,bytes): report=report.decode('utf8','replace')
        timings=[]
        for line in (report or "").splitlines():
            match=re.match(r"import time:\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([\w.]+)$",line)
            if match: timings.append(dict(self_us=int(match[1]),total_us=int(match[2]),module=match[3]))
        phase["top_self"]=sorted(timings,key=lambda x:-x['self_us'])[:15]
        phase["top_total"]=sorted(timings,key=lambda x:-x['total_us'])[:12]
        phase["last"]=timings[-3:]
        persist()
runtime._run=timed_run
try:
    pg_pid=(f.DATA/'postmaster.pid').read_text().splitlines()[0]
    verify('start1',controller.start())
    first=controller._process
    if len(sys.argv)>2:
        for phase in sys.argv[2].split(','):
            probe=subprocess.run([sys.executable,'-B','-X','utf8',str(OUT/'player.py'),label,phase],
                cwd=SERVER.parent,env=env)
            receipt["probe_"+phase]=probe.returncode
            persist()
            assert not probe.returncode,phase
    verify('repeat',controller.start())
    assert first is controller._process
    verify('stop1',controller.stop())
    assert first.returncode==0
    verify('start2',controller.start())
    second=controller._process
    if len(sys.argv)>3:
        for phase in sys.argv[3].split(','):
            probe=subprocess.run([sys.executable,'-B','-X','utf8',str(OUT/'player.py'),label,phase],cwd=SERVER.parent,env=env)
            receipt['restart_'+phase]=probe.returncode
            persist()
            assert not probe.returncode,phase
    verify('stop2',controller.stop())
    assert second.returncode==0
    assert (f.DATA/'postmaster.pid').read_text().splitlines()[0]==pg_pid
    receipt.update(verified=True,postgres_pid=pg_pid,api_exit_codes=[first.returncode,second.returncode])
finally:
    if controller._process is not None and controller._process.poll() is None:controller.stop()
    receipt['api_port_free']=f.is_free(port)
    persist()
    print(path,flush=True)
