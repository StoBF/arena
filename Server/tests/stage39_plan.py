"""Fixed mid-duel experiment. The only historical inputs played are labelled controls."""
from collections import Counter
import hashlib
import re

from tests.stage34c_study import ROOT, SERVER, LIMITS, now, read, entry
from tests.stage35_plan import sha, digest, LOCKS
from tests.stage38_audit import _snapshot
from tests.stage39_audit import collect
from tests.stage39_oldcheck import verify as recount_history

OUT=ROOT/"artifacts/stage3_9-20261220-2020"
E,V,C=[OUT/f for f in ("learning_evidence.json","verification.json","changes.json")]
BASE="e47d4c07132ad67a37c4ec76f8a6e28553424ad05523f8301cb9d2cac55274ac"
INITIAL="a59d4a334e7e3ca558a1f18fae6b94bc970038597bce45359b9f49766505fc94"
PAIRS=("F-N","F-A","F-B","F-S","A-N","B-N","S-N")
ROLES=("SUPPORT","VANGUARD","STRIKER")
BANDS=((24,55),(64,95))


def pins():
    assert sha(C)==INITIAL
    baseline=read(C)["initial"]["protected"]
    assert len(baseline)==735 and digest(baseline)==BASE
    actual={k:sha(ROOT/k) for k in baseline}
    assert actual==baseline,[k for k in actual if baseline[k]!=actual[k]]
    return actual


def sources():
    return {f.relative_to(ROOT).as_posix():sha(f)for f in (SERVER/"tests").glob("*stage39_*.py")}


def build(p):
    # Fingerprint actual projection, omitting identity and side-dependent metadata.
    ignore={"team_id","slot_index","combatant_id","user_id","hero_id","display_name","snapshot_diagnostics"}
    return digest({k:x for k,x in p.items() if k not in ignore and not k.startswith("spawn_")})


