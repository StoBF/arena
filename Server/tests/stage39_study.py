"""One serial Windows validation. Use -B -X utf8. No retry or model tuning."""
import time
START=time.perf_counter()
import datetime as dt
import gc
import io
import json
import os
import sys
import threading
import traceback
import unittest

from tests.stage3_4b_study import locked
from tests.stage3_4d_study import reject_concurrent
from tests.stage34c_study import ROOT, SERVER, offline, now, read, write, encode
from tests.stage35_study import Journal
from tests.stage39_plan import E,V,OUT,freeze,digest,sha,LOCKS,LIMITS,BASE,pins,sources,control,schedule
from tests import stage39_analysis as analysis, stage39_model as model

# Historical inspection 9.640625 + schedule check 6.96875 + pure tests
# 4.40625 CPU seconds. Wall preflight rounded up, not a simulator reset.
PRECHECK=dict(cpu_s=21.015625,wall_s=90,short=0,full=0)
RESERVE=dict(cpu_s=24,wall_s=90)


def affordable(current,kind,count,cpu,wall):
    return (current[kind]+count<=LIMITS[kind] and current["cpu_s"]+cpu+RESERVE["cpu_s"]<300
            and current["wall_s"]+wall+RESERVE["wall_s"]<1380)


class Meter:
    def __init__(self,phase):
        self.done=threading.Event()
        if phase=="train":
            self.status=dict(python=sys.version,priority="NORMAL_PRIORITY_CLASS",locks=LOCKS,limits=LIMITS,
                reserve=RESERVE,precheck=PRECHECK,attempts=[],errors=[],admissions=[],processes=[],started=now())
            self.start=START
            self.offset=PRECHECK["wall_s"]
            self.paid=PRECHECK["cpu_s"]
        else:
            prev=self.status=read(V)
            assert prev["state"]=="reload_required" and not prev["errors"] and sha(E)==prev["handoff_sha256"]
            end=prev["including_cleanup"]
            self.start=time.perf_counter()
            self.offset=end["wall_s"]+(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(prev["finished"])).total_seconds()
            self.paid=end["cpu_s"]
        self.used={k:sum(a["kind"]==k for a in self.status["attempts"])for k in ("short","full")}
        self.phase=phase
        self.status["processes"].append(dict(phase=phase,pid=os.getpid(),start=now(),before=self.cost()))
        self.status["state"]=phase
        self.commit()

    def cost(self):
        return dict(self.used,cpu_s=time.process_time()+self.paid,wall_s=self.offset+time.perf_counter()-self.start)

    def commit(self):
        self.status["cost"]=self.cost()
        write(V,self.status)

    def watch(self):
        while not self.done.wait(.2):
            c=self.cost()
            if c["cpu_s"]>=320 or c["wall_s"]>=1480:
                try:
                    self.status.update(state="watchdog")
                    self.commit()
                finally:os._exit(124)

    def reserve(self,name,count,ticks,full=False):
        before=self.cost()
        kind="full" if full else "short"
        paid=[q for q in self.status["attempts"]if q["status"]=="ok" and q["label"] not in ("plain","bare")]
        total=sum(q["elapsed_ticks"]for q in paid)
        cpu,wall=([sum(q[f]for q in paid)/total for f in ("cpu_s","wall_s")] if total else (.006,.018))
        estimate_cpu=count*max(2.5 if full else .45,1.15*ticks*cpu)
        estimate_wall=count*max(7.5 if full else 1.3,1.20*ticks*wall)
        ok=affordable(before,kind,count,estimate_cpu,estimate_wall)
        self.status["admissions"].append(dict(id=name,count=count,kind=kind,ticks_per_call=ticks,before=before,
                estimate_cpu_s=estimate_cpu,estimate_wall_s=estimate_wall,admitted=ok))
        self.commit()
        return ok

    def one(self,spec,label,policy):
        from app.schemas.combat_v2_replay import InitialBattleState
        from tests.stage39_kernel import play
        limit=spec["execution_horizon"]
        kind="full" if limit==1200 else "short"
        if not affordable(self.cost(),kind,1,0,0):raise TimeoutError("verification reservation or call limit")
        self.used[kind]+=1
        attempt=dict(id=spec["id"],label=label,phase=self.status["state"],kind=kind,limit=limit,status="booked")
        self.status["attempts"].append(attempt)
        self.commit()
        start=self.cost()
        try:
            state=InitialBattleState.model_validate(spec["initial"])
            assert digest(state.model_dump(mode="json"))==spec["input"]
            b=play(state,spec["own"],limit,policy,band=spec["band"])
            attempt.update(status="ok",elapsed_ticks=b["ticks"]+int(b["end"]!="time_limit"),events=b["events"])
            return b
        except Exception as ex:
            attempt.update(status="failed",exception=type(ex).__name__)
            raise
        finally:
            end=self.cost()
            attempt.update(cpu_s=end["cpu_s"]-start["cpu_s"],wall_s=end["wall_s"]-start["wall_s"])
            self.commit()


