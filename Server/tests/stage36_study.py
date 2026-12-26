"""Single-use Windows offline study; invoke from Server with -B and no optimization."""
import time
START=time.perf_counter()
import gc
import io
import re
import sys
import threading
import traceback
import unittest

from tests.stage34c_study import offline, now, ROOT, SERVER, read
from tests.stage3_4d_study import reject_concurrent
from tests.stage35_study import Journal, Meter as BaseMeter, stamp, same_prefix
from tests.stage35_compare import compare, SCHEMA
from tests.stage36_plan import BASE, LOCKS, ARMS, freeze, digest, sha, protected, helpers
from tests.stage36_analysis import attach, compressed, admission, arm
from tests.stage3_4b_study import locked

E="learning_evidence.json"
V="verification.json"


class Meter(BaseMeter):
    def __init__(self,out):
        super().__init__(out)
        self.full_costs=[]

    def snapshot(self):
        return dict(self.used,cpu_s=time.process_time(),wall_s=time.perf_counter()-START)

    def charge(self,start,run):
        super().charge(start,run)
        if run["execution_horizon"]==1200:
            end=self.snapshot()
            self.full_costs.append((end["cpu_s"]-start["cpu_s"],end["wall_s"]-start["wall_s"]))

    def admit(self,group,kind,count,ticks):
        budget=self.snapshot()
        cpu=1.15*self.cpu/max(self.ticks,1)*ticks
        wall=1.15*self.wall/max(self.ticks,1)*ticks
        if kind=="full":
            cpu=max(cpu,3.25,1.15*max((x[0] for x in self.full_costs),default=0))
            wall=max(wall,14,1.15*max((x[1] for x in self.full_costs),default=0))
        else:
            cpu=max(.45,cpu)
            wall=max(2,wall)
        ok=(self.used[kind]+count<=self.status["limits"][kind] and
            budget["cpu_s"]+count*cpu<300 and budget["wall_s"]+count*wall<1380)
        self.status["admissions"].append(dict(id=group,kind=kind,reserve=count,elapsed=budget,
              estimate_cpu_s=cpu*count,estimate_wall_s=wall*count,observed_ticks=self.ticks,admitted=ok))
        self.commit()
        return ok


def _check_anchor(spec,label,trace,previous):
    ref=spec["archive"][label]
    if ref is None:
        assert label=="F" and spec["planned_override"]
        return "missing_in_35"
    raw=previous["arms"][ref["physical"]]
    assert digest(raw)==ref["trace"]
    assert spec["input"]==raw["input"]==trace["input"]
    assert all(value==ref[k] for k,value in stamp(trace).items()),(spec["id"],label,"stamp")
    assert trace["order"]==raw["order"] and same_prefix(raw["focal"],trace["focal"])
    # The controller annotations differ, but these are full physical receipts,
    # including later decisions, earlier same-tick damage, payments, and rolls.
    for field in ("attacks","action_timing","chains","flow","draws","zones","posture","timeline",
                  "defense","cadence","proposals","contact_state","final_hp"):
        assert digest(trace[field])==digest(raw[field]),(spec["id"],label,field)
    before,after=raw["windows"],trace["windows"]
    assert len(before)==len(after)
    for i,(l,r) in enumerate(zip(before,after,strict=True)):
        assert same_prefix(l,r)
        assert all(l[k]==r[k] for k in ("native","proposed","applied","selected","realized","cost",
                                        "charge_seq","start_seq","roll","willingness"))
        if i:assert not r["applied"] and r["selected"]==r["native"]
    return "verified_35"


def _bind(spec,record,labels,previous=None):
    from tests.stage36_kernel import matches,projection
    base=record["arms"]["N"]
    first=base["focal"]
    keys=("tick","previous_seq","own","target")
    if spec["group"]=="U":
        assert (None if first is None else {k:first[k]for k in keys})==spec["key"]
        assert bool(first and projection(first,"N")["mask"])==bool(spec["planned_override"])
    record.update(tick=first["tick"] if first else None,proposed=first["proposed"] if first else None,
                  native=first["native"] if first else None,mask=bool(first and projection(first,"N")["mask"]))
    for label in labels:
        b=arm(record,label)
        assert b["input"]==spec["input"] and b["own"]==spec["own"]
        assert b["order"]==base["order"] and b["rng"]["initial"]==base["rng"]["initial"]
        assert b.get("execution_horizon",72)==spec["execution_horizon"]
        assert same_prefix(first,b["focal"])
        assert matches(b,label),(spec["id"],label,"action or cost")
        if first:
            assert first["proposed"]==b["focal"]["proposed"]
        if spec["group"]!="full":
            assert sum(w["applied"] for w in b["windows"])==int(first is not None)
        else:
            assert all(w["applied"] for w in b["windows"])
        proof=dict(same_input=True,predecision_equal=True,checked_decisions=len(b["windows"]),
                   first_request=projection(first,label),matched_debits=True,order_equal=True,
                   final_events=b["events"],final_rng=b["rng"],terminal=b["terminal"])
        if previous is not None:
            proof["archive"]=_check_anchor(spec,label,b,previous)
        record["alignment"][label]=proof
    return record