def rival(stage,j):
    from tests.stage3_3_stats import roots, BASE as base
    k=stage*31+j
    stats=dict(base,health=96+(5*k+2)%11,stamina=90+(7*k+3)%21,defense=9+(3*k+1)%4,
               speed=8+(7*k+5)%17,agility=9+(k*5+4)%14,vision=9+(4*k+1)%9,luck=5+(k%3),willpower=6+(k%4))
    role=ROLES[(j+j//6+stage)%3]
    snap,meta=roots(1791000000+stage*1000+j,stats,quality=1,role=role)
    return snap,dict(stats=stats,role=role,hero_id=meta["hero_id"],Q=1,equipment=meta["equipped"])


def schedule():
    from tests.stage37_plan import actor
    from tests.stage3_4d_plan import paired
    learners=[actor(i,0)for i in range(6)]
    inputs=[]
    for phase,(g,tag,n) in enumerate((("practice","K",16),("short","V",8),("full","D9",2)),1):
        pool=[rival(phase,j) for j in range(6 if g=="full" else n*3//2)]
        cohort=[]
        for k in range(n):
            for i,left in enumerate(learners):
                if g=="full":
                    j=i if k==0 else (2,5,4,1,0,3)[i]
                    band=BANDS[k]
                else:
                    j=k//4*6+(i+(0,2,1,3)[k%4])%6
                    band=BANDS[(k//2)%2]
                right=pool[j]
                ordinal=k*6+i
                side="ab"[(i+k)%2]
                state=paired(left[0],right[0],3900000+phase*10000+ordinal,side,None)
                info=entry(state,f"{tag}:{ordinal:03}",g,side)
                info.pop("kind")
                own,other=sorted(info["initial"]["participants"],key=lambda a:a["team_id"]!=side)
                assert own["hero_id"]==left[1]["hero_id"] and other["hero_id"]==right[1]["hero_id"]
                assert all(a["starting_stamina"]==a["stamina_base"] and not a["injuries"] and not a["skills"]
                           for a in (own,other))
                info.update(group=g,learner=f"H{i}",opponent=f"{tag}O{j:02}",role=own["primary_role"],
                    opponent_role=other["primary_role"],band=list(band),execution_horizon=1200 if g=="full" else 144,
                    roots=[left[1],right[1]],builds=[build(own),build(other)],template_kind="ordinary_1v1",
                    initiative=[own["initiative"],other["initiative"]])
                _snapshot(info)
                cohort.append(info)
        assert len({(s["learner"],s["opponent"])for s in cohort})==6*n
        assert len({(s["role"],s["opponent_role"])for s in cohort})==9
        for who in ("learner","opponent"):
            assert len(set(Counter((s[who],s["side"]) for s in cohort).values()))==1
            assert len(set(Counter((s[who],s["band"][0]) for s in cohort).values()))==1
            if g!="full":
                assert len(set(Counter((s[who],s["band"][0],s["side"]) for s in cohort).values()))==1
        for key in ("role","opponent_role"):
            assert len(set(Counter((s[key],s["band"][0])for s in cohort).values()))==1
        inputs.extend(cohort)
    return inputs


def history(inputs,seven,eight):
    prior=set()
    ids=set()
    seeds=set()
    uuids=set()
    prior_native={}
    for e in (seven,eight):
        for s in e["protocol"]["inputs"]:
            for a in s["initial"]["participants"]:
                if a["combatant_id"]==s["own"]:
                    assert prior_native.setdefault(s["learner"],build(a))==build(a)
                prior.add(build(a))
                ids.add(a["hero_id"])
            seeds.add(s["seed"])
            uuids.add(s["battle"])
    # Prior archives are read only. The 3.8 exclusion manifest identifies the
    # combat protocols (not server, client, SCC or environment files).
    source=eight["protocol"]["excluded"]["files"]
    for path,expected in source.items():
        raw=(ROOT/path).read_bytes()
        assert hashlib.sha256(raw).hexdigest()==expected
        seeds.update(x.decode()for x in re.findall(rb'"(?:seed|seed_fingerprint)"\s*:\s*"([0-9a-f]{16})',raw))
        uuids.update(x.decode()for x in re.findall(rb'"(?:battle|battle_uuid|uuid)"\s*:\s*"([0-9a-f-]{36})"',raw))
        ids.update(int(x)for x in re.findall(rb'"hero_id"\s*:\s*(\d+)',raw))
        if path.startswith(("artifacts/stage3_5-","artifacts/stage3_6-")) and path.endswith("learning_evidence.json"):
            import json
            for s in json.loads(raw)["protocol"]["inputs"]:
                prior.update(build(a) for a in s["initial"]["participants"])
    new={}
    for s in inputs:
        assert s["builds"][0]==prior_native[s["learner"]]
        identity=s["roots"][1]["hero_id"]
        key=s["builds"][1]
        assert identity not in ids and key not in prior
        assert new.setdefault(identity,key)==key
    assert len(new)==len(set(new.values()))==42
    assert not seeds.intersection(s["seed"]for s in inputs)
    assert not uuids.intersection(s["battle"]for s in inputs)
    for k in ("input","id","seed","battle"):assert len({s[k]for s in inputs})==len(inputs)
    return dict(identity_overlap=[],build_overlap=[],seed_overlap=[],battle_overlap=[],learners=prior_native,
        prior_ids=len(ids),prior_builds=len(prior),prior_seeds=len(seeds),prior_battles=len(uuids),
        scope="3.7 and 3.8 inputs including candidates, prior campaign identifiers from 3.8, projected builds from 3.5 to 3.8.",
        old_hash=digest([sorted(ids),sorted(prior),sorted(seeds),sorted(uuids)]),
        opponents={str(x):h for x,h in new.items()},old_files_sha256=digest(source))


def control():
    from tests.stage37_plan import actor
    from tests.stage38_plan import rival as previous
    from tests.stage3_4d_plan import paired
    state=paired(actor(1,0)[0],previous(1,False,"VANGUARD")[0],3810001,"b",None)
    info=entry(state,"R:001","calibration","b")
    info.update(band=[24,55],execution_horizon=96)
    return info


def freeze():
    from tests.stage39_kernel import COLUMNS
    pins()
    audit,seven,eight=collect()
    history_check=recount_history(audit)
    assert history_check["exact"]==309
    controls=control()
    spec=next(s for s in eight["protocol"]["inputs"] if s["id"]=="R:001")
    assert controls["input"]==spec["input"]
    r=next(x for x in eight["records"] if x["id"]=="R:001")
    ref=r["arms"][r["aliases"].get("N","N")]
    controls["prior"]={k:ref[k]for k in ("events","terminal","ticks","end","rng","event_count")}
    inputs=schedule()
    p=dict(schema="stage39_exchange_v1",run=OUT.name,frozen=now(),source_pins=sources(),protected_sha256=BASE,
        initial_sha256=INITIAL,prior_protocols=[seven["protocol_sha256"],eight["protocol_sha256"]],
        audit_sha256=digest(audit),calibration=controls,inputs=inputs,exclusion=history(inputs,seven,eight),
        columns=COLUMNS,thresholds=eight["protocol"]["thresholds"],rules=eight["protocol"]["rules"],
        locks=LOCKS,limits=LIMITS,bootstrap_seed=39001220,contrasts=list(PAIRS),bands=[list(b)for b in BANDS],
        pair=["jab","cross"],early_stop="No F assessment if 96 practice rooms incomplete, either cell lacks 8/3/3, a tie prevents both actions, or both F signs recommend one strike.",
        enrollment="First ordinary 3.7 authorized own selector in assigned band [24,55] or [64,95], both directed attacks already resolved against each other strictly before the event boundary. Never count pending, nor use outcomes to sample. One token, consumed even on a native match, refusal or unknown signal; all later actions native.",
        allowed="Original ordered pool incl duplicate weights and one-step anti-repeat, fresh sight, natural range/LOS, ready, no forced, reaction, counter, punish, chain, injury or special bypass, both prices payable. No edits to initial stamina, motion, initiative, RNG, startup or debit. Real kernel commits or refuses.",
        legal_signal="Own pending target and last_basic_attack_outcome after native _advance_basic_attack clears pending. Chain runtime already sees same committed outcome without extra delay. Fresh sight before and after that completion required. Hit and ordinary block positive by minimum 1; miss, dodge, parried, interrupted and whiff zero. Perfect block ambiguous; counter does not refresh basic field. Unknown for unseen/nonmatching/delayed/ambiguous, no fallback to older observations. No combat-log amounts, IDs, clocks, keys, hidden target state or future features.",
        update="Only first eligible opportunity per K room, real A and B same prefix, both paid and realized, known own bit and complete +24 (or earlier true terminal). Integer hundredths of A minus B, each independent room contributes once to both fresh pooled tables. F cells damage/zero; S high iff exact own STA/cap >= .8 else low. Count, sum, mean, distinct learners and opponents. Support >=8 rooms/3 learners/3 opponents for both. Strict sign positive jab, negative cross, exact tie, invalid, unknown or unsupported retain native. No personal models.",
        order="R:001 historical non-efficacy control only: plain/bare/N/same/A/B/N. K rooms A then B or untouched shared path without an opportunity. If practice passes, freeze bytes then clean process reload, cross-check real F and S on R:001 against references. V short and optional D9 in listed order: online F and S in separate callbacks on common state, F physically first then only distinct actions, N/A/B/S matched by complete prefix, debit and future identity. No training from evaluation.",
        score="All K and V cap 144 ticks. Event result_seq >= prechoice event count and result_tick <= t+24 or +48 inclusive; include lethal tick, preserve unresolved starts. Outgoing - incoming event damage - 0.02 times active-dodge STA; effective HP separate. No-window absolute null, paired zero only for identical paths. No imputed missing. D9 full only whole duel through elimination or 1200 cap.",
        pilot="All 48 short comparisons complete, >=10 chances in each band, F requests both jab and cross, differs from S, positive all-room mean on primary +48 vs N,A,B,S and safety vs each. No selection by outcomes within a cohort.",
        inference="2500 paired product-weight learner/opponent bootstrap replicates, sorted labels, seed 39001220, omit empty, nearest order-statistic 2.5/97.5 percentiles. Omit each learner, opponent and largest absolute room (earliest tie). Stability by deleting each learner and opponent from practice sums only. No sign reversals.",
        safety="No lost wins, mean offense >=-1, extra active-dodge STA <=12, mean paired engine duration growth <=5%, no extra false reactions, displaced defense or stalls. Efficacy vs each comparator requires all 12 full rooms, 6+6 participants, >=4 improving learners, mean >=1, lower 95% >0, all safety checks. Replication only.",
        budget="One normal-priority process at a time; both named locks. Charge before every call. Cumulative including verification and handoffs, soft stops 300/1380, hard 330/1500. Reserve entire comparison groups with running estimates and explicit 24 CPU/90 elapsed readback reserve. No retries for outcomes, no replacement. Keep incomplete evidence; mismatched identity blocks use.")
    return p,audit,history_check
