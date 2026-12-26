"""Read-only final analysis and seal for the single offline campaign. No battle calls."""
from collections import Counter
import json
from pathlib import Path
import sys
import time

from tests.stage36_analysis import summary, key
from tests.stage36_verify import verify
from tests.stage34c_study import ROOT, encode, read
from tests.stage36_plan import sha, digest, BASE, protected, helpers, OLD

OUT=ROOT/"artifacts/stage3_6-20261220-1747"
E=OUT/"learning_evidence.json"
V=OUT/"verification.json"
C=OUT/"changes.json"
REPORT=OUT/"REPORT_UK.md"


def agreement(main,other):
    matches=0
    for g,x in main.items():
        y=other["groups"][g]
        for k in ("planned","n","missing","eligible","learners","opponents"):
            assert x[k]==y[k],(k,x[k],y[k])
        for cut,data in x.get("contrasts",{}).items():
            for pair,row in data.items():
                res=y["contrasts"][cut][pair]
                for k in ("n","total","mean","eligible_n","eligible_mean","override_n","override_mean",
                          "better","tied","worse","ci95","loo","checks","safety","lost_wins","relative_duration"):
                    assert res[k]==row[k],(g,cut,pair,k,res[k],row[k])
                for k,v in res["means"].items():
                    if k!="ticks":assert v==row["means"][k],(g,cut,pair,k)
                for k in ("learner","opponent","role","side"):
                    assert res["by_"+k]=={s:a["mean"] for s,a in row["by"][k].items()}
                matches+=1
            for name,total in x["totals"][cut].items():
                independent=y["totals"][cut][name]
                for k,v in independent.items():
                    if k!="ticks":
                        assert v==total[k],(g,cut,name,k,v,total[k])
                    else:
                        assert v+total["adjudicated"]==total["duration_ticks"]
                assert x["exposure"][name]["overrides"]==y["overrides"][name]["decisions"]
                assert x["exposure"][name]["override_fights"]==y["overrides"][name]["cases"]
    return matches


def support(e):
    def stats(rows):
        if not rows:return None
        first=rows[0]
        return dict(n=len(rows),ids=[r["id"] for r in rows],
            eligible=sum(r["tick"] is not None for r in rows),
            activated=sum(r["mask"] for r in rows),
            substitution=sum(r["mask"] and r["proposed"]!="jab" for r in rows),
            effects={pair:{lag:dict(total=sum(v["score"] for v in group),
                positive=sum(v["score"]>0 for v in group),negative=sum(v["score"]<0 for v in group),
                neutral=sum(v["score"]==0 for v in group))
                for lag in first["paired"][pair]
                for group in [[r["paired"][pair][lag] for r in rows]]} for pair in first["paired"]})
    data={}
    for cohort in ("U","fresh"):
        rows=[r for r in e["records"] if r["status"]=="complete" and r["group"]==cohort]
        active=[r for r in rows if r["mask"]]
        data[cohort]=dict(proposed={v:stats([r for r in active if r["proposed"]==v]) for v in ("jab","cross","hook")},
              distinct_substitution=stats([r for r in active if r["proposed"]!="jab"]),
              all_changed=stats(active),all_enrolled=stats([r for r in rows if r["tick"] is not None]),
              per_person={p:stats([r for r in rows if r["learner"]==p]) for p in sorted({r["learner"]for r in rows})})
    return data


