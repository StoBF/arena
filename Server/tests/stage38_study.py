"""Single-use foreground Windows run. All proofs and failures are charged before dispatch."""
import time
START=time.perf_counter()
import gc
import io
import os
import sys
import threading
import traceback
import unittest

from tests.stage3_4b_study import locked
from tests.stage3_4d_study import reject_concurrent
from tests.stage34c_study import ROOT, SERVER, offline, now, read, write
from tests.stage35_study import Journal
from tests.stage38_plan import (digest, sha, freeze, candidates, select, classify, helpers, pins, BASE,
        ARMS, LOCKS, LIMITS, MODEL_PIN, MISSING, ROUNDS, SHORT, Shared, model)
from tests import stage38_measure as measure

OUT=ROOT/"artifacts/stage3_8-20261220-1931"
E=OUT/"learning_evidence.json"
V=OUT/"verification.json"


def affordable(used,kind,count,cpu,wall):
    return used[kind]+count<=LIMITS[kind] and used["cpu_s"]+cpu<300 and used["wall_s"]+wall<1380


class Meter:
    def __init__(self):
        self.done=threading.Event()
        self.status=dict(pid=os.getpid(),start=now(),priority="NORMAL_PRIORITY_CLASS",python=sys.version,limits=LIMITS,
             locks=LOCKS,attempts=[],admissions=[],errors=[],state="preflight")
        self.used=dict(short=0,full=0)

    def cost(self):
        return dict(self.used,cpu_s=time.process_time(),wall_s=time.perf_counter()-START)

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

    def estimate(self):
        paid=[q for q in self.status["attempts"] if q["status"]=="ok" and q["label"] not in ("plain","bare") and not q["screen"]]
        ticks=sum(q["elapsed_ticks"] for q in paid)
        if not ticks:return .006,.018
        return tuple(sum(q[k]for q in paid)/ticks for k in ("cpu_s","wall_s"))

    def reserve(self,name,count,ticks,full=False,optional=False):
        cpu,wall=self.estimate()
        before=self.cost()
        kind="full" if full else "short"
        # Screen receipts may be much cheaper than 32 ticks; never extrapolate
        # their price onto complete sims. Do not book individual arms in isolation.
        rate=max(2.5 if full else .16,1.15*cpu*ticks)
        delay=max(8 if full else .6,1.20*wall*ticks)
        cp=count*rate+(18 if optional else 0)
        elapsed=count*delay+(60 if optional else 0)
        ok=affordable(before,kind,count,cp,elapsed)
        self.status["admissions"].append(dict(id=name,count=count,kind=kind,ticks_per_call=ticks,before=before,
                estimate_cpu_s=cp,estimate_wall_s=elapsed,admitted=ok))
        self.commit()
        return ok

    def one(self,spec,label,policy="N",screen=False):
        from app.schemas.combat_v2_replay import InitialBattleState
        from tests.stage38_kernel import play
        limit=32 if screen else spec["execution_horizon"]
        kind="full" if limit==1200 else "short"
        if not affordable(self.cost(),kind,1,0,0):raise TimeoutError("cleanup reservation or call limit")
        self.used[kind]+=1
        attempt=dict(id=spec["id"],label=label,phase=self.status["state"],kind=kind,limit=limit,screen=screen,status="booked")
        self.status["attempts"].append(attempt)
        self.commit()
        start=self.cost()
        try:
            state=InitialBattleState.model_validate(spec["initial"])
            assert digest(state.model_dump(mode="json"))==spec["input"]
            b=play(state,spec["own"],limit,policy,screen=screen)
            attempt.update(status="ok",elapsed_ticks=b["ticks"]+(0 if screen else int(b["end"]!="time_limit")),
                           receipt=digest(b) if screen else b["events"])
            return b
        except Exception as ex:
            attempt.update(status="failed",exception=type(ex).__name__)
            raise
        finally:
            end=self.cost()
            attempt.update(cpu_s=end["cpu_s"]-start["cpu_s"],wall_s=end["wall_s"]-start["wall_s"])
            self.commit()


def run_tests(m):
    paths=sorted("tests."+p.stem for p in (SERVER/"tests").glob("test_stage38_*.py"))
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


