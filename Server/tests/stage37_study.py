"""Two serial, separately invoked Windows processes. One shared ledger. No resampling."""
import time
START=time.perf_counter()
import datetime as dt
import gc
import io
import os
import sys
import threading
import traceback
import unittest

from tests.stage3_4b_study import locked
from tests.stage3_4d_study import reject_concurrent
from tests.stage34c_study import ROOT, SERVER, offline, now, read, encode, write
from tests.stage35_study import Journal
from tests.stage37_plan import (plan, schedule, archive, sources, protected, sha, digest, BASE,
                                LOCKS, LIMITS, CHOICES)
from tests import stage37_score as scores, stage37_model as model

OUT=ROOT/"artifacts/stage3_7-20261220-1839"
E,V,T=[OUT/k for k in ("learning_evidence.json","verification.json","ordinary.lab.json")]


def admission(current,kind,count,price_cpu,price_wall):
    return (current[kind]+count<=LIMITS[kind] and current["cpu_s"]+count*price_cpu<300
            and current["wall_s"]+count*price_wall<1380)


def choose_size(used,cost):
    rows=[]
    for practice,test in CHOICES:
        # A+B; max three distinct actions per E, plus six physical P in each process.
        count=practice*12+test*18+12
        ticks=practice*12*56+(test*18+12)*96
        cpu=18+ticks*cost[0]*1.12
        wall=65+ticks*cost[1]*1.2
        ok=admission(used,"short",count,cpu/count,wall/count)
        rows.append(dict(size=[practice,test],ticks=ticks,upper_count=count,cpu_s=cpu,wall_s=wall,affordable=ok))
    return dict(observed=used,per_tick=cost,options=rows,selected=next((x["size"]for x in rows if x["affordable"]),None),
                rule="First affordable ordered balanced schedule; short study first. No outcome, estimates use calibration instrumented calls only. Pilot requires separate admission of 36.")


class Meter:
    def __init__(self,phase):
        self.done=threading.Event()
        if phase=="train":
            self.status=dict(limits=LIMITS,locks=LOCKS,priority="NORMAL_PRIORITY_CLASS",attempts=[],admissions=[],
                             errors=[],phases=[],python=sys.version,started=now())
            self.start,self.prev_cpu,self.offset=START,0.,0.
        else:
            prev=self.status=read(V)
            assert prev["state"]=="trained" and sha(E)==prev["handoff_sha256"] and not prev["errors"]
            before=prev["including_cleanup"]
            pause=(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(prev["finished"])).total_seconds()
            self.start,self.prev_cpu,self.offset=time.perf_counter(),before["cpu_s"],before["wall_s"]+pause
        self.used={k:sum(a["kind"]==k for a in self.status["attempts"])for k in ("short","full")}
        self.phase=phase
        self.status["phases"].append(dict(name=phase,started=now(),pid=os.getpid(),start_cost=self.snapshot()))
        self.status["state"]=phase
        self.commit()

    def snapshot(self):
        return dict(self.used,cpu_s=self.prev_cpu+time.process_time(),wall_s=self.offset+time.perf_counter()-self.start)

    def commit(self):
        self.status["cost"]=self.snapshot()
        write(V,self.status)

    def watch(self):
        while not self.done.wait(.2):
            c=self.snapshot()
            if c["cpu_s"]>=320 or c["wall_s"]>=1480:
                try:
                    self.status["state"]="watchdog"
                    self.commit()
                finally:os._exit(124)

    def per_tick(self):
        paid=[q for q in self.status["attempts"] if q["status"]=="ok" and q["label"] not in ("plain","bare")]
        total=sum(q["elapsed_ticks"]for q in paid)
        if not total:return [.012,.035]
        return [sum(q[k]for q in paid)/total for k in ("cpu_s","wall_s")]

    def reserve(self,key,count,ticks,full=False):
        c=self.snapshot()
        kind="full" if full else "short"
        cpu,wall=self.per_tick()
        rate=max(.25,cpu*1.15*ticks)
        delay=max(1.,wall*1.2*ticks)
        ok=admission(c,kind,count,rate,delay)
        self.status["admissions"].append(dict(id=key,before=c,kind=kind,count=count,estimate_ticks=ticks,
             estimated_cpu_s=count*rate,estimated_wall_s=count*delay,admitted=ok))
        self.commit()
        return ok

    def one(self,spec,label,policy,pair,movement=False):
        from app.schemas.combat_v2_replay import InitialBattleState
        from tests.stage37_kernel import play
        limit=spec["execution_horizon"]
        full=limit==1200
        kind="full" if full else "short"
        c=self.snapshot()
        if not admission(c,kind,1,0,0):raise TimeoutError("cleanup reservation")
        self.used[kind]+=1
        attempt=dict(id=spec["id"],label=label,phase=self.phase,kind=kind,limit=limit,status="booked")
        self.status["attempts"].append(attempt)
        self.commit()
        start=self.snapshot()
        try:
            state=InitialBattleState.model_validate(spec["initial"])
            assert digest(state.model_dump(mode="json"))==spec["input"]
            b=play(state,spec["own"],limit,policy,pair=pair,enroll=spec.get("enroll") or 47,every=full,movement=movement)
            attempt.update(status="ok",events=b["events"],elapsed_ticks=b["ticks"]+int(b["end"]!="time_limit"))
            return b
        except Exception as ex:
            attempt.update(status="expected_exception" if type(ex) is ControlException else "failed",exception=type(ex).__name__)
            raise
        finally:
            end=self.snapshot()
            attempt.update(cpu_s=end["cpu_s"]-start["cpu_s"],wall_s=end["wall_s"]-start["wall_s"])
            self.commit()


