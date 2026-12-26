"""Resume the sealed schedule at the interrupted control. Not a second experiment.

The historical observer has a shadow DodgeLedger with no policy. When it sees
no guard and a pending contact, it inspects the defense and parry values once
more. Prove that any extra reads are of exactly those two already bound keys.
Do not ignore any extra first query or re-evaluation under another seed.
"""
from collections import Counter
import datetime as dt
import gc
import json
import os
import sys
import threading
import time
import traceback

from tests import stage310_study as initial, stage310_score as score
from tests.stage310_plan import (digest, sha, sources, pins, BASE, E, V, LOCKS, HALF, STATES,
                                SPLITS)
from tests.stage310_audit import OLD
from tests.stage34c_study import read, write, now, offline, encode
from tests.stage3_4b_study import locked
from tests.stage3_4d_study import reject_concurrent
from tests.stage35_study import Journal

PIN="8c438f5d956ab1e4e0e42c23b0b1320505905e9569ccaa6e0f30e9289d2f52d7"
FAILED="a8975c967ac70f4ab642a081adb94809290c046ad4d218fbbc4acf0103ec547c"
LEDGER="467be7b95da944bc2e90c6b9a99de5b554a86e7fedd9e79188b5bfb62e3393e0"


class Meter(initial.Meter):
    def __init__(self,status):
        self.done=threading.Event()
        self.status=dict(status,prior_stop=status,pid=os.getpid(),errors=[],state="control_resume",
            attempts=status["attempts"].copy(),admissions=status["admissions"].copy(),resume_utc=now(),
            data_only_diagnosis_cpu_s=2.03125)
        self.previous=status["cost"]["cpu_s"]+2.03125
        self.offset=status["cost"]["wall_s"]+(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(status["finished"])).total_seconds()
        self.begin=time.perf_counter()
        self.commit()

    def cost(self):
        return dict(short=len(self.status["attempts"]),full=0,cpu_s=time.process_time()+self.previous,
                    wall_s=self.offset+time.perf_counter()-self.begin)


def compare_reads(bare,observed):
    # Require identical first-use sequence globally. Permit ONLY adjacent
    # copies of the same (guard,parry) pair, each already queried earlier.
    base=[x[:4] for x in bare]
    expanded=[x[:4] for x in observed]
    assert [x[:4]for j,x in enumerate(bare)if j==x[4]]==[x[:4]for j,x in enumerate(observed)if j==x[4]]
    def identify(i,j):
        while i<len(expanded):
            if (i>=2 and i+4<=len(expanded) and expanded[i:i+2]==expanded[i+2:i+4] and
                expanded[i][1].endswith("|defense") and expanded[i+1][1].endswith("|parry")
                and observed[i][4]<i and observed[i+1][4]<i and len(expanded)-i>len(base)-j):
                rest=identify(i+2,j)
                if rest is not None:return [i,i+1]+rest
            if j>=len(base) or base[j]!=expanded[i]:return None
            i+=1
            j+=1
        return [] if j==len(base) else None
    omitted=identify(0,0)
    assert omitted is not None and [q for n,q in enumerate(expanded)if n not in omitted]==base
    assert all(observed[k][4]<k and observed[observed[k][4]][1:4]==observed[k][1:4] for k in omitted)
    return dict(bare_count=len(base),instrumented_count=len(expanded),duplicate_indices=omitted,
                prior_indices=[observed[k][4]for k in omitted],same_first_use_order=True,identical_new_addresses=True)


def complete_probe(s,m,origin,proof):
    from tests.stage310_kernel import stamp,same_prefix
    from tests.stage310_address import check
    state=s["id"]
    def one(name,policy,mode="off",label=None):
        b=m.one(s,state+"/"+name,policy,mode,label,144)
        proof[name]=dict(stamp=stamp(b),random=b["random"])
        if b.get("focal"):proof[name].update(initial.trace_receipt(b))
        return b
    if not proof:
        if not m.reserve("pending-"+state,12,144):raise TimeoutError("complete control")
        plain=one("plain","plain")
        bare=one("bare","bare","identity")
        native=one("native","N")
        identity=one("identity","N","identity")
        same=one("same","same","identity")
        initial.equivalent(native,identity)
        initial.equivalent(native,same)
        assert same_prefix(native["focal"],origin["arms"]["A"]["focal"])
    else:
        assert state=="K:001" and set(proof)=={"plain","bare","native","identity","same"}
        if not m.reserve("remaining-"+state,7,144):raise TimeoutError("complete remaining control")
    stamps={key:r["stamp"] for key,r in proof.items()}
    for key in ("bare","plain","identity","same"):
        assert all(v is None or v==stamps["native"][k]for k,v in stamps[key].items())
    assert proof["same"]["focal"]["request"]==proof["native"]["focal"]["native"]
    assert len({proof[k]["witness"]for k in ("native","same","identity")})==1
    tape=proof["identity"]["random"]
    assert tape==proof["same"]["random"]
    proof["lookup_audit"]=compare_reads(proof["bare"]["random"]["queries"],tape["queries"])
    base=initial.anchor(proof["identity"])
    assert any(actor["pending"]for actor in base["boundary"]["actors"].values())
    checks={}
    copies={}
    for j,(tag,index,arm) in enumerate((("xA",0,"A"),("xB",0,"B"),("yB",1,"B"),
                                        ("yA",1,"A"),("reverseB",0,"B"),("reverseA",0,"A"))):
        b=one(tag,initial.VARIANTS[arm],"sample",s["labels"][index])
        initial.bind(s,b,origin["arms"][arm],initial.VARIANTS[arm])
        assert initial.anchor(b)==base
        checks[tag]=check(s,b)
        assert checks[tag]["fresh"]>0
        if j<4:copies[tag]=b
        else:assert b==copies["x"+arm]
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
    assert proof["restore"]==proof["native"]
    proof.update(checks=checks,shared_fresh_changed=switched,order_reversed_identical=True,restored=True,
                 identity_same_as_plain=True,identity_matches_bare_rng=True)

