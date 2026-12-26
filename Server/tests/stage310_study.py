"""Locked, single-use exact continuation study. No player-model training."""
import time
START=time.perf_counter()
from collections import Counter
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
from tests.stage34c_study import SERVER, offline, now, read, write, encode
from tests.stage35_study import Journal
from tests.stage310_plan import (digest, sha, freeze, sources, pins, BASE, E, V, LOCKS, LIMITS,
                                HALF, STATES, SPLITS)
from tests import stage310_score as score

# Data-only archive audit/inspection, initial git pins, selection and synthetic preflight.
PRECHECK=dict(cpu_s=20.625,wall_s=45,short=0,full=0)
RESERVE=dict(cpu_s=26,wall_s=100)
VARIANTS=dict(A="jab",B="cross")


def affordable(current,count,cpu,wall):
    return (current["short"]+count<=LIMITS["short"] and current["full"]==0 and
            current["cpu_s"]+cpu+RESERVE["cpu_s"]<300 and current["wall_s"]+wall+RESERVE["wall_s"]<1380)


class Meter:
    def __init__(self):
        self.done=threading.Event()
        self.status=dict(python=sys.version,priority="NORMAL_PRIORITY_CLASS",locks=LOCKS,limits=LIMITS,
          reserve=RESERVE,precheck=PRECHECK,attempts=[],errors=[],admissions=[],started=now(),pid=os.getpid(),state="preflight")
        self.started,self.cpu,self.wall=START,PRECHECK["cpu_s"],PRECHECK["wall_s"]
        if V.exists():
            # Only the two nested, failed preflights, before any frozen
            # schedule or invocation. Keep their ledgers and cumulative charge.
            if sha(V)!="11eb81f300d654d47e5b6eed8ca6d6725744c09bead2a66ec6506fce1451d7dc":
                raise SystemExit("prior dispatch exists")
            failure=read(V)
            assert failure["state"]=="stopped" and failure["attempts"]==[]
            assert failure["errors"][0]["phase"]=="preflight"
            self.status.update(preflight_failure=failure)
            self.started=time.perf_counter()
            self.cpu=failure["cost"]["cpu_s"]
            self.wall=failure["cost"]["wall_s"]+(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(failure["finished"])).total_seconds()
        self.commit()

    def cost(self):
        return dict(short=len(self.status["attempts"]),full=0,cpu_s=time.process_time()+self.cpu,
                    wall_s=time.perf_counter()-self.started+self.wall)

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

    def forecast(self,count,ticks):
        paid=[q for q in self.status["attempts"]if q["status"]=="ok" and q["policy"]not in ("plain","bare")]
        total=sum(q["elapsed_ticks"]for q in paid)
        cpu,wall=([sum(q[f]for q in paid)/total for f in ("cpu_s","wall_s")] if total else (.0043,.009))
        return dict(count=count,ticks=ticks,estimate_cpu_s=max(.22*count,1.12*cpu*ticks),
                    estimate_wall_s=max(.45*count,1.20*wall*ticks))

    def reserve(self,key,count,ticks):
        before=self.cost()
        q=self.forecast(count,count*ticks)
        ok=affordable(before,count,q["estimate_cpu_s"],q["estimate_wall_s"])
        self.status["admissions"].append(dict(id=key,before=before,admitted=ok,**q))
        self.commit()
        return ok

    def one(self,spec,tag,policy,mode,label=None,ticks=None):
        from app.schemas.combat_v2_replay import InitialBattleState
        from tests.stage310_kernel import play
        limit=ticks or spec["execution_horizon"]
        if not affordable(self.cost(),1,0,0):raise TimeoutError("verification reservation or call limit")
        assert 0<limit<=144
        q=dict(state=spec["id"],id=tag,phase=self.status["state"],policy=policy,mode=mode,label=label,
               limit=limit,status="booked")
        self.status["attempts"].append(q)
        self.commit()
        start=self.cost()
        try:
            initial=InitialBattleState.model_validate(spec["initial"])
            assert digest(initial.model_dump(mode="json"))==spec["input"]
            b=play(initial,spec["own"],limit,policy,band=spec["band"],label=label,mode=mode)
            q.update(status="ok",events=b["events"],elapsed_ticks=b["ticks"]+int(b["end"]!="time_limit"),
                  queries=len(b["random"]["queries"]),prefix_count=b["random"]["prefix_count"])
            return b
        except Exception as ex:
            q.update(status="failed",exception=type(ex).__name__)
            raise
        finally:
            end=self.cost()
            q.update(cpu_s=end["cpu_s"]-start["cpu_s"],wall_s=end["wall_s"]-start["wall_s"])
            self.commit()


