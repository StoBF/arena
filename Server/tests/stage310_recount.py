"""Independent export reconciliation. Standard library and independent readers only."""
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
from tests import stage310_verify as reader
from tests import stage310_address as tape

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"artifacts/stage3_10-20261220-2117"
OLD=ROOT/"artifacts/stage3_9-20261220-2020"
E,V,R,C=(OUT/f for f in ("learning_evidence.json","verification.json","REPORT_UK.md","changes.json"))
PIN="8c438f5d956ab1e4e0e42c23b0b1320505905e9569ccaa6e0f30e9289d2f52d7"
INITIAL="f9c5ef4b18962aa9518bae78d7164a6eb24ff0c16f2faca2baacb1561977cdcb"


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
    assert len(before["protected"])==747 and digest(before["protected"])==e["protocol"]["protected_sha256"]
    assert all(sha(ROOT/k)==h for k,h in before["protected"].items())
    for plan in (e["protocol"],e["control_amendment"]):
        for k,h in plan["source_pins"].items():
            if k=="Server/tests/stage310_continue.py":
                data=(ROOT/k).read_bytes()
                assert data.count(b"process_wall_s=time.perf_counter()-initial.START")==1
                original=data.replace(b"process_wall_s=time.perf_counter()-initial.START",b"process_wall_s=time.perf_counter()-START")
                assert hashlib.sha256(original).hexdigest()==h
            else:assert sha(ROOT/k)==h
    source=e["audit"]["source"]
    assert all(sha(OLD/f)==h for f,h in source["files"].items())
    v=read(OLD/"verification.json")
    assert digest(dict(v,verification_sha256=None))==v["verification_sha256"]
    return before


def provenance(e,v):
    assert digest(e["protocol"])==v["protocol_sha256"]==e["protocol_sha256"]==PIN
    assert digest(e["audit"])==e["protocol"]["audit_sha256"]
    assert digest(e["controls"])==v["controls_sha256"] and digest(e["control_amendment"])==v["amendment_sha256"]
    assert digest(e["protocol"]["schedule"])==v["schedule_sha256"]
    assert v["at_freeze"]["short"]==v["at_freeze"]["full"]==0 and v["frozen"]<=v["first_call"]
    original={k:e[k] for k in ("schema","protocol","protocol_sha256","audit")}
    assert digest(dict(original,records=[]))==v["original_header"]
    am=e["control_amendment"]
    stopped=v["prior_stop"]
    assert digest(stopped)==am["original_ledger"]
    assert len(stopped["attempts"])==am["simulations_before"]==5
    assert v["attempts"][:5]==stopped["attempts"]
    previous={k:e["controls"]["pending"]["K:001"][k]for k in ("plain","bare","native","identity","same")}
    prev_head=dict(original,records=[],controls=dict(pending={"K:001":previous},archived={}))
    assert digest(prev_head)==am["original_control_checkpoint"]
    assert digest(dict(prev_head,control_amendment=am))==v["resumed_header"]
    with E.open("rb")as f:
        assert hashlib.sha256(f.read(v["header_size"])+b"]}").hexdigest()==v["verified_header"]
    if e.get("choices"):
        assert v["choices_sha256"]==digest(e["choices"])==e["choices_sha256"]
        assert v["decision_at"]<=v["confirmation_opened"] and v["decision_seal"]==e["seal"]
        old_tail={k:e[k]for k in ("choices","choices_sha256","seal")}
        with E.open("rb")as f:
            h=hashlib.sha256(f.read(v["discovery_offset"]))
        h.update(b"],"+encode(old_tail)[1:])
        assert h.hexdigest()==v["discovery_checkpoint"]
        folded=[]
        for r in e["records"]:
            if r["split"]!="discovery":continue
            folded.append(dict(id=r["id"],state=r["state"],label=r["label"],split=r["split"],
                delta=r["delta"],cuts=r["cuts"],wins={k:b["win"]for k,b in r["arms"].items()}))
        assert digest(folded)==e["seal"]["discovery_sha256"]
        assert [x["id"]for x in folded]==e["seal"]["discovery_ids"]
        assert v["decision_cost"]["short"]==96+180
    assert len(v["attempts"])==96+2*len(e["records"])
    assert all(a["status"]=="ok" for a in v["attempts"])
    assert all(a["limit"]<=144 for a in v["attempts"])
    assert v["including_cleanup"]["short"]==len(v["attempts"]) and v["including_cleanup"]["full"]==0
    return dict(preflight_failures=2,stopped_after_controls=5,modified_before_amendment=0,
        original_header_verified=True,unchanged_schedule=True,prior_ledger_verified=True,
        discovery_checkpoint_verified=bool(e.get("choices")),same_cumulative_ledger=True)


