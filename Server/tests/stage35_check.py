"""Independent stdlib-only stage 3.5 handoff check. No launcher, DB, kernel or study imports."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import re
from statistics import mean
import sys


def digest(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,allow_nan=False,sort_keys=True,
                                     separators=(",",":")).encode()).hexdigest()


def recalc(row):
    actor=row["own"]
    hits=[(q[3],q[8]) for q in row["attacks"] if q[13] is not None]
    damage=sum(d for src,d in hits if src==actor)
    received=sum(d for src,d in hits if src!=actor)
    cost=sum(-f[4] for f in row["flow"] if f[2]==actor and f[3]=="dodge_attempt")
    return dict(score=damage-received-.02*cost,out=damage,inc=received,sta=cost,
                win=row["win"],duration=row["ticks"],stalls=int(row["end"] in ("timeout","time_limit","max_ticks","technical_failure")),
                chains=sum(q[14]for q in row["attacks"] if q[3]==actor and q[15]=="chain"))


def stability(full,comp):
    L=sorted(set(x["learner"] for x in full))
    O=sorted(set(x["opponent"] for x in full))
    score=[]
    for r in full:
        native,rule=[recalc(r["arms"][arm])for arm in (comp,"rule")]
        score.append(rule["score"]-native["score"])
    rng=random.Random(35001220)
    draws=[]
    for _ in range(2500):
        m=Counter(rng.choices(L,k=len(L)))
        n=Counter(rng.choices(O,k=len(O)))
        weights=[m[r["learner"]]*n[r["opponent"]] for r in full]
        if sum(weights):
            draws.append(sum(w*z for w,z in zip(weights,score))/sum(weights))
    draws.sort()
    improved={i for i in L if sum(v for r,v in zip(full,score) if r["learner"]==i)>0}
    ci=[round(draws[round((len(draws)-1)*q)],8)for q in (.025,.975)]
    return dict(mean=round(mean(score),8),ci=ci,improved=sorted(improved),
                omit={i:round(mean(v for r,v in zip(full,score) if r["learner"]!=i),8) for i in L})


def check(data):
    plan=data["protocol"]
    assert digest(plan)==data["protocol_sha256"]
    assert digest(data["audit"])==plan["audit_sha256"]
    assert digest(data["selection"])==data["seal"]["selection"] and digest(plan["policy"])==data["seal"]["rule"]
    assert all(digest(x["initial"])==x["input"]for x in plan["inputs"])
    # Completely independent cumulative HP and debit calculation on short records.
    rows=data["records"]
    counts=Counter()
    for r in rows:
        assert r["status"]=="complete"
        for k,b in r["arms"].items():
            counts["materialized"]+=1
            first=b["focal"]
            if first is None:continue
            for name in ("4","12","24"):
                bound=first["tick"]+int(name)
                a=r["outcomes"][k][name]
                events=[t for t in b["attacks"] if t[13] is not None and
                        t[13]>=first["prefix_length"] and t[6]<=bound]
                for field,index in (("outgoing",8),("hp_dealt",12)):
                    assert sum(t[index] for t in events if t[3]==b["own"])==a[field]
                for field,index in (("incoming",8),("hp_lost",12)):
                    assert sum(t[index] for t in events if t[4]==b["own"])==a[field]
                costs=[t for t in b["flow"] if t[0]>=first["prefix_length"] and t[1]<=bound and t[2]==b["own"]]
                assert abs(a["spent"]+sum(min(z[4],0)for z in costs))<1e-6
                assert abs(a["regen"]-sum(max(z[4],0)for z in costs))<1e-6
                assert a["chain_sta"]==sum(t[14]for t in b["attacks"] if t[15]=="chain" and t[3]==b["own"]
                                            and t[0]>=first["prefix_length"] and t[1]<=bound)
                counts["cuts"]+=1
    full=[r for r in rows if r["group"]=="full"]
    gate=data["analysis"]["full_gate"]
    assert len(full)==len({r["case_id"] for r in full})
    seen={z["case_id"] for z in full}
    result=dict(counts=counts,full=len(full),missing=[s["id"]for s in plan["inputs"]if s["group"]=="full" and s["id"] not in seen])
    if not full:return result
    groups={key:[recalc(r["arms"][key]) for r in full] for key in ("native","constant","rule")}
    arms=data["analysis"]["aggregate"]["full:choice:all"]
    sets=[]
    for key in ("native","constant"):
        stats=stability(full,key)
        contrast=arms["contrasts"]["rule-"+key]
        assert stats["ci"]==contrast["ci95"] and stats["omit"]==contrast["leave_one_learner_out"]
        assert stats["improved"]==gate["comparisons"][key]["improved"]
        sets.append(set(stats["improved"]))
        delta=lambda name:mean(x[name]-y[name] for x,y in zip(groups["rule"],groups[key]))
        safety=dict(offense=delta("out")>=-1,extra_active_sta=delta("sta")<=12,
            win_nonloss=delta("win")>=0,stalls=delta("stalls")<=0,
            duration=mean(x["duration"]/y["duration"]-1 for x,y in zip(groups["rule"],groups[key]))<=.05,
            no_displacement=sum(r["arms"]["rule"]["displaced"]-r["arms"][key]["displaced"] for r in full)<=0,
            no_false=sum(r["arms"]["rule"]["false_reactions"]-r["arms"][key]["false_reactions"] for r in full)<=0)
        assert safety==contrast["safety"]==gate["comparisons"][key]["checks"]
        assert (stats["mean"]>=1 and stats["ci"][0]>0)==gate["comparisons"][key]["effect_and_positive_lower"]
        result[key]=dict(stats,safety=safety)
    coverage=dict(learners=len({r["learner"]for r in full})>=6,opponents=len({r["opponent"]for r in full})>=6,
                  rooms=len(full)>=12,improved=len(set.intersection(*sets))>=4)
    assert coverage==gate["coverage"]
    result.update(coverage=coverage,improved_vs_both=sorted(set.intersection(*sets)))
    return result


if __name__=="__main__":
    if not __debug__:raise SystemExit("use assertions")
    root=Path(sys.argv[1]).resolve()
    v=json.loads((root/"verification.json").read_bytes())
    for name,pin in v["files"].items():
        assert hashlib.sha256((root/name).read_bytes()).hexdigest()==pin
    e=json.loads((root/"learning_evidence.json").read_bytes())
    assert check(e)==v["independent_thresholds"]
    assert len(v["attempts"])==sum(v["including_cleanup"][name] for name in ("short","full"))
    assert all(v["including_cleanup"][k]<=v["limits"][k]for k in ("short","full","cpu_s","wall_s"))
    assert set(p.name for p in root.iterdir())=={"REPORT_UK.md","learning_evidence.json","verification.json","changes.json"}
    for href in re.findall(r"\]\(([^)]+)\)",(root/"REPORT_UK.md").read_text("utf8")):
        assert (root/href).is_file()
    changes=json.loads((root/"changes.json").read_bytes())
    for name,item in {**changes["protected"],**changes["added_offline"]}.items():
        assert hashlib.sha256((root.parents[1]/name).read_bytes()).hexdigest()==item["after"]
    print("PASS: file and protocol hashes, exchange cuts, benefit thresholds, pilot, budget and protected files.")
