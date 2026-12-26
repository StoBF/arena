"""Read-only Stage 3.1 evidence audit. No application, SQL or network imports.

Recalculate with the fixed Stage 3.1 rules. Never evaluate an applied alias twice.
The optional --proof directory contains separate, targeted diagnostic replays
from stage3_2_audit_replay.py. Without it, pre-state equality stays unverified.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import mean, stdev


def digest(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Evidence:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.hashes = {}
        self.missing = []

    def data(self, rel, *, optional=False):
        path = (self.path / rel).resolve()
        if self.path not in path.parents:
            raise ValueError("outside evidence root")
        if not path.is_file() and optional:
            self.missing.append(rel)
            return None
        raw = path.read_bytes()
        self.hashes[rel] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)


def gain(a, b):
    return round(a["damage"] - b["damage"] - .02 * (b["stamina"] - a["stamina"]), 6)


def interval(values):
    if not values:
        return dict(n=0, mean=None, ci95=None)
    m = mean(values)
    half = 1.96 * stdev(values) / math.sqrt(len(values)) if len(values) > 1 else None
    return dict(n=len(values), mean=round(m, 6), ci95=None if half is None else
                [round(m - half, 6), round(m + half, 6)])


def totals(rows, arm):
    valid = [r for r in rows if r["valid"]]
    result = {k:sum(r[arm][k] for r in valid) for k in (
        "eligible","attempts","confirmed","damage","stamina","late","insufficient_stamina",
        "blocked","stalled","guarded","activated","truncated")}
    controls = [r for r in valid if r["pattern"] == "outside"]
    result.update(excluded=len(rows)-len(valid), episodes=len(valid), controls=len(controls),
                  false_reactions=sum(r[arm]["activated"] for r in controls),
                  success_rate=result["confirmed"]/result["attempts"] if result["attempts"] else None)
    return result


def failures(train, selection, held, plan):
    """Report *all* failed predicates, not just the first reason returned by _report."""
    good = [r for r in held if r["valid"]]
    eligible = [r for r in good if r["base"]["eligible"]]
    base, rule, after = (totals(held, name) for name in ("base","rule","after"))
    gains = {key:interval([gain(r[key],r["after"]) for r in eligible]) for key in ("base","rule")}
    train_n = totals(train, "base")["eligible"]
    timing = Counter(first_ttc(r) for r in eligible)
    delivery = dict(training_coverage=train_n>=plan["min_training"],
                    promotion_coverage=base["eligible"]>=plan["min_opportunities"],
                    controls=base["controls"]>=plan["min_controls"])
    safety = dict(no_false_reactions=not after["false_reactions"],no_stalls=not after["stalled"],
                  damage_vs_normal=after["damage"]<=base["damage"],
                  damage_vs_contact=after["damage"]<=rule["damage"],
                  stamina_limit=after["stamina"]<=plan["max_extra_stamina"]*base["eligible"],
                  no_displaced_defense=all(r["after"]["guarded"]>=r["base"]["guarded"] for r in good))
    improvement = dict(min_saves=after["confirmed"]>=plan["minimum_confirmed"],
                       saves_gt_normal=after["confirmed"]>base["confirmed"],
                       saves_gt_contact=after["confirmed"]>rule["confirmed"],
                       selection_coverage=totals(selection,"base")["eligible"]>0,
                       contact_coverage=timing[0]>=plan["minimum_timing_support"],
                       early_coverage=timing[1]>=plan["minimum_timing_support"])
    for k,g in gains.items():
        improvement[k+"_gain"] = g["mean"] is not None and g["mean"]>=plan["minimum_gain"]
        improvement[k+"_positive_lower_bound"] = g["ci95"] is not None and g["ci95"][0]>0
    delivered = all(delivery.values())
    safe = all(safety.values())
    promoted = delivered and safe and all(improvement.values())
    reason = ("insufficient_evidence" if not delivered else "regression" if not safe else
              "accepted" if promoted else "no_benefit")
    return dict(before=base,rule=rule,after=after,paired=gains,training_opportunities=train_n,
                controls=base["controls"],opportunities=base["eligible"],reason=reason,
                delivered=delivered,promoted=promoted), [
                    k for k,v in {**delivery,**safety,**improvement}.items() if not v]


def first_ttc(row):
    detail = row["base"]["detail"]
    return detail["active_tick"]-detail["opportunity_tick"] if detail else None


def support(train, plan, threshold):
    """Recalculate bounded support from the one student's exploration only."""
    groups = defaultdict(list)
    for r in train:
        v = r["explore"]
        if r["valid"] and r["base"]["eligible"] and v["attempts"]:
            view = v["detail"]["view"]
            key = f"{view['variant']}:{view['ticks_to_contact']}"
            groups[key].append((gain(r["base"],v),v["confirmed"]))
    cells,allow = {},[]
    for key,pairs in groups.items():
        data = [v for v,_ in pairs]
        score = round((sum(data)-max(data))/(len(data)-1+8),6)
        cell = dict(n=len(data),saves=sum(k for _,k in pairs),score=score,threshold=threshold)
        cells[key] = cell
        if cell["n"]>=plan["minimum_cell"] and cell["saves"]>=plan["minimum_saves"] and score>threshold:
            allow.append(key)
    return cells,sorted(allow)