def controls(e):
    p=e["protocol"]
    results={}
    for s in p["probes"]:
        q=e["controls"]["pending"][s["id"]]
        pristine=q["bare"]["random"]["queries"]
        native=q["identity"]["random"]
        observed=native["queries"]
        omitted=q["lookup_audit"]["duplicate_indices"]
        for k in omitted:
            assert observed[k][4]<k and observed[k][:4]==observed[observed[k][4]][:4]
            assert observed[k][1].endswith(("|parry","|defense"))
        assert [x[:4]for j,x in enumerate(observed)if j not in omitted]==[x[:4]for x in pristine]
        assert q["identity"]["stamp"]==q["bare"]["stamp"]==q["native"]["stamp"]==q["restore"]["stamp"]==q["same"]["stamp"]
        assert q["same"]["random"]==native
        for arm in "AB":
            assert q["x"+arm]==q["reverse"+arm]
            assert q["x"+arm]["random"]["label"]==s["labels"][0]
            assert q["y"+arm]["random"]["label"]==s["labels"][1]
        qcounts=Counter()
        for name in ("bare","identity","same","xA","xB","yA","yB","reverseA","reverseB"):
            r=q[name]["random"]
            per=Counter()
            tape._tape(s,r,per)
            qcounts.update(per)
            if name=="bare":continue
            n=native["prefix_count"]
            assert r["prefix_count"]==n and r["queries"][:n]==observed[:n]
            assert r["boundary"]==native["boundary"]
        assert any(z["pending"]for z in native["boundary"]["actors"].values())
        for arm in "AB":
            left,right=(q[k+arm]["random"] for k in ("x","y"))
            def fresh(r):return {a:h for _,a,_,h,j in r["queries"]if j>=r["prefix_count"]}
            a,b=fresh(left),fresh(right)
            common=a.keys()&b.keys()
            assert len(common)==q["shared_fresh_changed"][arm]>0
            assert all(a[k]!=b[k]for k in common)
        results[s["id"]]=dict(addresses=dict(qcounts),lookups=q["lookup_audit"],switched=q["shared_fresh_changed"])
    for s in p["inputs"]:
        key=s["id"]
        fact=e["audit"]["pairs"][key]
        arc=e["controls"]["archived"][key]
        for arm in "AB":
            proof=arc[arm]
            assert proof["off"]==proof["identity"]
            assert proof["identity"]["stamp"]["events"]==proof["archived_events"]==fact[arm]["events"]
            assert proof["identity"]["stamp"]["terminal"]==proof["archived_terminal"]==fact[arm]["terminal"]
            tape._tape(s,proof["random"],Counter())
    return results