class ControlException(Exception):pass


def calibrate(m,audit,prior):
    from tests.stage36_plan import cohort
    from tests.stage37_kernel import stamp,matches,same_prefix
    from app.services.combat_v2 import simulation_kernel as k, attack_variant_runtime as vr, parry_runtime
    def methods():
        return (k.select_basic_attack_variant,k.choose_chain,parry_runtime.preview_parry_decision,vr.preview_basic_attack_variant)
    actual=methods()
    pair=audit["pair"]
    fixtures=cohort(False)
    spec=dict(fixtures[0],execution_horizon=56,enroll=31)
    lonely=fixtures[10]
    for s in (spec,lonely):
        assert s["input"]==next(x["input"]for x in prior["inputs"]if x["id"]==s["id"])
    p=dict(schema="stage37_controls_v1",inputs=[spec,lonely],pair=pair,choices=CHOICES,source_pins=sources(),
          coverage=digest(audit),order="Archived S:000 plain,bare,N,same,opposite,N,exception,N at 56; S:010 N movement 96. No labels. Timing only.",
          budget="First feasible 24/8,20/8,16/8,12/8,12/6,10/6,8/4. Max 2 T runs, 3 E, 12 reload controls; measured instrumented time/tick x1.12 CPU x1.20 elapsed +18/65 reserve; 300/1380 dispatch.")
    controls={}
    header=dict(calibration_protocol=p,calibration_sha256=digest(p),audit=audit,controls=controls)
    write(E,header)
    m.status.update(calibration_sha256=digest(p),pre_control=m.snapshot())
    m.commit()
    assert m.reserve("S:000",8,56)
    try:
        for label in ("plain","bare","N","same","opposite","restore","exception","after_exception"):
            if label=="exception":
                def fail(view):raise ControlException("synthetic fail before selection")
                try:m.one(spec,label,fail,pair)
                except ControlException:
                    assert actual==methods()
                    controls["exception"]=dict(raised=True,methods_restored=True)
                    continue
                raise AssertionError("calibration never reached the selector")
            policy=label if label in ("plain","bare","same") else "N"
            if label=="opposite":
                w=controls["N"]["focal"]
                assert w
                policy=next(x for x in pair if x!=w["native"])
            controls[label]=m.one(spec,label,policy,pair)
            assert actual==methods()
        native=controls["N"]
        assert native["focal"] and matches(native,"N")
        for label in ("plain","bare","same","restore","after_exception"):
            assert all(v is None or native[k]==v for k,v in stamp(controls[label]).items())
        assert native==controls["restore"]==controls["after_exception"]
        assert matches(controls["same"],"same") and scores.departure(native,controls["same"]) is None
        assert same_prefix(native["focal"],controls["opposite"]["focal"]) and scores.departure(native,controls["opposite"])
        assert m.reserve("S:010",1,96)
        z=controls["S:010"]=m.one(lonely,"movement","N",pair,True)
        assert all(z[k]==audit["no_start"][k]for k in ("events","terminal","rng","end_sta"))
        assert not z["starts"] and not z["focal"] and z["end"]=="time_limit" and z["movement"]
        m.status["control_checks"]=dict(native_restored=True,exception_restored=True,same_action=True,
                prefix=True,observer_off=True,boundary_rng=True,archived_no_start=True)
    finally:
        write(E,header)
    return header