SPLITS = dict(train=("base","explore"),selection=("base","v0","v1"),sealed=("base","rule","after"))
EPISODE = ["index","split","pattern","valid","variant","signal","seen","first_eligible","contact",
           "attack_seq","initial_ttc","arms","input_sha256","seed"]
ARM = ["eligible","legal_without_attempt","last_decision","activated_tick","attempts","causal",
       "damage","dodge_sta","unknown","guarded","stalls","outcome","outcome_damage","draw"]


def compact(r,j):
    item = r["base"]["detail"] or {}
    trials=[]
    for arm in SPLITS[r["split"]]:
        v = r[arm]
        obs = v["detail"] or {}
        outcome = obs.get("outcome") or {}
        start = obs.get("start") or {}
        trials.append([v["eligible"],v["eligible"]-v["attempts"],obs.get("decision_tick"),start.get("tick"),
            v["attempts"],v["confirmed"],v["damage"],v["stamina"],v["unknown"],v["guarded"],
            v["stalled"],outcome.get("event"),outcome.get("damage"),obs.get("draw")])
    return [j,r["split"],r["pattern"],r["valid"],r["variant"],item.get("signal_tick"),
            item.get("observed_tick"),item.get("opportunity_tick"),item.get("active_tick"),
            item.get("attack_seq"),first_ttc(r),trials,r["input_digest"],r["seed"]]


def classify(row, witness):
    """Only equal pre-action state *and* common draw establish identical treatment."""
    a,b = row["after"],row["rule"]
    if not (a["attempts"] and b["attempts"]):
        return "candidate_only" if a["attempts"] else "rule_only" if b["attempts"] else "neither"
    left,right = a["detail"],b["detail"]
    if left["attack_seq"] != right["attack_seq"]:
        return "different_attack"
    if left["start"]["tick"] != right["start"]["tick"]:
        return "different_timing"
    if witness is None:
        return "ambiguous"
    if (witness["input"]!=row["input_digest"] or witness["after"]!=witness["rule"]
            or a!=b or left["draw"]!=row["base"]["detail"]["draw"]):
        return "ambiguous"
    t = witness["after"]
    frames = t["frames"]
    result = t["outcome"]
    key = digest([t["seq"],left["source"],left["target"],result["tick"],result["hit_roll"]])
    if not (frames and all(f.get("state_sha256") and f.get("rng_sha256") and f.get("prefix_sha256")
                           for f in frames) and frames[-1]["choice"]=="dodge"
            and frames[-1]["tick"]==left["decision_tick"]==t["start"]["tick"]
            and t["seq"]==left["attack_seq"] and key==left["draw"] and result["hit_key"]
            and t["measured"]["event_digest"]==a["event_digest"]
            and all(t["start"][k]==v for k,v in left["start"].items())
            and all(result[k]==v for k,v in left["outcome"].items())):
        return "ambiguous"
    return "identical"


