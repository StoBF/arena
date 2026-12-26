"""Read-only Stage 3.3 dose receipt verification and paired estimates. No application import."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import mean, stdev
import sys

DOSES = ("0","96","192","384")
CELLS = ("hook:0","hook:1","heavy:0","heavy:1")
ARM_FIELDS = ("eligible","attempts","activated","confirmed","damage","stamina","late","guarded",
              "blocked","insufficient_stamina","unknown","stalled","interrupted","truncated","events")
SHORT_FIELDS = ("variant","attack_seq","signal_tick","observed_tick","reaction_delay","opportunity_tick",
                "active_tick","decision_tick","decision","debit_tick","cost","until_exclusive",
                "outcome","outcome_tick","outcome_damage","causal","draw_hash")
EP_FIELDS = ("index","input_sha","uuid","values","arms","valid_for_dose")
LONG_FIELDS = ("incoming","outgoing","dodge_sta","spent","recovered","net","duration_ticks","win","stall",
               "displaced","score","opportunities","attempts","confirmed","false_reactions","unknown",
               "paired_saves","unpaired_branch_flags","basic_attacks","counterpunches","own_landed")


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def ratio(x, n):
    return round(x/n,6) if n else None


def wilson(successes,n):
    if not n:
        return None
    z=1.96
    p=successes/n
    scale=1+z*z/n
    mid=(p+z*z/(2*n))/scale
    half=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/scale
    return [round(max(0,mid-half),6),round(min(1,mid+half),6)]


def short_vector(arm):
    value=[arm[k] for k in ARM_FIELDS]
    sample=arm["detail"]
    if sample is None:
        return value+[None]
    start=sample.get("start") or {}
    event=sample.get("outcome") or {}
    details=[sample["view"]["variant"],sample["attack_seq"],sample["signal_tick"],sample["observed_tick"],
         sample["reaction_delay"],sample["opportunity_tick"],sample["active_tick"],sample["decision_tick"],
         sample["choice"],start.get("tick"),start.get("cost"),start.get("until_exclusive"),
         event.get("event"),event.get("tick"),event.get("damage"),event.get("causal"),sample.get("draw")]
    assert len(details)==len(SHORT_FIELDS)
    return value+[details]


def pack_episode(index, spec, by_dose):
    values=[]
    choices={}
    kept={}
    first=next(iter(by_dose.values()))
    for n,row in by_dose.items():
        assert all(row[field]==spec[field] for field in ("split","seed","family","pattern"))
        assert row["input_digest"]==first["input_digest"] and row["battle_uuid"]==first["battle_uuid"]
        assert row["base"]==first["base"]
        if "rule" in row:
            assert row["rule"]==first["rule"]
        kept[n]=row["valid"]
        for arm in ("base","explore","v0","v1","rule","after"):
            if arm not in row:
                continue
            key=arm if arm in ("base","rule","explore") else arm+":"+n
            packed=short_vector(row[arm])
            if packed not in values:
                values.append(packed)
            choices[key]=values.index(packed)
    return [index,first["input_digest"],first["battle_uuid"],values,choices,kept]


def growth(rows,candidate):
    samples={k:[] for k in CELLS}
    eligible=Counter()
    for r in rows:
        if not r["valid"] or not r["base"]["eligible"]:
            continue
        slot=r["base"]["detail"]
        eligible[slot["view"]["variant"]+":"+str(slot["active_tick"]-slot["opportunity_tick"])]+=1
        visited=r["explore"]
        if not visited["attempts"]:
            continue
        view=visited["detail"]["view"]
        cell=view["variant"]+":"+str(view["ticks_to_contact"])
        gain=round(r["base"]["damage"]-visited["damage"]-.02*(visited["stamina"]-r["base"]["stamina"]),6)
        samples[cell].append((r["input_digest"],gain,visited["confirmed"]))
    result={}
    for key,data in samples.items():
        size=len(data); good=sum(v[2] for v in data)
        failures=[]
        expected=None
        if not size: failures.append("unseen")
        if size<8: failures.append("n<8")
        if good<2: failures.append("saves<2")
        if size:
            scores=[x[1] for x in data]
            expected=round((sum(scores)-max(scores))/(size+7),6)
            if candidate:
                actual=candidate["parameters"][key]
                assert (size,good,expected)==(actual["n"],actual["saves"],actual["score"])
                if expected<=actual["threshold"]:
                    failures.append("score_not_above_selected_cut")
            else:
                failures.append("not_evaluated")
        result[key]=dict(first_eligible=eligible[key],n=size,distinct_states=len(set(x[0] for x in data)),
            confirmed=good,rate=ratio(good,size),wilson95=wilson(good,size),
            score=expected,unsupported=failures,proposes=not failures)
    return dict(scheduled=len(rows),valid=sum(r["valid"] for r in rows),
        valid_opportunities=sum(eligible.values()),distinct_episode_states=len({r["input_digest"] for r in rows}),
        contexts=result)


def short_metrics(rows,arm):
    kept=[r for r in rows if r["valid"]]
    result={k:sum(r[arm][k] for r in kept) for k in ARM_FIELDS}
    gains=[round(r["base"]["damage"]-r[arm]["damage"]-.02*(r[arm]["stamina"]-r["base"]["stamina"]),6)
           for r in kept if r["base"]["eligible"]]
    result.update(valid=len(kept),scheduled=len(rows),excluded=len(rows)-len(kept),
        per_attempt=ratio(result["confirmed"],result["attempts"]),
        per_opportunity=ratio(result["confirmed"],result["eligible"]),
        changed_from_base=sum(r[arm]["event_digest"]!=r["base"]["event_digest"] for r in kept),
        paired_gain_n=len(gains),paired_mean=mean(gains) if gains else None,
        paired_ci95=None if len(gains)<2 else [mean(gains)+s*1.96*stdev(gains)/math.sqrt(len(gains)) for s in (-1,1)])
    return result

def subject(root,i,member):
    directory=root/"dose-raw"/i
    training = [r for file in sorted(directory.glob('train-*.json')) for r in read(file)]
    held = read(directory/"promotion.json")
    probes = read(directory/"probes.json")
    selection = read(directory/"selection.json")
    models = read(directory/"decisions.json")
    original = read(directory/"candidates.json")
    assert len(training)==384 and len({r["input_digest"] for r in training})==384
    groups=member["groups"]
    units = {"train":[pack_episode(j,spec,{"prefix":training[j]}) for j,spec in enumerate(groups["train"])]}
    for split,records in (("selection",selection),("sealed",held),("probe",probes)):
        units[split]=[pack_episode(j,spec,{n:v[j] for n,v in records.items()}) for j,spec in enumerate(groups[split])]
    assert len({r[1] for batch in units.values() for r in batch})==656
    assert len({r[2] for batch in units.values() for r in batch})==656
    curves={}
    for n,state in models.items():
        selected=state["selected"]
        assert selected==original[n]["selected"]
        train=training[:int(n)]
        if selected:
            assert selected["training_digest"]==digest(train)
            assert selected["checksum"]==digest({k:v for k,v in selected.items() if k!="checksum"})
            assert selected["hero_id"]==member["hero_id"]
            assert state["scores"]==[
                sum(round(r["base"]["damage"]-r[key]["damage"]-.02*(r[key]["stamina"]-r["base"]["stamina"]),6)
                    for r in selection[n] if r["valid"]) for key in ("v0","v1")]
        fitted=state["candidates"][0] if not selected and state["candidates"] else selected
        counts=growth(train,fitted)
        if selected:
            assert sorted(k for k,v in counts["contexts"].items() if v["proposes"])==sorted(state["support"])
            assert state["report"]["training_opportunities"]==counts["valid_opportunities"]
            assert state["report"]["promoted"]==(not state["criteria"]["failed"])
        row=dict(training=counts,reference="no artifact" if n=="0" else "canonical size" if n=="96" else "offline sensitivity only",
            simulation="PASS" if n in probes else "NOT RUN",fit=state,decision="retain baseline" if not state["legally_promotable_dose"] else "would qualify at reference dose; no publication")
        if n in probes:
            for tag,batch in (("promotion",held[n]),("probe",probes[n])):
                row[tag]={arm:short_metrics(batch,arm) for arm in ("base","rule","after")}
            row["matched_changed_probe_seeds"]=[r["seed"] for r in probes[n] if r["valid"] and r["after"]["event_digest"]!=r["base"]["event_digest"]]
            if n != "0":
                row["selection_inputs"] = len(selection[n])
                row["selection_useful"] = sum(r['base']['eligible'] for r in selection[n] if r['valid'])
                for key in ("attempts","eligible","confirmed","damage","stamina"):
                    assert row["promotion"]["after"][key]==state["report"]["after"][key]
        curves[n]=row
    for greater,smaller in (("96","0"),("192","96"),("384","192")):
        if greater in probes and smaller in probes:
            common=[(a,b) for a,b in zip(probes[greater],probes[smaller],strict=True) if a["valid"] and b["valid"]]
            curves[greater]["probe_vs_lower"]=dict(previous=smaller,n=len(common),
                decisions_changed=sum((a["after"].get("detail") or {}).get("start")!=(b["after"].get("detail") or {}).get("start")
                                      for a,b in common),
                delta_saves=sum(a["after"]["confirmed"]-b["after"]["confirmed"] for a,b in common),
                delta_sta=sum(a["after"]["stamina"]-b["after"]["stamina"] for a,b in common))
    return dict(enrollment=int(i),hero_id=member["hero_id"],curves=curves,episodes=units)


def verified_saves(data, opponents):
    result=[]
    for row in data["observed"]:
        if not (row["start"] and row["start"]["policy"]):
            continue
        paid=next(f for f in row["frames"] if f["tick"]==row["start"]["tick"])
        assert paid["visible"] and paid["legal"] and paid["reserve"] and paid["normal"]=="no_guard"
        signal=row["outcome"] or {}
        match=None
        for other in opponents:
            if other["arm"]==data["arm"]:
                continue
            compare=next((x for x in other["observed"] if x["seq"]==row["seq"]),None)
            if not compare or compare["start"]:
                continue
            proof=next((f for f in compare["frames"] if all(f[k]==paid[k] for k in ("tick","prefix","state","rng","event_count","sta"))),None)
            outcome=compare["outcome"] or {}
            if proof and signal.get("hit_key") and all(outcome.get(k)==signal[k] for k in ("tick","hit_key","hit_roll")):
                match=dict(arm=other["arm"],damage=outcome["damage"],event=outcome["event"])
                break
        confirmed=bool(signal.get("causal") and match and match["event"]=="DAMAGE" and match["damage"]>0)
        result.append(dict(seq=row["seq"],tick=paid["tick"],variant=row["variant"],timing=paid["remaining"],
            before=paid["sta"],draw=signal.get("hit_key"),branch=bool(signal.get("causal")),confirmed=confirmed,
            ambiguous=match is None,matched=match))
    return result


def pack_fight(x,witnesses):
    summary={k:x[k] for k in ("arm","input","policy","events","terminal","event_count","end","rng",
          "incoming","outgoing","dodge_sta","spent","recovered","net","duration_ticks","win","stall","displaced","score","wall","cpu","own")}
    summary["selector_invoked"]=x.get("selector_invoked")
    summary.update(x["summary"])
    summary["charges"]=verified_saves(x,witnesses)
    assert len(summary["charges"])==summary["attempts"]
    summary["paired_saves"]=sum(c["confirmed"] for c in summary["charges"])
    summary["unpaired_branch_flags"]=sum(c["ambiguous"] and c["branch"] for c in summary["charges"])
    actor=x["trace"]["actors"][x["own"]]
    summary.update(basic_attacks=actor["basic"],counterpunches=actor["counter"],own_landed=actor["landed"])
    return summary

def paired(rows, dose, control):
    if not rows:
        return None
    ids=sorted({x["spec"]["student"] for x in rows})
    opp=sorted({x["spec"]["opponent"] for x in rows})
    pairs=[(r["spec"]["student"],r["spec"]["opponent"],r["arms"][dose],r["arms"][control]) for r in rows]
    delta=[a["score"]-b["score"] for i,j,a,b in pairs]
    diff={k:round(mean(a[k]-b[k] for i,j,a,b in pairs),6) for k in (
                "win","incoming","outgoing","dodge_sta","spent","recovered","duration_ticks","stall","displaced","false_reactions")}
    diff["relative_duration"]=round(mean(a["duration_ticks"]/max(1,b["duration_ticks"])-1 for i,j,a,b in pairs),6)
    safe=(diff["win"]>=0 and diff["outgoing"]>=-1 and diff["dodge_sta"]<=12 and diff["relative_duration"]<=.05
          and diff["stall"]<=0 and diff["displaced"]<=0 and diff["false_reactions"]<=0)
    rng=random.Random(331220)
    boot=[]
    for _ in range(2500):
        a,b=Counter(rng.choices(ids,k=len(ids))),Counter(rng.choices(opp,k=len(opp)))
        weights=[a[i]*b[j] for i,j,_,_ in pairs]
        if sum(weights):boot.append(sum(d*w for d,w in zip(delta,weights))/sum(weights))
    boot.sort()
    result=[round(boot[round(t*(len(boot)-1))],6) for t in (.025,.975)]
    return dict(control=control,dose=dose,n=len(rows),students=len(ids),opponents=len(opp),
        room_delta=[round(d,6) for d in delta],mean=round(mean(delta),6),interval95=result,resamples=len(boot),
        by_student={str(k):round(mean(v for v,(i,j,a,b) in zip(delta,pairs) if k==i),6) for k in ids},
        excluding_student={str(k):round(mean(v for v,(i,j,a,b) in zip(delta,pairs) if k!=i),6) for k in ids if len(ids)>1},
        changed_rooms=sum(a["events"]!=b["events"] for i,j,a,b in pairs),cost_delta=diff,guardrails=safe,
        point_and_interval=mean(delta)>=1 and result[0]>0)


def totals(rows,key):
    if not rows:
        return None
    vals=[r["arms"][key] for r in rows]
    summed={k:round(sum(r[k] for r in vals),6) for k in LONG_FIELDS}
    summed.update(rooms=len(rows),score_per_fight=round(mean(v["score"] for v in vals),6),
        zero_opportunity=sum(not v["opportunities"] for v in vals),zero_attempt=sum(not v["attempts"] for v in vals),
        counted_per_opportunity=ratio(summed["paired_saves"],summed["opportunities"]),
        counted_per_attempt=ratio(summed["paired_saves"],summed["attempts"]))
    return summed


def rooms(root,plan,per_person):
    results=[]
    detail={}
    for spec in plan["rooms"]:
        runs={}
        options=per_person[str(spec["student"])]["curves"]
        for key in ("ordinary","contact","96","192","384","restore"):
            if key in options and options[key]["fit"]["status"]!="valid":
                continue
            path=root/"dose-raw"/f"room-{spec['room']}-{key}.json"
            record=read(path)
            assert record["input"]==spec["frozen_input"]
            if key in options:assert record["policy"]==options[key]["fit"]["selected"]["checksum"]
            runs[key]=record
        base = runs["ordinary"]
        restored=runs.pop("restore")
        for field in ("input","events","terminal","event_count","duration_ticks","rng","win"):
            assert restored[field]==base[field]
        traces={}
        metadata={}
        summaries={}
        for name,run in runs.items():
            summaries[name]=pack_fight(run,list(runs.values()))
            # Deduplicate identical two-sided receipts for the same trajectory.
            trace={k:v for k,v in run["trace"].items() if k!="run"}
            trace_key=digest(trace)
            traces.setdefault(trace_key,trace)
            metadata[name]=dict(trace_key=trace_key,run=run["trace"]["run"],eligible=run["observed"])
            for c in run["observed"]:
                if c["start"] and c["start"]["policy"]:
                    for f in c["frames"]:
                        if f["choice"]=="dodge":
                            assert f["normal"]=="no_guard"
        detail[str(spec["room"])]=dict(traces=traces,mapping=metadata)
        aliases={"0":"ordinary","last_approved":"ordinary"}
        for n in DOSES:
            selected=options[n]["fit"]
            aliases["applied_"+n]=n if selected["legally_promotable_dose"] else "ordinary"
            aliases["would_pass_"+n]=n if selected["shadow_eligible"] else "ordinary"
        for a,b in aliases.items():
            summaries[a]=summaries[b]
        results.append(dict(spec=spec,restored_no_tracer=restored,aliases=aliases,arms=summaries))
    return results,detail


def aggregate(rows,per_person):
    estimates={}
    for n in DOSES:
        planned=[r for r in rows if n in r["arms"]]
        group={}
        for key in ("ordinary","contact","last_approved",n,"applied_"+n,"would_pass_"+n):
            if key in group:continue
            group[key] = totals(planned, key)
        by_scope={}
        for label,subset in (
            ("enrolled",planned),
            ("supported",[r for r in planned if per_person[str(r["spec"]["student"])]["curves"][n]["fit"].get("support")]),
            ("approved_reference",[r for r in planned if per_person[str(r["spec"]["student"])]["curves"][n]["fit"]["legally_promotable_dose"]])):
            if not subset:
                by_scope[label]=None
                continue
            by_scope[label]=dict(rooms=[r["spec"]["room"] for r in subset],contrasts={})
            for arm in (n,"applied_"+n,"would_pass_"+n):
                by_scope[label]["contrasts"][arm]={control:paired(subset,arm,control) for control in ("ordinary","contact")}
                if n in ("192","384"):
                    by_scope[label]["contrasts"][arm]["96"]=paired(subset,arm,"96")
        estimates[n]=dict(totals=group,subsets=by_scope,undertraining="BLOCKED",
            reason="Three enrolled students and three opponents cannot meet the prior minimum of six each, nor demonstrate improvement on four independent learners. A gate pass alone would not demonstrate undertraining.")
    return estimates


def build(root):
    plan=read(root/"dose-protocol.json")
    assert digest(plan)==(root/"dose-protocol.sha256").read_text().split()[0]
    assert sha(root/"roster.json")==plan["roster"]
    budget=read(root/"dose-cost.json")
    assert budget["completed"]
    chronology=[]
    for phase in ("fits","selected","decisions"):
        record=read(root/f"dose-lock-{phase}.json")
        assert record["phase"]==phase and record["protocol"]==digest(plan)
        assert all(sha(root/path)==h for path,h in record["hashes"].items())
        chronology.append(record)
    assert [r["utc"] for r in chronology]==sorted(r["utc"] for r in chronology)
    people={i:subject(root,i,member) for i,member in plan["members"].items()}
    output,traces=rooms(root,plan,people)
    # Avoid duplicating entire per-run summaries through treatment aliases.
    estimates=aggregate(output,people)
    for room in output:
        for alias in room['aliases']:del room["arms"][alias]
    manifests={p.relative_to(root).as_posix():sha(p) for p in (root/"dose-raw").rglob("*.json")}
    return dict(schema="dose_report_v1",purpose="Offline anonymous sensitivity of v2 active dodge only. No account, wallet, tactic or mastery change.",
        status="PASS",benefit="BLOCKED",power="Do not infer a trained strike model from a dodge lesson.",
        mechanism=dict(training="Personal timed.fit only: weight 1 per matched eligible exploration. Per hook/heavy × first actual activation timing. Score (sum pair gains - largest gain)/(n - 1 + 8); n>=8, saves>=2, score strictly above the chosen .20 or .08 cutoff. No pooling.",
            selection="Native selection gain sum on common valid pairs at both thresholds. Strictly higher .08 wins, ties retain .20. Every candidate frozen before opening promotion.",
            assessment="Canonical _report and all independent safety/support predicates on identical sealed inputs. Larger training prefixes are observational refits only; the fixed production request contract would reject extended work. For extended reports, evaluation protocol digest is still the canonical gate specification; selected policy protocol digest is the distinct offline training provenance.",
            access="One account introduction; a new account buying a hero does not enlarge its old table. Parent revision is 0 for this exercise. Existing selected policy cannot be replaced by an untested parent. Unpaired confirmed fights append retain_no_paired_control and separately capped XP.",
            attack="choose reads imminent visible basic variant × ticks-to-contact after legal defense, reach, reserve, order and guard/parry gates; no learned parameter is consumed by attack planning. Changed offense, stamina, positioning or outcomes after a dodge are indirect. No attack-policy training.",
            private="No sampled roll, RNG, encounter identity or outcome is an input feature. All post-contact keys are for audit only.",
            interpretations={"0":"No fit; use ordinary and last approved (=none).",
               "applied_N":"Gate and actual dose support; when rejected or inaccessible, ordinary. No publication in this study.",
               "would_pass_N":"What-if gating on the extended prefix (not a public artifact or a waiver).",
               "N":"Unpublished candidate, compared even on rejection. No retuning."}),
        protocol=plan,protocol_sha256=digest(plan),chronology=chronology,budget=budget,
        students=people,full=output,estimates=estimates,paired_actions=traces,
        columns=dict(episode=EP_FIELDS,values=list(ARM_FIELDS)+["detail"],detail=SHORT_FIELDS,
           specification="Join index to protocol.members[student].groups[split][index] for the exact seed and geometry. Each arms map indexes a packed value in the episode's values. Training rows belong to a dose iff index < dose; shared prefixes are never additional students.",
           validity="valid_for_dose is the native local exclusion indicator. 'prefix' means shared training. Adjacent dose comparisons use common valid rows.",
           doses="Numbers are counts of training episodes; selection/promotion/probe remain disjoint. HLT, STA etc inputs are roster indices bound to the same personal snapshot.",
           action=read(root/"dose-raw"/"strike-schema.json"),
           full="Follow room.aliases before reading score or trace. Benefit uses all students, including zero attempts and rejections. paired_actions mapping names run and indexes both participants’ action flows by trace_key. Branch flags are not strict saves unless a matched observation charged nothing and took damage."),
        digests=manifests)


if __name__=="__main__":
    root=Path(sys.argv[1]).resolve()
    assert root.parent==Path(__file__).resolve().parents[2]/"artifacts" and root.name.startswith("stage3_3_v2-")
    result=build(root)
    raw=json.dumps(result,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
    file=root/"dose.json"
    if file.exists():assert file.read_bytes()==raw
    else:
        with file.open("xb") as f:f.write(raw)
    print("verified",file.name,len(raw),sha(file),result["budget"])