def run_tests(m):
    paths=sorted("tests."+p.stem for p in (SERVER/"tests").glob("test_stage39_*.py"))
    jobs=unittest.defaultTestLoader.loadTestsFromNames(paths)
    def names(group):
        if isinstance(group,unittest.TestSuite):
            for member in group:yield from names(member)
        else:yield group.id()
    m.status["tests"]=list(names(jobs))
    buf=io.StringIO()
    result=unittest.TextTestRunner(stream=buf).run(jobs)
    if not result.wasSuccessful() or result.skipped:raise AssertionError(buf.getvalue())
    m.status.update(passed=result.testsRun)
    m.commit()


def calibrate(m,log,s):
    from tests import stage39_kernel as k
    m.status["state"]="controls"
    out={}
    assert m.reserve("controls",7,96)
    try:
        for name in ("plain","bare","N","same","A","B","restore"):
            policy={"A":"jab","B":"cross","restore":"N"}.get(name,name)
            out[name]=m.one(s,name,policy)
        n=out["N"]
        assert k.stamp(n)==s["prior"] and n["focal"] and n==out["restore"] and k.matches(n,"N")
        assert analysis.same_until_decision(n,out["same"]) is None
        assert analysis.same_until_decision(out["A"],out["B"])
        assert k.matches(out["A"],"jab") and k.matches(out["B"],"cross")
        for label in ("plain","bare"):
            assert all(x is None or n[field]==x for field,x in k.stamp(out[label]).items())
        m.status["controls"]=dict(native_restored=True,same=True,paired=True,observer_off=True,bare_rng=True,
                                  archived_N=True,known=n["focal"]["feedback"] is not None)
    finally:
        # Keep the whole control payload outside the frequently rewritten journal tail.
        log.update(control_stamps={l:k.stamp(x) for l,x in out.items()})
    return out


def attach_identity(r,s):
    from tests import stage39_kernel as k
    arms=r["arms"]
    reference=next(iter(arms.values()))
    first=reference["focal"]
    for label,request in r["requests"].items():
        name=r["aliases"].get(label,label)
        b=arms[name]
        assert b["own"]==s["own"] and b["input"]==s["input"] and list(b["band"])==s["band"]
        assert b["execution_horizon"]==s["execution_horizon"] and k.same_prefix(first,b["focal"])
        w=b["focal"] or {}
        if w and w["realized"] is None:
            assert label==name and w["refusal"] and w["charge_seq"] is None
        else:
            assert k.matches(b,request or "N"),(s["id"],label)
        result=next((x for x in b["attacks"] if x[0]==w.get("start_seq")),None)
        r["identity"][label]=dict(physical=name,request=request,selected=w.get("selected"),actual=w.get("realized"),
              prefix=w.get("prefix"),state=w.get("state"),rng=w.get("rng"),refusal=w.get("refusal"),
              paid=w.get("cost"),charge=w.get("charge_seq"),start=w.get("start_seq"),checked_calls=len(b["windows"]),
              terminal_seq=result[13] if result else None,events=b["events"],terminal=b["terminal"])
    analysis.attach(r,s)


def case(s,m,log,tables=None):
    r={k:s[k]for k in ("id","group","learner","opponent","own","side","role","opponent_role","band","execution_horizon","input")}
    r.update(arms={},aliases={},identity={},requests={},status="incomplete",tick=None,decisions={})
    arms=r["arms"]
    try:
        if s["group"]=="practice":
            a=arms["A"]=m.one(s,"A","jab")
            if a["focal"]:
                arms["B"]=m.one(s,"B","cross")
                r["requests"]=dict(A="jab",B="cross")
            else:
                r["aliases"]["B"]="A"
                r["requests"]=dict(A=None,B=None)
        else:
            f,sta=(model.Decision(tables[k])for k in "FS")
            b=arms["F"]=m.one(s,"F",("FS",(f,sta)))
            w=b["focal"]
            assert bool(f.receipt)==bool(sta.receipt)==bool(w)
            r["decisions"]=dict(F=f.receipt,S=sta.receipt)
            requests=r["requests"]=dict(F=f.receipt["request"] if w else None,S=sta.receipt["request"] if w else None,
                                       N=None,A="jab" if w else None,B="cross" if w else None)
            # All five decisions were fixed on the common state. Only action identity
            # and the presence of a valid commitment can reduce physical executions.
            first={}
            for label,req in requests.items():
                action=(req or w["native"]) if w else None
                if label!="F":
                    if action in first:r["aliases"][label]=first[action]
                    else:arms[label]=m.one(s,label,req or "N")
                z=analysis.branch(r,label)["focal"]
                if z is None or (z["realized"]==action and not z["refusal"]):
                    first.setdefault(action,label)
            assert len(arms)<=3
        attach_identity(r,s)
        return analysis.small(r)
    except Exception:
        r["status"]="incomplete"
        raise
    finally:
        r["budget_after"]=m.cost()
        log.update(r)


