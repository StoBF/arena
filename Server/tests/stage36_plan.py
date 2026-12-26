"""Frozen before the first treatment. Only in-memory official projections; no SQL."""
from collections import Counter

from tests.stage35_plan import ROOT, SERVER, LOCKS, LIMITS, D, C, paired, previous_seeds, digest, sha, now, read

OLD = ROOT/"artifacts/stage3_5-20261220-1624"
PIN = "06e25fd148b7540b62ddb55c47a6bb68eab01afd35c5a21e2996dd8fa7a26981"
BASE = "418b42b65a391067ee7e494c9c6289494940748d6a4690b3db171a54420f9280"
SEED = 36001220
ARMS = ("N","F","J")
MISSING = [f"U:{i:03d}" for i in (0,4,7,30,31,36,43,70,79,91,100,136)]


def protected():
    old=read(OLD/"changes.json")
    return {p:sha(ROOT/p) for p in {**old["protected"],**old["added_offline"]}}


def helpers():
    return {f.relative_to(ROOT).as_posix():sha(f) for f in (SERVER/"tests").glob("*stage36_*.py")}


def load_original():
    assert sha(OLD/"verification.json")=="bd8d5dbbe86c5cbb118d6ce477e1162a09049822ed278a1ddf2abdf860e17d01"
    v=read(OLD/"verification.json")
    assert all(sha(OLD/k)==h for k,h in v["files"].items())
    assert digest(protected())==BASE
    e=read(OLD/"learning_evidence.json")
    assert e["protocol_sha256"]==digest(e["protocol"])==PIN
    # collect() authenticates the readers and compares both complete recomputations.
    return e


def stamp(r):
    return {k:r.get(k) for k in ("events","terminal","ticks","end","rng","event_count","prefix48","n48","rng48","state48")}


def anchor(r,physical):
    if physical is None:return None
    b=r["arms"][physical]
    w=b["focal"] or {}
    return dict(stamp(b),physical=physical,action=w.get("realized"),charge=w.get("charge_seq"),
                start=w.get("start_seq"),price=w.get("cost"),prefix=w.get("prefix"),state=w.get("state"),
                decision_rng=w.get("rng"),trace=digest(b))


def archive(ev,audit):
    old={x["id"]:x for x in ev["protocol"]["inputs"]}
    ledger={x["id"]:x for x in audit["old_u"]}
    rows={r["case_id"]:r for r in ev["records"] if r["group"]=="fresh"}
    assert len(ledger)==len(rows)==144
    result=[]
    for key in sorted(rows):
        spec=dict(old[key])
        r=rows[key]
        focal=r["arms"]["native"]["focal"]
        assert spec["id"]==r["id"] and r["input"]==spec["input"]==digest(spec["initial"])
        assert spec["initial"]["battle_uuid"]==spec["battle"] and spec["initial"]["seed_fingerprint"]==spec["seed"]
        hold=ledger[key]
        links={name:anchor(r,hold["paths"][name]) for name in ARMS}
        decision={k:focal[k] for k in ("tick","own","target","previous_seq")} if focal else None
        spec.update(template_kind=spec.pop("kind"),group="U",execution_horizon=72,
                    archive=links,key=decision,planned_override=hold["mask"])
        result.append(spec)
    assert [s["id"] for s in result if s["archive"]["F"] is None]==MISSING
    assert sum(bool(s["planned_override"]) for s in result)==25
    return result,rows