def audit_learner(src,proof,i,hero,seal_sha):
    root=f"experiment-lessons/{i}/"
    seal=src.data(root+"seal.json")
    rows=src.data(root+"pairs.json")
    plan=src.data(root+"curriculum.json")
    selected=src.data(root+"selected.json")
    train,sel,held = rows[:96],rows[96:128],rows[128:]
    assert digest(seal)==seal_sha and digest(rows)==seal["report"]["evidence_digest"]
    candidate=seal["candidate"]
    assert seal["profile"]==digest(hero) and candidate["hero_id"]==hero["hero_id"]
    assert digest(plan)==candidate["protocol_digest"]==seal["plan"]
    assert digest(train)==candidate["training_digest"]
    assert selected["consumed"]==128 and selected["seal"]==candidate["checksum"]
    assert selected["candidate"]==candidate
    assert digest({k:v for k,v in candidate.items() if k!="checksum"})==candidate["checksum"]
    assert len(rows)==len(plan["episodes"])==320
    scores=[sum(gain(r["base"],r[k]) for r in sel if r["valid"]) for k in ("v0","v1")]
    assert scores==selected["selection"]
    threshold=plan["thresholds"][int(scores[1]>scores[0])]
    cells,allowed=support(train,plan,threshold)
    assert cells==candidate["parameters"]
    exact,failed=failures(train,sel,held,plan)
    assert all(v==seal["report"][k] for k,v in exact.items())
    assert exact["reason"]==seal["reason"] and exact["promoted"]==seal["promoted"]
    shadow=src.data(root+"shadow-pairs.json")
    assert digest(shadow)==seal["shadow"]["measured_report"]["evidence_digest"]
    assert [r["input_digest"] for r in rows]==[r["input_digest"] for r in shadow]
    for k,name in (("after","after"),("rule","rule"),("base","before")):
        assert totals(shadow[128:],k)==seal["shadow"]["measured_report"][name]
    witnesses=proof.data(f"audit-short-{i}.json",optional=True) if proof else None
    captured={r["episode"]:r for r in witnesses or []}
    buckets=Counter(); saves=Counter(); timing=Counter(); by_split=defaultdict(Counter)
    details=[];excluded=[];early_waits=0
    for j,(row,spec) in enumerate(zip(rows,plan["episodes"])):
        assert all(row[k]==spec[k] for k in ("family","seed","split","pattern"))
        if not row["valid"]:
            excluded.append(dict(index=j,variant=row["variant"],first_tick=row["base"]["detail"]["opportunity_tick"],
                    contact=row["base"]["detail"]["active_tick"],unknown=[row[k]["unknown"] for k in SPLITS[row["split"]]],
                    horizon_exclusive=8 if row["pattern"] in ("step","approach") else 6))
            continue
        for arm in SPLITS[row["split"]]:
            v=row[arm]
            assert 0<=v["confirmed"]<=v["attempts"]==v["activated"]<=v["eligible"]<=1
            if v["attempts"]:
                assert v["detail"]["draw"]==row["base"]["detail"]["draw"] and v["stamina"]==6
            if v["confirmed"]:
                assert row["base"]["detail"]["outcome"]["event"]=="DAMAGE"
                assert row["base"]["damage"]>v["damage"] and v["detail"]["outcome"]["causal"]
            if v["eligible"]:
                tag=v["detail"]["view"]["variant"]+":"+str(first_ttc(row))
                by_split[row["split"]+":"+tag][arm+"_opportunities"]+=1
                by_split[row["split"]+":"+tag][arm+"_activated"]+=v["attempts"]
                by_split[row["split"]+":"+tag][arm+"_skipped"]+=v["eligible"]-v["attempts"]
                by_split[row["split"]+":"+tag][arm+"_saves"]+=v["confirmed"]
        if row["split"]!="sealed" or not row["base"]["eligible"]:
            continue
        timing[str(first_ttc(row))]+=1
        witness=captured.get(j)
        category=classify(row,witness)
        buckets[category]+=1
        for arm in ("rule","after"):
            saves[category+"_"+arm]+=row[arm]["confirmed"]
        if witness and first_ttc(row)==1:
            frames=witness["rule"]["frames"]
            if ([x["remaining"] for x in frames]==[1,0] and
                    [x["choice"] for x in frames]==["baseline","dodge"]):
                early_waits+=1
        if witness:
            assert witness["index"]==i and witness["episode"]==j and witness["input"]==row["input_digest"]
            details.append(dict(episode=j,category=category,
                common_trace=witness["after"] if category=="identical" else None,
                paired_trace=None if category=="identical" else {"candidate":witness["after"],"rule":witness["rule"]}))
    return dict(enrollment=i,hero_id=hero["hero_id"],personal_policy=candidate["checksum"],support=cells,
                supported=allowed,selection_scores=scores,split_variant_first_ttc=by_split,
                promotion_check=exact,published_reason=seal["reason"],failed_predicates=failed,
                timing=timing,early_contact_rule_waits=early_waits,excluded=excluded,
                comparison=buckets,saves=saves,activation_proof=details,trace_on_off_rows=len(captured),
                v1_shadow_promoted=seal["shadow"]["promoted"],
                episodes=[compact(r,j) for j,r in enumerate(rows)])