def raw_checks(e,v):
    counts=Counter()
    counts_by_split={k:Counter()for k in reader.HALVES}
    specs={s["id"]:s for s in e["protocol"]["inputs"]}
    calls={a["id"]:a for a in v["attempts"]}
    assert len(calls)==len(v["attempts"])
    for r in e["records"]:
        key=r["state"]
        spec=specs[key]
        source=e["audit"]["pairs"][key]
        arc=e["controls"]["archived"][key]["A"]["random"]
        signatures=[]
        for arm,b in r["arms"].items():
            events=b["raw_events"]
            assert b["events"]==calls[r["id"]+"/"+arm]["events"]
            assert len(events)==b["event_count"] and all(z["seq"]==j for j,z in enumerate(events))
            edge=source["prefix_length"]
            first=encode(events[:edge])
            assert hashlib.sha256(first).hexdigest()==b["focal"]["prefix"]==source["prefix"]
            all_events=hashlib.sha256(first[:-1])
            all_events.update(b","+encode(events[edge:])[1:])
            assert all_events.hexdigest()==b["events"]
            assert b["focal"]["actor_observation"]==source["actor_observation"]
            rand=b["random"]
            n=arc["prefix_count"]
            assert rand["boundary"]==arc["boundary"] and rand["prefix_count"]==n and rand["queries"][:n]==arc["queries"][:n]
            assert rand["mode"]=="sample" and rand["label"]==r["label"]
            checked=tape.check(spec,b)
            counts_by_split[r["split"]].update(checked)
            counts.update(checked)
            counts["physical"]+=1
            counts["events"]+=len(events)
            counts["prior_matches"]+=1
            signatures.append({raw:(eff,h) for _,raw,eff,h,_ in rand["queries"]})
            for a in b["attacks"]:
                event=events[a[0]]
                assert event["event_type"]=="ATTACK_START" and event["tick"]==a[1]
                assert event["actor_combatant_id"]==a[3] and event["target_ids"]==[a[4]]
                assert event["payload"]["attack_variant"]==a[5]
                if a[13]is None:continue
                end=events[a[13]]
                assert end["seq"]>a[0] and end["tick"]==a[6] and end["event_type"]==a[7]
                if a[7]in ("DAMAGE","DODGE","MISS"):
                    assert end["payload"]["amount"]==a[8] and end["actor_combatant_id"]==a[3]
                else:assert a[8]==0
            for seq,t,who,reason,delta,before,after,offered in b["flow"]:
                x=events[seq]
                assert x["tick"]==t and x["actor_combatant_id"]==who and x["payload"]["reason"]==reason
                assert x["event_type"]in ("STAMINA_SPENT","STAMINA_RESTORED")
                assert abs(after-before-delta)<1e-8 and round(abs(delta),3)==x["payload"]["amount"]
                counts["debit_or_credit"]+=1
        left,right=signatures
        common=left.keys()&right.keys()
        assert all(left[k]==right[k]for k in common)
        counts["pair_common_addresses"]+=len(common)
        counts["pair_unique_to_jab"]+=len(left.keys()-right.keys())
        counts["pair_unique_to_cross"]+=len(right.keys()-left.keys())
    return dict(counts),{k:dict(c)for k,c in counts_by_split.items()}


def agreement(e,ind):
    matches=0
    if not e.get("summary"):return 0
    assert e["gate"]==ind["gate"] and e["choices"]==ind["choices"]
    for part in reader.HALVES:
        a,b=e["summary"][part],ind[part]
        assert a["pairs"]==b["pairs"] and a["choices"]==b["counts"]
        for key,z in a["states"].items():
            for cut,x in z.items():
                y=b["states"][key]["cuts"][cut]
                assert all(x[k]==y[k]for k in ("values","mean","sd"))
                assert x["direct"]==y["direct_mean"]
        for cut,data in a["contrasts"].items():
            for name,x in data.items():
                y=b["contrasts"][cut][name]
                for k in ("mean","ci95","safety","lost_wins","added_wins","relative_duration","by_learner","by_opponent"):
                    assert x[k]==y[k],(part,cut,name,k,x[k],y[k])
                assert sorted(x["disagreements"])==sorted(y["disagreements"])
                for k,val in x["means"].items():
                    if k in y["means"]:
                        assert abs(val-y["means"][k])<1.1e-7,(part,cut,name,k,val,y["means"][k])
                matches+=1
    return matches


def cost_groups(v):
    cases=v["attempts"]
    return {phase:dict(n=len(rows),actions=Counter(x["policy"]for x in rows),ticks=sum(x["elapsed_ticks"]for x in rows),
               cpu_calls_s=sum(x["cpu_s"] for x in rows),wall_calls_s=sum(x["wall_s"] for x in rows))
            for phase in ("pending_checks","archive_checks","discovery","confirmation")
            for rows in [[x for x in cases if x["phase"]==phase]]}