def policy_for(table,spec,label,pair):
    if label in ("A","B"):return pair[int(label=="B")]
    if label=="N":return label
    name=spec["learner"]
    actor=next(x for x in spec["initial"]["participants"] if x["combatant_id"]==spec["own"])
    assert actor["hero_id"]==spec["roots"][0]["hero_id"]==1771000000+int(name[1:])
    # The kernel calls only after confirming the legal mask and rechecks the payment.
    return lambda view:model.choose(table,label,name,view["sta"],view["cap"],pair)


def case(spec,m,log,p,labels,table=None,prior=None):
    from tests.stage37_kernel import matches,stamp
    r={k:spec[k]for k in ("id","input","group","learner","opponent","own","side","role","execution_horizon")}
    r.update(status="incomplete",arms={},aliases={},controls={},tick=None,identity={})
    arms=r["arms"]
    try:
        for label in labels:
            rule=policy_for(table,spec,label,p["pair"])
            force=spec["group"]=="full" or (prior is not None and label=="P")
            alias=None if force else next((name for name,b in arms.items() if matches(b,rule)),None)
            if alias is None:
                b=arms[label]=m.one(spec,label,rule,p["pair"])
            else:
                r["aliases"][label]=alias
                b=arms[alias]
            assert b["input"]==spec["input"] and b["execution_horizon"]==spec["execution_horizon"]
            assert b["own"]==spec["own"] and matches(b,rule)
            w=b["focal"] or {}
            r["identity"][label]=dict(physical=alias or label,windows=len(b["windows"]),realized=w.get("realized"),
                charge=w.get("charge_seq"),start=w.get("start_seq"),price=w.get("cost"),prefix=w.get("prefix"),
                state=w.get("state"),rng=w.get("rng"),checked_future=True,events=b["events"],terminal=b["terminal"])
        scores.attach(r,p,table)
        if prior is not None:
            b=arms["P"]
            assert prior["trace_sha256"]==digest(b) and prior["stamp"]==stamp(b)
            r["controls"]["reload"]=dict(equal=True,**prior)
        return r
    except Exception:
        r["status"]="incomplete"
        raise
    finally:
        r["cost_after"]=m.snapshot()
        log.update(r)


def fixtures(m):
    tests=sorted("tests."+f.stem for f in (SERVER/"tests").glob("test_stage37_*.py"))
    jobs=unittest.defaultTestLoader.loadTestsFromNames(tests)
    def names(group):
        if isinstance(group,unittest.TestSuite):
            for member in group:yield from names(member)
        else:yield group.id()
    m.status["tests"]=list(names(jobs))
    stream=io.StringIO()
    result=unittest.TextTestRunner(stream=stream).run(jobs)
    if not result.wasSuccessful() or result.skipped:raise AssertionError(stream.getvalue())
    m.status.update(passed=result.testsRun)
    m.commit()

