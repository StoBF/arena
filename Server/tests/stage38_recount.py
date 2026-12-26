"""Independent data readback / seal. No import of gameplay, sampler or fitting logic."""
from collections import Counter
import datetime as dt
import hashlib
import json
from pathlib import Path
import os
import sys
import time

from tests.stage3_4b_study import locked
from tests import stage38_verify as reader

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"artifacts/stage3_8-20261220-1931"
OLD=ROOT/"artifacts/stage3_7-20261220-1839"
E,V,R,C=(OUT/f for f in ("learning_evidence.json","verification.json","REPORT_UK.md","changes.json"))
PIN="f1f301366c03aa9d43626107aebc6ece37ab86978559eed12a8b3a969b89e0c5"


def read(q):
    return json.loads(q.read_bytes())


def sha(q):
    return hashlib.sha256(q.read_bytes()).hexdigest()


def encode(x):
    return json.dumps(x,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()


def digest(x):
    return hashlib.sha256(encode(x)).hexdigest()


def pins(e):
    prior=read(OLD/"changes.json")
    original={k:x["after"]for k,x in {**prior["protected"],**prior["added_offline"]}.items()}
    assert len(original)==725 and digest(original)==e["protocol"]["protected_sha256"]
    assert all(sha(ROOT/k)==h for k,h in original.items())
    assert all(sha(ROOT/k)==h for k,h in e["protocol"]["source_pins"].items())
    assert sha(OLD/"verification.json")=="4d75631682a0f1f201dfa7b0cd24acf24f4a3085636c3605ad59b45411f7fd09"
    v=read(OLD/"verification.json")
    assert digest(dict(v,verification_sha256=None))==v["verification_sha256"]
    assert all(sha(OLD/k)==h for k,h in v["files"].items())
    return original


def check_tables(main,other):
    matches=0
    assert main["n"]==other["n"]
    if not main["n"]:return matches
    assert main["counts"]==other["counts"] and main["eligible"]==other["eligible"]
    for cut,data in main["contrasts"].items():
        for pair,x in data.items():
            y=other["contrasts"][cut][pair]
            for k in ("mean","total","added_wins","lost_wins","relative_duration","median_relative_duration","safety"):
                assert x[k]==y[k],(cut,pair,k,x[k],y[k])
            assert len(x["disagreements"])==y["disagreement_n"]
            assert x["improved"]==sorted(name for name,val in y["by_learner"].items() if val>0)
            for k,item in x["means"].items():
                if k in y["means"]:assert item==y["means"][k],(cut,pair,k,item,y["means"][k])
            matches+=1
        for arm,a in main["totals"][cut].items():
            b=other["totals"][cut][arm]
            for k,value in a.items():
                if k in b:assert value==b[k],(cut,arm,k,value,b[k])
    return matches


def compare(e,ind):
    tests={}
    for cohort,x in e["summary"].items():
        y=ind["groups"][cohort]
        assert x["exclusions"]==y["exclusions"]
        tests[cohort]=dict(all_rooms=check_tables(x,y),inside=check_tables(x["inside"],y["inside"]),
             by_bin={k:check_tables(x["bins"][k],y["bins"][k]) for k in ("low","high")})
    for r in e["records"]:
        audit=ind["groups"][r["group"]]["by_room"][r["id"]]
        assert r["duration"]==audit["duration"]
        assert r["inside"]==audit["inside"] and r["cell"]==audit["cell"]
        assert {k:v["realized"]for k,v in r["identity"].items()}==audit["actions"]
        assert {k:v is not None for k,v in r["first_difference"].items()}==audit["disagrees"]
    return tests


def historical(e):
    # All earlier N,A,G paths stay archived. Only 17 missing cross branches can be new.
    if not e.get("exploratory_E"):return None
    additions=e.get("archived_additions",{})
    archive=e["exploratory_E"]
    lookup={s["id"]:s for s in e["protocol"]["historical_E"]}
    checked=Counter()
    stats={cut:{key:[] for key in reader.PAIRS}for cut in ("24","48","whole")}
    for identity,row in archive["records"].items():
        spec=lookup[identity]
        expected=e["audit"]["archived_E"][identity]
        assert expected["prior_starts"]==0 and expected["tick"]<=31
        values={}
        paths=row["originals"]
        for label in reader.ARMS:
            key=row["paths"][label]
            branch=additions[identity] if key=="new_B" else paths[key]
            if key=="new_B":
                assert label=="B" and expected["paths"]["B"] is None
            else:
                assert key==expected["paths"][label]
                assert digest(branch)==expected["physical"][key]["trace"]
                checked["prior_links"]+=1
            w=branch["focal"]
            assert all(w[k]==expected[k]for k in ("tick","prefix","prefix_length","state","rng","key_hash","native"))
            assert w["selected"]==w["realized"]==reader._action(label,w,reader._model(e["protocol"]))
            reader.prior._same_state(paths["N"],branch)
            if key not in values:
                values[key]=reader.prior._physical(spec,branch,e["protocol"],checked)
        for cut,data in stats.items():
            for pair,vals in data.items():
                lhs,rhs=(values[row["paths"][l]][cut] for l in pair.split("-"))
                assert lhs is not None and rhs is not None
                delta=round(lhs["score"]-rhs["score"],8)
                assert delta==row["paired"][pair][cut]["score"]
                vals.append(delta)
    summary={}
    if len(archive["records"])==48:
        assert len(additions)==17 and set(additions)==set(e["audit"]["missing_cross"])
        for cut,data in stats.items():
            summary[cut]={}
            for pair,deltas in data.items():
                x=archive["summary"]["contrasts"][cut][pair]
                total=sum(deltas)
                assert len(deltas)==48 and total==x["total"]
                summary[cut][pair]=dict(total=total,mean=round(total/48,8),better=sum(d>0 for d in deltas),
                    worse=sum(d<0 for d in deltas),equal=deltas.count(0),distinct=len(x["disagreements"]))
    return dict(checked=dict(checked),new=len(additions),complete=len(archive["records"]),effects=summary,
                missing=archive["unobserved"],exploratory_only=True)


def controls(e):
    out={}
    for identity,x in e["controls"].items():
        a=x["G"]
        twin="B" if identity=="E:000" else "A"
        reader._link(x["screen"],a["focal"])
        assert not reader.prior._same_state(a,x[twin])
        assert a["focal"]["realized"]==x["prediction"]["action"]==reader._action("G",a["focal"],reader._model(e["protocol"]))
        if identity=="E:000":
            n=x["N"]
            assert n==x["restore"] and not reader.prior._same_state(n,x["same"])
            assert reader.prior._same_state(n,a)
            for key in ("bare","plain"):
                assert all(n[k]==x[key][k]for k in reader.prior.STAMP if k!="rng" or key=="bare")
        out[identity]=dict(same_constant=twin,tick=a["focal"]["tick"],native=a["focal"]["native"],
                           receipt=x["prediction"],events=a["events"],screen_verified=True)
    return out


def budget(e,v):
    a=v["attempts"]
    cost=v["including_cleanup"]
    assert all(cost[k]<=v["limits"][k]for k in cost)
    assert v["at_freeze"]["short"]==v["at_freeze"]["full"]==0
    assert v["frozen"]<=v["first_call"]<v["selected_at"]
    assert all(x["status"]=="ok"for x in a)
    assert Counter(row["kind"]for row in a)==Counter({k:cost[k]for k in ("short","full")})
    index={(x["id"],x["label"]):x for x in a}
    assert len(index)==len(a)
    for r in e["records"]:
        for label,b in r["arms"].items():
            q=index[r["id"],label]
            assert q["receipt"]==b["events"] and q["elapsed_ticks"]==len(b["timeline"])
    for q in e["screening"]:
        assert digest(q["screen"])==index[q["id"],"screen"]["receipt"]
    assert len(a)==11+len(e["screening"])+sum(len(r["arms"])for r in e["records"])+len(e.get("archived_additions",{}))
    assert digest(e["controls"])==v["controls_sha256"] and digest(e["screening"])==v["screening"]
    assert digest(e["recruitment"])==v["selection"]
    return {phase:dict(n=len(rows),actions=Counter(x["label"]for x in rows),ticks=sum(x["elapsed_ticks"]for x in rows),
               cpu_calls_s=sum(x["cpu_s"] for x in rows),wall_calls_s=sum(x["wall_s"] for x in rows))
            for phase in ("controls","screening","short","full","exploratory")
            for rows in [[x for x in a if x["phase"]==phase]]}


def verify():
    import psutil
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    v=read(V)
    assert v["state"] in ("complete","partial") and sha(E)==v["measured_sha256"] and not v["errors"]
    with locked(v["locks"][0]),locked(v["locks"][1]):
        e=read(E)
        assert PIN==v["protocol_sha256"]==digest(e["protocol"])==e["protocol_sha256"]
        assert digest(e["audit"])==e["protocol"]["audit_sha256"]
        head={k:e[k] for k in ("schema","protocol","protocol_sha256","audit")}
        assert hashlib.sha256(encode(head)[:-1]+b',"records":[]}').hexdigest()==v["header_sha256"]
        assert v["model_sha256"]==v["end_model_sha256"]==e["protocol"]["model_sha256"]
        pins(e)
        raw=reader.verify(e)
        assert not any(k.startswith("app.") or k.startswith("tests.stage37_model") for k in sys.modules)
        print("READ",raw["checked"],raw["screening"],raw["full_gate"],flush=True)
        checks=compare(e,raw)
        cross=historical(e)
        v.update(independent=raw,independent_sha256=digest(raw),exploratory_checks=cross,
                 comparisons=checks,replayed_controls=controls(e),execution_accounting=budget(e,v))
        print("COMPARE",checks,v["execution_accounting"],flush=True)
    boundary=dt.datetime.now(dt.timezone.utc)
    prior=v["including_cleanup"]
    elapsed=prior["wall_s"]+(boundary-dt.datetime.fromisoformat(v["finished"])).total_seconds()
    # First postprocess exited before writing process_time. Charge a conservative
    # full single-core wall bound (16.9 s tool time rounded up), not a guessed CPU measurement.
    v["readback_failure"]=dict(stage="control stamp link after successful independent calculation",
         error="AttributeError: STAMP is defined by the previous data reader, not re-exported",
         corrected="Use reader.prior.STAMP. Re-read same frozen files; no simulator retry.",
         measured_wall_approx_s=16.9,charged_cpu_bound_s=18,simulations=0)
    v["with_recount"]=dict(prior,cpu_s=prior["cpu_s"]+time.process_time()+18,wall_s=elapsed)
    v["with_recount_cpu_is_conservative"]=True
    v["reader"]=dict(pid=os.getpid(),finished=boundary.isoformat(),cpu_s=time.process_time(),
        no_app_or_fitting_import=True,simulations=0)
    assert all(v["with_recount"][k]<=v["limits"][k]for k in v["with_recount"])
    v.update(commands_from_Server=[r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage38_study",
        r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage38_recount verify",
        r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage38_recount seal"],
        reader_only=r"..\.codex-venv\Scripts\python.exe -B -X utf8 tests/stage38_verify.py ../artifacts/stage3_8-20261220-1931/learning_evidence.json",
        test_command="During study after offline(): unittest.defaultTestLoader.loadTestsFromNames(sorted('tests.'+t.stem for t in Path('tests').glob('test_stage38_*.py')))",
        prefreeze="The first pure test preflight had 2 errors: synthetic actor missing chain_previous_outcome. Set that field to None on first choice fixture only, then all 26 tests passed before lock-in and again in the metered study. No game code change; no combat execution in any fixture.",
        scope="One metered simulation process and one later independent reader, normal priority, both mutexes. including_cleanup counts every physical execution. with_recount also includes the independent recount and elapsed handoff. No simulator restart. Report authoring and inspection are separate.",
        seeds=[dict(id=s["id"],phase=s["group"],seed=s["seed"],battle=s["battle"])for s in e["protocol"]["inputs"]])
    V.write_bytes(encode(v))
    print("COST",v["with_recount"])


def seal():
    v=read(V)
    e=read(E)
    original=pins(e)
    assert sha(E)==v["measured_sha256"] and digest(v["independent"])==v["independent_sha256"]
    assert R.stat().st_size>1000 and not C.exists()
    added={k:dict(before=None,after=h,phase="freeze")for k,h in e["protocol"]["source_pins"].items()}
    added[Path(__file__).resolve().relative_to(ROOT).as_posix()]=dict(before=None,after=sha(Path(__file__)),phase="readback")
    assert set(added)=={x.relative_to(ROOT).as_posix() for x in (ROOT/"Server/tests").glob("*stage38_*.py")}
    before=read(OLD/"changes.json")
    changes=dict(scope="Offline Stage 3.8 validation only; no edits to pre-existing files; earlier evidence and local changes retained.",
        source_head="33ee873ad89eea229d9ab7c943ef9862e39403c6",run=OUT.name,protocol_sha256=PIN,model_sha256=reader.PIN,
        original={f.name:sha(f)for f in OLD.iterdir() if f.is_file()},
        protected={k:dict(before=h,after=h) for k,h in original.items()},protected_sha256=digest(original),
        historical_scc_drift_not_ours=before["historical_scc_drift_not_ours"],
        added_offline=added,preserved=e["protocol"]["rules"],production_edits=[],db_operations=0,services_started=0,
        temporary=[],artifacts=[f.relative_to(ROOT).as_posix() for f in (E,V,C,R)],
        rollback="Remove only these new lab files and results after verifying their hashes, never reset existing work. No schema, model or runtime rollback.")
    C.write_bytes(encode(changes))
    v.update(files={q.name:sha(q) for q in (E,C,R)},protected_after=digest(original),protected_count=len(original),
             verification_sha256=None,self_hash_rule="Canonical sorted compact UTF-8 with verification_sha256 set to null")
    v["verification_sha256"]=digest(v)
    V.write_bytes(encode(v))
    check=read(V)
    check["verification_sha256"]=None
    assert digest(check)==v["verification_sha256"]
    assert all(sha(OUT/k)==h for k,h in check["files"].items())
    assert sorted(f.name for f in OUT.iterdir())==sorted(["verification.json",*v["files"]])
    print("SEALED",len(original),len(added),sha(V),v["files"])


if __name__=="__main__":
    assert __debug__ and sys.dont_write_bytecode
    {"verify":verify,"seal":seal}[sys.argv[1]]()
