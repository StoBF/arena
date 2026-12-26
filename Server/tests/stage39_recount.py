"""Independent data readback / seal. No imports of the learner or game."""
import time
START=time.perf_counter()
from collections import Counter
import datetime as dt
import hashlib
import json
from pathlib import Path
import os
import subprocess
import sys
import traceback

from tests.stage3_4b_study import locked
from tests import stage39_verify as independent
from tests import stage39_oldcheck

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"artifacts/stage3_9-20261220-2020"
E,V,R,C=(OUT/f for f in ("learning_evidence.json","verification.json","REPORT_UK.md","changes.json"))
PIN="c0d8de1ed0002c22f2445868ac268f2ecc79babe44781b278650dcba3176a8e6"
INITIAL="a59d4a334e7e3ca558a1f18fae6b94bc970038597bce45359b9f49766505fc94"


def read(q):
    return json.loads(q.read_bytes())


def sha(q):
    with q.open("rb")as f:return hashlib.file_digest(f,"sha256").hexdigest()


def encode(x):
    return json.dumps(x,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()


def digest(x):
    return hashlib.sha256(encode(x)).hexdigest()


def pinned(e):
    assert sha(C)==INITIAL==e["protocol"]["initial_sha256"]
    before=read(C)["initial"]
    assert len(before["protected"])==735 and digest(before["protected"])==e["protocol"]["protected_sha256"]
    assert all(sha(ROOT/k)==h for k,h in before["protected"].items())
    assert all(sha(ROOT/k)==h for k,h in e["protocol"]["source_pins"].items())
    for item in e["audit"]["source"].values():
        folder=ROOT/"artifacts"/item["directory"]
        assert all(sha(folder/f)==h for f,h in item["files"].items())
        x=read(folder/"verification.json")
        assert digest(dict(x,verification_sha256=None))==x["verification_sha256"]
    return before


def raw_checks(e):
    checks=Counter()
    for r in e["records"]:
        if r["status"]!="complete":continue
        for label,b in r["arms"].items():
            events=b["raw_events"]
            assert len(events)==b["event_count"] and digest(events)==b["events"]
            assert all(i==x["seq"]for i,x in enumerate(events))
            for a in b["attacks"]:
                start=events[a[0]]
                assert start["event_type"]=="ATTACK_START" and start["tick"]==a[1]
                assert start["actor_combatant_id"]==a[3] and start["payload"]["attack_variant"]==a[5]
                if a[13] is not None:
                    result=events[a[13]]
                    assert result["seq"]>a[0] and result["tick"]==a[6]
                    if result["event_type"] in ("DAMAGE","DODGE","MISS"):
                        assert result["payload"]["amount"]==a[8] and result["actor_combatant_id"]==a[3]
                    else:assert a[8]==0 and result["event_type"] in ("PARRY","ATTACK_CANCELLED")
                    checks["resolved"]+=1
                else:checks["unresolved"]+=1
            for seq,t,who,reason,delta,before,after,offered in b["flow"]:
                x=events[seq]
                assert x["tick"]==t and x["actor_combatant_id"]==who and x["payload"]["reason"]==reason
                assert x["event_type"] in ("STAMINA_SPENT","STAMINA_RESTORED")
                assert abs(after-before-delta)<1e-8 and round(abs(delta),3)==x["payload"]["amount"]
                checks["debit_or_credit"]+=1
            checks["events"]+=len(events)
            checks["physical"]+=1
            w=b["focal"]
            if not w:continue
            checks["focal_prefix"]+=1
            edge=w["prefix_length"]
            assert digest(events[:edge])==w["prefix"]
            flows=[q for q in b["flow"]if q[0]<edge and q[2]==r["own"]]
            res=r["resources"]
            assert abs(res["starting"]+sum(x[4]for x in flows)-w["sta"])<1e-6
            assert abs(sum(res["debits"].values())+sum(min(0,x[4])for x in flows))<1e-6
            assert abs(res["restored"]-sum(max(0,x[4])for x in flows))<1e-6
            assert abs(res["clipped"]-sum(z[-1] for z in b["clipping"]if z[1]==r["own"] and z[0]<=w["tick"]))<1e-6
            assert r["source"]["seq"]==w["own_result"] and r["incoming"]["seq"]==w["incoming_result"]
            assert all(s in b["resolutions"]for s in (r["source"],r["incoming"]))
            assert r["source"]["result_seq"]<edge and r["incoming"]["result_seq"]<edge
            if r["source"]["tick"]==w["tick"]:checks["same_tick_own"]+=1
            if r["incoming"]["tick"]==w["tick"]:checks["same_tick_incoming"]+=1
    return dict(checks)


def comparisons(e,result):
    checked=Counter()
    for k,data in e.get("summary",{}).items():
        if not data:continue
        other=result["groups"][k]
        assert data["n"]==other["n"]
        for cut,cs in data["contrasts"].items():
            for pair,x in cs.items():
                chk=other["contrasts"][cut][pair]
                for field in ("total","mean","safety","lost_wins","relative_duration"):
                    assert x[field]==chk[field],(k,cut,pair,field)
                assert len(x["disagreements"])==chk["disagreement_n"]
                for key,val in x["means"].items():
                    if key in chk["means"]:assert chk["means"][key]==val,(k,cut,pair,key)
                checked[k]+=1
            for arm,x in data["totals"][cut].items():
                chk=other["totals"][cut][arm]
                if x is None:assert chk is None;continue
                for field,val in x.items():
                    if field in chk:assert val==chk[field],(k,cut,arm,field)
    return dict(checked)


def verify_cost(e,v):
    a=v["attempts"]
    end=v["including_cleanup"]
    assert v["at_freeze"]["short"]==v["at_freeze"]["full"]==0 and v["frozen"]<=v["first_call"]
    assert all(x["status"]=="ok" for x in a)
    assert Counter(row["kind"]for row in a)==Counter({k:end[k]for k in ("short","full")})
    data={(x["id"],x["label"]):x for x in a if x["phase"] in ("practice","assessment","full")}
    assert len(data)==sum(len(r["arms"])for r in e["records"])
    for r in e["records"]:
        for label,b in r["arms"].items():
            q=data[r["id"],label]
            assert q["events"]==b["events"] and q["elapsed_ticks"]==len(b["timeline"])
    stamps=e["control_stamps"]
    assert stamps["N"]==stamps["restore"]==stamps["bare"]==stamps["same"]==e["protocol"]["calibration"]["prior"]
    assert all(x is None or stamps["N"][k]==x for k,x in stamps["plain"].items())
    assert stamps["A"]["events"]!=stamps["B"]["events"]
    if e.get("reload"):
        assert e["reload"]["checks"]==e["in_memory"] and e["reload"]["boundary"]==e["boundary"]
        assert v["processes"][0]["pid"]!=v["processes"][1]["pid"]
        for q in e["in_memory"].values():assert q["stamp"]==stamps[q["ref"]]
        assert v["model_after"]==v["model_hashes"]==e["model_after"]
    else:
        assert not e["practice_gate"]["proceed"] and len(v["processes"])==1
    assert len(a)==len(data)+(11 if e.get("reload") else 7)
    return {phase:dict(n=len(rows),actions=Counter(x["label"]for x in rows),ticks=sum(x["elapsed_ticks"]for x in rows),
               cpu_calls_s=sum(x["cpu_s"] for x in rows),wall_calls_s=sum(x["wall_s"] for x in rows))
            for phase in ("controls","practice","before_reload","after_reload","assessment","full")
            for rows in [[x for x in a if x["phase"]==phase]]}


def diagnostics(e):
    def group(rows):
        opportunities=[r for r in rows if r["tick"] is not None]
        valid=[r for r in rows if r["sample"]]
        ticks=sum(len(b["timeline"])for r in rows for b in r["arms"].values())
        prior=Counter()
        for r in opportunities:
            for k,val in r["resources"]["debits"].items():prior[k]+=val
            for k in ("starting","observed","restored","clipped"):prior[k]+=r["resources"][k]
        values=[r["sample"]["delta_cp"] for r in valid]
        result=dict(rooms=len(rows),pairs=len(valid),attempts=sum(len(r["arms"])for r in rows),
            opportunities=len(opportunities),unknown=len(opportunities)-len(valid),ticks=ticks,seconds=ticks/10,
            prior_STA={k:round(x,8)for k,x in prior.items()},
            failures=Counter(r["excluded"]for r in rows if r["excluded"]),channels=Counter(r["feedback_reason"]for r in opportunities),
            observed=Counter(r["feedback"] or "unknown" for r in opportunities),labels_cp=sum(values),
            positive=sum(x>0 for x in values),negative=sum(x<0 for x in values),tie=values.count(0),
            fee_gap=round(sum(r["resources"]["capacity"]-r["resources"]["observed"] for r in opportunities),8),
            outcomes={})
        for label in "AB":
            vals=[r["outcomes"][label]["24"] for r in valid]
            result["outcomes"][label]={k:round(sum(x[k] for x in vals),8) for k in (
                "outgoing","incoming","score","hp_dealt","hp_lost","starts","spent","regen","dodge_sta","denied",
                "blocks","perfect","counters","guards","interrupted","unresolved_starts","displaced","false_reactions","stalls")}
        assert abs(100*(result["outcomes"]["A"]["score"]-result["outcomes"]["B"]["score"])-sum(values))<1e-6
        if valid:
            largest=max(valid,key=lambda r:abs(r["sample"]["delta_cp"]))
            cp=largest["sample"]["delta_cp"]
            result["strongest"]=dict(id=largest["id"],delta=cp/100,sum_excluding=(sum(values)-cp)/100)
        return result
    rows=[r for r in e["records"]if r["group"]=="practice" and r["status"]=="complete"]
    result=dict(all=group(rows))
    for k in ("learner","opponent","feedback","energy","band"):
        result[k]={label:group([r for r in rows if str(r[k])==label])for label in sorted({str(r[k])for r in rows})}
    result["energy_by_feedback"]={k:dict(Counter(r["feedback"] or "unknown" for r in rows if r["energy"]==k))
              for k in ("below_60","60_to_80","at_least_80")}
    return result


def verify():
    import psutil
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    v=read(V)
    assert v["state"] in ("practice_stop","complete","partial") and not v["errors"]
    old_attempts=v.setdefault("reader_runs",[])
    started=dt.datetime.now(dt.timezone.utc)
    try:
        with locked(v["locks"][0]),locked(v["locks"][1]):
            assert sha(E)==v["measured_sha256"]
            e=read(E)
            pinned(e)
            assert v["protocol_sha256"]==digest(e["protocol"])==e["protocol_sha256"]==PIN
            head={k:e[k] for k in ("schema","protocol","protocol_sha256","audit")}
            assert hashlib.sha256(encode(head)[:-1]+b',"records":[]}').hexdigest()==v["header_sha256"]
            assert digest(e["audit"])==e["protocol"]["audit_sha256"]
            assert stage39_oldcheck.verify(e["audit"])==v["history"]
            result=independent.verify(e)
            assert result["tables"]==e["models"] and result["sign_stability"]==e["stability"]
            assert result["model_hashes"]==v["model_hashes"]==e["freeze_model"]["hashes"]
            assert not any(k.startswith("app.") or k.startswith("tests.stage39_model") for k in sys.modules)
            print("READER",result["checked"],result["practice"],flush=True)
            checks=raw_checks(e)
            prices=verify_cost(e,v)
            d=diagnostics(e)
            assert d["all"]["pairs"]==result["practice"]["pairs"]
            v.update(independent=result,independent_sha256=digest(result),practice_audit=d,
                checksums=checks,comparisons_recomputed=comparisons(e,result),execution_accounting=prices,
                no_engine_or_model_imports=True)
            print("RAW",checks,prices,flush=True)
            print("PRACTICE",d["all"],flush=True)
        old_attempts.append(dict(ok=True,pid=os.getpid(),start=started.isoformat(),cpu_s=time.process_time(),
            elapsed_s=time.perf_counter()-START,simulations=0))
    except Exception:
        old_attempts.append(dict(ok=False,pid=os.getpid(),start=started.isoformat(),cpu_s=time.process_time(),
            elapsed_s=time.perf_counter()-START,error=traceback.format_exc(),simulations=0))
        raise
    finally:
        prior=v["including_cleanup"]
        elapsed=prior["wall_s"]+(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(v["finished"])).total_seconds()
        v["with_recount"]=dict(prior,cpu_s=prior["cpu_s"]+sum(x["cpu_s"] for x in old_attempts),wall_s=elapsed)
        V.write_bytes(encode(v))
        print("COST",v["with_recount"])
    assert all(v["with_recount"][k]<=v["limits"][k]for k in v["with_recount"])


def git(*args):
    return subprocess.run(["git","--no-optional-locks",*args],cwd=ROOT,capture_output=True,check=True).stdout


def diff_scope(before,added):
    raw=git("status","--porcelain=v1","-z","--untracked-files=all")
    rows=raw.decode("utf8","replace").strip("\0").split("\0")
    prefix=OUT.relative_to(ROOT).as_posix()+"/"
    originals=[x for x in rows if not x[3:].startswith(prefix) and x[3:] not in added]
    current=hashlib.sha256(("\0".join(originals)+"\0").encode()).hexdigest()
    changes=read(OLD8/"changes.json")["added_offline"]
    statuses=before["status"]["stage38"]
    assert {x[3:]for x in statuses}==set(changes) and all(x.startswith("?? ")for x in statuses)
    assert not before["old_diff_scope"]
    assert all(before["protected"][k]==h["after"]for k,h in changes.items())
    # Porcelain -z emits a second path after a rename. Count entries, not NUL fields.
    positions=before["status"]["tracked"]
    tracked=[]
    it=iter(positions)
    for record in it:
        entry=dict(status=record[:2],path=record[3:])
        if "R" in record[:2] or "C" in record[:2]:entry["from"]=next(it)
        tracked.append(entry)
    before_status=before["status"]
    index=hashlib.sha256(git("ls-files","-s","-z")).hexdigest()
    return dict(preexisting_status_hash_after=current,preexisting_status_equal=current==before_status["digest"],
        head_after=git("rev-parse","HEAD").decode().strip(),index_after=index,index_equal=index==before["index"],
        prior_tracked=tracked,tracked_n=len(tracked),untracked_n=before_status["by_status"]["??"],
        logical_entries=len(tracked)+before_status["by_status"]["??"],porcelain_nul_fields=before_status["n"],
        renames=sum("from" in x for x in tracked),stage38_manifest=changes,stage38_untracked=statuses,
        stage38_reconciliation="10/10 present, byte hashes match; all untracked at entry. git diff HEAD does not include them. No assertion about a separate UI diff.",
        caveat="Preexisting status digest excludes only this run; -z NUL stream includes rename sources. The original by_status/by_top are raw field counts. No read or cleanup of inaccessible pytest-of-Dell.")


OLD8=ROOT/"artifacts/stage3_8-20261220-1931"


def seal():
    v=read(V)
    assert v["reader_runs"][-1]["ok"] and digest(v["independent"])==v["independent_sha256"]
    assert R.stat().st_size>1000 and sha(E)==v["measured_sha256"]
    e=read(E)
    before=pinned(e)
    added={k:dict(before=None,after=h,phase="freeze")for k,h in e["protocol"]["source_pins"].items()}
    added[Path(__file__).resolve().relative_to(ROOT).as_posix()]=dict(before=None,after=sha(Path(__file__)),phase="readback")
    assert set(added)=={x.relative_to(ROOT).as_posix() for x in (ROOT/"Server/tests").glob("*stage39_*.py")}
    scope=diff_scope(before,added)
    changes=dict(initial=before,initial_file_sha256=INITIAL,git_reconciliation=scope,
        scope="New Stage 3.9 offline tests and these four files. No edits to prior evidence or existing source.",
        run=OUT.name,protocol_sha256=PIN,original={k:x["files"]for k,x in e["audit"]["source"].items()},
        protected={k:dict(before=h,after=h) for k,h in before["protected"].items()},
        protected_sha256=digest(before["protected"]),historical_scc_drift_not_ours=read(OLD8/"changes.json")["historical_scc_drift_not_ours"],
        added_offline=added,preserved=e["protocol"]["rules"],production_edits=[],db_operations=0,services_started=0,
        temporary=[],artifacts=[f.relative_to(ROOT).as_posix()for f in (E,V,C,R)],
        rollback="Check hashes and remove only the listed Stage 3.9 files and results. No migration, player or model rollback. Do not reset the existing worktree.")
    C.write_bytes(encode(changes))
    commands=[r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage39_study train"]
    if len(v["processes"])==2:commands.append(r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage39_study evaluate")
    commands.extend([r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage39_recount verify",
                     r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage39_recount seal"])
    v.update(commands_from_Server=commands,
        standalone_reader=r"..\.codex-venv\Scripts\python.exe -B -X utf8 tests/stage39_verify.py ../artifacts/stage3_9-20261220-2020/learning_evidence.json",
        test_command="Within train after offline(): unittest.defaultTestLoader.loadTestsFromNames(sorted('tests.'+t.stem for t in Path('tests').glob('test_stage39_*.py'))), also synthetic preflight.",
        budget_scope="Includes 21.015625 CPU and conservative 90 wall seconds for data-only preflight, all kernel attempts/controls, tests in study, cleanup and independent reader runs. Idle authoring, source review and report formatting are not simulator work.",
        seeds=[dict(id=s["id"],phase=s["group"],band=s["band"],seed=s["seed"],battle=s["battle"])for s in e["protocol"]["inputs"]],
        files={q.name:sha(q)for q in (E,C,R)},protected_after=changes["protected_sha256"],protected_count=len(before["protected"]),
        verification_sha256=None,self_hash_rule="Canonical sorted compact UTF-8 with verification_sha256 set to null")
    v["verification_sha256"]=digest(v)
    V.write_bytes(encode(v))
    check=read(V)
    check["verification_sha256"]=None
    assert digest(check)==v["verification_sha256"] and all(sha(OUT/k)==h for k,h in check["files"].items())
    assert sorted(f.name for f in OUT.iterdir())==sorted(["verification.json",*v["files"]])
    print("SEALED",v["protected_count"],len(added),sha(V),v["files"],scope["preexisting_status_equal"],scope["index_equal"],scope["logical_entries"])


def reconcile():
    """Reconcile the status-only difference seen during the original seal.

    Only the Git path list is used; no PostgreSQL files are opened here.
    """
    assert sha(C)=="8778bb6ca5f5aafc3d6919734d391654ecd8eb978b3198d74c4ef6c6b9b2752e"
    assert sha(V)=="dd45460247a9ff98ebdca33ffed9b1ae1aa4604ba60a4b564ec621c3903fe534"
    c,v=read(C),read(V)
    assert digest(dict(v,verification_sha256=None))==v["verification_sha256"]
    assert sha(E)==v["files"][E.name] and digest({"initial":c["initial"]})==INITIAL
    before=c["initial"]
    scope=c["git_reconciliation"]
    assert scope["index_equal"] and not scope["preexisting_status_equal"]
    original=before["status"]
    raw=git("status","--porcelain=v1","-z","--untracked-files=all")
    rows=raw.decode("utf8","replace").strip("\0").split("\0")
    prefix=OUT.relative_to(ROOT).as_posix()+"/"
    rest=[x for x in rows if x[3:] not in c["added_offline"] and not x[3:].startswith(prefix)]
    extra="?? .codex-tools/postgresql15/data/log/postgresql-2026-12-20_000000.log"
    def fingerprint(items):
        return hashlib.sha256(("\0".join(items)+"\0").encode()).hexdigest()
    assert rest.count(extra)==1
    assert fingerprint(rest)==scope["preexisting_status_hash_after"]
    assert fingerprint([x for x in rest if x!=extra])==original["digest"]
    assert [x for x in rest if not x.startswith("??")]==original["tracked"]
    assert all(sha(ROOT/k)==h for k,h in before["protected"].items())
    scope.update(unrelated_untracked_delta=[extra],without_that_entry_equal=True,tracked_status_unchanged=True,
        note="Removing only this Git status entry from the comparison restores the exact original path/status digest. No claim about its writer. No DB operation or log cleanup.")
    source=Path(__file__).resolve().relative_to(ROOT).as_posix()
    c["added_offline"][source]["after"]=sha(ROOT/source)
    assert all(sha(ROOT/k)==x["after"]for k,x in c["added_offline"].items())
    C.write_bytes(encode(c))
    v["commands_from_Server"].append(r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage39_recount reconcile")
    v["reconciliation"]=dict(unrelated_paths=1,tracked_status_equal=True,index_equal=True,additional_simulations=0)
    v.update(files={q.name:sha(q)for q in (E,C,R)},verification_sha256=None)
    v["verification_sha256"]=digest(v)
    V.write_bytes(encode(v))
    assert digest(dict(read(V),verification_sha256=None))==v["verification_sha256"]
    assert all(sha(OUT/k)==h for k,h in read(V)["files"].items())
    print("Reconciled one external status entry. All generated and protected hashes verified.",sha(V))


if __name__=="__main__":
    assert __debug__ and sys.dont_write_bytecode
    {"verify":verify,"seal":seal,"reconcile":reconcile}[sys.argv[1]]()