def ratio(a,b):
    return round(a/b,6) if b else None


@lru_cache(maxsize=32)
def resampling(design):
    """Exact 3.1 independent learner/opponent resampling; never resample arms."""
    students=sorted({i for i,j in design})
    opponents=sorted({j for i,j in design})
    rng=random.Random(311219)
    for_weights=[]
    for _ in range(2500):
        a=Counter(rng.choices(students,k=len(students)))
        b=Counter(rng.choices(opponents,k=len(opponents)))
        w=[a[i]*b[j] for i,j in design]
        if sum(w):
            for_weights.append((w,sum(w)))
    return for_weights


def comparison(rooms,treatment,control):
    if not rooms:
        return None
    ids=tuple((room["spec"]["hero"],room["spec"]["opponent"]) for room in rooms)
    pairs=[(room["fights"][treatment],room["fights"][control]) for room in rooms]
    deltas=[x["utility"]-y["utility"] for x,y in pairs]
    estimates=sorted(sum(w[k]*x for k,x in enumerate(deltas))/n for w,n in resampling(ids))
    bounds=[round(estimates[round(z*(len(estimates)-1))],6) for z in (.025,.975)]
    costs={k:round(mean(x[k]-y[k] for x,y in pairs),6) for k in (
        "ticks","outgoing","incoming","dodge_sta","won","false_reactions","stalled","displaced")}
    costs["relative_time_growth"]=round(mean((x["ticks"]-y["ticks"])/max(1,y["ticks"]) for x,y in pairs),6)
    safe=(costs["relative_time_growth"]<=.05 and costs["outgoing"]>=-1 and costs["dodge_sta"]<=12
          and costs["stalled"]<=0 and costs["false_reactions"]<=0 and costs["displaced"]<=0 and costs["won"]>=0)
    by_hero=defaultdict(list)
    for (i,_),value in zip(ids,deltas):
        by_hero[str(i)].append(value)
    return dict(control=control,treatment=treatment,students=len(by_hero),opponents=len({j for _,j in ids}),
        pairs=len(pairs),bootstrap_draws=2500,usable_cluster_draws=len(estimates),
        mean=round(mean(deltas),6),interval95=bounds,mean_cost_delta=costs,guardrails=safe,
        threshold_and_interval=mean(deltas)>=1 and bounds[0]>0,
        per_hero={i:round(mean(v),6) for i,v in by_hero.items()})


def full_totals(rooms,arm):
    if not rooms:
        return None
    values=[room["fights"][arm] for room in rooms]
    n=len(values)
    result={k:round(sum(r[k] for r in values),6) for k in (
        "opportunities","opportunities_0","opportunities_1","attempts","confirmed","paired_confirmed",
        "ambiguous_saves","false_reactions","unknown","won","incoming","outgoing","all_sta","dodge_sta",
        "ticks","guarded","displaced","stalled","baseline_attempts")}
    result.update(n=n,zero_attempt_fights=sum(not v["attempts"] for v in values),
                  causal_per_opportunity=ratio(result["paired_confirmed"],result["opportunities"]),
                  causal_per_attempt=ratio(result["paired_confirmed"],result["attempts"]),
                  rate_won=ratio(result["won"],n),avg_net_hp_after_sta=round(mean(v["utility"] for v in values),6))
    return result


def group(rooms,arms):
    return dict(rooms=len(rooms),totals={a:full_totals(rooms,a) for a in arms},
        comparisons={item:{control:comparison(rooms,item,control) for control in ("baseline","contact")}
                     for item in ("applied","candidate","stage3")})