def provenance(e,v):
    first=v["initial_run"]
    assert digest(first)==e["technical_amendment"]["original_ledger_sha256"]
    assert digest(e["technical_amendment"])==v["amendment_sha256"]
    assert digest(e["protocol"])==v["protocol_sha256"]==first["protocol_sha256"]
    assert digest(e["order_control"])==v["calibration"]["proof"]
    header={k:e[k] for k in ("audit","protocol","protocol_sha256","schema")}
    import hashlib
    original=encode(header)[:-1]+b',"records":['
    assert hashlib.sha256(original+b"]}").hexdigest()==v["before_sha256"]
    failed=original+encode(e["records"][0])+b"]}"
    assert hashlib.sha256(failed).hexdigest()==e["technical_amendment"]["failed_checkpoint_sha256"]
    assert first["at_freeze"]["short"]==first["at_freeze"]["full"]==0
    assert sum(r["status"]!="complete" for r in e["records"])==1
    assert v["attempts"][:6]==first["attempts"]
    guessed=[]
    for r in e["records"]:
        category="full" if r["group"]=="full" else "short"
        labels=[l for l in ("plain","bare") if l in r["controls"]]
        labels.extend(l for l in ("N","F","J") if l in r["arms"] and l not in r["borrowed"])
        if r["controls"].get("restore"):labels.append("restore")
        guessed.extend([[category,r["id"],l,r["execution_horizon"]]for l in labels])
    assert guessed==v["attempts"]
    costs=v["including_cleanup"]
    assert all(costs[k]<=v["limits"][k]for k in costs)
    assert all(sum(a[0]==k for a in guessed)==costs[k]for k in ("short","full"))
    assert v["passed"]==len(set(v["tests"]))==20
    assert v["decision"]==digest(e["admission"])
    return dict(incomplete=1,recovered=1,failed_control_still_in_ledger=True,all_attempts_in_dispatch_order=True,
        by_cohort={c:dict(Counter(a[2] for a in guessed if a[1][0]==c))for c in ("U","S","D")},
        grouped_reservations=len(v["admissions"]),rejected=[a["id"]for a in v["admissions"] if not a["admitted"]],
        checked_anchors=420,old_snapshots=144)


def analyze():
    start=time.perf_counter()
    e,v=read(E),read(V)
    assert v["state"]=="complete" and sha(E)==v["measured_sha256"]
    assert digest(protected())==BASE
    receipts=provenance(e,v)
    independent=verify(e)
    print("raw reader OK",independent["checked"],flush=True)
    main=summary(e)
    matches=agreement(main,independent)
    assert all(all(v==e["admission"][arm][k]for k,v in gate.items())for arm,gate in independent["admission"].items())
    assert all(a["status"]=="complete" for a in e["records"][1:])
    for g,group in main.items():
        print(g,group["n"],group.get("exposure"))
        for cut,t in group.get("contrasts",{}).items():
            for name,val in t.items():
                print(cut,name,val["total"],val["mean"],val["ci95"],val["better"],val["tied"],val["worse"],
                      val["safety"],val["lost_wins"],val["added_wins"])
    e.update(summary=main,support=support(e))
    v.update(receipts=receipts,independent=independent,comparisons_recomputed=matches,
             description="First failed control remains in records[0], not analyzed. The timestamped amendment changes "
             "only the reconstruction of dictionary insertion order. Attempts include all six failed-run calls. "
             "Wall time includes the technical pause. See initial_run.errors and technical_recheck.",
             commands_from_Server=[r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage36_study 20261220-1747",
             r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage36_resume",
             r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage36_results analyze",
             r"..\.codex-venv\Scripts\python.exe -B -X utf8 tests/stage36_verify.py ../artifacts/stage3_6-20261220-1747/learning_evidence.json",
             r"..\.codex-venv\Scripts\python.exe -B -X utf8 -m tests.stage36_results seal"],
             fixtures="20 synthetic unit tests, no simulation; preflight and again in original metered runner. "
             "Order: offline(); unittest.defaultTestLoader.loadTestsFromNames(sorted('tests.'+t.stem for t in Path('tests').glob('test_stage36_*.py'))).")
    E.write_bytes(encode(e))
    v.update(analysis_only=dict(cpu_s=time.process_time(),wall_s=time.perf_counter()-start,simulations=0))
    V.write_bytes(encode(v))
    print("matched",matches,receipts,v["including_cleanup"],v["analysis_only"])


def departures(e):
    """Prove sameness up to the first actual disagreement, not just the first window."""
    from tests.stage36_verify import PREFIX
    result={}
    for r in e["records"]:
        if r["status"]!="complete":continue
        for pair in r["paired"]:
            a,b=(r["arms"][key(r,k)] for k in pair.split("-"))
            receipt=None
            for i,(l,h) in enumerate(zip(a["windows"],b["windows"],strict=True)):
                assert all(l[z]==h[z] for z in PREFIX)
                if l["realized"]!=h["realized"]:
                    assert l["native"]=="stop" and l["mask"] and h["mask"]
                    receipt=dict(ordinal=i+1,tick=l["tick"],prefix_length=l["prefix_length"],
                        prefix=l["prefix"],state=l["state"],previous_seq=l["previous_seq"],
                        proposal=l["proposed"],realized=[l["realized"],h["realized"]],price=[l["cost"],h["cost"]])
                    break
                assert all(l[z]==h[z] for z in ("cost","charge_seq","start_seq"))
            if receipt is None:
                assert all(a[z]==b[z] for z in ("events","terminal","rng","timeline","flow","attacks"))
            if r["group"]=="full":result.setdefault(r["id"],{})[pair]=receipt
    return result


