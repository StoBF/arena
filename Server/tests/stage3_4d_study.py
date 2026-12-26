"""One serialized freeze + run. Use python -B -X utf8 -m tests.stage3_4d_study RUN-ID from Server."""
import time
START = time.perf_counter()
import gc
import io
import os
from pathlib import Path
import re
import sys
import threading
import traceback
import unittest

from tests.stage3_4b_study import locked
from tests.stage34c_study import offline, now, read, encode, ROOT, LIMITS, LOCK

EVIDENCE = "learning_evidence.json"
VERIFY = "verification.json"
CPU_SOFT, WALL_SOFT = 300, 1390


def write(path, value):
    with path.open("wb") as file:
        file.write(encode(value))
        file.flush()


def reject_concurrent():
    import psutil
    for p in psutil.process_iter(("pid","name")):
        if p.pid == os.getpid() or not (p.info["name"] or "").lower().startswith(("python","godot")):
            continue
        try:
            args=" ".join(p.cmdline()).lower().replace("\\","/")
        except (psutil.AccessDenied,psutil.NoSuchProcess):
            continue
        if any(s in args for s in ("stage3_4a_scc","scc_database_diagnostics-","scc_import_timeout-","server_control/runner.py",
                                    "stage3_4a_budget","stage3_4b_study","tests.stage34c_study",
                                    "test_server_control_", "test_control_center_prepare", "test_operational_health")):
            raise RuntimeError("concurrent SCC or other benchmark")


class Meter:
    def __init__(self, path):
        self.path=path
        self.stop=threading.Event()
        self.status=dict(pid=os.getpid(),start=now(),python=sys.version,exclusive=LOCK,attempts=[],
                         errors=[],batch=[],tests=[],state="preflight")
        self.used=dict(short=0,full=0)

    def cost(self):
        return dict(self.used,cpu_s=time.process_time(),wall_s=time.perf_counter()-START)

    def save(self):
        self.status["cost"]=self.cost()
        write(self.path,self.status)

    def check(self):
        c=self.cost()
        if c["cpu_s"]>=CPU_SOFT or c["wall_s"]>=WALL_SOFT:
            raise TimeoutError("cleanup reservation")

    def book(self,kind,key,name):
        self.check()
        if self.used[kind]>=LIMITS[kind]:
            raise TimeoutError("execution ceiling")
        self.used[kind]+=1
        self.status["attempts"].append([kind,key,name])
        self.save()

    def watch(self):
        while not self.stop.wait(.2):
            c=self.cost()
            if c["cpu_s"]>=320 or c["wall_s"]>=1480:
                try:
                    self.status["state"]="watchdog"
                    self.save()
                finally:
                    os._exit(124)


class Evidence:
    """A valid self-contained checkpoint after each finished case, including on a soft cap."""
    def __init__(self,path,head):
        write(path,dict(head,parry=[],cases=[]))
        self.path=path
        self.head=head
        self.parry=[]
        self.count=0

    def emit(self,result):
        self.parry.append(result)
        write(self.path,dict(self.head,parry=self.parry,cases=[]))

    def open(self):
        doc=read(self.path)
        assert not doc.pop("cases")
        self.prefix=encode(doc)[:-1]+b',"cases":['
        with self.path.open("wb") as f:
            f.write(self.prefix+b"]}")
        self.offset=len(self.prefix)

    def append(self,case):
        data=encode(case)
        with self.path.open("r+b") as f:
            f.seek(self.offset)
            if self.count:f.write(b",")
            f.write(data)
            self.offset=f.tell()
            f.write(b"]}")
            self.count+=1


def stamp(run):
    return {k:run[k] for k in ("events","terminal","ticks","rng","event_count","end")}


def execute(spec,controls,meter,checkpoint):
    from app.schemas.combat_v2_replay import InitialBattleState
    from tests.stage3_4d_arms import ARMS, play, matches
    from tests.stage3_4d_analysis import summarize_arms
    from tests.stage3_4d_plan import digest
    key,kind=spec["id"],spec["kind"]
    case=dict(id=key,kind=kind,cohort=spec["cohort"],learner=spec["learner"],opponent=spec["opponent"],
              input=spec["input"],status="incomplete",arms={},aliases={},controls={})
    def one(name):
        init=InitialBattleState.model_validate(spec["initial"])
        assert digest(init.model_dump(mode="json"))==spec["input"]
        meter.book(kind,key,name)
        value=play(init,spec["own"],"ordinary" if name=="restore" else name,48 if kind=="short" else 1200)
        assert digest(init.model_dump(mode="json"))==spec["input"]
        return value
    try:
        if controls:
            for name in ("plain","bare"):
                case["controls"][name]=one(name)
        for name in ARMS:
            alias=next((k for k,r in case["arms"].items() if matches(r,name)),None)
            if alias is None:
                row=one(name)
                case["arms"][name]=row
                assert row["input"]==spec["input"] and row["own"]==spec["own"]
                if name=="ordinary":
                    assert all(row[k]==v for k,v in spec.get("proof",{}).items()),("original",key)
                else:
                    assert row["rng"]["initial"]==case["arms"]["ordinary"]["rng"]["initial"]
            else:
                case["aliases"][name]=alias
        if controls:
            restored=one("restore")
            case["controls"]["restore"]=stamp(restored)
            original=case["arms"]["ordinary"]
            assert restored==original
            for receipt in case["controls"].values():
                assert all(original[k]==v for k,v in receipt.items() if v is not None)
        summarize_arms(case)
        case["status"]="complete"
        return case
    finally:
        case["cost_after"]=meter.cost()
        checkpoint.append(case)
        gc.collect()