def arm_check(bundle):
    raw=bundle["record"]
    obs=bundle["observed"]
    assert not obs["truncated"] and obs["battle"]==raw["battle"]
    rows=obs["rows"]
    assert len({(r["battle"],r["target"],r["attack_seq"]) for r in rows})==len(rows)
    assert Counter(r["reason"] for r in rows)==raw["reasons"]
    assert all(r["battle"]==raw["battle"] and r["target"]==obs["combatant"] for r in rows)
    paid=[r for r in rows if r["start"] and r["start"]["policy"]]
    opportunities=[r for r in rows if r["eligible"]]
    assert len(paid)==raw["attempts"]
    assert len(opportunities)==raw["opportunities"]
    for k in (0,1):
        assert sum(r["first_view"]["ticks_to_contact"]==k for r in opportunities)==raw["opportunities_"+str(k)]
    assert sum(r["start"]["cost"] for r in rows if r["start"])==raw["dodge_sta"]
    assert raw["incoming"]>=0 and raw["outgoing"]>=0
    assert raw["utility"]==raw["outgoing"]-raw["incoming"]-.02*raw["dodge_sta"]
    assert sum(bool((v["outcome"] or {}).get("causal")) for v in paid)==raw["confirmed"]==0
    assert sum(r["unknown"] for r in opportunities)==raw["unknown"]
    assert sum(bool(r["outcome"] and r["outcome"]["event"]=="ATTACK_CANCELLED") for r in paid)==raw["false_reactions"]
    for r in paid:
        start=r["start"]
        frame=next(f for f in r["frames"] if f["tick"]==start["tick"])
        assert (r["eligible"] and frame["dodge"] and frame["normal_choice"]=="no_guard"
                and frame["visible"] and frame["reserve"] and not frame["active_guard"])
        assert start["cost"]==6 and math.isclose(start["before"]-start["after"],6,abs_tol=1e-8)
        assert start["until_exclusive"]==start["tick"]+2 and start["cooldown_until"]==start["tick"]+12
    return dict(raw,paired_confirmed=0,ambiguous_saves=0,displaced=0,contact_checks=[]),rows