def fixtures(m):
    paths=sorted("tests."+p.stem for p in (SERVER/"tests").glob("test_stage310_*.py"))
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


def anchor(b):
    r=b["random"]
    return dict(boundary=r["boundary"],queries=r["queries"][:r["prefix_count"]])


def bind(s,b,old,which):
    from tests.stage310_kernel import same_prefix,matches
    assert b["input"]==old["input"]==s["input"] and b["own"]==s["own"]
    assert b["order"]==old["order"] and b["rng"]["initial"]==old["rng"]["initial"]
    w=b["focal"]
    assert w and same_prefix(w,old["focal"]) and w["tick"]==s["tick"]
    edge=w["prefix_length"]
    assert b["raw_events"][:edge]==old["raw_events"][:edge]
    assert w["realized"]==which and matches(b,which)
    assert w["start_seq"]==old["focal"]["start_seq"] and w["charge_seq"]==old["focal"]["charge_seq"]
    assert w["cost"]==old["focal"]["cost"] and w["target"]==s["enemy"]
    # No intervention after the current ordinary assignment. In particular
    # a later veto or repeat cannot supply a second intervention.
    assert sum(z["applied"] for z in b["windows"])==1
    assert all(z["native_index_calls"]==1 and z["rng_stable"] and
        (z["applied"] or z["selected"]==z["native"] and z["request"] is None) for z in b["windows"])


def equivalent(a,b):
    from tests.stage310_kernel import stamp
    assert stamp(a)==stamp(b)
    assert all(a[k]==b[k]for k in ("raw_events","attacks","action_timing","chains","flow","draws","zones",
        "timeline","defense","cadence","proposals","resolutions","final_hp","order","input"))


def trace_receipt(b):
    from tests.stage310_kernel import stamp
    keys=["attacks","action_timing","chains","flow","draws","zones","timeline","defense","cadence","proposals",
          "resolutions","final_hp","order","input"]
    return dict(stamp=stamp(b),witness=digest({k:b[k]for k in keys}),focal=b["focal"])


def control_probe(s,m,origin,out):
    from tests.stage310_kernel import stamp,same_prefix
    from tests.stage310_address import check
    assert m.reserve("pending-"+s["id"],12,144)
    state=s["id"]
    proof=out[state]={}
    def one(name,policy,mode="off",label=None):
        b=m.one(s,state+"/"+name,policy,mode,label,144)
        proof[name]=dict(stamp=stamp(b),random=b["random"])
        if b.get("focal"):
            proof[name].update(trace_receipt(b))
        return b
    plain=one("plain","plain")
    bare=one("bare","bare","identity")
    native=one("native","N")
    identity=one("identity","N","identity")
    same=one("same","same","identity")
    assert all(value is None or value==native[k]for b in (plain,bare) for k,value in stamp(b).items())
    equivalent(native,identity)
    equivalent(native,same)
    assert same["focal"]["request"]==same["focal"]["native"]
    assert identity["random"]==same["random"] and bare["random"]["queries"]==identity["random"]["queries"]
    base=anchor(identity)
    assert any(actor["pending"]for actor in base["boundary"]["actors"].values())
    assert same_prefix(native["focal"],origin["arms"]["A"]["focal"])
    checks={}
    copies={}
    for j,(tag,index,arm) in enumerate((("xA",0,"A"),("xB",0,"B"),("yB",1,"B"),
                                        ("yA",1,"A"),("reverseB",0,"B"),("reverseA",0,"A"))):
        b=one(tag,VARIANTS[arm],"sample",s["labels"][index])
        bind(s,b,origin["arms"][arm],VARIANTS[arm])
        assert anchor(b)==base
        checks[tag]=check(s,b)
        assert checks[tag]["fresh"]>0
        if j<4:copies[tag]=b
        else:
            assert b==copies["x"+arm]
    switched={}
    for arm in "AB":
        def fresh(b):
            tape=b["random"]
            edge=tape["prefix_count"]
            return {key:h for _,key,_,h,first in tape["queries"][edge:] if first>=edge}
        left,right=fresh(copies["x"+arm]),fresh(copies["y"+arm])
        common=left.keys() & right.keys()
        assert common and all(left[key]!=right[key]for key in common)
        switched[arm]=len(common)
    restored=one("restore","N")
    assert restored==native
    proof.update(checks=checks,shared_fresh_changed=switched,order_reversed_identical=True,restored=True,
                 identity_same_as_plain=True,identity_matches_bare_rng=True)


