"""Immutable enrollment and gates for a one-process offline jab study. No battle calls."""
from collections import Counter
import hashlib
from pathlib import Path
import json

from tests.stage34c_study import ROOT, SERVER, A, B, LOCK, LIMITS, entry, now, read, encode
from tests.stage3_4d_plan import digest, sha, C, original, previous_seeds, paired, fighter

D=ROOT/"artifacts/stage3_4d-20261220-1352"
START_PIN="c33f83d599c342894e0a171d90853c8c55b09f441fbb593040dd0b9a31eeece4"
VERSION="landed_jab_exchange_v1"
SURFACES={"variant":("jab","cross","hook"),"choice":("stop","jab","cross","hook")}
LOCKS=(r"Local\ARENA_QA_benchmark_exclusive",LOCK)
FRESH_N=144
BATCH=12


def protected():
    original_pins=read(D/"learning_evidence.json")["protocol"]["source_sha256"]
    assert digest(original_pins)==START_PIN
    return {path:sha(ROOT/path) for path in original_pins}


def helpers():
    return {f.relative_to(ROOT).as_posix():sha(f) for f in (SERVER/"tests").glob("*stage35_*.py")}


def prior():
    from tests.stage3_4d_verify import verify
    assert sha(D/"verification.json")=="8061564493291349fd892f54e9ebdc7b6995bab2c06e28546256536aa1a30a90"
    receipt=read(D/"verification.json")
    saved=receipt["files"]["verification.json"]
    receipt["files"]["verification.json"]=None
    assert digest(receipt)==saved
    assert all(not value or sha(D/file)==value for file,value in receipt["files"].items())
    ev=read(D/"learning_evidence.json")
    assert digest(ev["protocol"])==ev["protocol_sha256"]
    assert verify(ev)==receipt["independent"]
    earlier,provenance=original()
    pins=protected()
    assert digest(pins)==START_PIN
    old=previous_seeds(earlier)
    old.update(x["seed"] for x in ev["protocol"]["cases"])
    for x in ev["protocol"]["cases"]:
        assert digest(x["initial"])==x["input"] and x["initial"]["battle_uuid"]==x["battle"]
    return ev,old,dict(files={q.name:{f.name:sha(f) for f in (q/"changes.json",q/"learning_evidence.json",
        q/"verification.json",q/"REPORT_UK.md")}for q in (A,C,D)},stage34d_recount=receipt["independent"]["checked"],
        protocol_d=ev["protocol_sha256"],early=provenance,protected_sha256=START_PIN)


def _identity(spec,group,learner,opponent):
    data=spec["initial"]
    own,other=sorted(data["participants"], key=lambda a:a["combatant_id"]!=spec["own"])
    assert own["team_id"]==spec["side"] and other["combatant_id"]==spec["enemy"]
    return {**spec,"group":group,"learner":learner,"opponent":opponent,"role":own["primary_role"],
            "opponent_role":other["primary_role"]}