def verify():
    import psutil
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    v=read(V)
    if "last_booked" not in v:
        assert sha(V)=="8d949fffd3e045fcc6139b3f768d6b82d1cbe0a5d9a52ecba4ed91c6cc0a546f"
        assert sha(E)=="d29e9408b1cd8f4e4480ac3631efdcc1715a13ead557893c9de6ae4e2cb012bd"
        assert v["cost"]["short"]==456 and len(v["attempts"])==456 and v["attempts"][-1]["status"]=="ok"
        end=dt.datetime.fromtimestamp(V.stat().st_mtime,dt.timezone.utc)
        checked_at=dt.datetime.fromisoformat("2026-12-20T20:38:54.705667+00:00")
        assert 0<(checked_at-end).total_seconds()<16.5
        v.update(last_booked=v["cost"],state="pending_readback",finished=checked_at.isoformat(),
           measured_sha256=sha(E),last_ledger_sha256=sha(V),
           finalization_error=dict(message="NameError: START not defined in final elapsed-time metadata after cleanup",
                fix="Qualify initial.START in the final clock only; original source hash verified by reversing this one-line edit.",
                original_last_write=end.isoformat(),confirmed_exited=checked_at.isoformat(),last_printed_cpu_s=266.4375,
                cpu_allowance_s=16.5,time_is_upper_allowance=True,attempts_repeated=0),
           including_cleanup=dict(v["cost"],cpu_s=v["cost"]["cpu_s"]+16.5,
                wall_s=v["cost"]["wall_s"]+(checked_at-end).total_seconds()),
           reader_runs=[dict(ok=False,simulations=0,cpu_s=1.1,allowance=True,error="First reader refused unfinished status before processing; added explicit digest-bound recovery.")])
    assert sha(E)==v["measured_sha256"] and not v["errors"]
    old_attempts=v.setdefault("reader_runs",[])
    started=dt.datetime.now(dt.timezone.utc)
    try:
        with locked(v["locks"][0]),locked(v["locks"][1]):
            assert sha(E)==v["measured_sha256"]
            e=read(E)
            pinned(e)
            verified=provenance(e,v)
            checks=controls(e)
            print("PROVENANCE",verified,flush=True)
            result=reader.verify(e)
            assert not any(k.startswith("app.") or k.startswith("tests.stage310_score") for k in sys.modules)
            print("READER",result["checked"],result["gate"],flush=True)
            matches=agreement(e,result)
            total,split=raw_checks(e,v)
            assert len(e["records"])==180 and all(x["status"]=="complete" for x in e["records"])
            v.update(state="complete_by_readback",gate=result["gate"],independent=result,independent_sha256=digest(result),draw_checks=total,split_draw_checks=split,
                     replayed_controls=checks,provenance=verified,comparisons_recomputed=matches,
                     execution_accounting=cost_groups(v),no_simulator_or_discovery_imports=True)
            print("RAW",total,"COMPARISONS",matches,flush=True)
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

