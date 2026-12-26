"""Generate the Stage 3.1 verification index only from actual local receipts."""
from pathlib import Path
import hashlib,sys,json,platform,os,datetime,re,statistics,collections
from importlib.metadata import version
d=Path(__file__).resolve().parent
root=d.parents[1]
prev=d.parent/'stage3-20261219'
def read(p):return (d/p).read_text(encoding="utf-8-sig")
def load(p):return json.loads(read(p))
def sha(p):return hashlib.sha256((d/p).read_bytes()).hexdigest()
def last(pattern):return sorted(d.glob(pattern))[-1].relative_to(d).as_posix()
def utc(seconds):return datetime.datetime.fromtimestamp(seconds,datetime.timezone.utc).isoformat()
def series():
    logs=[]
    for p in sorted(d.glob("*.log"),key=lambda path:path.name.split("-")[-1]):
        if not re.fullmatch(r"[a-z0-9]+-(test|migrate)-\d{19}\.log",p.name):continue
        label,action,ts=p.stem.split("-")
        s=read(p)
        first=s.splitlines()[0]
        args=first.split("no:cacheprovider ",1)[-1] if action=="test" else first.split("upgrade ",1)[-1]
        end=p.stat().st_mtime
        start=int(ts)/1e9
        counts={k:int(n) for n,k in re.findall(r"(\d+) (passed|failed|skipped|errors?|warnings?)(?:\s|,|$)",s[-1000:])}
        failures=re.findall(r"^(?:FAILED|ERROR) (tests/[^\r\n]+)",s,re.M)
        flags=dict(database=label,command="pg.py "+label+" "+action+" "+args,inner=first,
                   start=utc(start),end=utc(end),elapsed_s=round(end-start,3),counts=counts,failures=failures,log=p.name)
        flags["status"]="FAIL" if failures or counts.get("failed") or "TIMEOUT:" in s or (action=="test" and not counts.get("passed")) else "PASS"
        flags["overlap"]=[other["log"] for other in logs if other["end"]>flags["start"]]
        flags["same_db_overlap"]=[other["log"] for other in logs if other["end"]>flags["start"] and other["database"]==label]
        logs.append(flags)
    return logs