def control_archives(s,m,old,proof):
    from tests.stage310_kernel import stamp
    from tests.stage310_address import check
    key=s["id"]
    assert m.reserve("archive-"+key,4,144)
    result=proof[key]={}
    for arm,action in VARIANTS.items():
        ref=old["arms"][arm]
        a=m.one(s,key+"/off-"+arm,action,"off",ticks=144)
        bind(s,a,ref,action)
        equivalent(a,ref)
        b=m.one(s,key+"/identity-"+arm,action,"identity",ticks=144)
        bind(s,b,ref,action)
        equivalent(a,b)
        assert {k:v for k,v in a.items()if k!="random"}=={k:v for k,v in b.items()if k!="random"}
        checks=check(s,b)
        result[arm]=dict(off=trace_receipt(a),identity=trace_receipt(b),random=b["random"],checked=checks,
                         archived_events=ref["events"],archived_terminal=ref["terminal"])
    first,second=(result[l]["random"]for l in "AB")
    assert first["boundary"]==second["boundary"]
    n=first["prefix_count"]
    assert n==second["prefix_count"] and first["queries"][:n]==second["queries"][:n]
    return dict(boundary=first["boundary"],queries=first["queries"][:n])

def execute(s,item,m,log,old,expected):
    r=dict(item,arms={},status="incomplete")
    try:
        for arm,action in VARIANTS.items():
            b=r["arms"][arm]=m.one(s,item["id"]+"/"+arm,action,"sample",item["label"])
            bind(s,b,old["arms"][arm],action)
            assert anchor(b)==expected and b["random"]["label"]==item["label"]
        a,b=r["arms"]["A"],r["arms"]["B"]
        assert a["focal"]["realized"]=="jab" and b["focal"]["realized"]=="cross"
        assert a["focal"]["prefix_length"]==b["focal"]["prefix_length"]
        return score.attach(r)
    except Exception:
        r["status"]="incomplete"
        raise
    finally:
        r["budget_after"]=m.cost()
        log.update(r)


def control_phase(p,archived,m,head):
    controls=dict(pending={},archived={})
    anchors={}
    try:
        m.status["state"]="pending_checks"
        for s in p["probes"]:
            control_probe(s,m,archived[s["id"]],controls["pending"])
            print("PROBE",s["id"],m.cost(),flush=True)
        m.status["state"]="archive_checks"
        for i,s in enumerate(p["inputs"]):
            anchors[s["id"]]=control_archives(s,m,archived[s["id"]],controls["archived"])
            if (i+1)%6==0:
                gc.collect()
                print("ARCHIVE",i+1,m.cost(),flush=True)
    finally:
        head["controls"]=controls
        write(E,dict(head,records=[]))
    m.status.update(controls_sha256=digest(controls),after_controls=m.cost(),control_states=len(anchors))
    assert len(anchors)==STATES
    log=Journal.__new__(Journal)
    log.path,log.n,log.tail=E,0,{}
    with E.open("wb") as stream:
        stream.write(encode(head)[:-1]+b',"records":[')
        log.offset=stream.tell()
        stream.write(b"]}")
    m.status.update(verified_header=sha(E),header_size=log.offset)
    m.commit()
    return anchors,log


