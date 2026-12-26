"""One foreground Windows compute process, one exclusive study and one immutable schedule."""
import time
START=time.perf_counter()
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
from tests.stage3_4d_study import reject_concurrent
from tests.stage34c_study import offline, now, encode, read, ROOT, LIMITS
from tests.stage35_plan import freeze, digest, sha, protected, helpers, SURFACES, LOCKS, BATCH
from tests.stage35_metrics import outcomes, best, selection, full_admission
from tests.stage35_compare import compare, SCHEMA

V="verification.json"
E="learning_evidence.json"
STAMP="events terminal rng event_count ticks end prefix48 n48 state48 rng48".split()
PREFIX="tick own target previous_seq prefix_length prefix state rng key_hash native roll sta candidates view actors".split()


def save(path,data):
    with path.open("wb") as stream:
        stream.write(encode(data))
        stream.flush()


class Journal:
    """The exported evidence itself is a parseable checkpoint after each case."""
    def __init__(self,path,head):
        self.path=path
        self.n=0
        with path.open("xb") as f:
            f.write(encode(head)[:-1]+b',"records":[')
            self.offset=f.tell()
            f.write(b"]}")
        self.tail={}

    def update(self, row=None, **extra):
        value=encode(row) if row is not None else None
        self.tail.update(extra)
        suffix=b']'+(b','+encode(self.tail)[1:] if self.tail else b'}')
        with self.path.open("r+b") as f:
            f.seek(self.offset)
            if value is not None:
                if self.n:f.write(b",")
                f.write(value)
                self.offset=f.tell()
                self.n+=1
            f.write(suffix)
            f.truncate()
            f.flush()


class Meter:
    def __init__(self,out):
        self.out=out
        self.done=threading.Event()
        self.status=dict(pid=os.getpid(),start=now(),priority="NORMAL_PRIORITY_CLASS",python=sys.version,
            limits=LIMITS,locks=LOCKS,attempts=[],admissions=[],errors=[],state="preflight")
        self.used=dict(short=0,full=0)
        self.ticks=0
        self.cpu=self.wall=0

    def snapshot(self):
        return dict(self.used,cpu_s=time.process_time(),wall_s=time.perf_counter()-START)

    def commit(self):
        self.status["cost"]=self.snapshot()
        save(self.out/V,self.status)

    def book(self,kind,key,name,ticks):
        cost=self.snapshot()
        if cost["cpu_s"]>=300 or cost["wall_s"]>=1380 or self.used[kind]>=LIMITS[kind]:
            raise TimeoutError("cleanup reservation or simulator ceiling")
        self.used[kind]+=1
        self.status["attempts"].append([kind,key,name,ticks])
        self.commit()

    def charge(self,start,run):
        cost=self.snapshot()
        self.ticks+=max(1,run["ticks"])
        self.cpu+=cost["cpu_s"]-start["cpu_s"]
        self.wall+=cost["wall_s"]-start["wall_s"]

    def admit(self,group,kind,count,ticks):
        budget=self.snapshot()
        cpu=count*max(5 if kind=="full" else 0,1.15*self.cpu/max(self.ticks,1)*ticks)
        wall=count*max(20 if kind=="full" else 0,1.15*self.wall/max(self.ticks,1)*ticks)
        ok=self.used[kind]+count<=LIMITS[kind] and budget["cpu_s"]+cpu<300 and budget["wall_s"]+wall<1380
        self.status["admissions"].append(dict(group=group,kind=kind,count=count,elapsed=budget,
              estimate_cpu_s=cpu,estimate_wall_s=wall,observed_ticks=self.ticks,admitted=ok))
        self.commit()
        return ok

    def watch(self):
        while not self.done.wait(.2):
            c=self.snapshot()
            if c["cpu_s"]>=320 or c["wall_s"]>=1480:
                try:
                    self.status["state"]="watchdog"
                    self.commit()
                finally:
                    os._exit(124)


def stamp(row):
    return {k:row.get(k) for k in STAMP}


