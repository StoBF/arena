"""Aggregate immutable SQL and worker observations, no DB connection or resampling."""
from pathlib import Path
import hashlib,json,statistics,sys,datetime
OUT=Path(__file__).resolve().parent
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(path):return json.loads(path.read_text(encoding="utf-8-sig"))
def one(pattern):
    [path]=list(OUT.glob(pattern))
    return load(path)
def stats(xs):
    return {"n":len(xs),"median":statistics.median(xs),"max":max(xs)} if xs else {"n":0,"median":None,"max":None}

protocol=OUT/"queue-protocol.json"
assert sha(protocol)==(OUT/"queue-protocol.sha256").read_text().split()[0]
limits=load(protocol)["limits"]
gate=limits["gate"]
reference=one("queue-uninterrupted-*.json")
resumed=one("queue-resume-*.json")
failed=one("queue-exhausted-*.json")
assert reference["hashes"]==resumed["hashes"] and resumed["late_generation_rejected"]
assert resumed["final"]["generation"]==41 and reference["final"]["generation"]==40
for lesson in (reference,resumed):
    outcome=lesson["final"]
    assert outcome["state"]=="COMPLETED" and outcome["quota"]=="CONSUMED"
    assert outcome["effects"]==outcome["deliveries"]==1 and outcome["mastery"]>0
    assert outcome["claims"]==outcome["holds"]==outcome["postings"]==outcome["xp"]==0
    assert lesson["before"]==lesson["after"] and not any(lesson["checks"].values())
    assert lesson["stopped"] and lesson["lost_accept"] and lesson["lost_final"]
assert failed["final"]["quota"]=="RELEASED" and failed["final"]["failures"]==1
reports=dict(protocol=load(protocol),protocol_sha256=sha(protocol),
    recovery=dict(equal_six_hashes=True,uninterrupted=reference,interrupted=resumed,terminal_exhaustion=failed),
    pressure=[one("queue-pressure-"+x+"-*.json") for x in ("five","raid")],
    notes=[
        "Normal 20 s matchmaking/betting window measured on the PostgreSQL clock, never counted as a lesson delay.",
        "Direct: authenticated create/join, real PostgreSQL claim, START and heartbeat; deliberate technical cancellation after START, no XP. A canonical cancellation receipt is expected.",
        "Native: same endpoints, real Dispatcher and signed Windows worker through terminal commit. SQL started_at is inside its transaction; child timing includes the real return from COMMIT. perf_counter_ns comparable across Windows processes.",
        "Mixed: an authentic lesson lease is held across admission. Revalidate at eligibility; in index 6 begin import up to four seconds before eligibility to expose a cold race. Warm: previously persisted block; idle-warm drains it before the match. No child is carried across fights.",
        "The two technical pressure probes use real 5v5 consent and bounded Raid admission. Neither is counted as a completed gameplay match.",
        "Recovery and pre-optimization runs share this development host with other tests. No host-wide performance qualification. No percentiles inferred.",
        "Direct first attempt (fixture) wrongly expected no canonical cancellation receipt; retained as a failed probe, no predeclared limits changed.",
        "An initial Stage 3 worker test overlapped incomplete lesson_protocol integration. Current v2 recovery runs are separate."
    ], cohorts={})