def run(m):
    from tests.stage39_plan import schedule as public_schedule
    from tests.stage310_verify import _plan,_selection
    head=read(E)
    assert head.pop("records")==[]
    p=head["protocol"]
    assert head["protocol_sha256"]==digest(p)==PIN
    assert head["audit"] and digest(head["audit"])==p["audit_sha256"]
    _plan(p)
    _selection(p,head["audit"])
    assert digest(pins())==BASE
    extra=sources()
    assert all(extra[k]==h for k,h in p["source_pins"].items())
    assert len(extra)==len(p["source_pins"])+1
    old=read(OLD/"learning_evidence.json")
    assert sha(OLD/"learning_evidence.json")==head["audit"]["source"]["files"]["learning_evidence.json"]
    index={s["id"]:s for s in public_schedule()}
    # Preserve the construction order of dictionaries for legacy repr hashes.
    for s in (*p["inputs"],*p["probes"]):
        rebuilt=index[s["id"]]["initial"]
        assert s["initial"]==rebuilt and s["input"]==digest(rebuilt)
        s["initial"]=rebuilt
    assert digest(p)==PIN
    needed={s["id"]for s in (*p["inputs"],*p["probes"])}
    archived={r["id"]:r for r in old["records"] if r["id"] in needed}
    del old,index
    controls=head["controls"]
    saved=controls["pending"]["K:001"]
    receipt=compare_reads(saved["bare"]["random"]["queries"],saved["identity"]["random"]["queries"])
    correction=dict(time=now(),source_pins=extra,protocol_sha256=PIN,original_control_checkpoint=FAILED,
           original_ledger=LEDGER,observed=receipt,simulations_before=5,modified_paths_before=0,
           diagnosis="The 3.9 observer installs a shadow DodgeLedger.propose for own no_guard. It previews parry; both hashes already existed. Strict list equality caught two additional reads, not extra values. No distinct key, event, final state or RNG difference.",
           rule="Preserve raw receipts. Require bare native first-use order and all values exactly, permitting only adjacent duplicates of the identical already bound defense and parry pair. Resume remaining controls only. No sampler, roster, weighting, seed, split, threshold or gameplay change.")
    head.update(control_amendment=correction)
    write(E,dict(head,records=[]))
    m.status.update(amendment_sha256=digest(correction),state="pending_checks",resumed_header=sha(E))
    m.commit()
    assert digest(read(E)["control_amendment"])==m.status["amendment_sha256"]
    print("RESUME",receipt,m.cost(),flush=True)
    anchors={}
    try:
        for s in p["probes"]:
            complete_probe(s,m,archived[s["id"]],controls["pending"].setdefault(s["id"],{}))
            print("PROBE",s["id"],m.cost(),flush=True)
        m.status["state"]="archive_checks"
        for i,s in enumerate(p["inputs"]):
            anchors[s["id"]]=initial.control_archives(s,m,archived[s["id"]],controls["archived"])
            if (i+1)%6==0:
                gc.collect()
                print("ARCHIVE",i+1,m.cost(),flush=True)
    finally:
        write(E,dict(head,records=[]))
    assert len(anchors)==STATES
    log=Journal.__new__(Journal)
    log.path,log.n,log.tail=E,0,{}
    with E.open("wb") as stream:
        stream.write(encode(head)[:-1]+b',"records":[')
        log.offset=stream.tell()
        stream.write(b"]}")
    ticks=20*sum(s["execution_horizon"]for s in p["inputs"])
    m.status.update(controls_sha256=digest(controls),after_controls=m.cost(),control_states=len(anchors),
          verified_header=sha(E),header_size=log.offset,primary_forecast=m.forecast(360,ticks),start_primary=now())
    m.commit()
    print("ADMITTED EXACT",m.status["primary_forecast"],m.cost(),flush=True)
    del head,controls
    gc.collect()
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
                rows.append(initial.execute(s,item,m,log,archived[sid],anchors[sid]))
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
    assert digest(pins())==BASE and sources()==extra and digest(p)==PIN
    m.status.update(state="complete",gate=gate,measured_sha256=sha(E))


def main():
    import psutil
    if not __debug__ or not sys.dont_write_bytecode:raise SystemExit("use -B with assertions")
    offline()
    assert psutil.Process().nice()==psutil.NORMAL_PRIORITY_CLASS
    with locked(LOCKS[0]),locked(LOCKS[1]):
        reject_concurrent()
        assert sha(E)==FAILED and sha(V)==LEDGER
        prior=read(V)
        assert prior["state"]=="stopped" and len(prior["attempts"])==5
        m=Meter(prior)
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
                    process_wall_s=time.perf_counter()-initial.START)
    m.commit()
    print("END",m.status["state"],m.cost(),m.status["errors"],flush=True)
    return int(bool(m.status["errors"]))


if __name__=="__main__":
    raise SystemExit(main())