def admit(meter,groups,cohort,reason):
    n=len(groups)
    count=5*n+3
    c=meter.cost()
    if not reason:
        why="no_predeclared_trigger"
    elif c["full"]+count>LIMITS["full"]:
        why="insufficient_slots_for_complete_batch"
    elif c["cpu_s"]+4*count>=CPU_SOFT or c["wall_s"]+16*count>=WALL_SOFT:
        why="insufficient_cost_reservation"
    else:
        why="admitted"
    meter.status["batch"].append(dict(cohort=cohort,trigger=bool(reason),n=n,cost=c,reserve=count,decision=why))
    meter.save()
    return why=="admitted"


def run(path,meter):
    from tests.stage3_4d_plan import freeze_data, digest, sources, sha
    from tests import stage3_4d_parry as parry
    from tests.stage3_4d_analysis import triggers
    reject_concurrent()
    checks=unittest.TestLoader().loadTestsFromNames(
        ["tests.test_stage3_4d_arms","tests.test_stage3_4d_analysis"])
    def names(group):
        for x in group:
            if isinstance(x,unittest.TestSuite):yield from names(x)
            else:yield x.id()
    meter.status["tests"]=list(names(checks))
    outcome=unittest.TextTestRunner(stream=io.StringIO(),verbosity=1).run(checks)
    assert outcome.wasSuccessful() and not outcome.skipped, (outcome.failures,outcome.errors)
    history,plan=freeze_data()
    pin=digest(plan)
    log=Evidence(path/EVIDENCE,dict(schema="stage3_4d_measurements_v1",history=history,
        protocol=plan,protocol_sha256=pin))
    archived=read(path/EVIDENCE)
    assert digest(archived["protocol"])==pin and digest(archived["history"])==plan["history_sha256"]
    assert sources()==plan["source_sha256"]
    meter.status.update(state="frozen",protocol_sha256=pin,freeze_cost=meter.cost(),
                        before_interventions=sha(path/EVIDENCE),frozen=now())
    meter.save()
    print("FROZEN",pin,meter.cost(),flush=True)
    reject_concurrent()
    meter.status.update(state="running",first_open=now())
    idx=iter((x["spec"]["id"],name) for x in plan["parry"]["inputs"] for name in plan["parry"]["requests"])
    def charge():
        meter.book("short",*next(idx))
    try:
        parry.run(log.emit,charge)
        assert next(idx,None) is None
    except TimeoutError:
        raise
    except Exception:
        meter.status["errors"].append(dict(lane="historical_parry",error=traceback.format_exc()))
    log.open()
    cases=[]
    for group in ("inspected_short","mechanics","fresh","full_pilot","inspected_full"):
        specs=[x for x in plan["cases"] if x["cohort"]==group]
        if specs[0]["kind"]=="full":
            signals=triggers(cases)
            meter.status["triggers"]=signals
            reason=signals["benefit"] or (group=="inspected_full" and signals["offense_risk"])
            if not admit(meter,specs,group,reason):
                continue
        for i,spec in enumerate(specs):
            case=execute(spec,i==0,meter,log)
            cases.append({k:case[k] for k in ("id","kind","status","focal")})
            if (i+1)%32==0 or i+1==len(specs) or spec["kind"]=="full":
                print(group,i+1,meter.cost(),flush=True)
    assert sources()==plan["source_sha256"]
    meter.status.update(state="complete" if not meter.status["errors"] else "partial",
                        measured_sha256=sha(path/EVIDENCE))


def main(run_id):
    assert re.fullmatch(r"\d{8}-\d{4,6}",run_id) and sys.dont_write_bytecode and __debug__
    offline()
    out=ROOT/"artifacts"/("stage3_4d-"+run_id)
    with locked(r"Local\ARENA_QA_benchmark_exclusive"), locked(LOCK):
        reject_concurrent()
        out.mkdir()
        meter=Meter(out/VERIFY)
        meter.save()
        watcher=threading.Thread(target=meter.watch,daemon=True)
        watcher.start()
        try:
            run(out,meter)
        except Exception:
            meter.status["errors"].append(dict(lane=meter.status["state"],error=traceback.format_exc()))
            meter.status["state"]="stopped"
        finally:
            gc.collect()
            meter.stop.set()
            watcher.join()
    meter.status.update(finished=now(),including_cleanup=meter.cost())
    meter.save()
    print("CLOSED",meter.status["state"],meter.cost(),meter.status["errors"],flush=True)
    return int(bool(meter.status["errors"]))


if __name__=="__main__":
    raise SystemExit(main(sys.argv[1]))