def cohort(full):
    from tests.stage3_3_stats import roots, BASE as stats
    from tests.stage34c_study import entry
    group,tag,n,rounds,room=("full","D",6,2,3620000) if full else ("fresh","S",12,8,3610000)
    roles=("SUPPORT","VANGUARD","STRIKER")
    start=1_762_000_000 if full else 1_761_000_000
    def actor(i,enemy):
        j=i+17*int(enemy)+37*int(full)
        values=dict(stats, speed=8+(7*j+4)%15,agility=9+(5*j+1)%14,vision=9+(j*4+1)%9,
                    defense=9+(j*3)%4, health=97+(j*7)%9, stamina=88+((j*11+3)%23))
        snap,meta=roots(start+i+500*int(enemy),values,quality=1,role=roles[j%3])
        return snap,dict(stats=values,Q=1,earned_level=None,equipment=meta["equipped"])
    left=[actor(i,False) for i in range(n)]
    right=[actor(i,True) for i in range(n)]
    out=[]
    for k in range(rounds):
        for i in range(n):
            j=(i+(4*k if full else k))%n
            side="ab"[(i+(k if full else k//2))%2]
            index=n*k+i
            initial=paired(left[i][0],right[j][0],room+index,side,None)
            info=entry(initial,f"{tag}:{index:03d}",group,side)
            own,enemy=sorted(initial.participants,key=lambda a:a.team_id!=side)
            # Do not inherit the 3.5 helper's 'short' display label for a full execution.
            info.pop("kind")
            info.update(group=group,template_kind="ordinary_1v1",execution_horizon=1200 if full else 96,
                learner=f"{tag}{i:02}",opponent=f"{tag}O{j:02}",role=own.primary_role,opponent_role=enemy.primary_role,
                initiative=[own.initiative,enemy.initiative],roots=[left[i][1],right[j][1]],key=None)
            out.append(info)
    assert len({(x["learner"],x["opponent"]) for x in out})==n*rounds
    for key in ("learner","opponent"):
        pair=Counter((x[key],x["side"]) for x in out)
        assert len(pair)==2*n and set(pair.values())=={rounds//2}
    assert {int(x["intervals"][0]>x["intervals"][1])-int(x["intervals"][0]<x["intervals"][1]) for x in out}=={-1,0,1}
    return out


def freeze(run):
    ev=load_original()
    from tests.stage36_audit import collect
    audit=collect(ev)
    old,rows=archive(ev,audit)
    fresh,full=cohort(False),cohort(True)
    new=fresh+full
    past=previous_seeds(read(C/"learning_evidence.json"))
    for source in (read(D/"learning_evidence.json")["protocol"]["cases"],ev["protocol"]["inputs"]):
        past.update(r["seed"][:16] for r in source)
    old_ids={p["hero_id"] for r in ev["protocol"]["inputs"] for p in r["initial"]["participants"]}
    old_ids.update(p["hero_id"] for r in ev["analysis"]["archived_frozen_states"].values() for p in r["participants"])
    new_ids={p["hero_id"] for r in new for p in r["initial"]["participants"]}
    assert not old_ids.intersection(new_ids) and len(new_ids)==36
    assert not past.intersection(x["seed"][:16] for x in new)
    for k in ("seed","battle","input","id"):
        assert len({x[k] for x in old+new})==len(old)+len(new)
    from tests.stage36_kernel import COLUMNS,COST,RESERVE
    from tests.stage35_compare import SCHEMA
    thresholds=ev["protocol"]["thresholds"]
    assert RESERVE==12 and COST==dict(jab=6,cross=7,hook=8)
    plan=dict(schema="stage36_jab_acceptance_v1",run=run,frozen=now(),prior_protocol=PIN,
        original={f.name:sha(f) for f in OLD.iterdir() if f.is_file()},
        archive_source="stage3_5-20261220-1624/learning_evidence.json; group=fresh only for U. All 3.5 evidence exploratory.",
        audit_sha256=digest(audit),source_pins=helpers(),protected_sha256=BASE,limits=LIMITS,locks=LOCKS,
        rules=dict(mode="one_v_one",ruleset="pvp_legacy_r1_5",migration="0062_dodge_lesson",
                   ARENA_TRAINING_ENABLED=False,ARENA_LEARNED_DODGE_ENABLED=False),
        inputs=old+new,columns=COLUMNS,comparison_columns=SCHEMA,thresholds=thresholds,
        seeds=dict(old_count=len(past),old_digest=digest(sorted(past)),distinct_new=len(new),id_overlap=[],seed_overlap=[]),
        seed_derivation="Official 3.3 roots and 3.2 ordinary builder. Rooms 3610000..3610095 and 3620000..3620011. "
            "Seed from installed version, room, participant checksum; UUID from the same material and seed. "
            "Fresh 12x8 cyclic opponent rotations with both sides balanced per person; full 6x2 with two distinct rivals, opposite sides. "
            "No preview, filtering, replacements or seed search. Only the roster and exogenous inputs are reused between arms.",
        arms=dict(N="No intervention.",F="Only override a native tactical decline at an enrolled window; accept its exact proposal.",
                  J="Same decline and reserve mask priced on the original proposal; instead request jab and check affordability again."),
        mask=dict(allowed=["jab","cross","hook"],cost=COST,reserve=RESERVE,reason="tactical_preference",
            predicate="own successful unblocked jab at t-1; same actor, target and previous_seq; full ordered candidate set. "
                      "Native decline AND original binary64 sta - proposed cost >= 12. Earlier approvals and hard vetoes stand. "
                      "Use the already determined native proposal; never change a draw. Reapply native executor checks; no retry on refusal."),
        order="Audit first. Inspected U sorted by ID. 25 declined keys re-executed N,F,J,N (J aliases F on original jab); "
              "on U:000 also uninstrumented plain and bare RNG-boundary controls. Missing 12 hook trajectories only from real engine. "
              "Other 119 exact archived N traces serve all arms after complete receipt check. Fresh S in order, first triple even if accepted, "
              "N then nonidentical F,J then restored N after changed paths. On S:000 also plain and bare controls. "
              "D in listed order: N then each qualifying treatment in F,J order on its entire evolving path. Execute all full arms.",
        horizon="U: first eligible through t47, one choice, 72 ticks, primary t+24; report +4,+12,+24 and absolute t71 sensitivity. "
                "S: first eligible through t47, one choice, 96 ticks, +24 and primary +48. Full: through elimination or kernel limit 1200. "
                "Include results at or after focal prefix_length through cutoff inclusive. Include last lethal tick. No time-limit wins.",
        comparison="F-N acceptance, J-N accept with jab, J-F substitution at the same early decision. Report conditional on "
                   "window and actual overrides separately. Zero-window paired delta=0, absolute focal outcomes null. "
                   "Whole totals separate; for full paths no post-treatment attribution. Never impute unplayed or mismatched paths.",
        estimand="outgoing event damage - incoming event damage - 0.02 * active dodge STA. Also actual HP lost (clip overkill), "
                 "chain and total STA, regen, denied starts, blocks, counters, interruptions, outcomes. No credit for unspent reserve.",
        statistics="Deterministic independent two-way resampling of learner and opponent, 2500 draws per comparison with replacement, "
                   "sorted labels; product weights on observed rooms, omit empty resamples; percentiles using round((n-1)*p), "
                   "leave out one learner at a time; contrasts are paired, conditional and per room. Descriptive only.",
        bootstrap_seed=SEED,pilot_gate="Require all S rooms; arm vs N positive per-room mean at both +24 and +48; >=3 positive individual "
            "means at +48. At BOTH endpoints enforce mean offense >=-1, additional dodge STA <=12. Whole path: no N win lost, "
            "mean relative duration growth <=5%, no extra displacement, false reactions or stalls. No rule change after freeze. "
            "Full efficacy separately: >=12 rooms, >=6+6 participants, >=4 improving learners, >=+1 gain and lower 95% >0 "
            "vs each applicable comparator, no safety breach. Fixed policies are not a trained personal comparator.",
        budget_rule="One normal-priority process; elapsed and CPU through cleanup. Before each call book count. First 6-call U calibration. "
            "Admit whole cases only, worst-case physical count, 1.15x observed per-tick CPU/time or conservative floor; full reserve >=3.25 CPU "
            "and >=14 wall per execution, adapting to whole observed pilot price. Cap includes controls, zero retries, no restart. "
            "Soft 300 CPU or 1380 wall, watchdog 320/1480. Stop at invalid reconstruction, keep partial cases. No incomplete efficacy claims.")
    return plan,audit,rows