def shell(spec):
    r={k:spec[k]for k in ("id","input","group","learner","opponent","own","side","role",
                          "execution_horizon","template_kind")}
    return dict(r,status="incomplete",arms={},aliases={},controls={},alignment={},comparison={},tick=None)


def held(spec,previous):
    # These inputs have no enrolled tactical decline. An identical sequence
    # of choices is proved at every offered tick, not inferred from scores.
    assert spec["group"]=="U" and not spec["planned_override"]
    r=shell(spec)
    r["arms"]["N"]=previous["arms"]["native"]
    r["aliases"].update(F="N",J="N")
    r["borrowed"]=["N"]
    _bind(spec,r,ARMS,previous)
    attach(r)
    r["status"]="complete"
    return r


def execute(spec,meter,log,labels,previous=None,first=False):
    from app.schemas.combat_v2_replay import InitialBattleState
    from tests.stage36_kernel import play,matches
    r=shell(spec)
    group=spec["group"]
    full=group=="full"
    horizon=spec["execution_horizon"]
    arms=r["arms"]
    checks=r["controls"]
    r["borrowed"]=[]

    def one(name):
        init=InitialBattleState.model_validate(spec["initial"])
        assert digest(init.model_dump(mode="json"))==spec["input"]
        meter.book("full" if full else "short",spec["id"],name,horizon)
        start=meter.snapshot()
        value=play(init,spec["own"],horizon,"N" if name=="restore" else name,
                   key=spec["key"],every=full)
        meter.charge(start,value)
        assert digest(init.model_dump(mode="json"))==spec["input"]
        return value

    try:
        if first:
            for name in ("plain","bare"):
                checks[name]=one(name)
        base=arms["N"]=one("N")
        for label in labels[1:]:
            other=None if full else next((k for k,b in arms.items() if matches(b,label)),None)
            if other is None:
                arms[label]=one(label)
            else:
                r["aliases"][label]=other
        if not full and (len(arms)>1 or first):
            restored=one("restore")
            checks["restore"]=stamp(restored)
            assert restored==base,(spec["id"],"restoration")
        for name,ctrl in checks.items():
            assert all(v is None or base[k]==v for k,v in ctrl.items()),(spec["id"],name)
        _bind(spec,r,labels,previous)
        for label,ref in (("F","N"),("J","N"),("J","F")):
            if label not in labels or ref not in labels:continue
            u,b=arm(r,ref),arm(r,label)
            if b is u:
                r["comparison"][label+"-"+ref]=dict(alias=True)
                continue
            item=compare(u,b,spec["own"],r["tick"])
            assert item["prefix_equal"] if r["tick"] is not None else u["events"]==b["events"]
            r["comparison"][label+"-"+ref]=item
        attach(r)
        r["status"]="complete"
        return compressed(r)
    finally:
        for b in arms.values():b.pop("event_log",None)
        r["budget_after"]=meter.snapshot()
        log.update(r)
        gc.collect()


def test_logic(meter):
    paths=sorted("tests."+p.stem for p in (SERVER/"tests").glob("test_stage36_*.py"))
    jobs=unittest.defaultTestLoader.loadTestsFromNames(paths)
    def names(group):
        if isinstance(group,unittest.TestSuite):
            for member in group:yield from names(member)
        else:yield group.id()
    meter.status["tests"]=list(names(jobs))
    result=unittest.TextTestRunner(stream=io.StringIO()).run(jobs)
    if not result.wasSuccessful() or result.skipped:
        raise AssertionError((result.failures,result.errors))
    meter.status.update(passed=result.testsRun)