def training(m):
    from tests.stage37_kernel import stamp
    from tests.stage37_verify import _specs
    from app.services.combat_v2.dodge_policy import validate_policy
    fixtures(m)
    audit,prior=archive()
    header=calibrate(m,audit,prior)
    choice=choose_size(m.snapshot(),m.per_tick())
    m.status["schedule"]=choice
    m.commit()
    assert choice["selected"] is not None
    p=plan(OUT.name,audit,prior,choice)
    _specs(p)
    pin=digest(p)
    header.update(schema="stage37_lab_1",protocol=p,protocol_sha256=pin)
    # The control-only checkpoint is completely included in this header.
    assert digest(read(E))==digest({k:header[k]for k in ("calibration_protocol","calibration_sha256","audit","controls")})
    journal=Journal.__new__(Journal)
    journal.path=E
    journal.n=0
    journal.tail={}
    with E.open("wb")as f:
        f.write(encode(header)[:-1]+b',"records":[')
        journal.offset=f.tell()
        f.write(b"]}")
    assert digest(read(E)["protocol"])==pin
    m.status.update(frozen=now(),at_freeze=m.snapshot(),protocol_sha256=pin,header_sha256=sha(E),state="frozen")
    m.commit()
    print("FROZEN",pin,choice["selected"],choice["per_tick"],m.snapshot(),flush=True)
    reject_concurrent()
    m.status.update(first_practice=now(),state="practice")
    rows=[]
    for spec in p["inputs"]:
        if spec["group"]!="practice":continue
        if not m.reserve(spec["id"],2,56):break
        rows.append(case(spec,m,journal,p,"AB"))
        if len(rows)%24==0:
            gc.collect()
            print("TRAIN",len(rows),m.snapshot(),flush=True)
    samples=[r["sample"]for r in rows if r["sample"] is not None]
    fitted=model.fit(p["initial"],samples)
    final=fitted["final"]
    frozen=final["model"]
    assert not validate_policy(frozen,1771000000)
    payload=model.dumps(frozen)
    assert model.loads(payload,final["sha256"])==frozen
    with T.open("xb")as f:f.write(payload)
    assert sha(T)==final["sha256"]
    copies={k:model.dumps(fitted[k]["model"]).decode()for k in ("empty","intermediate","final")}
    journal.update(samples=samples,fit=fitted,serialized=copies,
                   freeze_model=dict(utc=now(),sha256=sha(T),log=digest(samples),practice_count=len(rows),
                       before_first_evaluation=True,not_approved_policy=True))
    m.status.update(model_sha256=sha(T),state="model_frozen",after_practice=m.snapshot(),
                    practice_n=len(rows),pairs=len(samples),fit_sha256=digest(fitted),samples_sha256=digest(samples))
    m.commit()
    print("FITTED",len(samples),sha(T),m.snapshot(),flush=True)
    assert sha(T)==final["sha256"] and p["source_pins"]==sources()
    del rows
    gc.collect()
    # First six predetermined evaluation P paths, repeated solely for persistence.
    before={}
    if m.reserve("in_memory_P",6,96):
        for spec in [x for x in p["inputs"]if x["group"]=="short"][:6]:
            policy=policy_for(frozen,spec,"P",p["pair"])
            b=m.one(spec,"in_memory_P",policy,p["pair"])
            before[spec["id"]]=dict(trace_sha256=digest(b),stamp=stamp(b),focal=b["focal"])
            journal.update(in_memory=before)
    assert sha(T)==model.digest(frozen)==final["sha256"] and len(before)==6
    m.status.update(state="trained",offset=journal.offset,count=journal.n,handoff_sha256=sha(E))
    assert digest(protected())==BASE