def same_prefix(a,b):
    if not a or not b:
        return bool(a is None and b is None)
    return all(a[k]==b[k] for k in PREFIX)


def check48(native,original,spec):
    return (all(original[k]==v for k,v in spec["old_stamp"].items()) and
            all(native[k]==original[k] for k in ("prefix48","n48","state48","rng48")))


def request(w,surface,name,selected):
    from tests.stage35_policy import rule,stamina
    from tests.stage35_kernel import route
    if w is None:
        return dict(request=None,selected=None,refusal="no_enrolled_window")
    if name=="native":
        option=None
    elif name=="constant":
        option=selected[surface]["constant"]
    elif name in ("rule","stamina"):
        option=(rule if name=="rule" else stamina)(w["view"],surface)
    else:
        option=name
    action,why=route(w["native"],option,surface,w["variant_map"])
    return dict(request=option,selected=action,refusal=why)


def compact(row):
    # Event chunks retained as digests, decision prefixes and first differences.
    row.pop("event_log",None)
    return row


def execute(spec,meter,journal,*,key=None,chosen=None,pilot=None,control=False):
    from app.schemas.combat_v2_replay import InitialBattleState
    from tests.stage35_kernel import play
    from tests.stage35_policy import rule
    group=spec["group"]
    full=group=="full"
    horizon=1200 if full else 48 if group=="attributes" else 72
    identity=spec["id"]+(f'@{key["tick"]}:{key["previous_seq"]}' if key else "")
    own=spec["own"]
    record=dict(group=group,id=identity,case_id=spec["id"],own=own,opponent=spec["opponent"],learner=spec["learner"],
        role=spec["role"],side=spec["side"],first=key["first"] if key else True,
        tick=key["tick"] if key else None,status="incomplete",input=spec["input"],
        controls={},arms={},requests={},surfaces={},comparisons={},outcomes={})
    arms=record["arms"]
    checks=record["controls"]

    def one(name,treatment,ticks=horizon,surface="choice"):
        kind="full" if full else "short"
        initial=InitialBattleState.model_validate(spec["initial"])
        assert digest(initial.model_dump(mode="json"))==spec["input"]
        meter.book(kind,identity,name,ticks)
        start=meter.snapshot()
        result=play(initial,own,ticks,treatment,key,surface=surface,every=full,enroll=47)
        meter.charge(start,result)
        assert digest(initial.model_dump(mode="json"))==spec["input"]
        return result

    try:
        if key:
            checks["original48"]=one("original48","bare",48)
        base=arms["native"]=one("native","native")
        w=base["focal"]
        if key:
            assert check48(base,checks["original48"],spec),("extension mismatch",identity)
            assert w and all(key[k]==w[k] for k in ("tick","own","target","previous_seq","native","sta"))
            assert w["prior_recovery"]==w["tick"]+2
        if w is not None:record["tick"]=w["tick"]
        if control:
            checks["plain"]=one("plain","plain")
            same=one("same","same")
            checks["same"]=stamp(same)
            assert same["focal"]["request"]==w["native"] and same_prefix(w,same["focal"])
            del same
        if full:
            assert pilot is not None
            arms["constant"]=one("constant",chosen[pilot]["constant"],surface=pilot)
            arms["rule"]=one("rule",lambda view:rule(view,pilot),surface=pilot)
            record["surfaces"][pilot]={k:k for k in arms}
            record["requests"][pilot]={k:request(w,pilot,k,chosen) for k in arms}
        elif group!="attributes":
            # A single focal treatment. Only identical accepted decisions can
            # share a whole path, regardless of how the request was formed.
            targets={}
            for s,opts in SURFACES.items():
                if group=="fresh" and not chosen[s]["gate"]:continue
                labels=("native",*opts,"rule","stamina") if key else ("native","constant","rule","stamina")
                receipts=record["requests"][s]={k:request(w,s,k,chosen) for k in labels}
                mapping=record["surfaces"][s]={}
                for label,r in receipts.items():
                    action=r["selected"]
                    if w is None or action==w["native"]:
                        mapping[label]="native"
                    else:
                        mapping[label]=action
                        targets.setdefault(action,(s,r["request"]))
            for action in ("stop","jab","cross","hook"):
                if action not in targets:continue
                surface,proposed=targets[action]
                branch=one(action,proposed,surface=surface)
                arms[action]=branch
                assert branch["focal"]["selected"]==action
            for s,labels in record["surfaces"].items():
                for label,arm in labels.items():
                    actual=arms[arm]["focal"]
                    r=record["requests"][s][label]
                    if actual:
                        assert actual["selected"]==r["selected"]
                        r.update(realized=actual["realized"],charge_seq=actual["charge_seq"],
                                 cost=actual["cost"],start_seq=actual["start_seq"])
                        if actual["realized"] is None:r["refusal"]=actual["refusal"]
        if control:
            restore=one("restore","native")
            assert restore==base
            checks["restore"]=stamp(restore)
            for k,x in checks.items():
                if k!="original48":
                    assert all(v is None or base[field]==v for field,v in x.items())
        for label,row in arms.items():
            assert row["input"]==spec["input"] and row["rng"]["initial"]==base["rng"]["initial"]
            assert same_prefix(w,row["focal"]),("different pre-decision state",identity,label)
            assert full or sum(a["applied"] for a in row["windows"])<=1
            if label!="native":
                cmp=compare(base,row,own,record["tick"])
                record["comparisons"][label]=cmp
                assert cmp["prefix_equal"] if w else row["events"]==base["events"]
            record["outcomes"][label]=outcomes(row)
        if key:
            # Even where native chose a punch, compare that same punch with
            # a real decline. No extra simulation is required.
            names=record["surfaces"]["choice"]
            record["vs_stop"]={k:compare(arms[names["stop"]],arms[names[k]],own,w["tick"])
                               for k in ("jab","cross","hook")}
            record["oracle"]={s:best(record,s,SURFACES[s]) for s in SURFACES}
        record["status"]="complete"
        return record
    finally:
        for a in arms.values():compact(a)
        record["budget_after"]=meter.snapshot()
        journal.update(record)
        gc.collect()


