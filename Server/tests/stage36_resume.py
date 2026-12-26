"""One technical continuation of the sealed run; no seed, outcome or policy selection.

The 3.5 state digest uses repr, which depends on initial dictionary insertion
order. Use the same input factory and require *both* value and digest equality.
Keep the failed prefix control and all of its costs, including the pause. The
first complete group must reproduce all physical receipts of the failed one.
"""
import datetime as dt
import gc
import sys
import time
import threading
import traceback
from pathlib import Path

from tests import stage36_study as study
from tests.stage36_plan import (digest, sha, protected, BASE, helpers, load_original,
                                cohort, ARMS, LOCKS)
from tests.stage35_plan import _new
from tests.stage34c_study import now, offline, read, ROOT

ROOT_ID="stage3_6-20261220-1747"
PIN="11108cb9bb071f2f38b1df884c785f6eeb115d2b118c73410a965ffc153fa1ba"
FAILED="68c5f26a9806ef2cfefbfe7a95a6dceabe231e65267d647582bd5f52f3959369"
LEDGER="d97e2c68708148758b2d749e3bb589ac9ceed619ac9617f465c80501bb148348"


class Cumulative(study.Meter):
    def __init__(self,out,first):
        super().__init__(out)
        self.cpu_initial=first["cost"]["cpu_s"]
        self.previous_end=dt.datetime.fromisoformat(first["finished"])
        self.offset=first["cost"]["wall_s"]+(dt.datetime.now(dt.timezone.utc)-self.previous_end).total_seconds()
        self.start=time.perf_counter()
        self.used.update(short=6)
        self.status.update(initial_run=first,attempts=first["attempts"].copy(),admissions=first["admissions"].copy(),
                           passed=first["passed"],tests=first["tests"],protocol_sha256=PIN,first_open=first["first_open"],
                           at_freeze=first["at_freeze"],frozen=first["frozen"],before_sha256=first["before_sha256"],
                           technical_recheck="U:000 only; four additional short calls after insertion-order failure. "
                           "Original no-restart rule deviated once. No discretionary outcome retry.",
                           elapsed_includes_pause=True)

    def snapshot(self):
        return dict(self.used,cpu_s=time.process_time()+self.cpu_initial,wall_s=self.offset+time.perf_counter()-self.start)


def compare_calibration(bad,fixed):
    changed={}
    for name in ARMS:
        a,b=bad["arms"][name],fixed["arms"][name]
        diff=[k for k in sorted(a) if digest(a[k])!=digest(b[k])]
        assert set(diff)<=set("attack_state frames state48 windows focal".split()),diff
        for w,z in zip(a["windows"],b["windows"],strict=True):
            assert digest({**w,"state":z["state"]})==digest(z)
        assert a["focal"]["state"]!=b["focal"]["state"]
        for field in ("attack_state","frames"):
            for l,r in zip(a[field],b[field],strict=True):
                for left,right in zip(l,r,strict=True):
                    if left!=right:
                        assert all(isinstance(h,str) and len(h)==64 for h in (left,right))
        changed[name]=dict(different_fields=diff,events=a["events"],terminal=a["terminal"],
             common_prefix=a["focal"]["prefix"],first_state=a["focal"]["state"],ordered_state=b["focal"]["state"])
    return changed