def seal():
    """Package the already checked readback as plain files; no simulator dispatch."""
    v=read(V)
    assert v["state"]=="complete_by_readback" and v["reader_runs"][-1]["ok"]
    assert v["comparisons_recomputed"]==24 and v["independent"]["checked"]["paired"]==180
    assert digest(v["independent"])==v["independent_sha256"]
    assert sha(C)==INITIAL and R.stat().st_size>1000
    before=read(C)["initial"]
    with E.open("rb")as f:
        head=json.loads(f.read(v["header_size"])+b"]}")
    p=head["protocol"]
    assert digest(p)==PIN and digest(head["control_amendment"])==v["amendment_sha256"]
    measured=head["control_amendment"]["source_pins"]
    additions={k:dict(before=None,after=sha(ROOT/k),measured=h,
                phase="freeze" if k in p["source_pins"] else "control_amendment")for k,h in measured.items()}
    for k,item in additions.items():
        if item["after"]!=item["measured"]:
            assert k=="Server/tests/stage310_continue.py"
            data=(ROOT/k).read_bytes()
            assert hashlib.sha256(data.replace(b"process_wall_s=time.perf_counter()-initial.START",
                   b"process_wall_s=time.perf_counter()-START")).hexdigest()==item["measured"]
            item["post_run_edit"]="Qualify final bookkeeping clock as initial.START. All execution logic untouched."
    additions[Path(__file__).resolve().relative_to(ROOT).as_posix()]=dict(before=None,after=sha(Path(__file__)),phase="readback")
    assert set(additions)=={f.relative_to(ROOT).as_posix()for f in (ROOT/"Server/tests").glob("*stage310_*.py")}
    # pinned() was called successfully in the independent process after the
    # last simulation, prior to accepting any comparison or score.
    assert digest(before["protected"])==p["protected_sha256"]
    checks=dict(initial=before,initial_file_sha256=INITIAL,run=OUT.name,
            scope="Stage 3.10 offline validation. New test files and this four-file directory only. No edits to previous evidence or pre-existing files.",
            prior_files=head["audit"]["source"]["files"],preserved=p["rules"],protocol_sha256=PIN,
            protected={k:dict(before=h,after=h)for k,h in before["protected"].items()},
            protected_sha256=p["protected_sha256"],protected_verified_by="independent reader pinned() after all executions",
            added_offline=additions,production_edits=[],db_operations=0,services_started=0,temporary=[],
            existing_status_preserved="Prior tracked entries + untracked counts and digest in initial. No staging, reset or SCC work.",
            artifacts=[f.relative_to(ROOT).as_posix()for f in (E,V,C,R)],
            rollback="After checking hashes, remove only the listed additions from this run. No gameplay, DB, model or replay rollback.")
    C.write_bytes(encode(checks))
    v.update(commands_from_Server=[
        dict(command=r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage310_study",invocations=3,
             note="Two failed zero-simulation preflights, followed by five native checks. Preserved in prior_stop and nested preflight_failure."),
        dict(command=r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage310_continue",invocations=1,
             note="Remaining 91 controls and all 360 study calls; final metadata error after journal and lock cleanup."),
        dict(command=r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage310_recount verify",invocations=2,
             note="Reader initially rejected the interrupted clock status. Full digest-bound recovery ran with no simulator imports or new paths."),
        dict(command=r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage310_recount seal",invocations=1)],
        standalone_reader=r"..\.codex-venv\Scripts\python.exe -B -X utf8 tests/stage310_verify.py ../artifacts/stage3_10-20261220-2117/learning_evidence.json",
        tests_command="After offline(), unittest.defaultTestLoader.loadTestsFromNames(sorted('tests.'+t.stem for t in Path('tests').glob('test_stage310_*.py'))). Pure fixture preflight and again before simulation.",
        cumulative_scope="One workload process at a time. Full ledger includes prechecks, failures, control continuation, remaining interventions, cleanup allowances and independent verification. Last unmeasured closing tail charged conservatively, not an exact measurement. Simulation dispatch closed. Report writing and metadata sealing are separate.",
        failures=["Preflight NameError OUT, no calls","Preflight TypeError freeze argument, no calls",
            "Five native controls: shadow duplicate assertion, receipts preserved","Closing process_wall_s NameError after last scheduled confirmation",
            "Initial reader refused incomplete timing metadata; corrected and recomputed from unchanged data"],
        protected_count=len(before["protected"]),protected_after=p["protected_sha256"],
        files={E.name:v["measured_sha256"],C.name:sha(C),R.name:sha(R)},verification_sha256=None,
        self_hash_rule="Canonical sorted compact UTF-8 with verification_sha256 set to null.")
    v["verification_sha256"]=digest(v)
    V.write_bytes(encode(v))
    check=read(V)
    check["verification_sha256"]=None
    assert digest(check)==v["verification_sha256"] and all(sha(OUT/k)==h for k,h in check["files"].items())
    assert sorted(f.name for f in OUT.iterdir())==sorted(["verification.json",*v["files"]])
    print("SEALED",v["protected_count"],len(additions),sha(V),v["files"])


if __name__=="__main__":
    assert __debug__ and sys.dont_write_bytecode
    {"verify":verify,"seal":seal}[sys.argv[1]]()