def _light(record):
    return {k:v for k,v in record.items() if k not in ("controls","comparisons","vs_stop")} | dict(
        arms={name:{k:z[k] for k in ("focal","ticks")} for name,z in record["arms"].items()})


def run(out,meter):
    tests=sorted("tests."+p.stem for p in (ROOT/"Server/tests").glob("test_stage35_*.py"))
    suite=unittest.defaultTestLoader.loadTestsFromNames(tests)
    def ids(test):
        if isinstance(test,unittest.TestSuite):
            for t in test:yield from ids(t)
        else:yield test.id()
    meter.status["tests"]=list(ids(suite))
    res=unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    if not res.wasSuccessful() or res.skipped:raise AssertionError((res.failures,res.errors,res.skipped))
    audit,plan=freeze(out.name)
    plan["comparison_columns"]=SCHEMA
    plan["records_schema"]=dict(case_id="protocol.inputs.id",arms="physical base or one unique selected action; surfaces point to arms",
        requests="Requested/accepted action and late commit receipt per surface. Full pilot all sequential windows stored in each arm.",
        outcomes="whole battle and, if enrolled, through focal impact (decline=t), common +4, +12, +24. All inclusive. Censored branches retain missing outcome.",
        action="seq start due variant cost type result_kind damage outcome; ready_clock=can_basic and cooldown, ready_range_floor=also visible/range/line/4 STA",
        controls="original48 bare boundary sampler; plain no instrumentation; same requested native action; restore observer after other arms.")
    pin=digest(plan)
    log=Journal(out/E,dict(schema="stage35_receipts_v1",protocol=plan,protocol_sha256=pin,audit=audit))
    pre=read(out/E)
    assert digest(pre["protocol"])==pin and digest(pre["audit"])==plan["audit_sha256"]
    assert protected()==plan["protected"] and helpers()==plan["source_pins"]
    meter.status.update(state="frozen",protocol_sha256=pin,frozen_at=now(),at_freeze=meter.snapshot(),
        evidence_before=sha(out/E),passed=res.testsRun)
    meter.commit()
    print("FROZEN",pin,meter.snapshot(),flush=True)
    reject_concurrent()
    meter.status.update(state="measuring",begin=now())
    specs={x["id"]:x for x in plan["inputs"]}
    dev=[]
    for group in ("dev","grid"):
        jobs=[k for k in plan["focal_keys"] if k["group"]==group]
        for j,key in enumerate(jobs):
            calibration=group=="dev" and j==0
            if not calibration and not meter.admit(group+str(j),"short",5,72):break
            record=execute(specs[key["case_id"]],meter,log,key=key,control=calibration)
            if group=="dev":dev.append(_light(record))
            if calibration:
                meter.status["calibration"]=dict(n=meter.used["short"],ticks=meter.ticks,cpu=meter.cpu,wall=meter.wall)
            if calibration or (j+1)%10==0 or j+1==len(jobs):
                print(group,j+1,meter.snapshot(),flush=True)
    attributes=[x for x in specs.values() if x["group"]=="attributes"]
    for ix in range(0,len(attributes),3):
        if not meter.admit(f"attributes{ix}","short",3,48):break
        for spec in attributes[ix:ix+3]:
            execute(spec,meter,log)
    chosen=selection(dev)
    seal=dict(utc=now(),selection=digest(chosen),rule=digest(plan["policy"]),cost=meter.snapshot())
    log.update(selection=chosen,seal=seal)
    meter.status.update(seal=seal,state="selected")
    meter.commit()
    print("SELECTED",[(k,v["constant"],v["gate"]) for k,v in chosen.items()],meter.snapshot(),flush=True)
    assert digest(read(out/E)["selection"])==seal["selection"]
    fresh=[x for x in specs.values() if x["group"]=="fresh"]
    held=[]
    if any(x["gate"] for x in chosen.values()):
        for i in range(0,len(fresh),BATCH):
            group=fresh[i:i+BATCH]
            if not meter.admit(f"fresh{i}","short",4*len(group),72):break
            for spec in group:
                record=execute(spec,meter,log,chosen=chosen)
                held.append(_light(record))
            print("FRESH",len(held),meter.snapshot(),flush=True)
    admission=full_admission(held,chosen)
    log.update(admission=admission)
    meter.status.update(admission=digest(admission),state="pilot_decided")
    meter.commit()
    print("PILOT",admission["surface"],meter.snapshot(),flush=True)
    if admission["surface"]:
        for spec in (x for x in specs.values() if x["group"]=="full"):
            if not meter.admit(spec["id"],"full",3,700):break
            execute(spec,meter,log,chosen=chosen,pilot=admission["surface"])
            print("FULL",spec["id"],meter.snapshot(),flush=True)
    assert protected()==plan["protected"] and helpers()==plan["source_pins"]
    meter.status.update(state="complete",measured_sha256=sha(out/E))


def main(runid):
    import psutil
    assert re.fullmatch(r"\d{8}-\d{4,6}",runid) and __debug__ and sys.dont_write_bytecode
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    offline()
    out=ROOT/"artifacts"/("stage3_5-"+runid)
    with locked(LOCKS[0]),locked(LOCKS[1]):
        reject_concurrent()
        out.mkdir()
        meter=Meter(out)
        meter.commit()
        watchdog=threading.Thread(target=meter.watch,daemon=True)
        watchdog.start()
        try:
            run(out,meter)
        except Exception:
            meter.status["errors"].append(dict(state=meter.status["state"],traceback=traceback.format_exc()))
            meter.status.update(state="stopped")
        finally:
            gc.collect()
            meter.done.set()
            watchdog.join()
    meter.status.update(finished=now(),including_cleanup=meter.snapshot())
    meter.commit()
    print("END",meter.snapshot(),meter.status["state"],meter.status["errors"],flush=True)
    return int(bool(meter.status["errors"]))


if __name__=="__main__":
    raise SystemExit(main(sys.argv[1]))