def build_desc(h):
    fields=("hero_id","primary_role","secondary_role","agility_base","vision_base","stamina_base",
            "equipment_bonus","equipment_coverage","attack_power","basic_attack_range_cm","basic_attack_interval_ticks")
    row={k:h[k] for k in fields}
    row["expected_delay"]=max(1,min(3,3-int(h["agility_base"]+h["vision_base"]
        +h["equipment_bonus"].get("agility",0)+h["perk_bonus"].get("agility",0))//20))
    return row


def external_controls(src):
    controls=[]
    for label,n in (("original",3),("new",4)):
        for i in range(1,n+1):
            job=src.data(f"{label}-job-{i}.json",optional=True)
            data=src.data(f"trace-{label}-{i}.json",optional=True)
            if job is None or data is None:
                continue
            initial=job["payload"]["initial_state"]
            enemy,=[p for p in initial["participants"] if p["hero_id"]!=data["hero_id"]]
            assert initial["battle_uuid"]==data["identity"]["battle_uuid"]
            events=job["artifact"]["body"]["simulation_result"]["events"]
            for row in data["rows"]:
                assert events[row["attack_seq"]]["payload"]["attack_variant"]==row["variant"]
            controls.append(dict(source=label,index=i,battle=initial["battle_uuid"],
                opponent=build_desc(enemy),variants=Counter(r["variant"] for r in data["rows"]),
                heavy=[dict(seq=r["attack_seq"],action=r["choice"],reason=r["reason"],
                    first_eligible=r["opportunity_tick"],contact=r["active_tick"]) for r in data["rows"]
                       if r["variant"]=="heavy"]))
    return controls


def audit_rooms(src,proof,study,heroes,learners,summary):
    source=src.data("experiment-final.json")["rows"]
    assert [r["spec"] for r in source]==study["final"]
    reasons=Counter(); variants=Counter(); blocks=Counter(); baseline=[]; delays=Counter()
    changed=[]; attempts=[]; checked=[]; modes=study["final_arms"]
    all_seeds=set(); all_normalized=set()
    for item in source:
        spec=item["spec"]; room=spec["room"]
        indexes=(spec["hero"],spec["opponent"])
        builds=[build_desc(heroes[i]) for i in indexes]
        assert builds[1]["primary_role"]=="SUPPORT"
        lock=proof.data(f"audit-room-{room}.json",optional=True) if proof else None
        variants_per_room=Counter()
        branch={}
        for arm in modes:
            path=f"experiment-final/{room}-{arm}.json"
            bundle=src.data(path)
            assert src.hashes[path]==summary["traces"][path]
            assert bundle["record"]==item["fights"][arm]
            record,rows=arm_check(bundle)
            assert record["hero"]==spec["hero"] and record["opponent"]==spec["opponent"]
            assert bundle["observed"]["hero_id"]==builds[0]["hero_id"]
            branch[arm]=record
            if arm=="candidate":
                assert record["policy"]==learners[str(spec["hero"])]["personal_policy"]
                for r in rows:
                    if r["start"] and r["start"]["policy"]:
                        attempts.append(dict(hero_index=spec["hero"],hero_id=builds[0]["hero_id"],room=room,
                            attack_seq=r["attack_seq"],signal=r["signal_tick"],seen=r["observed_tick"],
                            initial=r["opportunity_tick"],start=r["start"],outcome=r["outcome"]))
            if arm!="baseline":
                continue
            for r in rows:
                seq=r["attack_seq"]
                reason=r["reason"]
                frames=r["frames"]
                final=frames[-1] if frames else {}
                locks=lock["locks"].get(str(seq),[]) if lock else []
                assert not lock or [f["tick"] for f in frames]==[f["tick"] for f in locks]
                assert r["reaction_delay"]==builds[0]["expected_delay"]
                assert r["observed_tick"]==r["signal_tick"]+1
                if reason=="late_reaction":
                    assert r["observed_tick"]+r["reaction_delay"]>r["active_tick"]
                if reason=="defense_unavailable" and locks:
                    assert locks[-1]["locks"] and not final["dodge"]
                    blocks["+".join(locks[-1]["locks"])]+=1
                if reason=="out_of_reach":
                    assert final["distance_cm"]>final["range_cm"]
                reasons[reason]+=1
                variants[r["variant"]]+=1
                variants_per_room[r["variant"]]+=1
                delays[str(r["reaction_delay"])]+=1
                baseline.append([room,seq,r["variant"],r["signal_tick"],r["observed_tick"],r["reaction_delay"],
                    r["active_tick"],r["opportunity_tick"],reason,final.get("tick"),final.get("distance_cm"),
                    final.get("range_cm"),final.get("stamina"),locks[-1] if locks else None])
        for k in ("battle","seed","normalized","snapshot","hero","opponent","side"):
            assert len({v[k] for v in branch.values()})==1
        for field in ("event_hash","terminal"):
            assert branch["baseline"][field]==branch["restored"][field]
            assert branch["candidate"][field]==branch["stage3"][field]
        base=branch["baseline"]; candidate=branch["candidate"]
        all_seeds.add(base["seed"]); all_normalized.add(base["normalized"])
        applied=item["fights"]["applied"]
        assert applied==("candidate" if learners[str(spec["hero"])]["promotion_check"]["promoted"] else "baseline")
        branch["applied"]=branch[applied]
        if candidate["event_hash"]!=base["event_hash"]:
            changed.append(dict(room=room,hero_index=spec["hero"],hero_id=builds[0]["hero_id"],
                extra_outgoing=candidate["outgoing"]-base["outgoing"],extra_incoming=candidate["incoming"]-base["incoming"],
                extra_dodge_sta=candidate["dodge_sta"]-base["dodge_sta"],win_change=candidate["won"]-base["won"],
                delta=round(candidate["utility"]-base["utility"],6),immediate_saves=candidate["confirmed"]))
        checked.append(dict(spec=spec,applied=applied,fights=branch))
    assert len(all_seeds)==len(all_normalized)==len(source)
    assert len(attempts)==4 and len(changed)==2
    assert all((v["hero_index"],v["hero_id"])==(12,13) for v in attempts+changed)
    assert checked==summary["fights"]
    supported={int(i) for i,r in learners.items() if r["supported"]}
    arms=modes+["applied"]
    groups=dict(
        all=group(checked,arms),promoted=group([r for r in checked if r["applied"]=="candidate"],arms),
        supported=group([r for r in checked if r["spec"]["hero"] in supported],arms))
    assert all(groups[k]==summary["subsets"][k] for k in ("all","promoted"))
    loo={}
    for index in learners:
        retained=[r for r in checked if r["spec"]["hero"]!=int(index)]
        loo[index]={arm:comparison(retained,"candidate",arm) for arm in ("baseline","contact")}
    assert loo["12"]["baseline"]["mean"]==0 and loo["12"]["baseline"]["interval95"]==[0,0]
    primary=groups["all"]
    targets=study["coverage_min"]
    n=len({r["spec"]["opponent"] for r in checked})
    coverage=(len(learners)>=targets["independent_enrolled"] and n>=targets["independent_opponents"] and
              min(primary["totals"]["baseline"][f"opportunities_{k}"] for k in (0,1))>=targets["per_timing_baseline_opportunities"])
    passed=(coverage and all(x["threshold_and_interval"] and x["guardrails"] for x in primary["comparisons"]["applied"].values()))
    verdict="PASS" if passed else "FAIL" if coverage else "BLOCKED"
    assert verdict==summary["added_value"] and coverage==summary["sample_coverage"]
    return dict(unique_inputs=len(checked),runs=len(modes)*len(checked),applied_is_alias=True,
        sampled_heroes={str(i):build_desc(heroes[i]) for i in range(10,24)},verified=checked,
        baseline_columns=["room","attack_seq","variant","signal","seen","reaction_delay","contact","first_eligible",
            "last_reason","last_tick","distance_cm","range_cm","sta_at_last_signal","last_lock_state"],
        baseline=baseline,unique_student_side_attacks=len(baseline),reasons=reasons,variants=variants,delay=delays,
        unavailable_by_exact_locks=blocks,changed=changed,candidate_attempts=attempts,
        subsets=groups,leave_one_enrollment_out=loo,coverage=coverage,added_value=verdict,
        explanation="All seven ordinary opponents were SUPPORT. Their production pool at STA ratio >=.60 is jab/cross/jab/hook, at .35–.60 jab/cross/hook/jab; lower tiers tired_light with optional jab. No heavy in any tier. Repetition avoidance and injury lightening cannot add heavy. At high reserve VANGUARD and STRIKER pools include heavy. No gear or attributes changed. A signal seen one tick later with delay 2 or 3 cannot answer a 1- or 2-tick windup. A four-tick hook may be legal unless committed to offense, parry or other priority.",
        scope="Bundle hashes and stored per-arm records, branch equality, attack traces, STA and utility independently checked. Full raw event lists do not survive for every offline branch. All 14 baseline event, trace and terminal hashes additionally reproduced from inputs when lock proof is present. Non-baseline outgoing/incoming damage, win and terminal values are aggregate-only receipts, not 98 newly simulated fights. No separate applied arm.",
        natural_controls=external_controls(src))

def build(source, reconstructions=None):
    if not __debug__:
        raise RuntimeError("Run without -O: consistency assertions must be active")
    src=Evidence(source)
    proof=Evidence(reconstructions) if reconstructions else None
    study=src.data("experiment-protocol.json")
    lock=src.data("experiment-lock.json")
    dev=src.data("experiment-development.json")
    heroes=src.data("experiment-heroes.json")
    summary=src.data("experiment-summary.json")
    assert lock["protocol"]==digest(study)==src.hashes["experiment-protocol.json"]==summary["protocol_sha256"]
    assert src.hashes["experiment-heroes.json"]==study["source_order_sha256"]
    assert digest(dev)==lock["development"] and study==summary["frozen"]
    assert [digest(h) for h in heroes]==study["snapshots_sha256"]
    dev_scores={arm:mean(r["fights"][arm]["utility"] for r in dev["rows"]) for arm in study["control_arms"][1:]}
    assert dev_scores==dev["scores"] and max(dev_scores,key=dev_scores.get)==summary["comparator"]=="contact"
    learners={i:audit_learner(src,proof,int(i),heroes[int(i)],h) for i,h in sorted(lock["seals"].items())}
    assert sorted(learners)==[str(i) for i in range(10,17)]
    support_ids=[int(i) for i,r in learners.items() if r["supported"]]
    early_ids=[int(i) for i,r in learners.items() if r["timing"]["1"]]
    assert support_ids==[10,12] and early_ids==[13,15] and not set(support_ids).intersection(early_ids)
    assert sum(x["promotion_check"]["promoted"] for x in learners.values())==summary["promoted_count"]==0
    reports=[r["promotion_check"] for r in learners.values()]
    counts={arm:{k:sum(r[arm][k] for r in reports)
                  for k in ("episodes","excluded","eligible","attempts","confirmed","damage","stamina","controls")}
            for arm in ("before","rule","after")}
    for r in counts.values():
        r["causal_per_opportunity"]=ratio(r["confirmed"],r["eligible"])
        r["causal_per_attempt"]=ratio(r["confirmed"],r["attempts"])
    stats=Counter()
    for r in learners.values():
        stats.update(r["comparison"])
    categories={}
    for category in ("identical","rule_only","candidate_only","different_timing","different_attack","ambiguous","neither"):
        categories[category]=dict(episodes=stats[category],**{
            arm+"_saves":sum(r["saves"][category+"_"+arm] for r in learners.values()) for arm in ("after","rule")})
    assert sum(stats.values())==counts["before"]["eligible"]==283
    assert (counts["rule"]["attempts"],counts["rule"]["confirmed"])==(283,28)
    assert (counts["after"]["attempts"],counts["after"]["confirmed"])==(59,5)
    assert counts["before"]["episodes"]==1343 and counts["before"]["excluded"]==1
    assert learners["15"]["excluded"]==[dict(index=302,variant="hook",first_tick=7,contact=8,
                                              unknown=[1,1,1],horizon_exclusive=8)]
    raw=[row for h in learners.values() for row in h["episodes"]]
    for k in ["input_sha256","seed"]:
        assert len({r[EPISODE.index(k)] for r in raw})==len(raw)==2240
    rooms=audit_rooms(src,proof,study,heroes,learners,summary)
    complete=bool(proof and not proof.missing)
    if complete:
        assert stats["identical"]==59 and stats["rule_only"]==224
        assert sum(r["early_contact_rule_waits"] for r in learners.values())==40
        assert sum(rooms["unavailable_by_exact_locks"].values())==68
    return dict(schema="stage3_2_prior_audit_v1",method="Read-only replay of the archived gate, not a new fit. Zero publication.",
        published_verdict=summary["added_value"],recomputed_verdict=rooms["added_value"],
        witness_status="PASS" if complete else "BLOCKED", frozen_protocol=study, lock=lock, development_scores=dev_scores,
        support_indices=support_ids,early_sealed_indices=early_ids,intersection=sorted(set(support_ids)&set(early_ids)),
        excluded_reason="Index 15, episode 302 (zero-based), approach: second windup at t4, first eligible at t7, contact t8 beyond the eight-tick [0,8) horizon. All three arms unknown=1. Excluded, not a miss, failure or save.",
        split_arms=SPLITS,episode_columns=EPISODE,arm_columns=ARM,
        definitions="Each eligible opportunity is one attack; several legal frames do not create multiple samples. legal_without_attempt counts eligible threats with no activation, not individual ticks. Null means missing or undefined. first_eligible and contact are as observed by the baseline; the comparison retains actual activation ticks per arm. Full snapshots are bound via SHA-256; no seed or result is fed to the policy.",
        timing_proof="For candidate actions, compare the reconstructed trace and no-trace events, final states, debits and counters to the raw stored public digests. Both arms share the same initial input, attack, pre-choice and prefix hash, RNG state, window, draw and outcome. The common trace is stored once. Other contact-only rows without a witness remain archived receipts, not an unlogged reconstruction.",
        scheduled_sealed=1344,sealed=counts,action_classes=categories,
        conditional_bound=dict(verified=complete and stats["identical"]==counts["after"]["attempts"],
            proof="One scored threat per retained comparison. Let R be charged attacks of contact and C of candidate. If C is a subset of R with the same causal indicators on C, saves(C)-saves(R) = -sum(save on R minus C) <= 0. Strictly more saves is impossible under those premises. Zero attempts has no per-attempt success rate.",
            observed_difference=counts["after"]["confirmed"]-counts["rule"]["confirmed"],
            conditional_maximum=counts["rule"]["confirmed"],
            not_universal="Contact may wait at t-1 and decide again at t0. In this sample all 40 valid early opportunities were actionable at t0. Neither a persistent lock nor departure before contact is ruled out in other data. Different timing, a future lost attack or a second affordable defense can invalidate the premises. There is no global impossibility theorem. Unsupported early timing and lack of heavy windups in ordinary opponents are sample/roster effects. No offline oracle was turned into a policy."),
        learners=learners,rooms=rooms,receipts=src.hashes,diagnostic_receipts=proof.hashes if proof else {},
        missing_sources=src.missing+(proof.missing if proof else ["trace on/off and lock reconstruction directory not supplied"]),
        limitations="Mandatory raw inputs fail closed if absent or inconsistent. Unreplayed development scores, normalized-ID-independent count and non-baseline aggregate-only fields are identified as receipts; archive-only mode never claims identical unobserved pre-choice states. Optional diagnostic gaps are listed separately.")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--proof",type=Path)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    result=build(args.source,args.proof)
    if args.out:
        target=args.out.resolve()
        if args.source.resolve() in target.parents:
            raise ValueError("the source evidence is read only")
        data=json.dumps(result,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
        if target.exists():
            if target.read_bytes()!=data:
                raise FileExistsError("Use a new report path; never replace a different observation")
        else:
            with target.open("xb") as f:
                f.write(data)
        print(target.name,len(data),hashlib.sha256(data).hexdigest())
    print(result["recomputed_verdict"],result["witness_status"],result["sealed"],result["action_classes"])


if __name__=="__main__":
    main()