def curve(tables):
    # Synthetic boundary calls prove restoration only; no reward labels here.
    inputs=dict(F=[True,False,None],S=[dict(sta=79.99999999999999,cap=100),dict(sta=80,cap=100),None])
    return {k:[model.predict(tables[k],x)for x in values]for k,values in inputs.items()}


def model_controls(m,s,tables,refs):
    from tests.stage39_kernel import stamp
    if not m.reserve("policy_checks_"+m.phase,2,96):raise TimeoutError("cannot reserve model checks")
    result={}
    for name in "FS":
        cb=model.Decision(tables[name])
        b=m.one(s,name,(name,cb))
        assert cb.receipt
        ref={"jab":"A","cross":"B",None:"N"}[cb.receipt["request"]]
        assert stamp(b)==refs[ref]
        result[name]=dict(receipt=cb.receipt,ref=ref,stamp=stamp(b),trace_sha256=digest(b),focal=b["focal"])
    return result

def training(m):
    from tests.stage39_verify import _specs
    run_tests(m)
    p,audit,check=freeze()
    specs=_specs(p)
    pin=digest(p)
    log=Journal(E,dict(schema="stage39_exchange_paths_v1",protocol=p,protocol_sha256=pin,audit=audit))
    saved=read(E)
    assert digest(saved["protocol"])==pin and digest(saved["audit"])==p["audit_sha256"]
    assert sources()==p["source_pins"] and digest(pins())==BASE
    m.status.update(history=check,at_freeze=m.cost(),frozen=now(),header_size=log.offset,
                    header_sha256=sha(E),protocol_sha256=pin,state="frozen")
    m.commit()
    print("FROZEN",pin,m.cost(),flush=True)
    reject_concurrent()
    m.status["first_call"]=now()
    controls=calibrate(m,log,p["calibration"])
    print("CONTROLS",m.status["controls"],m.cost(),flush=True)
    m.status.update(state="practice",first_practice=now())
    practice=[]
    for s in specs["practice"]:
        if not m.reserve(s["id"],2,144):break
        practice.append(case(s,m,log))
        if len(practice)%12==0:
            gc.collect()
            print("PRACTICE",len(practice),m.cost(),flush=True)
    samples=[r["sample"]for r in practice if r["sample"]]
    models=model.fit(samples)
    gate=model.practice_gate(models,len(practice)==96)
    encoded={k:model.dump(t) for k,t in models.items()}
    seals={k:model.pin(raw)for k,raw in encoded.items()}
    after=m.cost()
    m.status.update(after_practice=after,practice_gate=gate,pairs=len(samples),practice_count=len(practice),
                    model_hashes=seals,model_freeze=now(),sample_sha256=digest(samples))
    m.commit()
    log.update(samples=samples,models=models,serialized=encoded,practice_gate=gate,stability=model.stability(samples),
               freeze_model=dict(utc=m.status["model_freeze"],samples=digest(samples),hashes=seals,practice_only=True),
               coverage={"practice":analysis.describe(practice)})
    print("MODEL",len(samples),gate,models,m.cost(),flush=True)
    if gate["proceed"]:
        m.status["state"]="before_reload"
        proof=model_controls(m,p["calibration"],models,log.tail["control_stamps"])
        log.update(in_memory=proof,boundary=curve(models))
        m.status.update(state="reload_required",offset=log.offset,count=log.n,handoff_sha256=sha(E))
    else:
        log.update(admission=None,summary={},reload=None,full_reason="practice_"+gate["reason"])
        m.status.update(state="practice_stop",measured_sha256=sha(E))
    assert sources()==p["source_pins"] and digest(pins())==BASE