def run(m):
    from tests.stage310_verify import _plan,_selection
    fixtures(m)
    p,audit,archived=freeze()
    _plan(p)
    _selection(p,audit)
    pin=digest(p)
    head=dict(schema="stage310_exact_pairs_v1",protocol=p,protocol_sha256=pin,audit=audit)
    with E.open("xb")as f:f.write(encode(dict(head,records=[])))
    saved=read(E)
    assert digest(saved["protocol"])==pin and digest(saved["audit"])==p["audit_sha256"]
    assert sources()==p["source_pins"] and digest(pins())==BASE
    ticks=20*sum(s["execution_horizon"] for s in p["inputs"])
    control_calls=len(p["probes"])*12+4*STATES
    m.status.update(state="frozen",frozen=now(),at_freeze=m.cost(),protocol_sha256=pin,
        original_header=sha(E),schedule_sha256=digest(p["schedule"]),
        initial_forecast=m.forecast(control_calls+360,control_calls*144+ticks))
    m.commit()
    print("FROZEN",pin,m.cost(),flush=True)
    reject_concurrent()
    m.status["first_call"]=now()
    anchors,log=control_phase(p,archived,m,head)
    del head,saved
    gc.collect()
    m.status.update(primary_forecast=m.forecast(360,ticks),start_primary=now())
    print("ADMITTED EXACT",m.status["primary_forecast"],m.cost(),flush=True)
    summaries={}
    for half in SPLITS:
        rows=[]
        m.status.update(state=half)
        if half=="confirmation":
            assert digest(choices)==m.status["choices_sha256"]
            m.status["confirmation_opened"]=now()
            m.commit()
        for i,s in enumerate(p["inputs"]):
            sid=s["id"]
            group=[q for q in p["schedule"] if q["state"]==sid and q["split"]==half]
            assert len(group)==HALF
            if not m.reserve(half+"/"+sid,2*HALF,s["execution_horizon"]):
                log.update(shortfall=dict(split=half,first_unplayed=sid,completed_pairs=len(rows)))
                m.status.update(state="partial",measured_sha256=sha(E))
                return
            for item in group:
                rows.append(execute(s,item,m,log,archived[sid],anchors[sid]))
            gc.collect()
            if (i+1)%3==0:print(half,i+1,m.cost(),flush=True)
        if half=="discovery":
            choices=score.lock_choices(rows)
            decision=digest(choices)
            log.update(choices=choices,choices_sha256=decision,seal=dict(utc=now(),discovery_ids=[r["id"]for r in rows],
                         discovery_sha256=digest(rows),rule="+24 only. Ties jab. Equal weight per state."))
            with E.open("rb")as f:
                f.seek(log.offset)
                assert f.read(2)==b"],"
                persisted=json.loads(b"{"+f.read())
                assert persisted["choices_sha256"]==digest(persisted["choices"])==decision
            m.status.update(choices_sha256=decision,decision_at=now(),decision_cost=m.cost(),
                    discovery_offset=log.offset,discovery_checkpoint=sha(E),decision_seal=log.tail["seal"])
            m.commit()
            print("SEALED CHOICES",decision,Counter(choices["states"].values()),choices["global"],m.cost(),flush=True)
        summaries[half]=score.summarize(rows,choices,p["inputs"])
    gate=score.decision(summaries["confirmation"])
    log.update(summary=summaries,gate=gate)
    assert digest(pins())==BASE and sources()==p["source_pins"] and digest(p)==pin
    m.status.update(state="complete",gate=gate,measured_sha256=sha(E))


def main():
    import psutil
    if not __debug__ or not sys.dont_write_bytecode:raise SystemExit("use -B with assertions")
    offline()
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    with locked(LOCKS[0]),locked(LOCKS[1]):
        reject_concurrent()
        if E.exists():raise SystemExit("already dispatched")
        m=Meter()
        watcher=threading.Thread(target=m.watch,daemon=True)
        watcher.start()
        try:
            run(m)
        except Exception:
            m.status["errors"].append(dict(phase=m.status["state"],traceback=traceback.format_exc()))
            m.status["state"]="stopped"
        finally:
            gc.collect()
            m.done.set()
            watcher.join()
    m.status.update(finished=now(),including_cleanup=m.cost(),process_cpu_s=time.process_time(),
                    process_wall_s=time.perf_counter()-START)
    m.commit()
    print("END",m.status["state"],m.cost(),m.status["errors"],flush=True)
    return int(bool(m.status["errors"]))


if __name__=="__main__":
    raise SystemExit(main())
