"""Read the sealed Stage 3.7 receipts, without fitting, importing the kernel or playing.

The old reader's physical, event and debit validators are authenticated before
use. We only add aggregates of observed T pairs and leave-one-person-out signs.
The stored model itself is read verbatim, not rebuilt or changed here.
"""
from collections import Counter
import hashlib
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "artifacts/stage3_7-20261220-1839"
MODEL_PIN = "ab5d62279be507faa1fa4825f332821c738c0f706ec68a57bd79f15dbe804b47"
PROTOCOL_PIN = "6184567263bdab0a433b0cbe2a97f5820b37ab32fa0abe7cb9683eba544964aa"
VERIFICATION_PIN = "4d75631682a0f1f201dfa7b0cd24acf24f4a3085636c3605ad59b45411f7fd09"
MISSING = [f"E:{i:03d}" for i in (2,5,15,16,20,21,23,26,27,33,34,38,40,41,44,45,47)]


def _bytes(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(obj):
    return _sha(_bytes(obj))


def _read(path,pin):
    data=path.read_bytes()
    if _sha(data)!=pin:
        raise ValueError(f"3.7 file digest mismatch: {path.name}")
    return data


def _snapshot(s):
    # All these inputs have empty directives, so the official checksum's
    # non-deterministic directive fields are absent. No game code required.
    state=s["initial"]
    assert s["input"]==_digest(state)
    assert not any(state["team_directives"].values()) and not any(x["team_directive"] for x in state["participants"])
    fields="room_id mode arena_id arena_version arena_checksum tick_rate sim_version team_directives participants"
    payload={k:state[k] for k in fields.split()}
    if state.get("required_capabilities"):
        payload["required_capabilities"]=state["required_capabilities"]
    snap=_sha(json.dumps(payload,sort_keys=True,ensure_ascii=True,separators=(",",":")).encode())
    material=f"{state['sim_version']}:{state['room_id']}:{snap}"
    seed=_sha(material.encode())[:16]
    assert snap==s["snapshot"]==state["snapshot_checksum"]
    assert seed==s["seed"]==state["seed_fingerprint"]
    assert s["battle"]==state["battle_uuid"]==str(uuid5(NAMESPACE_URL,f"combat-v2:{material}:{seed}"))


def _original():
    v=json.loads(_read(OLD/"verification.json",VERIFICATION_PIN))
    assert _digest(dict(v,verification_sha256=None))==v["verification_sha256"]
    assert set(v["files"])=={"changes.json","learning_evidence.json","REPORT_UK.md"}
    files=dict(v["files"],**{"verification.json":VERIFICATION_PIN})
    _read(OLD/"REPORT_UK.md",files["REPORT_UK.md"]).decode("utf8")
    c=json.loads(_read(OLD/"changes.json",files["changes.json"]))
    e=json.loads(_read(OLD/"learning_evidence.json",files["learning_evidence.json"]))
    plan=e["protocol"]
    assert _digest(plan)==PROTOCOL_PIN==e["protocol_sha256"]==v["protocol_sha256"]==c["protocol_sha256"]
    assert v["measured_sha256"]==files["learning_evidence.json"]
    assert _digest(v["independent"])==v["independent_sha256"]
    assert _digest(e["fit"])==v["fit_sha256"]
    assert plan["rules"]==dict(mode="one_v_one",ruleset="pvp_legacy_r1_5",migration="0062_dodge_lesson",
                               ARENA_TRAINING_ENABLED=False,ARENA_LEARNED_DODGE_ENABLED=False)
    assert _digest(e["calibration_protocol"])==v["calibration_sha256"]==e["calibration_sha256"]
    assert _digest(e["audit"])==plan["coverage_sha256"]==e["calibration_protocol"]["coverage"]
    head={k:e[k] for k in ("calibration_protocol","calibration_sha256","controls","audit","protocol","protocol_sha256","schema")}
    assert _sha(_bytes(head)[:-1]+b',"records":[]}')==v["header_sha256"]
    assert v["at_freeze"]["short"]==9 and v["at_freeze"]["full"]==0 and v["frozen"]<=v["first_practice"]
    assert v["schedule"]==plan["budget_selection"] and v["schedule"]["selected"]==[24,8]
    assert plan["source_pins"]==e["calibration_protocol"]["source_pins"]
    for k,h in plan["source_pins"].items():
        assert c["added_offline"][k]["after"]==h
        _read(ROOT/k,h)
    for s in plan["inputs"]+e["calibration_protocol"]["inputs"]:
        _snapshot(s)
    raw=e["serialized"]["final"].encode()
    original=json.loads(raw)
    assert _bytes(original)==raw and _sha(raw)==MODEL_PIN==v["model_sha256"]==v["independent"]["model"]["hashes"]["final"]
    assert e["model_after_evaluation"]==e["freeze_model"]["sha256"]==e["fit"]["final"]["sha256"]==MODEL_PIN
    assert original==e["fit"]["final"]["model"]==v["independent"]["model"]["reconstructed"]
    assert original["schema"]=="stage37_ordinary_v1" and original["pair"]==plan["pair"]==["jab","cross"]
    assert original["bins"]==plan["bins"]==2 and original["pooled"]=={"low":[30,-4800],"high":[112,5600]}
    assert plan["initial_sha256"]==_digest(plan["initial"])==e["fit"]["empty"]["sha256"]
    source=dict(files=files,verification_self_sha256=v["verification_sha256"],protocol=PROTOCOL_PIN,
        calibration=e["calibration_sha256"],header=v["header_sha256"],model=MODEL_PIN,
        snapshot_checks=len(plan["inputs"]),calibration_snapshots=len(e["calibration_protocol"]["inputs"]))
    return e,v,original,source


def _controls(e,v,reader):
    assert all(v["control_checks"].values()) and not v["errors"] and v["reload_replays"]==6
    inputs=e["calibration_protocol"]["inputs"]
    c=e["controls"]
    n=c["N"]
    assert c["restore"]==c["after_exception"]==n and c["exception"]["methods_restored"]
    for label in ("plain","bare","same"):
        for k in reader.STAMP:
            assert (k=="rng" and label=="plain" and c[label][k] is None) or c[label][k]==n[k]
    assert not reader._same_state(n,c["same"]) and reader._same_state(n,c["opposite"])
    assert c["same"]["focal"]["realized"]==n["focal"]["native"]=="cross"
    assert c["opposite"]["focal"]["realized"]=="jab"
    assert not c["S:010"]["starts"] and c["S:010"]["win"] is None
    assert all(c["S:010"][k]==e["audit"]["no_start"][k] for k in ("events","terminal","rng","end_sta"))
    for name in ("N","same","opposite","S:010"):
        # Retain exactly the recorded limits and enrollment cutoffs.
        first=name!="S:010"
        spec=dict(inputs[0 if first else 1],group="practice" if first else "short")
        reader._physical(spec,c[name],e["protocol"],Counter())
    assert len(e["in_memory"])==6
    for r in e["records"]:
        if r["id"] in e["in_memory"]:
            assert _digest(r["arms"]["P"])==e["in_memory"][r["id"]]["trace_sha256"]


def _energy(w):
    return w["sta"]/w["cap"]


def _inside(w):
    return 68/94<=_energy(w)<=100/109


def _earlier(b,w):
    return sum(a[3]==w["own"] and a[0]<w["prefix_length"] for a in b["attacks"])


def _first(b):
    w=b["focal"]
    assert w and w["applied"] and w["eligible"] and w["tick"]<=31
    assert w==b["windows"][0] and w["authorization"]=="ordinary" and w["start_seq"] is not None
    assert _earlier(b,w)==0 and w["start_seq"]==min(a[0] for a in b["attacks"] if a[3]==b["own"])
    assert w["previous"]=="" and w["target"]!=b["own"]
    return w


def _training(rows,checked,reader,e,v,m):
    points=[]
    missing={}
    for r in rows:
        result=checked[r["id"]]
        sample,reason=reader._sample(result,m["pair"])
        if reason:
            missing[r["id"]]=reason
            assert not r["sample"]
            continue
        choices=[_first(r["arms"][reader._resolve(r,k)]) for k in "AB"]
        a,b=choices
        assert [x["realized"] for x in choices]==["jab","cross"]
        assert a["prefix"]==b["prefix"] and a["state"]==b["state"] and a["rng"]==b["rng"]
        assert sample["cell"]==("high" if _energy(a)>=.8 else "low") and r["sample"]==sample
        points.append(dict(sample,tick=a["tick"],sta=a["sta"],cap=a["cap"],prior_starts=0,
            A=result["arms"]["A"]["values"]["24"]["score"],B=result["arms"]["B"]["values"]["24"]["score"]))
    samples=[{k:x[k] for k in ("id","learner","cell","delta_cp")} for x in points]
    assert samples==e["samples"] and _digest(samples)==v["samples_sha256"]==e["freeze_model"]["log"]
    assert len(rows)==144 and len(points)==142 and missing=={"T:030":"no_opportunity","T:089":"no_opportunity"}
    low,high=min(points,key=_energy),max(points,key=_energy)
    assert (low["sta"],low["cap"],high["sta"],high["cap"])==(68,94,100,109)

    def totals(omit=None):
        data={}
        for cell,reference in m["pooled"].items():
            subset=[z["delta_cp"] for z in samples if z["cell"]==cell and z["learner"]!=omit]
            cost=sum(subset)
            assert len(subset)>=8
            if omit is None:assert [len(subset),cost]==reference
            data[cell]=dict(n=len(subset),sum_cp=cost,sum_score=cost/100,
                preference="jab" if cost>0 else "cross" if cost<0 else None,
                sign_matches=(cost*reference[1]>0))
        return data
    loo={hero:totals(hero) for hero in sorted({s["learner"] for s in samples})}
    assert [(h,k) for h,row in loo.items() for k,x in row.items() if not x["sign_matches"]]==[("H3","high")]
    return dict(pairs=len(points),no_prior_start=len(points),missing=missing,observed_ends=[[68,94],[100,109]],
                energy_range=[_energy(low),_energy(high)],groups=totals(),leave_one_learner_out=loo,rows=points)


def _anchor(b,metrics,reader):
    w=b["focal"]
    assert sum(x["applied"] for x in b["windows"])==1
    assert all(not x["applied"] and x["selected"]==x["native"] for x in b["windows"][1:])
    return dict(trace=_digest(b),stamp={k:b[k] for k in reader.STAMP},action=w["realized"],
                charge=w["charge_seq"],start=w["start_seq"],cost=w["cost"],metrics=metrics,
                subsequent_ordinary_calls=len(b["windows"])-1,later_overrides=0)

def _short(rows,checked,reader):
    archived={}
    counts=Counter()
    for r in rows:
        identity=r["id"]
        branches=r["arms"]
        check=checked[identity]
        w=_first(branches["N"])
        for branch in branches.values():
            _first(branch)
            reader._same_state(branches["N"],branch)
        paths={new:reader._resolve(r,old) for new,old in zip("NAGP","NCGP")}
        paths["B"]=next((label for label in sorted(branches) if branches[label]["focal"]["realized"]=="cross"),None)
        n,a,g,p=[branches[paths[k]]["focal"]["realized"] for k in "NAGP"]
        assert a=="jab" and g==("jab" if _energy(w)>=.8 else "cross")
        effect=check["arms"]["P"]["values"]["48"]["score"]-check["arms"]["G"]["values"]["48"]["score"]
        assert effect==r["paired"]["P-G"]["48"]["score"]
        counts.update({"P_changed":int(p!=n),"P_changed_matches_G":int(p!=n and p==g),
                       "P_changed_differs_G":int(p!=n and p!=g),"P_native_G_changed":int(p==n and g!=n),
                       "P_G_differ":int(p!=g),"G_A_differ":int(g!=a),"G_B_differ":int(g!="cross"),
                       "inside":int(_inside(w)),"P_G_48":effect})
        physical={k:_anchor(b,check["arms"][k]["values"],reader) for k,b in branches.items()}
        archived[identity]=dict(input=r["input"],learner=r["learner"],opponent=r["opponent"],role=r["role"],
                side=r["side"],cell=r["cell"],inside=_inside(w),paths=paths,physical=physical,
                P_G_48=effect,P_G_changed=p!=g,prior_starts=0,
                **{k:w[k] for k in ("tick","sta","cap","prefix","prefix_length","state","rng","key_hash","native")})
    missing=sorted(k for k,r in archived.items() if r["paths"]["B"] is None)
    assert missing==MISSING and len(archived)==48
    assert (counts["P_changed"],counts["P_changed_matches_G"],counts["P_changed_differs_G"],
            counts["P_native_G_changed"],counts["P_G_differ"],counts["G_A_differ"])==(34,25,9,3,12,11)
    assert counts["P_G_48"]==9 and archived["E:025"]["P_G_48"]==51
    people=sorted({x["learner"] for x in archived.values() if x["P_G_changed"]})
    assert people==["H0","H1"]
    summary=dict(counts,n=48,no_prior_start=48,E025=archived["E:025"]["P_G_48"],different_profiles=people,
        G_A_fraction=counts["G_A_differ"]/48,G_B_fraction=counts["G_B_differ"]/48,cross_available=48-len(missing))
    return summary,archived,missing


def _full(rows,reader):
    results={}
    for label in ("G","P"):
        applications=[]
        for r in rows:
            b=r["arms"][label]
            _first(b)
            for w in b["windows"]:
                if not w["applied"]:continue
                if label=="G":assert w["selected"]==("jab" if _energy(w)>=.8 else "cross")
                applications.append(dict(id=r["id"],prior_starts=_earlier(b,w),inside=_inside(w),
                    changed=w["selected"]!=w["native"],**{k:w[k]for k in ("tick","sta","cap","native","selected","start_seq")}))
        phase={}
        for name,later in (("opening",False),("after_start",True)):
            subset=[w for w in applications if bool(w["prior_starts"])==later]
            phase[name]=dict(n=len(subset),outside=sum(not w["inside"]for w in subset),
                             changed=sum(w["changed"] for w in subset),
                             changed_outside=sum(w["changed"] and not w["inside"] for w in subset))
        assert phase["opening"]["n"]==12 and phase["after_start"]["n"]==71
        results[label]=dict(n=len(applications),phase=phase,outside=sum(not x["inside"] for x in applications),
                changed=sum(x["changed"]for x in applications),rows=applications)
    assert (results["G"]["outside"],results["P"]["outside"])==(51,52)
    assert results["G"]["changed"]==50 and results["G"]["phase"]["after_start"]["changed"]==42
    equal=[r["id"] for r in rows if r["arms"]["G"]["events"]==r["arms"]["P"]["events"]]
    disagree=[r["id"] for r in rows if r["arms"]["G"]["focal"]["realized"]!="jab"]
    assert len(equal)==9 and len(disagree)==1
    lost=next(r for r in rows if r["id"]=="L:005")
    n,g,p=[lost["arms"][k]for k in "NGP"]
    assert n["win"]==1 and g["win"]==p["win"]==0 and g["events"]==p["events"]
    assert all(_first(b)["realized"]=="jab"for b in (n,g,p))
    assert reader._same_state(n,g)
    ix=next(i for i,(l,r) in enumerate(zip(n["windows"],g["windows"])) if l["selected"]!=r["selected"])
    first=g["windows"][ix]
    assert first["tick"]==54 and _inside(first) and ix==lost["first_difference"]["G-N"]["index"]
    detail=dict(id=lost["id"],opening="jab",wins=[n["win"],g["win"],p["win"]],
        scores=[n["score"],g["score"],p["score"]],tick=54,prior_starts=_earlier(g,first),sta=first["sta"],
        cap=first["cap"],ratio=_energy(first),inside=True,native=n["windows"][ix]["selected"],
        G=first["selected"],prefix=first["prefix"],state=first["state"],
        interpretation="First divergence inside observed energy range; no attribution of defeat to one strike or exhaustion.")
    return dict(results,n=len(rows),same_events_G_P=equal,G_A_differ=disagree,
                G_A_fraction=len(disagree)/len(rows),G_B_fraction=1-len(disagree)/len(rows),L005=detail)


def collect():
    """Return audit receipts and the authenticated original evidence, read-only by convention."""
    if not __debug__:raise ValueError("assertions required")
    e,v,original,source=_original()
    from tests import stage37_verify as reader
    _controls(e,v,reader)
    plan=e["protocol"]
    specs,_=reader._specs(plan)
    by_id=reader._index(e["records"],"id")
    assert len(by_id)==len(plan["inputs"])==204 and all(r["status"]=="complete" for r in by_id.values())
    counts=Counter(inputs=len(by_id),complete=len(by_id))
    groups={}
    checked={}
    for group in ("practice","short","full"):
        groups[group]=[]
        for s in specs[group]:
            r=by_id[s["id"]]
            groups[group].append(r)
            checked[s["id"]]=reader._one(s,r,plan,None if group=="practice" else original,counts)
    assert dict(counts)==v["independent"]["checked"]
    source.update(physical_checks=dict(counts),calibration_checks=v["control_checks"])
    training=_training(groups["practice"],checked,reader,e,v,original)
    short,archived,missing=_short(groups["short"],checked,reader)
    full=_full(groups["full"],reader)
    assert _digest(original)==MODEL_PIN
    return dict(source=source,training=training,short=short,full=full,
                missing_cross=missing,archived_E=archived),e