def save(name,v):
    (d/name).write_text(json.dumps(v,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
def complete(pattern):
    return [dict(load(p),log=p.name) for p in sorted(d.glob(pattern)) if load(p).get('passed')]

def assemble_learning():
    old=load('original-recount.json')
    proof=load('attribution-original.json')
    assert (proof['saved_distinct'],proof['reconstructed'],proof['ambiguous'],proof['attempts'],proof['confirmed'])==(2,3,0,5,0)
    all_repeats={}
    for run in ['original-repeat','original-current','v1-final']:
        now=load('attribution-'+run+'.json')
        for original,repeated in zip(proof['records'],now['records'],strict=True):
            for field in ('identity','original_counts','metric','opportunities','rng','totals'):
                if field=='opportunities':
                    def clean(rows):return [{k:v for k,v in x.items() if k!='run'} for x in rows]
                    assert clean(original[field])==clean(repeated[field])
                else: assert original[field]==repeated[field],field
            assert repeated['original_events_and_terminal_equal'] and repeated['trace_on_off_identical']
        all_repeats[run]=[x['raw_sha256'] for x in now['records']]
    for row in proof['records']:row["all_trace_rows"]=load(row['raw'])["rows"]
    experiment=load('experiment-summary.json')
    assert sha("experiment-protocol.json")==experiment["protocol_sha256"]==load('experiment-lock.json')['protocol']
    assert load('experiment-lock.json')['checks']['normalized_duplicates']==0
    assert len(experiment["fights"])==14 and len(experiment["lessons"])==7
    assert experiment['added_value']=='BLOCKED'
    obs=load('experiment-opportunities.json')
    assert len(obs)==112
    active=load('attribution-new.json')
    assert active["natural_fights"]==4
    exposures=[]
    for i,r in enumerate(active['records'],1):
        p=load(r['job_export'])
        spec=p["payload"]["duel_learning"]
        assert spec['schema']=="duel_learning_v2" and spec['legacy_cells']=={"1":[]}
        assert spec['actors']['1']['revision']==1 and spec['actors']['1']['artifact']==old['heroes']['H1']['policy']
        assert r["epoch"]==(3 if i<=2 else 4) and r['original_counts']['invoked']
        assert r['metric']['restored'] and r['metric']['A']==r['metric']['A2']==r['metric']['B']
        assert r['original_counts']['attempts']==0
        exposures.append(r['original_counts'].get('unsupported_context',0))
        r["all_trace_rows"]=load(r['raw'])["rows"]
        r['pinned_personal_support']=spec['legacy_cells']
    gear={p.name:load(p) for p in sorted(d.glob("agility-*.json"))}
    app=load(last('market2-ledger-*.json'))
    v2=load(last('fresh-ledger-*.json'))
    weights=dict(damage=1,sta=.02)
    src=['original-recount.json','experiment-summary.json','experiment-opportunities.json','experiment-lock.json',
         'experiment-protocol.json','experiment-heroes.json','experiment-development.json','experiment-final.json',
         'attribution-original.json','attribution-v1-final.json','attribution-new.json','forward-veto.json',
         'experiment_summary.py','experiment_lessons.py','experiment_fights.py','veto_check.py','trace_jobs.py',
         'experiment-pilot-full.json','experiment-pilot-short.json','experiment-gear.json']
    report=dict(schema="stage3_1_learning_evidence_v1",date="2026-12-19",status=experiment['added_value'],
        scope="Тест на відкладеній вибірці. Застосована політика, неприйнятий кандидат і попередня версія розділені. Кожна кімната рахується один раз.",
        baseline_drill=old,original_duels=proof,original_correspondence=all_repeats,
        historical_note="Сесії 1–3 не перераховано як нові бої. Два свідчення в оригінальних лічильниках, три реконструкції. Для кожної спроби — окремий прогін з незмінним префіксом та випадковим значенням до рішення. Повні події і фінал звірено із записом БД, без перенесення секретів чи повторного підпису.",
        pilot=dict(short=load("experiment-pilot-short.json"),full=load("experiment-pilot-full.json")),
        split="Generated sequentially without selection: 0–3 pilot, 4–9 development, indices 10–16 students, 17–23 opponents. 96 train, 32 select, 192 promotion per student. All decisions frozen before unseen duels.",
        study=experiment,closed_full_fight_traces=obs,gear=dict(database=gear,controlled=load('experiment-gear.json')),
        formulas=dict(score="outgoing minus incoming minus 0.02 times STA spent specifically for active dodge",drill="damage(control)-damage(candidate) - 0.02 * (extra defensive STA)",
           windows="start <= contact < start+2; entry 10, cost 6, learner reserve 12, cooldown 12; reaction 3→2 across AGI+VIS 19→20",
           credit="must change a corresponding ordinary hit to an active avoidance on same pre-choice RNG draw; natural misses, passive DODGEs, late or unresolved traces do not count",
           intervals="Two-way clustered bootstrap with seed 311219. Draw students and opponents with replacement separately, each weighted room receives product of frequencies. Drop empty replicates. 2500 draws. Paired 2.5/97.5% quantiles. All enrolled incl. rejections; no promoted-only inference when n=0.",
           units=weights,empty_rate=None),
        post_study_scope="No refitting. New signed matches may only restrict an old approved v1 by personal timing support from its training prefix. The gate cannot add an action and is not included in the frozen comparison. Original signed v1 retains its old behavior. Ordinary games do not promote policies.",
        safety_control=load("forward-veto.json"),actual_new_duels=active,unsupported_decisions=exposures,
        live_reports=dict(fresh=v2,approved_fixture=app),source_file_hashes={p:sha(p) for p in src})
    path=d/'learning_evidence.json'
    path.write_text(json.dumps(report,ensure_ascii=False,separators=(',',':'),allow_nan=False),encoding='utf8')
    print(path.name,path.stat().st_size,"fights",len(obs),"support vetoes",exposures)

if __name__=="__main__":
    assemble_learning()
base=load("baseline.json")
previous={p:sha(prev/p)==h for p,h in base['stage3_evidence'].items()}
assert all(previous.values()) and not base["drift"]
assert sha(d.parent/"stage2-20261218"/"paired.json")=="8529f62654c48d4eb94e15385b41960cef7111297a8344630285d6be1edf6641"
changes=load("changes.json")
assert all((sha(root/k) if v["after"] else None)==v["after"] for k,v in changes["paths"].items())
assert not changes['manifest']['missing_runtime']
tests=series()
godot=[]
for p in sorted(d.glob("lessons-*/RESULT.json"),key=lambda p:p.stat().st_mtime):
    item=load(p)
    g={k:item.get(k) for k in ("mode","action","size","exit","passed","checks","errors","failures","provider","captures","observed","command")}
    g['log']=p.relative_to(d).as_posix()
    g['warnings']=[l[:300] for file in ("stdout.log","godot.log") if (p.parent/file).exists() for l in read(p.parent/file).splitlines() if 'WARNING:' in l][:8]
    godot.append(g)
for mode in ('contract','layout','render'):
    for size in (['1366x768','1920x1080'] if mode in ('layout','render') else ['1366x768']):
        assert [x for x in godot if x['mode']==mode and x['size']==size][-1]['passed']
history=load('history-index.json')
scc=[]
for p in sorted(d.glob("*-scc-*.json")):
    r=load(p)
    r['log']=p.name
    r['command']='scc.py '+' '.join(r['argv'])
    scc.append(r)
ledgers={p:load(p) for p in sorted(x.name for x in d.glob('*-ledger-*.json'))}
proof=load('learning_evidence.json')
initial=complete('fresh-live-new_account-*.json')[-1]
restart=complete('fresh-live-reload-*.json')[-1]
persisted=load(last('fresh-ledger-*.json'))
comparisons=[]
assert initial["database"]==persisted["database"]==restart["database"]
assert initial["passed"] and restart["passed"] and initial["session"]["report"]==restart["report"]
assert initial["progress"]==restart["progress"] and restart["artifact"]==[[1,persisted["approved"],persisted["policy"]]]
for r in (initial,restart):
    screen=Path(next(probe["result"] for probe in r["probes"] if probe["action"]=="report"))
    raw=load(screen)
    obs=raw["observed"]
    assert raw['passed'] and obs['id']==initial['session']['id']
    assert obs['progress']==initial['progress'] and obs["before"]==restart["report"]["before"]
    assert obs["comparison"]==restart["report"]["after"] and obs["promoted"]==persisted["approved"]
    comparisons.append(dict(after_restart=(r is restart),report=screen.as_posix(),
        quota=obs["quota"],approval=obs["promoted"],checks=raw['checks'],verified=True))
rel=last('reconciliation-*.json')
rec=load(rel)
state=load("final-service-state.json")
assert not state['test_pid_file_exists'] and not any(state['listener_pids'][p] for p in ('52783','52867'))
assert all(v["revision"]=="0062_dodge_lesson" for v in rec.values())
dbchecks=sum(len(v["views"]) for v in rec.values())
violations=sum(sum(v['views'].values()) for v in rec.values())
assert not violations
for label,v in rec.items():
    for metric,count in v["outstanding"].items():
        if metric=="practice_claims" and label=="final":
            assert count==len(v["stage1_control"]["raw_claims"])==1 and not v["lesson_states"]
        else:
            assert count==0,(label,metric,count)
q=load("queue-index.json")
old=load(prev/'verification.json')
def receipt_paths():
    for pat in ('*.json','*.log','*.py','*.sha256','*/RESULT.json','*/*.png'):
        for p in sorted(d.glob(pat)):
            if p.name not in ('verification.json',):
                yield p.relative_to(d).as_posix()
evidence={p:sha(p) for p in receipt_paths()}
environment=dict(platform=platform.platform(),cpu=platform.processor(),machine=platform.machine(),
    threads=os.cpu_count(),workspace=str(root),python=sys.executable,version=sys.version,
    versions={k:version(k) for k in ("fastapi","sqlalchemy","psycopg2-binary","asyncpg","pytest","alembic")},
    database=dict(server="PostgreSQL 15.18",host="127.0.0.1",port=52783,verified_marker="7718713905942285576",
        api="http://127.0.0.1:52867",head="0062_dodge_lesson",migrations_changed=False,
        excludes=["operator database","hero_manager","Stage 1 and 2 databases","outside services"],
        source="Read-only historical extraction plus TEMPLATE of the exact preceding marked Stage 3 learner fixture for a separate, uniquely named test database. Source checked before/after. No writes on retained accounts."),
    godot="4.5 stable x64 Windows; scripted input; controlled GL/offscreen vs authenticated loopback vs headless separated",
    deployment="NOT RUN",physical_mouse="NOT RUN",flags_live=dict(ARENA_TRAINING_ENABLED=False,ARENA_LEARNED_DODGE_ENABLED=False))
commands=dict(cwd=str(root),prefix=r".codex-venv\Scripts\python.exe -B -X utf8 artifacts/stage3_1-20261219-1805/",
    note="QA invocation inventory, not instructions to recreate or reset retained databases. Each test child cwd=Server; pg.py test verifies the marker, role, cluster and revision then pytest truncates its own fixture. Test subprocess limits are not runtime timeouts.",
    cluster=[r".codex-venv\Scripts\python.exe -B -X utf8 Server\tests\manual_control_startup_pg15.py "+op for op in ("state","start","stop")],
    create=["pg.py "+label+" create" for label in sorted(rec) if label!='market2']+["clone_approved.py"],
    measurements=["original.py","jobs.py original","cohort.py cohort","trace_jobs.py original","trace_jobs.py original --current","trace_jobs.py original --output original-repeat","trace_jobs.py original --current --output v1-final","experiment_pilot.py","experiment_freeze.py","experiment_fights.py development","experiment_lessons.py","experiment_fights.py final","experiment_summary.py","experiment_tests.py","queue_freeze.py","queue_index.py","veto_check.py","jobs.py new","trace_jobs.py new --hero 1 --aba"],
    godot=["lessons.py contract","lessons.py layout","lessons.py render"]+["history.py "+k for k in sorted(set(r['replay_scope'] for r in history['runs']))]+["history.py index"],
    live=[r['command'] for r in scc],final=["inventory.py","ledger_audit.py fresh","ledger_audit.py market2","reconcile.py","endstate.py","receipts.py","check_delivery.py"])
result=dict(schema="stage3_1_verification_v1",environment=environment,commands=commands,
    preflight=dict(head=base["git_head"],file_hashes=len(base["source_sha256"]),dirty_paths=len(base['dirty']),stage3_count=len(base["stage3"]),prior_drift=base["drift"],stage3_evidence_intact=len(previous),prior_paths=base["stage3"],external_search=load('fixture-search.json')),
    files=dict(inventory=changes["manifest"],counts=changes['counts'],checks_complete=True),
    test_series=tests,offline_logs={p.name:read(p)[-990:] for p in d.glob("*tests-*.log")},
    exceptions_and_retries=[
     "First clean START prepared all 63 revisions with a full automatic SQL backup. The test harness expected no backup on blank DB and stopped at that assertion after the controller reached READY; the next START on the same database independently verified HTTP and idempotent restart. No setting, DB or runtime timeout changed.",
     "Unknown pytest timeout options and legacy UTC deprecation warnings are counted in their own logs. The original matrix test is intentionally unchanged. No historical input was substituted.",
     "An early queue run preceded the lesson_protocol integration. One incomplete measurement assumed a technical cancellation had no result receipt. It has a canonical receipt with no XP. Separate attempts are preserved; timing limits unchanged.",
     "Consent fixtures now finish only their own linkages through the real bridge. The 46-case sequence is the same set in reversed module/case order, not two independent efficacy samples.",
     "Different DBs do not imply isolated CPU. The series includes wall intervals and concurrency. The seven-hero offline study overlapped regression/recovery and part of direct timing, not the native campaign. Only complete predeclared groups used for gates.",
     "Direct scheduler and mode pressure controls stop after a real START. These are not reward tests. Native dispatcher and later SCC matches are separate completed groups. Two cases per condition do not support p95/p99.",
     "Input export uses read-only SQL. ASCII canonical encoding is required for the pinned execution checksum, UTF-8 for replay. One initial verification stopped at this encoding mismatch; only the reader was corrected. No HMAC key or signature was exported.",
     "Signed legacy jobs are read historically without re-admission. New legacy policy veto is a prospective safety rule, not a change to the frozen evaluation or a second set of holdout data."],
    prior_latency=[v for k,v in old["worker"].items() if k.startswith("worker-mixed-")],
    queue=q,scc=scc,cloned_fixture=load("market2.owned.json"),live_sql=ledgers,
    client_server_comparisons=comparisons,authenticated={p.name:load(p) for p in sorted(d.glob("*live-*.json"))},
    playback=history,prior_playback=load(prev/'history-index.json'),godot=godot,
    reconciliation=dict(file=rel,databases=rec,checks=dbchecks,violations=violations),cleanup=state,
    evidence_sha256=evidence)
save('verification.json',result)
print("DB checks",dbchecks,"violations",violations,"Godot",len(godot),"test logs",len(tests),"preserved",len(previous))