def work(out,m,original):
    ev=read(out/study.E)
    p=ev["protocol"]
    assert ev["protocol_sha256"]==digest(p)==PIN and digest(ev["audit"])==p["audit_sha256"]
    assert len(ev["records"])==1 and ev["records"][0]["status"]=="incomplete"
    bad=ev["records"][0]
    assert bad["id"]=="U:000" and original["including_cleanup"]["short"]==6
    pinset=helpers()
    assert all(pinset[k]==v for k,v in p["source_pins"].items()) and digest(protected())==BASE
    prior=load_original()
    archive={r["id"]:r for r in prior["records"] if r["group"]=="fresh"}
    del prior
    ordered=_new(False)+cohort(False)+cohort(True)
    specs=[]
    for spec,factory in zip(p["inputs"],ordered,strict=True):
        assert spec["id"]==factory["id"] and spec["initial"]==factory["initial"]
        assert spec["input"]==digest(factory["initial"])
        specs.append(dict(spec,initial=factory["initial"]))
    assert digest(specs)==digest(p["inputs"])
    # The original failed row remains the first row in the very same journal.
    log=study.Journal.__new__(study.Journal)
    log.path=out/study.E
    assert log.path.read_bytes().endswith(b"]}")
    log.n,log.offset,log.tail=1,log.path.stat().st_size-2,{}
    amendment=dict(utc=now(),source_pins=pinset,original_ledger_sha256=LEDGER,failed_checkpoint_sha256=FAILED,
        protocol_sha256=PIN,canonical_inputs_sha256=digest(specs),reason=m.status["technical_recheck"],
        correction="Restore 3.5 _new(False) mapping insertion order, including zone_trauma and snapshot_diagnostics. "
        "Require exact old repr stamps, and full equality of events, RNG, costs, physical windows and outcomes with "
        "the failed calibration. Never use an incomplete row. No change to schedule, seeds, arms or thresholds. "
        "Count both attempts including cleanup and downtime; stop on any other mismatch.")
    log.update(technical_amendment=amendment)
    m.status.update(state="resume_sealed",amendment_sha256=digest(amendment))
    m.commit()
    assert digest(read(log.path)["technical_amendment"])==m.status["amendment_sha256"]
    print("RESUME",m.snapshot(),m.status["amendment_sha256"],flush=True)
    study.reject_concurrent()
    m.status["state"]="running"
    for s in specs:
        if s["group"]!="U":continue
        origin=archive[s["id"]]
        if not s["planned_override"]:
            log.update(study.held(s,origin))
            continue
        reserve=3 if origin["arms"]["native"]["focal"]["proposed"]=="jab" else 4
        if not m.admit(s["id"],"short",reserve,72):
            raise TimeoutError("cannot reserve group")
        study.execute(s,m,log,ARMS,origin)
        if s["id"]=="U:000":
            proof=compare_calibration(bad,read(log.path)["records"][1])
            log.update(order_control=proof)
            m.status.update(calibration=dict(short=m.used["short"],recheck_ticks=m.ticks,proof=digest(proof)))
            print("ORDER VERIFIED",m.snapshot(),flush=True)
    del archive
    gc.collect()
    print("U complete",m.snapshot(),flush=True)
    heldout=[]
    for i,s in enumerate(x for x in specs if x["group"]=="fresh"):
        if not m.admit(s["id"],"short",6 if i==0 else 4,96):break
        heldout.append(study.execute(s,m,log,ARMS,first=i==0))
        if (i+1)%12==0:print("FRESH",i+1,m.snapshot(),flush=True)
    gate=study.admission(heldout)
    full_labels=["N"]+[k for k in ("F","J") if gate[k]["pass_gate"]]
    log.update(admission=gate)
    m.status.update(state="pilot_decided",decision=digest(gate),decision_at=now(),full_labels=full_labels)
    m.commit()
    assert read(out/study.E)["admission"]==gate
    print("GATE",gate,m.snapshot(),flush=True)
    if len(full_labels)>1:
        for s in (x for x in specs if x["group"]=="full"):
            if not m.admit(s["id"],"full",len(full_labels),550):break
            study.execute(s,m,log,full_labels)
            print(s["id"],m.snapshot(),flush=True)
    assert helpers()==pinset and digest(protected())==BASE
    m.status.update(state="complete",measured_sha256=sha(out/study.E))


def main():
    import psutil
    assert __debug__ and sys.dont_write_bytecode
    offline()
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    out=ROOT/"artifacts"/ROOT_ID
    with study.locked(LOCKS[0]),study.locked(LOCKS[1]):
        study.reject_concurrent()
        assert sha(out/study.E)==FAILED and sha(out/study.V)==LEDGER
        first=read(out/study.V)
        m=Cumulative(out,first)
        m.commit()
        watcher=threading.Thread(target=m.watch,daemon=True)
        watcher.start()
        try:
            work(out,m,first)
        except Exception:
            m.status["errors"].append(dict(stage=m.status["state"],traceback=traceback.format_exc()))
            m.status["state"]="stopped"
        finally:
            gc.collect()
            m.done.set()
            watcher.join()
    m.status.update(finished=now(),including_cleanup=m.snapshot())
    m.commit()
    print("END",m.snapshot(),m.status["state"],m.status["errors"],flush=True)
    return int(bool(m.status["errors"]))


if __name__=="__main__":
    raise SystemExit(main())