def seal():
    e,v=read(E),read(V)
    p=e["protocol"]
    assert REPORT.stat().st_size>1000 and not C.exists()
    assert digest(p)==v["protocol_sha256"] and digest(e["audit"])==p["audit_sha256"]
    assert {k:sha(OLD/k) for k in p["original"]}==p["original"]
    assert provenance(e,v)==v["receipts"]
    assert agreement(e["summary"],v["independent"])==v["comparisons_recomputed"]
    import hashlib
    cli=hashlib.sha256(json.dumps(v["independent"],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    assert cli=="71c825aa4907eee2528ed6f888338a709636c6061f9ca65851cb38084a2733ab"
    v.update(cli_readback=dict(stdout_sha256_without_newline=cli,equals_independent=True,engine_imports=False),
             first_disagreement=departures(e),attempt_accounting=dict(
                short_primary_and_controls=235,technical_recheck=4,total_short=239,full=36,
                deletion_or_replacement_of_outcomes=False,protocol_deviation=True,
                reason="One recovery after strict 3.5 repr anchor mismatch; no result selection. The frozen zero-retry plan is unchanged as a historical record."),
             cost_scope="Two serial study process lifetimes, normal priority, both mutexes, CPU charged cumulatively; elapsed includes intervening pause and cleanup. Analysis-only cost is separate. No simulations by tests or readers.")
    pins=protected()
    assert digest(pins)==BASE and len(pins)==703
    staged=helpers()
    for part in (p,e["technical_amendment"]):
        assert all(staged[k]==h for k,h in part["source_pins"].items())
    before=read(OLD/"changes.json")
    assert pins=={k:h["after"] for k,h in {**before["protected"],**before["added_offline"]}.items()}
    assert set(staged)-set(e["technical_amendment"]["source_pins"])=={"Server/tests/stage36_results.py"}
    changes=dict(scope="Offline Stage 3.6 only. Additions in Server/tests and this directory; existing dirty files and original artifacts preserved.",
        run=OUT.name,head_before="33ee873ad89eea229d9ab7c943ef9862e39403c6",protocol_sha256=v["protocol_sha256"],
        original=p["original"],protected_sha256=BASE,protected={k:dict(before=h,after=h) for k,h in pins.items()},
        historical_scc_drift_not_ours=before.get("historical_scc_drift_not_ours"),
        added_offline={k:dict(before=None,after=h,phase="freeze" if k in p["source_pins"] else
            "order_correction" if k in e["technical_amendment"]["source_pins"] else "readback") for k,h in staged.items()},
        preserved=p["rules"],changes_to_existing_files=[],schema_writes=0,service_operations=0,
        artifacts=[(OUT/k).relative_to(ROOT).as_posix() for k in ("learning_evidence.json","REPORT_UK.md","changes.json","verification.json")],
        rollback="Remove only these additions after checking hashes. Do not reset the working tree; no migrations or game changes to revert.")
    C.write_bytes(encode(changes))
    v.update(protected_unchanged=len(pins),protected_sha256=BASE,
        files={f.name:sha(f)for f in (E,REPORT,C)},self_hash_rule="SHA256 of canonical JSON with verification_sha256 set to null.",
        verification_sha256=None)
    v["verification_sha256"]=digest(v)
    V.write_bytes(encode(v))
    check=read(V)
    pin=check["verification_sha256"]
    check["verification_sha256"]=None
    assert digest(check)==pin and all(sha(OUT/k)==h for k,h in check["files"].items())
    assert sorted(t.name for t in OUT.iterdir())==sorted(["verification.json",*v["files"]])
    print("verified",len(pins),len(staged),sha(V),v["files"])


if __name__=="__main__":
    assert __debug__ and sys.dont_write_bytecode
    {"analyze":analyze, "seal":seal}[sys.argv[1]]()