def controls(m,log,specs,archive,table):
    from tests import stage38_kernel as k
    m.status["state"]="controls"
    out={}
    assert m.reserve("controls",11,96)
    try:
        for index,sequence in enumerate((("plain","bare","N","same","G","B","restore"),("G","A"))):
            key=f"E:{index:03}"
            spec=specs[key]
            original=archive[key]
            group=out[key]={}
            check=group["screen"]=m.one(spec,"screen_control",screen=True)
            shared=Shared(table,spec["learner"])
            for name in sequence:
                policy={"G":shared,"A":"jab","B":"cross","restore":"N"}.get(name,name)
                group[name]=m.one(spec,name,policy)
            g=group["G"]
            assert shared.receipt and k.screen_matches(check,g)
            group["prediction"]=shared.receipt
            twin="B" if index==0 else "A"
            assert k.matches(g,shared.receipt["action"]) and k.matches(group[twin],shared.receipt["action"])
            assert measure.same_until_choice(g,group[twin]) is None
            archived=original["arms"][original["aliases"].get("G","G")]
            assert measure.same_until_choice(g,archived)is None
            if index==0:
                n=group["N"]
                assert k.matches(n,"N") and n==group["restore"] and k.matches(group["same"],"same")
                assert measure.same_until_choice(n,group["same"]) is None
                assert measure.same_until_choice(n,g)
                assert measure.same_until_choice(n,original["arms"]["N"]) is None
                for name in ("plain","bare"):
                    assert all(value is None or n[field]==value for field,value in k.stamp(group[name]).items())
            else:
                assert k.matches(g,"N")
        m.status["control_checks"]=dict(observer=True,bare_rng=True,same=True,restored=True,screen=True,
            G_equals_A=True,G_equals_B=True,identical_native_alias=True,prior_events=True)
    finally:
        log.update(controls=out)
    m.status.update(controls_sha256=digest(out),post_control=m.cost())
    m.commit()


def recruit(p,m,log):
    m.status["state"]="screening"
    pool=p["inputs"][SHORT:]
    logs=[]
    for turn in range(ROUNDS):
        pending=[s for s in pool if s["round"]==turn and len(candidates(logs)[s["slot"]])<2]
        if not m.reserve(f"screen:{turn}",len(pending),32):
            raise TimeoutError("not enough budget for the next screening round")
        for spec in pending:
            screen=m.one(spec,"screen",screen=True)
            logs.append(classify(spec,screen))
            log.update(screening=logs)
        selection=select(logs)
        if selection["complete"]:break
    for q in logs:q["selected"]=q["id"]in selection["ids"]
    log.update(screening=logs,selected_full=selection["ids"],recruitment=selection)
    m.status.update(selection=digest(selection),screening=digest(logs),selected_at=now(),after_screens=m.cost())
    m.commit()
    print("SCREENED",len(logs),selection,m.cost(),flush=True)
    return {q["id"]:q["screen"]for q in logs if q["selected"]},selection["ids"]


def case(spec,m,log,table,screen=None):
    from tests import stage38_kernel as k
    r={key:spec[key] for key in ("id","group","input","learner","opponent","own","side","role","opponent_role","execution_horizon")}
    r.update(status="incomplete",arms={},aliases={},identity={},prediction=None)
    arms=r["arms"]
    try:
        # G is always played. The plan for every remaining call can be read
        # from this single opening decision; no score or winner enters it.
        shared=Shared(table,spec["learner"])
        g=arms["G"]=m.one(spec,"G",shared)
        r["prediction"]=shared.receipt
        w=g["focal"]
        assert bool(shared.receipt)==bool(w)
        if w:assert w["request"]==shared.receipt["action"]==w["realized"]
        desired=dict(G=shared.receipt["action"] if w else None,A="jab" if w else None,
                     B="cross" if w else None,N=w["native"] if w else None)
        first_for={}
        for label in ARMS:
            action=desired[label]
            existing=first_for.setdefault(action,label)
            if existing!=label:
                r["aliases"][label]=existing
            elif label!="G":
                arms[label]=m.one(spec,label,"N" if label=="N" else action)
            b=arms[existing]
            assert b["input"]==spec["input"] and b["execution_horizon"]==spec["execution_horizon"]
            assert b["own"]==spec["own"] and k.same_prefix(w,b["focal"])
            assert k.matches(b,"N" if label=="N" or action is None else action),(spec["id"],label)
            if screen is not None:assert k.screen_matches(screen,b)
            z=b["focal"] or {}
            r["identity"][label]=dict(physical=existing,desired=action,realized=z.get("realized"),
                 cost=z.get("cost"),charge_seq=z.get("charge_seq"),start_seq=z.get("start_seq"),
                 prefix=z.get("prefix"),state=z.get("state"),rng=z.get("rng"),checked_windows=len(b["windows"]),
                 events=b["events"],terminal=b["terminal"],screen_equal=True if screen else None)
        assert len(arms)<=3 and model.digest(table)==MODEL_PIN
        measure.attach(r)
        return measure.lightweight(r)
    except Exception:
        r["status"]="incomplete"
        raise
    finally:
        r["cost_after"]=m.cost()
        log.update(r)