def evaluation(m):
    assert m.status["phases"][0]["pid"]!=os.getpid()
    data=read(E)
    p=data["protocol"]
    assert digest(p)==m.status["protocol_sha256"] and p["source_pins"]==sources()
    assert digest(protected())==BASE
    checkpoint=data["fit"]["final"]
    payload=T.read_bytes()
    assert payload.decode()==data["serialized"]["final"]
    table=model.loads(payload,m.status["model_sha256"])
    assert table is not None and table==checkpoint["model"]
    assert digest(data["fit"])==m.status["fit_sha256"] and digest(data["samples"])==m.status["samples_sha256"]
    # Rebuild production snapshots in their original insertion order for repr-based observer hashes.
    specs=schedule(*p["budget_selection"]["selected"])
    assert digest(specs)==digest(p["inputs"])
    reloaded={}
    for hero,by_cell in checkpoint["predictions"].items():
        reloaded[hero]={cell:{l:model.predict(table,l,hero,cell)for l in "CGP"}for cell in by_cell}
    assert reloaded==checkpoint["predictions"]
    journal=Journal.__new__(Journal)
    journal.path,journal.n,journal.offset=E,m.status["count"],m.status["offset"]
    journal.tail={k:data[k]for k in ("samples","fit","serialized","freeze_model","in_memory")}
    assert len(data["records"])==journal.n
    with E.open("rb")as f:
        f.seek(journal.offset)
        assert f.read(2)==b"],"
    before=data["in_memory"]
    del data
    gc.collect()
    m.status.update(state="reloaded",after_reload=m.snapshot(),clean_model=True,identical_predictions=True)
    rows=[]
    short=[s for s in specs if s["group"]=="short"]
    for s in short:
        proof=before.get(s["id"])
        if not m.reserve(s["id"],4 if proof else 3,96):break
        rows.append(case(s,m,journal,p,"NCGP",table,proof))
        assert model.digest(table)==checkpoint["sha256"]
        if len(rows)%12==0:
            gc.collect()
            print("EVAL",len(rows),m.snapshot(),flush=True)
    results=dict(short=scores.summary(rows,"short"))
    gate=scores.gate(results["short"],len(short))
    if m.status["practice_n"]!=sum(s["group"]=="practice" for s in specs):
        gate.update(labels=[],block="incomplete_practice")
    journal.update(admission=gate,summary=results)
    m.status.update(decision=digest(gate),decision_at=now(),state="pilot_decided",after_short=m.snapshot(),
                    reload_replays=sum(bool(r["controls"])for r in rows))
    m.commit()
    print("GATE",gate,m.snapshot(),flush=True)
    labels=gate["labels"]
    if labels and m.reserve("pilot",36,495,True):
        pilot=[]
        for s in (s for s in specs if s["group"]=="full"):
            if not m.reserve(s["id"],3,550,True):break
            pilot.append(case(s,m,journal,p,labels,table))
            print(s["id"],m.snapshot(),flush=True)
            assert model.digest(table)==checkpoint["sha256"]
        results["full"]=scores.summary(pilot,"full")
    journal.update(summary=results,model_after_evaluation=model.digest(table))
    assert sha(T)==m.status["model_sha256"]==model.digest(table)
    assert digest(protected())==BASE and sources()==p["source_pins"]
    assert T.resolve()==OUT.resolve()/"ordinary.lab.json" and not T.is_symlink()
    T.unlink()
    m.status.update(state="complete",temporary_model_removed=True,measured_sha256=sha(E))


def main(phase):
    import psutil
    if not __debug__ or not sys.dont_write_bytecode or phase not in ("train","evaluate"):
        raise SystemExit("use -B, assertions and train or evaluate")
    offline()
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    with locked(LOCKS[0]),locked(LOCKS[1]):
        reject_concurrent()
        if phase=="train":OUT.mkdir()
        m=Meter(phase)
        watchdog=threading.Thread(target=m.watch,daemon=True)
        watchdog.start()
        try:
            (training if phase=="train" else evaluation)(m)
        except Exception:
            m.status["errors"].append(dict(stage=m.status["state"],traceback=traceback.format_exc()))
            m.status["state"]="stopped"
        finally:
            gc.collect()
            m.done.set()
            watchdog.join()
    end=m.snapshot()
    m.status.update(finished=now(),including_cleanup=end)
    m.status["phases"][-1].update(finished=m.status["finished"],end_cost=end,process_cpu_s=time.process_time(),
                                  process_wall_s=time.perf_counter()-START)
    m.commit()
    print("END",phase,m.status["state"],m.snapshot(),m.status["errors"],flush=True)
    return int(bool(m.status["errors"]))


if __name__=="__main__":
    raise SystemExit(main(sys.argv[1]))
