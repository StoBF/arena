"""Data only. Reconstruct prior inputs and seal a new, unfiltered schedule without playing any turns."""
import hashlib
import json
from pathlib import Path
import re

from tests.stage34c_study import ROOT, SERVER, LOCK, LIMITS, A, B, entry, encode, read, now
from tests.stage34c_census import census, unrelated
from tests.stage34c_verify import verify as recount_c

C = ROOT / "artifacts/stage3_4c-20261220-1229"
VERSION = "own_cadence_legal_fallback_v1"
ARMS = ("ordinary", "contact", "reserve", "earliest", "readiness")
C_PIN = "4feb10aa74bd48efb8522214c5637b7db4d16199731a1ae55df67cf0d87e173c"
HISTORY = ("room-4-0", "room-5-1", "fresh-1-0")
OLD_SHORT = ("control:043", "untouched:020", "untouched:011")


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def digest(x):
    return hashlib.sha256(encode(x)).hexdigest()


def original():
    assert sha(C / "changes.json") == C_PIN
    changes = read(C/"changes.json")
    files = changes["added_artifacts"]
    own = (C/"changes.json").relative_to(ROOT).as_posix()
    self_pin = files[own]
    files[own] = None
    assert hashlib.sha256(json.dumps(changes, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest() == self_pin
    for name,h in {**files, **changes["added_offline"]}.items():
        if h:
            assert sha(ROOT/name) == h
    ev = read(C/"learning_evidence.json")
    v = read(C/"verification.json")
    plan = ev["protocol"]
    assert ev["protocol_sha256"] == digest(plan) == v["protocol_sha256"]
    assert digest(ev["census"]) == plan["census_sha256"]
    assert ev["census"] == census()
    assert recount_c(ev) == v["independent"]
    for spec, raw in zip(plan["cases"],ev["cases"],strict=True):
        assert spec["id"] == raw["id"] and digest(spec["initial"]) == spec["input"] == raw["input"]
        assert spec["initial"]["battle_uuid"] == raw["battle"]
        assert spec["initial"]["seed_fingerprint"] == raw["seed"]
    for key,h in plan["sources"].items():
        if sha(ROOT/key) != h:
            assert [h,sha(ROOT/key)] == changes["initial_to_final_helpers"][key]
    previous = read(B/"protocol.json")["sources"]
    drift = {path:[h,sha(ROOT/path)] for path,h in previous.items() if h!=sha(ROOT/path)}
    # Current launcher work has independent ownership. Never roll back edits
    # or accept changes to combat on the basis of an old SCC manifest.
    assert all(unrelated(path) for path in drift)
    return ev, dict(c_files={name:sha(ROOT/name) for name in files},c_protocol=digest(plan),
        c_inputs=len(plan["cases"]), c_ledger=v["independent"]["checked"],c_prior=plan["prior"],
        c_helper_revisions=changes["initial_to_final_helpers"],b_prior_unrelated=drift,
        c_launcher_drift_at_its_freeze=plan["prior_drift"])


def sources():
    protected = set(read(B/"protocol.json")["sources"]) | set(read(C/"changes.json")["added_offline"])
    protected.update(str(p.relative_to(ROOT).as_posix()) for p in (SERVER/"tests").glob("*stage3_4d*.py"))
    protected.update(("ARENA_SERVER_ONE_LUNCHER/COMPATIBILITY_FILES.json","Server/docs/runtime_contract_snapshot.md"))
    return {path:sha(ROOT/path) for path in sorted(protected)}


def previous_seeds(ev):
    def scan(v):
        if isinstance(v,dict):
            for k,x in v.items():
                if k in ("seed","seed_fingerprint") and isinstance(x,str):
                    yield x[:16]
                elif isinstance(x,(list,dict)):
                    yield from scan(x)
        elif isinstance(v,list):
            for row in v:
                yield from scan(row)
    inputs = [ev["protocol"]["cases"], ev["census"]["duels"],read(B/"protocol.json")]
    inputs.extend(read(A/f) for f in ("dose-protocol.json","strike-plan.json","stats-protocol.json","protocol.json"))
    for rel in ("stage3_2-20261219-1954/exchange-protocol.json","stage3-20261219/learning-evaluation-1/result.json"):
        inputs.append(read(A.parent/rel))
    inputs.extend(read(p) for p in (A.parent/"stage3_1-20261219-1805/experiment-lessons").glob("*/pairs.json"))
    return {x for obj in inputs for x in scan(obj) if re.fullmatch("[0-9a-f]{16}",x)}


def fighter(hid, role, speed, agility, vision, start, level=1):
    from tests.stage3_3_stats import roots, BASE
    from app.services.combat_v2.runtime_models import CombatantSnapshot
    root = dict(BASE,speed=speed,agility=agility,vision=vision)
    hero,_ = roots(hid,root,quality=level,role=role)
    assert 0 < start <= hero["stamina_base"] == hero["starting_stamina"]
    return CombatantSnapshot.model_validate({**hero,"starting_stamina":start}).model_dump(mode="json")


def paired(left, right, room, side, gap):
    """As in the existing stats probe, use legal contact spawns for mechanics only.
    Derive checksum, seed AND UUID from the actual participants after geometry changes.
    """
    from tests.stage3_2_exchange import ordinary
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
    from app.services.combat_v2.runtime_models import CombatantSnapshot
    initial = ordinary(left,right,dict(room=room,side=side))
    if gap is None:
        return initial
    fields=initial.model_dump(mode="python")
    for j,p in enumerate(fields["participants"]):
        p.update(spawn_x_cm=gap*j-gap//2,spawn_z_cm=0,spawn_facing_deg=180*j)
    people=[CombatantSnapshot.model_validate(p) for p in fields["participants"]]
    builder=CombatSnapshotBuilder(None,arena_id="signal_ring_v1")
    opts={k:fields[k] for k in ("mode","room_id","arena_id","arena_checksum","arena_version",
                               "tick_rate","sim_version","team_directives","required_capabilities")}
    checksum=builder._generate_snapshot_checksum(participants=people,**opts)
    seed=builder._generate_seed_fingerprint(room_id=room,snapshot_checksum=checksum,sim_version=builder.sim_version)
    uid=builder._generate_battle_uuid(room_id=room,snapshot_checksum=checksum,seed_fingerprint=seed)
    return InitialBattleState.model_validate(dict(fields,snapshot_checksum=checksum,seed_fingerprint=seed,battle_uuid=uid))


def ids(prefix, index):
    return 1_740_000_000 + 10000*prefix + index


def prospective(prefix, n):
    # The fresh grid has distinct immutable projections and no opening stratifier.
    roles=("SUPPORT","VANGUARD","STRIKER")
    learners=[fighter(ids(prefix,i),roles[i%3],8+3*(i%5),12+(i*5)%9,10+i%6,100) for i in range(n)]
    opponents=[fighter(ids(prefix,500+i),roles[(i+1)%3],10+(i*7)%17,10+(i*3)%11,11+i%5,100) for i in range(n)]
    return learners, opponents


def make_specs(ev):
    from tests.stage3_2_exchange import ordinary
    out=[]
    def add(initial,name,group,side,kind="short",**kw):
        item=entry(initial,name,group,side,**kw)
        item["kind"]=kind
        me,enemy=sorted(initial.participants,key=lambda a:a.team_id!=side)
        item.update(learner=me.hero_id,opponent=enemy.hero_id,initiative=[me.initiative,enemy.initiative])
        out.append(item)

    from app.schemas.combat_v2_replay import InitialBattleState
    for key in OLD_SHORT:
        spec,=[r for r in ev["protocol"]["cases"] if r["id"]==key]
        raw,=[r for r in ev["cases"] if r["id"]==key]
        add(InitialBattleState.model_validate(spec["initial"]),key,"inspected_short",spec["side"],
            proof={k:raw["arms"]["00"][k] for k in ("events","terminal","rng")})

    # Ex ante cadence grids, not a filter on an actual attack or on an AI decision.
    # Eight tapes per student, rotating enemies within each four-profile block.
    profiles=[("SUPPORT",9,16,12),("VANGUARD",11,15,12),("SUPPORT",13,18,14),("VANGUARD",9,12,10)]
    enemies=[("STRIKER",15,11,12),("STRIKER",14,12,11),("VANGUARD",35,14,12),("STRIKER",19,17,11)]
    for k in range(8):
        for i in range(16):
            variant=i%4
            left=profiles[variant]
            block=i//4
            j=(i+4*k)%16
            right=enemies[variant] if j//4 != 3 else ("VANGUARD",9,12,10)
            # Repeated templates are deliberate; an ID alone is not independent evidence.
            a=fighter(ids(1,i),*left,(100,21,100,24)[block],level=1+block%2)
            b=fighter(ids(1,500+j),*right,100,level=1+j//4)
            side="ab"[(k+i)%2]
            ix=16*k+i
            add(paired(a,b,3404000+ix,side,120+(k*3+variant)%11),f"grid:{ix:03}","mechanics",side)
    for group, prefix, n, rounds in (("fresh",2,12,8),("full_pilot",3,6,1)):
        me,op=prospective(prefix,n)
        for k in range(rounds):
            for i,a in enumerate(me):
                j=(i+k)%n
                ix=k*n+i
                side="ab"[(i+k)%2]
                add(paired(a,op[j],3404000+prefix*1000+ix,side,None),f"{group}:{ix:03}",group,side,
                    kind="short" if group=="fresh" else "full")
    old_roster=A.parent/"stage3_2-20261219-1954/development-heroes.json"
    assert sha(old_roster)==read(A/"strike-plan.json")["rosters"]["archived"]
    for key in HISTORY:
        sample,=[x for x in ev["census"]["duels"] if x["id"]==key]
        roster=read(A/"roster.json" if key.startswith("fresh-") else old_roster)
        spec=sample["spec"]
        init=ordinary(roster[spec["student"]],roster[spec["opponent"]],spec)
        add(init,key,"inspected_full",spec["side"],kind="full",
            proof={k:sample[k] for k in ("events","terminal","rng")})
        assert all(out[-1][k]==sample[k] for k in ("input","battle","seed","snapshot"))
    new=[x for x in out if not x.get("proof")]
    used=previous_seeds(ev)
    assert not used.intersection(x["seed"] for x in new)
    for key in ("seed","input","battle","id"):
        assert len({x[key] for x in out})==len(out)
    assert len(new)==230
    return out,dict(distinct_old=len(used),sha256=digest(sorted(used)),new=len(new),overlap=[])


def freeze_data():
    from tests import stage3_4d_history as history, stage3_4d_parry as parry
    ev, prior = original()
    audit=history.collect()
    # Only after the historical, data-only review: construct unopened initial states.
    from tests.stage3_4d_arms import COLUMNS
    specs,seeds=make_specs(ev)
    plan=dict(version=VERSION,frozen=now(),lock=LOCK,additional_lock=r"Local\ARENA_QA_benchmark_exclusive",
        limits=LIMITS,prior=prior,history_sha256=digest(audit),
        source_sha256=sources(),seeds=seeds,cases=specs,parry=parry.plan(),columns=COLUMNS,arms=ARMS,
        rules="one_v_one / pvp_legacy_r1_5 / 0062_dodge_lesson. Flags off. Private fresh kernel per materialized trajectory.",
        enrollment="Inspected: 3 known short cases and conditional 3 historical full witnesses, kept separate. "
            "Mechanics: 16 x 8, fixed projected cadence/resource blocks, range 120..130. Fresh: 12 x 8 opponent shifts, "
            "natural spawns and full resources; full pilot 6 separate pairs. Roles/profiles and sides are fixed before simulation. "
            "Automatic seed + UUID derived by builder after snapshot, no roll, opening, success or impending attack screen.",
        units="Ticks at 10 Hz. seq numbers local to the individual branch. A case is one immutable pair. aliases is a map to a materialized arm. "
            "attack_pairs contains [local control seq, local treatment seq, match status]; null means unmatched. "
            "divergence values are [index,left,right] in that channel or null if identical. payments.seq is the incoming strike, charge the paid event. "
            "Focal ledger rows are indexed by the ordinary incoming seq. HP loss excludes overkill; scores use event damage.",
        predictor="At legal t=T-1 only: most recent self ATTACK_START basic strictly before t (chains and recovery responses count; counters don't) "
            "+ effective interval announced by that start <= t. Unknown start/interval: unknown risk, do not pay early. "
            "Previous tick's kernel deadline is diagnostic only. No pending result, future attack, seed or identity as predictor input.",
        behavior="ordinary: no extra request. contact: legal T. reserve: legal T and >=24 STA. earliest: legal t. "
            "readiness: legal t iff predicted risk. Both early arms fall back to legal T if unpaid; one debit per threat. "
            "Use the real ledger, no suppression. Reuse an arm only when every reachable native choice is identical.",
        order="Two archived parry checks first, then all short cases. Within case ordinary/contact/reserve/earliest/readiness. "
            "Additional plain, RNG boundary and restored ordinary controls for the first of each group. "
            "Full pilot only on a strict new short rescue by readiness and a positive score vs contact through the matched exchange. "
            "If full pilot runs OR an early payment changes a matched own start or costs own HP damage in the short exchange, "
            "check all 3 inspected duels for harm if >=18 full slots remain. No selection within either roster. "
            "At full-batch admission require remaining soft CPU and wall >= 4 and 16 seconds respectively per worst-case execution.",
        horizon="Short 48 ticks [0,47], full to terminal or 1200. Focal cumulative exchange through T+12 inclusive capped at last observed tick, "
            "retain shorter follow-up and label censoring. Short time limits not wins or stalls. Never extend a record.",
        attribution="All ordinary early offers, not just first. A cadence closure requires a resolved incoming attack and unavailable T because of own startup at t. "
            "Match source,target,type (basic including chain or counter),variant,start,due uniquely across ordinary/contact/treatment; same pre-t prefix, actors, RNG, eligibility, "
            "same hit key and roll, both controls lose HP, contact opportunity lost, active legal early paid DODGE in window. "
            "Report own focal attack separately. No direct credit after path divergence. Keep unmatched cases, failed activation, empty and censored paths.",
        estimand="Raw outgoing minus incoming damage minus .02 per all active-dodge STA; no balance bonus. Compare readiness-contact first, then "
            "ordinary, reserve, earliest. Whole-case paired effects including zero; exchange rows nested, do not pool with cases.",
        uncertainty="Per group two-way independent cluster bootstrap, 2500 draws using Python Random(34042026), resample learner and opponent, "
            "product weights on original rooms, discard empty resamples, 2.5 and 97.5 empirical percentiles. Leave out each learner. "
            "Descriptive only for constructed and repeated profiles; not an efficacy or promotion test.",
        gates=read(A/"dose-protocol.json")["thresholds"],
        decision="No personal learning unless repeatable material safe gains over simple comparators and heterogeneous choices demonstrable before action. "
            "Minimums and safety as in 3.3; at least 8 examples and 2 verified benefits per personal cell remain necessary, never sufficient. "
            "No new dodge sweep if signal accurate but benefit absent, too sparse or outweighed by offense.",
        cost="10 parry + 227*5 short + 3*3 controls = 1154 max short. Estimate ~310 short via identical maps in sparse data, ~0.2 CPU s each; "
            "reserve up to 36 full incl 3 controls, ~4 CPU s each. Worst-case resource stop takes precedence over counts. "
            "Full batch admission needs projected remaining cost. 3.4C: 205 short + 26 full cost 115.41 CPU s. No guaranteed completion.",
        stopping="Single process and exclusive mutex. Reserve executions before entry and flush progress. No retries. Soft stop 300 CPU or 1390 wall, "
            "watchdog 320 CPU/1480 wall, hard budget 330/1500 incl cleanup. Reject incomplete pairs for efficacy, retain for accounting. "
            "Never change order, input or thresholds after freeze.")
    return audit,plan