def cross(m,log,audit,old_specs,old_rows):
    """No effect on prospective enrollment, score, threshold or termination."""
    from tests import stage38_kernel as k
    m.status["state"]="exploratory"
    allowed=m.reserve("archived 17 crossings",len(MISSING),96,optional=True)
    raw={}
    added={}
    cases=[]
    try:
        for key in sorted(old_specs):
            spec=old_specs[key]
            source=old_rows[key]
            info=audit["archived_E"][key]
            paths={l:info["paths"][l]for l in ARMS}
            originals={x:source["arms"][x]for x in set(paths.values())if x is not None}
            if paths["B"] is None and allowed:
                b=added[key]=m.one(spec,"B","cross")
                log.update(archived_additions=added)
                assert b["input"]==spec["input"] and k.matches(b,"cross")
                assert k.same_prefix(originals["N"]["focal"],b["focal"])
                paths["B"]="new_B"
            if paths["B"] is None:continue
            branches={**originals}
            if key in added:branches.update(new_B=added[key])
            # Historical E all hit their first true opening by t31; never
            # borrow a path obtained by multiple calls into a strategy.
            r={k:spec[k]for k in ("id","group","input","learner","opponent","own","side","role")}
            r.update(arms={},aliases={},prediction=dict(cell=info["cell"]),status="incomplete")
            unique={}
            for label in ARMS:
                target=paths[label]
                if target not in unique:
                    unique[target]=label
                    r["arms"][label]=branches[target]
                else:r["aliases"][label]=unique[target]
            measure.attach(r)
            cases.append(measure.lightweight(r))
            raw[key]=dict(paths=paths,originals=originals,paired=r["paired"],cell=info["cell"])
    finally:
        log.update(exploratory_E=dict(complete=len(cases),expected=48,new_B=len(added),records=raw,
              unobserved=[k for k in MISSING if k not in added],summary=measure.aggregate(cases,"short") if allowed and len(cases)==48 else None))
    m.status["archived_B"]=len(added)

def run(m):
    from tests.stage38_verify import _specs,_model,_recruit
    p,audit,table,old_specs,old_rows=freeze(OUT.name)
    run_tests(m)
    _model(p)
    _,splits=_specs(p)
    pin=digest(p)
    log=Journal(E,dict(schema="stage38_paths_v1",protocol=p,protocol_sha256=pin,audit=audit))
    saved=read(E)
    assert digest(saved["protocol"])==pin and digest(saved["audit"])==p["audit_sha256"]
    assert helpers()==p["source_pins"] and digest(pins())==BASE
    m.status.update(frozen=now(),at_freeze=m.cost(),state="frozen",protocol_sha256=pin,
                    model_sha256=MODEL_PIN,header_sha256=sha(E))
    m.commit()
    print("FROZEN",pin,m.cost(),flush=True)
    reject_concurrent()
    m.status["first_call"]=now()
    controls(m,log,old_specs,old_rows,table)
    print("CONTROLS",m.status["control_checks"],m.cost(),flush=True)
    selected,ids=recruit(p,m,log)
    _recruit(splits["full"],read(E)["screening"],ids)
    by_id={s["id"]:s for s in p["inputs"]}
    short=[]
    full=[]
    m.status["state"]="short"
    for s in splits["short"]:
        if not m.reserve(s["id"],3,96):break
        short.append(case(s,m,log,table))
        if len(short)%16==0:
            gc.collect()
            print("SHORT",len(short),m.cost(),flush=True)
    results=dict(short=measure.aggregate(short,"short"))
    log.update(summary=results)
    m.status.update(after_short=m.cost(),state="full")
    if len(short)==SHORT:
        for key in ids:
            if not m.reserve(key,3,550,full=True):break
            full.append(case(by_id[key],m,log,table,selected[key]))
            gc.collect()
            print("FULL",key,m.cost(),flush=True)
    results["full"]=measure.aggregate(full,"full")
    log.update(summary=results)
    m.status.update(after_full=m.cost(),prospective_sha256=sha(E))
    m.commit()
    if len(full)==12 and len(short)==SHORT:
        cross(m,log,audit,old_specs,old_rows)
    assert model.digest(table)==MODEL_PIN and digest(pins())==BASE and helpers()==p["source_pins"]
    m.status.update(state="complete" if len(full)==12 and len(short)==96 else "partial",
                    measured_sha256=sha(E),end_model_sha256=model.digest(table))


def main():
    import psutil
    if not __debug__ or not sys.dont_write_bytecode:raise SystemExit("use -B with assertions")
    offline()
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    with locked(LOCKS[0]),locked(LOCKS[1]):
        reject_concurrent()
        OUT.mkdir()
        m=Meter()
        m.commit()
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
    m.status.update(finished=now(),including_cleanup=m.cost())
    m.commit()
    print("END",m.status["state"],m.cost(),m.status["errors"],flush=True)
    return int(bool(m.status["errors"]))


if __name__=="__main__":
    raise SystemExit(main())