for kind in ("direct","native"):
    cases=[]
    for p in sorted(OUT.glob("queue-"+kind+"-*.json"),key=lambda p:int(p.stem.split("-")[-1])):
        data=load(p)
        if data.get("worker_metrics"):
            timings=data["worker_metrics"].get("timing",{})
            phases=timings.get("phases",{})
            if "worker_start_transaction" in phases:
                data["eligible_to_start_commit_s"]=(phases["worker_start_transaction"]["last_end_ns"]-data["eligibility_observed_ns"])/1e9
            data["heartbeat_count"]=phases.get("worker_heartbeat_transaction",{}).get("count",0)
            data["timing_seconds"]={k:round(x["wall_ns"]/1e9,6) for k,x in phases.items()}
            if data.get("passed"):
                assert data["worker_resources"]["active_processes"]==0 and data["host_before_battle"]["active_processes"]==0
                assert data["sql"]["results"]==1 and data["sql"]["awards"]==2
                assert data["native_exit"]==0 and data["sql"]["state"]=="COMPLETED"
                assert data["heartbeat_count"]>=1
        cases.append(dict(file=p.name,**data))
    # Preserve EVERY attempt. Only the complete fixed-order rerun is the timing cohort.
    ordered=[]
    for row in cases:
        if row["index"]==0:
            ordered=[]
        if row.get("passed") and row["index"]==len(ordered) and limits["order"][row["index"]]==row["mode"]:
            ordered.append(row)
    result={"attempts":cases,"ordered_files":[r["file"] for r in ordered],"complete":len(ordered)==len(limits["order"]),
            "by_condition":{},"paired_gates":{}}
    for data in ordered:
        assert data["practice"]["yields"]==int(data["mode"].startswith("mixed"))
        assert data["practice"]["blocks"]==int(data["mode"].endswith("warm"))
        assert data["sql"]["attempt_count"]==data["sql"]["generation"]==1
        assert not any(data["checks"].values())
    if result["complete"]:
        assert len({r["enqueued"]["source_sha256"] for r in ordered})==1
        assert len({r["sql"]["job_id"] for r in ordered})==len(ordered)
        assert all(r["sql"]["match_window_s"]>19 for r in ordered)
    result["time_axis"]="perf_counter_ns from observed SQL eligibility to post-COMMIT (Windows QPC, shared clock across processes). SQL started_at and finished_at separately measured within transaction."
    result["non_overlapping_reservations"]=all(r.get("host_before_battle",{}).get("active_processes")==0 for r in ordered) if kind=="native" and ordered else None
    for mode in sorted(set(limits["order"])):
        group=[r for r in ordered if r["mode"]==mode]
        values=[r.get("eligible_to_start_commit_s") for r in group]
        valid=[x for x in values if x is not None]
        result["by_condition"][mode]=dict(eligible_to_start_commit_s=stats(valid),
             api_s=stats([x for r in group for x in r["api_s"]]),
             handoff_s=stats([r["handoff_s"] for r in group]),
             practice_peak_bytes=stats([r["practice"]["peak_rss"] for r in group]),
             job_cpu_s=stats([r["worker_resources"]["cpu"] for r in group if r.get("worker_resources")]),
             job_peak_rss_bytes=stats([r["native_peak_bytes"] for r in group if r.get("native_peak_bytes")]),
             heartbeat_transactions=stats([r["heartbeat_count"] for r in group if r.get("heartbeat_count")]),
             worker_start_s=stats([r["timing_seconds"]["worker_start_transaction"] for r in group if r.get("timing_seconds")]),
             sql={k:stats([r["sql"][k] for r in group]) for k in ("match_window_s","lease_wait_s","lease_to_start_s","eligible_to_start_s","queue_age_s","completion_s")})
    for temp in ("cold","warm"):
        idle,mixed=[result["by_condition"][mode+"-"+temp]["eligible_to_start_commit_s"] for mode in ("idle","mixed")]
        if not result["complete"] or min(mixed["n"],idle["n"])!=limits["count_per_cell"]:
            result["paired_gates"][temp]={"status":"BLOCKED"}
            continue
        diff=mixed["median"]-idle["median"]
        ratio=mixed["median"]/idle["median"]
        passed=dict(marginal=diff<=gate["delta_s"],ratio=ratio<=gate["ratio"],
                    median=mixed["median"]<=gate[kind+"_median_s"])
        if kind=="direct":
            passed["maximum"]=mixed["max"]<=gate["direct_max_s"]
        result["paired_gates"][temp]=dict(delta_s=diff,ratio=ratio,met=passed,
            status="PASS" if all(passed.values()) else "FAIL")
    reports["cohorts"][kind]=result
    print(kind,len(cases),len(ordered),result["paired_gates"])
reports["evidence_sha256"]={p.name:sha(p) for p in sorted(OUT.glob("queue*")) if p.is_file() and p.name!="queue-index.json"}
(OUT/"queue-index.json").write_text(json.dumps(reports,indent=2,ensure_ascii=False),encoding="utf-8")