def evaluation(m):
    v=m.status
    assert v["processes"][0]["pid"]!=os.getpid()
    # Read the sealed header and canonical model tail, without importing fitted
    # state or carrying forward RNG, Python object state or learner callbacks.
    log=Journal.__new__(Journal)
    log.path,log.offset,log.n=E,v["offset"],v["count"]
    with E.open("rb")as f:
        p=json.loads(f.read(v["header_size"])+b"]}")["protocol"]
        f.seek(v["offset"])
        assert f.read(2)==b"],"
        log.tail=json.loads(b"{"+f.read())
    assert digest(p)==v["protocol_sha256"] and p["source_pins"]==sources()
    assert digest(pins())==BASE
    assert digest(log.tail["samples"])==v["sample_sha256"]
    tables={k:model.load(log.tail["serialized"][k],v["model_hashes"][k],k)for k in "FS"}
    assert tables==log.tail["models"] and curve(tables)==log.tail["boundary"]
    s=control()
    assert s["input"]==p["calibration"]["input"]
    specs=schedule()
    assert digest(specs)==digest(p["inputs"])
    v["state"]="after_reload"
    checks=model_controls(m,s,tables,log.tail["control_stamps"])
    assert checks==log.tail["in_memory"]
    log.update(reload=dict(checks=checks,identical=True,boundary=curve(tables),hashes=v["model_hashes"]))
    v.update(state="assessment",after_reload=m.cost(),replayed=2)
    m.commit()
    print("RELOADED",m.cost(),flush=True)
    short=[]
    for spec in (s for s in specs if s["group"]=="short"):
        if not m.reserve(spec["id"],3,144):break
        short.append(case(spec,m,log,tables))
        assert tables==log.tail["models"]
        if len(short)%12==0:
            gc.collect()
            print("SHORT",len(short),m.cost(),flush=True)
    results=dict(short=analysis.summary(short,"short"))
    coverage=dict(log.tail["coverage"],short=analysis.describe(short))
    gate=analysis.gate(short,results["short"])
    log.update(summary=results,coverage=coverage,admission=gate)
    v.update(state="pilot_gate",gate=gate,gate_at=now(),after_short=m.cost())
    m.commit()
    print("PILOT",gate,m.cost(),flush=True)
    full=[]
    if gate["proceed"]:
        v["state"]="full"
        for spec in (s for s in specs if s["group"]=="full"):
            if not m.reserve(spec["id"],3,550,True):break
            full.append(case(spec,m,log,tables))
            assert tables==log.tail["models"]
            gc.collect()
            print(spec["id"],m.cost(),flush=True)
        results.update(full=analysis.summary(full,"full"))
        coverage.update(full=analysis.describe(full))
    reason="gate_not_met" if not gate["proceed"] else "budget" if len(full)<12 else "complete"
    end_hashes={k:model.pin(model.dump(t))for k,t in tables.items()}
    assert end_hashes==v["model_hashes"]
    log.update(coverage=coverage,summary=results,model_after=end_hashes,full_reason=reason)
    assert digest(pins())==BASE and sources()==p["source_pins"]
    v.update(state="complete" if gate["complete"] and reason!="budget" else "partial",
             measured_sha256=sha(E),full_reason=reason,model_after=end_hashes)


def main(phase):
    import psutil
    if not __debug__ or not sys.dont_write_bytecode or phase not in ("train","evaluate"):
        raise SystemExit("use -B with assertions and train or evaluate")
    offline()
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    with locked(LOCKS[0]),locked(LOCKS[1]):
        reject_concurrent()
        if phase=="train" and (E.exists() or V.exists()):raise SystemExit("first pass already dispatched")
        m=Meter(phase)
        watch=threading.Thread(target=m.watch,daemon=True)
        watch.start()
        try:
            (training if phase=="train" else evaluation)(m)
        except Exception:
            m.status["errors"].append(dict(phase=m.status["state"],traceback=traceback.format_exc()))
            m.status["state"]="stopped"
        finally:
            gc.collect()
            m.done.set()
            watch.join()
    end=m.cost()
    m.status.update(finished=now(),including_cleanup=end)
    m.status["processes"][-1].update(finished=m.status["finished"],after=end,process_cpu_s=time.process_time(),
                                     process_wall_s=time.perf_counter()-START)
    m.commit()
    print("END",phase,m.status["state"],m.cost(),m.status["errors"],flush=True)
    return int(bool(m.status["errors"]))


if __name__=="__main__":
    raise SystemExit(main(sys.argv[1]))