def run(out,meter):
    plan,audit,archive=freeze(out.name)
    test_logic(meter)
    plan.update(comparison_columns=SCHEMA,record_schema=dict(
        key="id joins protocol.inputs; raw windows contain local previous_seq only. archive links authenticated physical paths.",
        cohorts="U=old, S=fresh W<=47 only, D=separate full. Raw attacks reuse stage 3.5 columns. Duration in trace ticks is last tick on elimination, exclusive horizon at time_limit.",
        controls="plain no instrumentation; bare boundary state/RNG; restore N after alternatives. aliases map only within same snapshot and same timing/decision/action sequence.",
        outcomes="cuts use result_seq >= pre-choice event count; 71 absolute; others relative. whole includes lethal tick. No window = null absolute exchange and zero paired change. Chain STA reported, not subtracted again.",
        labels="N original; F original proposal accepted; J jab for exactly the same reserve mask. Each physical full path uses its own subsequent windows."),
        calibration="First short calibration U:000 six executions. Later short reserve max(.45 CPU, 2 elapsed floors respectively, 1.15 x observed cost per tick) times worst count. Full uses 550 ticks cost estimate, 1.15 x highest completed full cost or floors, whichever is larger.")
    pin=digest(plan)
    log=Journal(out/E,dict(schema="stage36_paths_v1",protocol=plan,protocol_sha256=pin,audit=audit))
    saved=read(out/E)
    assert digest(saved["protocol"])==pin and digest(saved["audit"])==plan["audit_sha256"]
    assert helpers()==plan["source_pins"] and digest(protected())==BASE
    meter.status.update(state="frozen",frozen=now(),before_sha256=sha(out/E),protocol_sha256=pin,at_freeze=meter.snapshot())
    meter.commit()
    print("FROZEN",pin,meter.snapshot(),flush=True)
    reject_concurrent()
    meter.status.update(state="running",first_open=now())
    specs=plan["inputs"]
    for s in specs:
        if s["group"]!="U":continue
        origin=archive[s["id"]]
        if not s["planned_override"]:
            log.update(held(s,origin))
            continue
        first=s["id"]=="U:000"
        reserve=3 if origin["arms"]["native"]["focal"]["proposed"]=="jab" else 4
        if not meter.admit(s["id"],"short",6 if first else reserve,72):
            raise TimeoutError("cannot safely dispatch all inspected arms")
        execute(s,meter,log,ARMS,origin,first)
        if first:
            meter.status["calibration"]=dict(n=meter.used["short"],ticks=meter.ticks,cpu_s=meter.cpu,wall_s=meter.wall)
            print("CONTROL",meter.status["calibration"],flush=True)
    del archive
    gc.collect()
    print("U complete",meter.snapshot(),flush=True)
    heldout=[]
    for i,s in enumerate(x for x in specs if x["group"]=="fresh"):
        if not meter.admit(s["id"],"short",6 if i==0 else 4,96):break
        heldout.append(execute(s,meter,log,ARMS,first=i==0))
        if (i+1)%12==0:print("FRESH",i+1,meter.snapshot(),flush=True)
    gate=admission(heldout)
    full_labels=["N"]+[k for k in ("F","J") if gate[k]["pass_gate"]]
    log.update(admission=gate)
    meter.status.update(state="pilot_decided",decision=digest(gate),decision_at=now(),full_labels=full_labels)
    meter.commit()
    assert read(out/E)["admission"]==gate
    print("GATE",gate,meter.snapshot(),flush=True)
    if len(full_labels)>1:
        for s in (x for x in specs if x["group"]=="full"):
            if not meter.admit(s["id"],"full",len(full_labels),550):break
            execute(s,meter,log,full_labels)
            print(s["id"],meter.snapshot(),flush=True)
    assert helpers()==plan["source_pins"] and digest(protected())==BASE
    meter.status.update(state="complete",measured_sha256=sha(out/E))


def main(run_id):
    import psutil
    if not __debug__ or not sys.dont_write_bytecode or not re.fullmatch(r"\d{8}-\d{4,6}",run_id):
        raise SystemExit("use -B, assertions and a new run ID")
    offline()
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    out=ROOT/"artifacts"/("stage3_6-"+run_id)
    with locked(LOCKS[0]),locked(LOCKS[1]):
        reject_concurrent()
        out.mkdir()
        meter=Meter(out)
        meter.commit()
        watcher=threading.Thread(target=meter.watch,daemon=True)
        watcher.start()
        try:
            run(out,meter)
        except Exception:
            meter.status["errors"].append(dict(stage=meter.status["state"],traceback=traceback.format_exc()))
            meter.status["state"]="stopped"
        finally:
            gc.collect()
            meter.done.set()
            watcher.join()
    meter.status.update(finished=now(),including_cleanup=meter.snapshot())
    meter.commit()
    print("END",meter.snapshot(),meter.status["state"],meter.status["errors"],flush=True)
    return int(bool(meter.status["errors"]))


if __name__=="__main__":
    raise SystemExit(main(sys.argv[1]))