def sample_grid(windows):
    # Descriptive 24 split only. No disposition, damage or later eligibility enters.
    grid=[x for x in windows if x["cohort"]=="mechanics"]
    focus=[x for x in grid if 18<=x["sta"]<20]
    assert len(focus)==8 and {"grid:045","grid:053","grid:069"}<={x["id"] for x in focus}
    for lo,hi in ((0,18),(20,24),(24,101)):
        candidates=sorted((x for x in grid if lo<=x["sta"]<hi),key=lambda x:(x["sta"],x["id"],x["tick"]))
        # Four equally spaced midpoints for each other nonempty band.
        n=min(4,len(candidates))
        focus.extend(candidates[(2*i+1)*len(candidates)//(2*n)] for i in range(n))
    return sorted(focus,key=lambda x:(x["id"],x["tick"]))


def _spec(initial,key,group,side,left,right):
    return _identity(entry(initial,key,group,side),group,left,right)


def _new(full):
    group,tag,n,rounds=("full","P",6,2) if full else ("fresh","U",12,12)
    start=1_752_000_000 if full else 1_751_000_000
    roles=("STRIKER","SUPPORT","VANGUARD")
    def make(h,opponent):
        j=h+int(opponent)*17+int(full)*37
        return fighter(start+h+int(opponent)*500,roles[j%3],8+(j*7+1)%17,
                       9+(j*5+4)%14,9+(j*3+2)%9,100)
    students=[make(i,False) for i in range(n)]
    enemies=[make(i,True) for i in range(n)]
    result=[]
    for k in range(rounds):
        for i in range(n):
            # Each independent rotation assigns each counterpart exactly once.
            j=(i+k)%n
            side="ab"[(i+k//2)%2] if not full else "ab"[(i+k)%2]
            ix=k*n+i
            initial=paired(students[i],enemies[j],(3510000 if not full else 3520000)+ix,side,None)
            result.append(_spec(initial,f"{tag}:{ix:03}",group,side,f"{tag}{i:02}",f"{tag}O{j:02}"))
    assert len({x["input"] for x in result})==len(result)
    return result


def _diff(a,b,prefix=""):
    if isinstance(a,dict) and isinstance(b,dict) and a.keys()==b.keys():
        return {p:w for k in a for p,w in _diff(a[k],b[k],prefix+"."+k if prefix else k).items()}
    if isinstance(a,list) and isinstance(b,list) and len(a)==len(b):
        return {p:w for i,(l,r) in enumerate(zip(a,b)) for p,w in _diff(l,r,f"{prefix}.{i}").items()}
    return {prefix:[a,b]} if a!=b else {}


def attributes():
    """Only base root goes in. No patch to effective values or environment."""
    from app.schemas.combat_v2_replay import InitialBattleState
    out=[]
    for i in range(6):
        side="ab"[i%2]
        role=("SUPPORT","STRIKER","VANGUARD")[i%3]
        enemy=fighter(1_753_000_500+i,("STRIKER","VANGUARD","SUPPORT")[i%3],10+i,12+i,10,100)
        for label,speed,agi in (("base",12,11),("agility",12,12),("speed",13,11)):
            student=fighter(1_753_000_000+i,role,speed,agi,8,100)
            initial=paired(student,enemy,3530000+i,side,None)
            if label=="base":
                origin=initial
            else:
                fields=initial.model_dump(mode="python")
                # Explicit paired exogenous tape, not a released battle.
                fields.update(seed_fingerprint=origin.seed_fingerprint,battle_uuid=origin.battle_uuid)
                initial=InitialBattleState.model_validate(fields)
            diffs=_diff(origin.model_dump(mode="json"),initial.model_dump(mode="json"))
            if label!="base":
                ix=0 if side=="a" else 1
                assert all(k=="snapshot_checksum" or k.startswith(f"participants.{ix}.") for k in diffs)
                assert [11,12] == diffs[f"participants.{ix}.agility_base"] if label=="agility" else (
                    [12,13]==diffs[f"participants.{ix}.speed_base"])
            row=_spec(initial,f"attr:{i}:{label}","attributes",side,f"A{i:02}",f"AO{i:02}")
            row.update(pair=i,change=label,derived_changes=diffs,root=dict(speed=speed,agility=agi,vision=8))
            out.append(row)
    return out


def freeze(run):
    from tests import stage35_audit,stage35_kernel,stage35_policy
    ev,old,source=prior()
    audit=stage35_audit.collect()
    natural=[x for x in audit["windows"] if x["cohort"]=="fresh"]
    grid=sample_grid(audit["windows"])
    assert len(natural)==38 and len({x["id"] for x in natural})==35
    previous={z["id"]:z for z in ev["protocol"]["cases"]}
    traces={z["id"]:z for z in ev["cases"]}
    selected={}
    keys=[]
    for group,windows in (("dev",natural),("grid",grid)):
        for f in windows:
            key=f["id"]
            spec=previous[key]
            assert f["own"]==spec["own"] and f["target"]==spec["enemy"] and f["input"]==spec["input"]
            row=traces[key]
            native=row["arms"][row["aliases"].get("ordinary","ordinary")]
            selected[key]=dict(_identity(spec,group,f["learner"],f["opponent"]),
                old_stamp={k:native[k]for k in ("events","terminal","ticks","event_count","rng")})
            keys.append(dict(group=group,case_id=key,first=f["index"]==0,native=f["native"],sta=f["sta"],
                **{k:f[k] for k in ("tick","previous_seq","own","target")}))
    assert sum(k["first"] and k["group"]=="dev" for k in keys)==35
    # Retain exact initial snapshots even for development fights with no choice.
    for key,spec in previous.items():
        if spec["cohort"] in ("fresh","mechanics") and key not in selected:
            prefix="N" if spec["cohort"]=="fresh" else "M"
            selected[key]=_identity(spec,"audit_only",prefix+f'{spec["learner"]%100:02}',
                                    prefix+"O"+f'{spec["opponent"]%100:02}')
    attrs=attributes()
    fresh,full=_new(False),_new(True)
    new=fresh+full+attrs[::3]
    assert len(new)==len({x["seed"] for x in new})==len({x["battle"] for x in new})
    assert not old.intersection(x["seed"] for x in new)
    assert not {p["hero_id"] for x in new for p in x["initial"]["participants"]}.intersection(
        p["hero_id"]for x in previous.values() for p in x["initial"]["participants"])
    inputs=list(selected.values())+attrs+fresh+full
    assert len(inputs)==len({x["id"] for x in inputs})
    assert all(digest(x["initial"])==x["input"] for x in inputs)
    manifest=dict(schema=VERSION,run=run,frozen=now(),source=source,source_pins=helpers(),revision="33ee873ad89eea229d9ab7c943ef9862e39403c6 + pinned local files",
        protected=ev["protocol"]["source_sha256"],locks=LOCKS,limits=LIMITS,normal_priority=True,
        audit_sha256=digest(audit),inputs=inputs,focal_keys=keys,columns=stage35_kernel.COLUMNS,
        version=dict(mode="one_v_one",rules="pvp_legacy_r1_5",migration="0062_dodge_lesson",flags=[False,False]),
        seed_guard=dict(previous_count=len(old),previous_hash=digest(sorted(old)),distinct_new=len(new),intersections=[]),
        seed_rule="3.3 roots → 3.2 ordinary builder using room + checksum, no preview/roll filters. Attribute controls reuse base UUID and seed only, retaining the newly computed snapshot checksum. All initial states included.",
        cohorts="Inspected natural: all 38 in listed order, 35 distinct fights; controls: all [18,20), then up to 4 equal-index midpoints in each [0,18), [20,24), [24,101) ordered by raw STA/id/t. Six pairs × three base-attribute projections. Fresh: 12 by 12 balanced round robin, full: separate 6+6 × 2 rotations. Synthetic projections, not population samples.",
        ordering="Small control on first development case, all original windows including repeats before any grid or attribute controls, then fresh only after a gate. Within a window untouched native then legal choices stop, jab, cross, hook. No nonfocal substitutions. Within each full room native, constant, rule; treatment at every eligible decision on its own path.",
        surfaces=SURFACES,policy=stage35_policy.describe(),thresholds=ev["protocol"]["gates"],
        eligibility="Same actor, target, immediate own unblocked jab hit one tick earlier, linked previous_seq, active legal chain window and exactly ordered jab,cross,hook. No decision elsewhere. No special guard on decline. Native hard checks reapply at execution. Return to native on missing view.",
        horizon="Development/grid: first reproduce original at 48; if t+24 exceeds 47 all outcome arms use 72 and native prefix through 47 omitting BATTLE_ENDED must match. Fresh: [0,47] first eligible, 72 ticks in all arms. Endpoints impact, t+12, primary t+24 inclusive; only event seq >= pre-choice length. Natural death retained. Time-capped unfinished attacks remain censored. Full=1200 or true terminal.",
        comparisons="Distinct physical actions materialized from original start. Reuse same input, deadline and prestate only when final stochastic choice at the single decision is identical. Variant-only keeps native declines, recomputes willingness at original roll for alternatives. Choice can replace stochastic selection only. Frequency diagnostic compares native proposal vs stop. No path splice or altered draws.",
        scoring="Event outgoing minus incoming damage minus 0.02 times active-dodge STA, HP loss after clipping reported separately. No bonus or double charge. Zero-window paired delta=0. Track resources, KO, defense and decision shifts separately.",
        discovery="Within each surface mean over first eligible only per dev fight. Select best fixed mean once; ties by surfaces order. Proceed only if complete paired hindsight ceiling is >=1 over BOTH native and this constant. Otherwise stop that surface. All-window estimates and equal-fight sensitivity secondary. No exclusions by outcome.",
        validation="Controlled and archive outcomes never efficacy evidence. Freeze rule & constants before opening fresh. Compare native, constant, contextual and reserve diagnostic on identical paths. Primary unfiltered per fight with zeros, also conditional. No retuning. Full pilot only if contextual mean positive against both, >=3 distinct learners improve against both and safety passes. If both surfaces qualify, choice first. If no context variation treat as fixed balance check, no personal claim.",
        inference="For each paired contrast: ordinary 2-way cluster bootstrap 2500 indexed learner/opponent samples with multiplicative weights, empty discarded, 2.5/97.5 percentiles, Random(35001220); repeated windows same fight share weights. Leave out each learner. Planning minimums do not imply power. Intervals descriptive only.",
        dispatch="First natural decision: replay bare 48, native 72, uninstrumented plain 72, same-action 72, three other choices, restored native. Then remaining dev and grid: bare 48, native 72 and three distinct alternatives. Every arm shares the 72-tick cap. Grid and dev one window per run. Attribute controls: native 48. Fresh: 12 consecutive blocks of 12 fights; native + unique selected actions, at most 4 trajectories per fight, no tuning or favorable replacements. Preserve zeros. Fresh enrollment through t47 only. Pilot: new exclusive triplets, all decisions incl later on each trajectory; the inspected controls count as short, no extra unbudgeted full control.",
        budget_model="After first inspected window, use cumulative CPU and elapsed per observed tick with 15% overhead for complete short batches (dev/grid individual 5-call sets, matched attribute triples, fresh 12 sets of <=4). For full sets allow >=5 CPU/20 wall per execution or the measured price for 700 ticks if higher, in addition to hard running caps. Avoid adding any triplet if reservation fails. No policy-dependent resampling.",
        stopping="Check CPU/wall at every dispatch; soft CPU 300, wall 1380; watchdog 320/1480. All invocations including controls count. Cost calibration before batches; no replacement seeds, no retries. Admit complete groups only. For pilot reserve three full actions per pair. Initial probes and errors retained. No efficacy claim for incomplete comparisons.")
    return audit,manifest
