"""Independent export reconciliation, including lab persistence. No combat or model imports."""
from collections import Counter
import datetime as dt
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time
from tests.stage3_4b_study import locked
from tests.stage37_verify import verify

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"artifacts/stage3_7-20261220-1839"
OLD=ROOT/"artifacts/stage3_6-20261220-1747"
E,V,R,C=(OUT/f for f in ("learning_evidence.json","verification.json","REPORT_UK.md","changes.json"))
PIN="6184567263bdab0a433b0cbe2a97f5820b37ab32fa0abe7cb9683eba544964aa"


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def encode(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()


def digest(x):
    return sha256(encode(x)).hexdigest()


def controls(e):
    c=e["controls"]
    n=c["N"]
    for l in ("plain","bare","same","restore","after_exception"):
        for k in ("terminal","events","ticks","end","rng","event_count"):
            assert c[l][k]==n[k] or (k=="rng" and l=="plain" and c[l][k] is None)
    a,b=n["focal"],c["opposite"]["focal"]
    assert c["same"]["focal"]["realized"]==a["realized"]==a["native"]!=b["realized"]
    for k in ("tick","own","target","prefix_length","prefix","state","pool","legal","rng","key_hash","native"):
        assert a[k]==b[k]
    assert c["exception"]["methods_restored"] and n==c["restore"]==c["after_exception"]
    r=c["S:010"]
    assert not r["starts"] and not r["windows"] and r["win"] is None
    assert all(r[k]==e["audit"]["no_start"][k]for k in ("events","terminal","rng","end_sta"))
    motions=r["movement"]
    legs=[x for x in motions if x["pre"]["xy"]!=x["post"]["xy"]]
    cells=Counter(tuple(x["post"]["xy"]) for x in legs)
    distances=[x["pre"]["distance"] for x in motions]
    fees=[f for f in r["flow"]if f[2]==r["own"]]
    assert len(fees)==96 and all(f[4]==-1 for f in fees)
    assert Counter(f[3] for f in fees)=={"move_search":21,"move_engage":75}
    return dict(pre_control=True,exception_restored=True,original_reproduced=True,observer_equal=True,
        opening=dict(tick=a["tick"],native=a["native"],alternative=b["realized"],prefix=a["prefix"]),
        S010=dict(censored=True,charges=Counter(f[3]for f in fees),motion_calls=len(motions),moving=len(legs),
             start=motions[0]["pre"],finish=motions[-1]["post"],nearest=min(distances),farthest=max(distances),
             reach=sorted({x["pre"]["reach"] for x in motions}),
             within=sum(x["pre"]["distance"]<=x["pre"]["reach"] for x in motions),
             visible=sum(x["pre"]["visible"]for x in motions),sight=sum(x["pre"]["sight"]for x in motions),
             line=sum(x["pre"]["line"]for x in motions),positions=len(cells),most_common=cells.most_common(5),
             backtrack_ticks=[x["tick"]for i,x in enumerate(legs) if i and x["post"]["xy"]==legs[i-1]["pre"]["xy"]],
             reasons=Counter(str(x["reason"])for x in motions),methods=Counter(x["method"]for x in motions)))


def accounting(e,v):
    a=v["attempts"]
    cost=v["including_cleanup"]
    assert all(cost[k]<=v["limits"][k]for k in cost)
    assert Counter(x["kind"]for x in a)==Counter({k:cost[k]for k in ("short","full")})
    assert [x["label"] for x in a if x["status"]!="ok"]==["exception"]
    assert len(a)==9+len(e["in_memory"])+sum(len(r["arms"])for r in e["records"])
    assert v["at_freeze"]["short"]==9 and v["at_freeze"]["full"]==0 and v["frozen"]<=v["first_practice"]
    assert v["clean_model"] and v["identical_predictions"] and v["temporary_model_removed"]
    assert len(e["in_memory"])==v["reload_replays"]==6
    for i,rec in enumerate(r for r in e["records"] if r["id"] in e["in_memory"]):
        assert rec["group"]=="short" and rec["controls"]["reload"]["equal"]
        assert digest(rec["arms"]["P"])==e["in_memory"][rec["id"]]["trace_sha256"]
    assert digest(e["fit"])==v["fit_sha256"] and digest(e["samples"])==v["samples_sha256"]
    for name,value in e["serialized"].items():
        assert value.encode()==encode(e["fit"][name]["model"])
        assert sha256(value.encode()).hexdigest()==e["fit"][name]["sha256"]
    assert v["model_sha256"]==e["model_after_evaluation"]==e["freeze_model"]["sha256"]
    assert v["decision"]==digest(e["admission"])
    return {g:dict(count=len(items),attempts=Counter(x["label"]for x in items),
               elapsed_ticks=sum(x.get("elapsed_ticks",0)for x in items),cpu_calls_s=sum(x["cpu_s"] for x in items),
               wall_calls_s=sum(x["wall_s"] for x in items))
            for g in ("controls","practice","persistence","short","full")
            for items in [[x for x in a if ("persistence" if x["label"]=="in_memory_P" else
            {"S":"controls","T":"practice","E":"short","L":"full"}[x["id"][0]])==g]]}


def compare(e,ind):
    matches=0
    for group,main in e["summary"].items():
        if not main:continue
        other=ind["groups"][group]
        assert all(other[k]==main[k] for k in ("n","eligible"))
        for cut,data in main["contrasts"].items():
            for pair,row in data.items():
                chk=other["contrasts"][cut][pair]
                for k in ("total","mean","safety","lost_wins","relative_duration"):
                    assert row[k]==chk[k],(group,cut,pair,k,row[k],chk[k])
                assert len(row["disagreements"])==chk["disagreement_n"]
                for k,x in row["means"].items():
                    if k in chk["means"]:assert chk["means"][k]==x,(group,cut,pair,k,x,chk["means"][k])
                matches+=1
            for key,vals in main["totals"][cut].items():
                chk=other["totals"][cut][key]
                for k,x in vals.items():
                    if k in chk:assert x==chk[k],(group,cut,key,k,x,chk[k])
    assert e["admission"]==ind["admission"]
    return matches


def transfer(e,ind):
    m=ind["model"]["predictions"]
    held=[r for r in e["records"]if r["group"]=="short" and r["tick"] is not None]
    # Hypothetical comparisons of *predictions*, never assign another profile in the kernel.
    actions={h:[m[h][r["cell"]]["P"]["action"] or r["native"] for r in held] for h in m}
    for i,r in enumerate(held):
        assert actions[r["learner"]][i]==r["decision"]["realized"]["P"]
        assert r["decision"]["empty"]["action"] is None
    differences={h:{g:sum(x!=y for x,y in zip(actions[h],actions[g])) for g in m}for h in m}
    training={}
    for h in m:
        cases=[r for r in e["records"] if r["group"]=="practice" and r["learner"]==h]
        valid=[r for r in cases if r["sample"]]
        directions=Counter("positive" if r["sample"]["delta_cp"]>0 else "negative" if r["sample"]["delta_cp"]<0 else "tie" for r in valid)
        training[h]=dict(inputs=len(cases),paired=len(valid),signs=directions,
            simulated_seconds=sum(len(b["timeline"])for r in cases for b in r["arms"].values())/10,
            pair_seconds=sum(len(b["timeline"]) for r in valid for b in r["arms"].values())/10)
    return dict(n=len(held),ordered_ids=[r["id"] for r in held],profile_choices=actions,
                same_state_profile_disagreements=differences,practice=training)


def pinned(e):
    prior=read(OLD/"changes.json")
    pins={k:x["after"]for k,x in {**prior["protected"],**prior["added_offline"]}.items()}
    assert digest(pins)==e["protocol"]["protected"]
    assert all(sha(ROOT/k)==h for k,h in pins.items())
    assert all(sha(ROOT/k)==h for k,h in e["protocol"]["source_pins"].items())
    assert all(sha(OLD/k)==h for k,h in e["audit"]["prior_files"].items())
    return pins


def recount():
    v=read(V)
    assert v["state"]=="complete" and sha(E)==v["measured_sha256"] and not v["errors"]
    old_cpu=v["including_cleanup"]["cpu_s"]
    with locked(v["locks"][0]),locked(v["locks"][1]):
        e=read(E)
        assert v["protocol_sha256"]==digest(e["protocol"])==e["protocol_sha256"]==PIN
        assert digest(e["audit"])==e["protocol"]["coverage_sha256"]
        assert digest(e["calibration_protocol"])==e["calibration_sha256"]==v["calibration_sha256"]
        assert len(pinned(e))==714
        ind=verify(e)
        assert not any(k.startswith("app.") or k.startswith("tests.stage37_model") for k in sys.modules)
        print("INDEPENDENT",ind["checked"],ind["practice"],ind["admission"],flush=True)
        agree=compare(e,ind)
        v.update(independent=ind,independent_sha256=digest(ind),comparisons=agree,
                 practice_and_transfer=transfer(e,ind),replayed_controls=controls(e),execution_accounting=accounting(e,v))
        print("MATCH",agree,v["execution_accounting"],flush=True)
        print("MOVEMENT",v["replayed_controls"]["S010"],flush=True)
    boundary=dt.datetime.now(dt.timezone.utc)
    total_wall=v["including_cleanup"]["wall_s"]+(boundary-dt.datetime.fromisoformat(v["finished"])).total_seconds()
    v["with_recount"]=dict(v["including_cleanup"],cpu_s=old_cpu+time.process_time(),wall_s=total_wall)
    v["reader"]=dict(pid=os.getpid(),finished=boundary.isoformat(),cpu_s=time.process_time(),
        no_app_or_fitting_import=True,simulations=0)
    assert all(v["with_recount"][k]<=v["limits"][k]for k in v["with_recount"])
    v.update(commands_from_Server=[r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage37_study train",
         r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage37_study evaluate",
         r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage37_recount verify",
         r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage37_recount seal"],
         offline_reader_only=r"..\.codex-venv\Scripts\python.exe -B -X utf8 tests/stage37_verify.py ../artifacts/stage3_7-20261220-1839/learning_evidence.json",
         test_command="Within train after offline(): unittest.defaultTestLoader.loadTestsFromNames(sorted('tests.'+t.stem for t in Path('tests').glob('test_stage37_*.py'))). Pure fixture preflight also used before the metered study; no simulator calls.",
         scope="Simulations, controls and cleanup counted in including_cleanup; two sequential processes for the required reload. Separate raw reader included in with_recount; time includes process handoffs. Synthetic fixtures, report writing and source inspection supply zero fights. Expected selector exception is counted, not a retry.",
         seeds=[dict(id=s["id"],phase=s["group"],seed=s["seed"],battle=s["battle"]) for s in e["protocol"]["inputs"]])
    V.write_bytes(encode(v))
    print("COST",v["with_recount"])


def seal():
    v=read(V)
    assert "independent" in v and sha(E)==v["measured_sha256"]
    e=read(E)
    pins=pinned(e)
    assert len(pins)==714 and digest(v["independent"])==v["independent_sha256"]
    assert digest(e["protocol"])==PIN and digest(e["fit"])==v["fit_sha256"]
    assert R.stat().st_size>1000 and not C.exists()
    added={k:dict(before=None,after=h,phase="frozen") for k,h in e["protocol"]["source_pins"].items()}
    added[Path(__file__).resolve().relative_to(ROOT).as_posix()]=dict(before=None,after=sha(Path(__file__)),phase="postrun")
    assert set(added)=={x.relative_to(ROOT).as_posix() for x in (ROOT/"Server/tests").glob("*stage37_*.py")}
    changes=dict(scope="Offline Stage 3.7 only; no edits to pre-existing files; earlier evidence and local changes retained.",
        source_head="33ee873ad89eea229d9ab7c943ef9862e39403c6",run=OUT.name,protocol_sha256=PIN,original=e["audit"]["prior_files"],
        protected={k:dict(before=h,after=h)for k,h in pins.items()},protected_sha256=digest(pins),
        historical_scc_drift_not_ours=read(OLD/"changes.json")["historical_scc_drift_not_ours"],
        added_offline=added,preserved=e["protocol"]["rules"],production_edits=[],db_operations=0,services_started=0,
        temporary=[dict(file="ordinary.lab.json",sha256=v["model_sha256"],removed=True,retained_as="learning_evidence.json:serialized.final")],
        artifacts=[f.relative_to(ROOT).as_posix() for f in (E,V,C,R)],
        rollback="Verify hashes first. Remove only the new lab files in added_offline and this result directory, never reset existing work. No schema, policy or runtime rollback.")
    C.write_bytes(encode(changes))
    v.update(files={q.name:sha(q) for q in (E,C,R)},protected_after=digest(pins),protected_count=len(pins),
             verification_sha256=None,self_hash_rule="Canonical sorted compact UTF-8 with verification_sha256 set to null")
    v["verification_sha256"]=digest(v)
    V.write_bytes(encode(v))
    check=read(V)
    check["verification_sha256"]=None
    assert digest(check)==v["verification_sha256"]
    assert all(sha(OUT/k)==h for k,h in check["files"].items())
    assert sorted(f.name for f in OUT.iterdir())==sorted(["verification.json",*v["files"]])
    print("SEALED",len(pins),len(added),sha(V),v["files"])


if __name__=="__main__":
    assert __debug__ and sys.dont_write_bytecode
    {"verify":recount,"seal":seal}[sys.argv[1]]()
