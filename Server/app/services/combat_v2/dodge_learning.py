"""One free, CPU-bounded introduction. No database or application callbacks.

All cohorts are fixed before observing feedback. A block starts new short
encounters; the continuation contains verified measurements, never a partial
simulation state. No holdout row participates in fitting or model selection.
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import math
from statistics import mean, stdev
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

from app.services.combat_v2.dodge_policy import (
    CAPABILITY, FEATURES, MAJOR, METHOD, RULESET, SCHEMA, VARIANTS,
    digest, validate_policy,
)
from app.services.combat_v2 import dodge_curriculum as timed
from app.services.combat_v2.dodge_curriculum import lesson_protocol

VERSION = "visible_dodge_1v1_v1"
BLOCK = 8
TRAIN, SELECT, HOLDOUT = 96, 32, 192
STAMINA_PRICE = 0.02  # provisional evaluation score only; not a wallet operation
MIN_GAIN = 0.02


def protocol():
    """Versioned curriculum. Opponent and geometry, never outcomes, vary by family."""
    cohorts = (("train", TRAIN), ("selection", SELECT), ("sealed", HOLDOUT))
    episodes = []
    for group, (cohort, count) in enumerate(cohorts):
        for i in range(count):
            seed = digest([VERSION,cohort,i])[:24]
            family = ("lateral", "reverse", "vertical")[group]
            # Include distant approaches as pre-specified negative controls,
            # and unfiltered starts to observe actual late/blocked responses.
            pattern = "outside" if i%8 == 7 else ("approach" if i%8 == 6 else "contact")
            distance = 1150 if pattern == "outside" else (
                137 + int(seed[1:3],16)%90 if pattern == "approach" else 120+int(seed[1:3],16)%11)
            episodes.append(dict(split=cohort, family=family, seed=seed, pattern=pattern, distance=distance,
                                 reverse=bool(i%2), offset=int(seed[3:5],16)%41-20))
    return dict(schema="dodge_protocol_v1",exercise=VERSION,mode="one_v_one",ruleset=RULESET,
        feature_schema=FEATURES,capability=CAPABILITY,semantic_major=MAJOR,method=METHOD,episodes=episodes,
        blocks=len(episodes)//BLOCK,block_size=BLOCK,train=TRAIN,selection=SELECT,sealed=HOLDOUT,
        min_training=12,min_opportunities=20,min_controls=12,minimum_confirmed=2,
        decision="dodge now or leave normal defense in control; visible hook/heavy due in 0-1 ticks",
        sampling="First natural jab vs hook/heavy from up to 128 public opening variants. Never condition on a hit, defense roll, damage or outcome. Also include unfiltered approaches and distant controls.",
        selection_rule="choose by paired utility on selection, conservative tie break, no further fitting",
        comparator="visible imminent heavy attack inside actual reach with a jab in reserve; preserve prior defenses",
        gain="paired damage prevented minus 0.02 HP per extra defensive STA",
        minimum_gain=MIN_GAIN,stamina_price=STAMINA_PRICE,max_extra_stamina=6,
        max_false_reactions=0,max_extra_damage=0,max_stalls=0,max_displaced_defenses=0,
        max_activation_lag_ticks=0,minimum_extra_credited_vs_each=1,
        uncertainty="paired mean and descriptive 95% normal interval across independent eligible episodes, not a population guarantee",
        rationale="A measurable reduction against both controls must pay for its stamina and create verified active avoidance, without losing a selected guard or creating false reactions. Small cohorts only justify a provisional isolated revision.",
        budget=dict(max_ticks_per_episode=8,max_arms=3,max_variants_per_start=128,
                    max_episode_runs=TRAIN*2+SELECT*3+HOLDOUT*3,max_attempts_per_block=3),
        mastery_cap=5,mastery_per_verified=1,parent_revision=0)


@lru_cache(maxsize=1)
def _protocol_digest():
    return digest(protocol())


@lru_cache(maxsize=2)
def _bot(hero_id, user_id):
    # Existing PvP resolver and ordinary primary values. The system opponent
    # never receives trainee internals, orders, rolls or evaluation labels.
    from app.services.combat_v2.hero_profile import preview_snapshot
    hero=SimpleNamespace(id=hero_id,owner_id=user_id,name="Coach",primary_role="VANGUARD",
        secondary_role=None,stats=SimpleNamespace(health=100,stamina=100,defense=10,
        vision=10,speed=10,agility=10,luck=5,willpower=5),hero_generation_level=1,
        current_hp=140,max_hp_override=None,equipment_items=[],skills=[],perks=[],tags=[])
    return preview_snapshot(hero,RULESET)


def drill_initial(snapshot, entry):
    """Private, non-publishable encounter; never allocate a room, market or job."""
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.runtime_models import CombatantSnapshot
    from app.services.combat_v2.runtime_factory import CombatRuntimeFactory
    from app.services.combat_v2.arena.arena_loader import load_arena_definition
    from app.services.combat_v2.anatomy_policy import ZONES
    from app.services.combat_v2.attack_variant_runtime import preview_basic_attack_variant

    learner = CombatantSnapshot.model_validate(snapshot)
    if learner.hero_stat_contract is not None or learner.anatomy_version != 2:
        raise ValueError("DODGE_REQUIRES_CURRENT_PVP")
    if "coach_pool" in entry:
        pool = entry["coach_pool"]
        moving = entry["pattern"] == "step"
        identity = 1_800_000_000 + pool*10 + 2*int(moving)
        bot = timed.coach(pool,moving,identity+int(learner.hero_id==identity),
                          identity+int(learner.user_id==identity))
    else:
        bot = _bot(2_000_000_000-int(learner.hero_id==2_000_000_000),
                   2_000_000_000-int(learner.user_id==2_000_000_000))
    arena = load_arena_definition("signal_ring_v1")
    gap, offset = entry["distance"],entry["offset"]
    x,z = ((0,1) if entry["family"]=="vertical" and entry["pattern"]!="outside" else (1,0))
    sign = -1 if entry["reverse"] != (entry["family"]=="reverse") else 1
    # The validation cohort has a distinct lane even when reflected.
    if entry["family"]=="reverse":
        offset+=65
    participants=[]
    for base, team, name, scale, facing in ((learner,"a","student",-(gap//2),0),(bot,"b","coach",(gap+1)//2,180)):
        participants.append(base.model_copy(update=dict(
            combatant_id=name,team_id=team,slot_index=0,
            spawn_x_cm=sign*scale*x + offset*z, spawn_z_cm=sign*scale*z + offset*x,
            spawn_facing_deg=(facing+(180 if sign<0 else 0)+90*z)%360)))
    facts=dict(mode="one_v_one", room_id=None, arena_id=arena.arena_id,arena_version=arena.arena_version,
               arena_checksum=arena.checksum, sim_version="dodge-drill-v1",tick_rate=10,
               team_a_user_ids=[learner.user_id], team_b_user_ids=[bot.user_id], team_directives={"a":{},"b":{}},
               participants=participants, anatomy_version=2,zone_order=list(ZONES), schema_version=2,
               replay_schema_version=2,event_schema_version=2,checkpoint_schema_version=2)
    version = timed.EXERCISE if "coach_pool" in entry else VERSION
    checksum = digest([version,entry,[s.model_dump(mode="json") for s in participants],arena.checksum])
    seed = entry["seed"]
    initial = InitialBattleState(**facts,snapshot_checksum=checksum,seed_fingerprint=seed[:16],
                                 battle_uuid=str(uuid5(NAMESPACE_URL,seed)))
    if entry["pattern"] not in ("contact","step"):
        return initial
    # Choose the announced timing stratum, not a successful outcome. Both
    # actors remain under the ordinary kernel; no actual variant is supplied.
    roster,_ = CombatRuntimeFactory.create_runtime_roster(initial)
    a,b = roster["student"],roster["coach"]
    for index in range(128):
        ctx = SimpleNamespace(current_tick=0,battle_uuid=str(uuid5(NAMESPACE_URL,f"{seed}:{index}")),
                              seed_fingerprint=seed[:16])
        # A faster approaching coach first moves into range. With a jab
        # at t0 the trainee can be out of recovery one tick before contact.
        opening = preview_basic_attack_variant(context=ctx,attacker=a,target=b)
        ctx.current_tick = int(entry["pattern"]=="step")
        if (opening.variant=="jab" and
                preview_basic_attack_variant(context=ctx,attacker=b,target=a).variant in VARIANTS):
            return initial.model_copy(update={"battle_uuid":ctx.battle_uuid})
    return initial  # bounded unfiltered fallback; not a synthetic missed attempt


def episode(initial, arm, policy=None, *, ticks=6, trace_cap=128, verify_pair=False):
    """Read-only real kernel. The independent ledger survives diagnostic truncation."""
    from app.services.combat_v2.observation import CombatObservation
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    kernel=CombatV2SimulationKernel(max_ticks=ticks)
    kernel.drill_arm=arm
    kernel.observation=CombatObservation(max_records=trace_cap)
    hid=initial.participants[0].hero_id
    kernel.dodge_policies={hid:policy}
    result=kernel.run_battle(initial)
    totals=kernel.dodge_counters[str(hid)]
    rows=kernel.observation.export()
    records=[r for r in rows["records"] if r["source"]=="coach"]
    sample=totals["example"] or totals["sample"]
    if verify_pair and sample and sample.get("outcome"):
        # Post-episode measurement only. Never feed rolls or arbitration
        # diagnostics to a policy or to the public client report.
        contact = result.events[sample["outcome"]["seq"]]
        sample["draw"] = digest([sample["attack_seq"],sample["source"],sample["target"],
                                 contact.tick,contact.payload.get("hit_roll")])
        sample["resolved"] = contact.payload.get("hit_roll") is not None
    count=lambda reason: sum((r["refusal"] or {}).get("reason")==reason for r in records)
    actual=[e for e in result.events if str(getattr(e.event_type,"value",e.event_type))=="STAMINA_SPENT"
            and e.actor_combatant_id=="student" and e.payload.get("reason")=="dodge_attempt"]
    return dict(eligible=totals["opportunities"],attempts=totals["attempts"],confirmed=totals["confirmed"],
        damage=sum(int(e.payload["amount"]) for e in result.events
            if str(getattr(e.event_type,"value",e.event_type))=="DAMAGE" and "student" in e.target_ids),
        stamina=sum(float(e.payload["amount"]) for e in actual),
        unknown=totals["unknown"],blocked=totals["blocked"],guarded=totals["guarded"],
        late=count("late_reaction"),insufficient_stamina=count("insufficient_stamina"),
        truncated=rows["truncated"],detail=sample, prefix=digest([
            [e.seq,e.tick,e.actor_combatant_id,e.payload.get("attack_variant")] for e in result.events
            if getattr(e.event_type,"value",e.event_type)=="ATTACK_START" and e.tick==0]),
        interrupted=sum(bool(r.get("interruption")) for r in records),
        activated=len(actual),events=len(result.events),stalled=int(result.total_ticks>ticks),
        event_digest=digest([e.model_dump(mode="json") for e in result.events]))


def paired_gain(base, treatment):
    return round(base["damage"]-treatment["damage"]-STAMINA_PRICE*(treatment["stamina"]-base["stamina"]),6)


def _fit(rows,hero_id,training_digest,shrink):
    usable=[r for r in rows if r["valid"] and r["base"]["eligible"] and r["explore"]["attempts"]]
    pooled=sum(paired_gain(r["base"],r["explore"]) for r in usable)/max(1,len(usable))
    table={}
    for variant in VARIANTS:
        values=[paired_gain(r["base"],r["explore"]) for r in usable if r["variant"]==variant]
        if values:
            table[variant]=dict(n=len(values),score=round((sum(values)+shrink*pooled)/(len(values)+shrink),6))
    policy=dict(schema=SCHEMA, hero_id=hero_id, capability=CAPABILITY,semantic_major=MAJOR,
        features=FEATURES,method=METHOD,ruleset=RULESET,training_digest=training_digest,
        protocol_digest=_protocol_digest(),parent_revision=0,parameters=table)
    policy["checksum"]=digest(policy)
    return policy


def _selection_score(rows, key):
    return sum(paired_gain(r["base"],r[key]) for r in rows if r["valid"])


def _episode_set(initial, spec, policies, *, trace_cap=128):
    verify_pair = "coach_pool" in spec
    values={name:episode(initial,arm,policy,ticks=8 if spec["pattern"] in ("step","approach") else 6,
                         trace_cap=trace_cap,verify_pair=verify_pair) for name,arm,policy in policies}
    base=values["base"]
    valid=(all(not v["unknown"] and not v["stalled"] and v["prefix"]==base["prefix"]
               and v["activated"]==v["attempts"] for v in values.values()) and base["eligible"]<=1)
    sample=base["detail"]
    if spec["pattern"]=="outside":
        # A non-threat is designed and checked, never inferred merely because
        # the trained actor prevented an attack.
        valid=valid and all(not v["eligible"] and v["prefix"]==digest([]) for v in values.values())
    if base["eligible"]:
        valid=valid and bool(sample and sample.get("outcome"))
        for v in values.values():
            if v["attempts"] and not (v["detail"] and v["detail"]["outcome"]
                    and v["detail"]["attack_seq"]==sample["attack_seq"]):
                valid=False
            if verify_pair and v["attempts"]:
                own = v["detail"] or {}
                if (not sample or not own.get("resolved") or own.get("draw") != sample.get("draw")
                        or (v["confirmed"] and not (base["damage"]>v["damage"] and
                            sample["outcome"]["event"]=="DAMAGE" and sample["outcome"]["damage"]>0))):
                    valid=False
    return dict(split=spec["split"],family=spec["family"],seed=spec["seed"],
        pattern=spec["pattern"],battle_uuid=initial.battle_uuid,input_digest=digest(initial.model_dump(mode="json")),
        valid=valid,variant=sample["view"]["variant"] if sample else None,**values)


def _aggregate(rows,arm):
    valid=[r for r in rows if r["valid"]]
    keep=[r[arm] for r in valid]
    result={k:sum(v[k] for v in keep) for k in ("eligible","attempts","confirmed","damage","stamina","late",
            "insufficient_stamina","blocked","stalled","guarded","activated","truncated")}
    result["controls"]=sum(r["pattern"]=="outside" for r in valid)
    result["false_reactions"]=sum(r[arm]["activated"] for r in valid if r["pattern"]=="outside")
    result["success_rate"]=result["confirmed"]/result["attempts"] if result["attempts"] else None
    result.update(excluded=len(rows)-len(keep),episodes=len(keep))
    return result


def _delta(rows, arm):
    values=[paired_gain(r[arm],r["after"]) for r in rows if r["valid"] and r["base"]["eligible"]]
    if not values:
        return dict(n=0,mean=None,ci95=None)
    m=mean(values)
    half=1.96*stdev(values)/math.sqrt(len(values)) if len(values)>1 else None
    return dict(n=len(values),mean=round(m,6),ci95=[round(m-half,6),round(m+half,6)] if half is not None else None)


def _report(rows,candidate,protocol):
    training=[r for r in rows if r["split"]=="train"]
    held=[r for r in rows if r["split"]=="sealed"]
    train=_aggregate(training,"base")
    base,rule,after=(_aggregate(held,k) for k in ("base","rule","after"))
    gains={k:_delta(held,k) for k in ("base","rule")}
    delivered=(train["eligible"]>=protocol["min_training"] and base["eligible"]>=protocol["min_opportunities"]
               and base["controls"]>=protocol["min_controls"])
    safe=(after["false_reactions"]==0 and after["stalled"]==0
        and after["damage"]<=min(base["damage"],rule["damage"])
        and after["stamina"]<=protocol["max_extra_stamina"]*base["eligible"]
        and not any(r["after"]["guarded"]<r["base"]["guarded"] for r in held if r["valid"]))
    improved=(after["confirmed"]>=protocol["minimum_confirmed"]
        and after["confirmed"]>max(base["confirmed"],rule["confirmed"])
        and all(g["mean"] is not None and g["mean"]>=protocol["minimum_gain"] for g in gains.values()))
    if protocol["exercise"] == timed.EXERCISE:
        improved = improved and timed.promotion(rows,gains,protocol)
    accepted=delivered and safe and improved
    reason=("insufficient_evidence" if not delivered else "regression" if not safe else
            "accepted" if accepted else "no_benefit")
    verified=sum(r["explore"]["confirmed"] for r in training if r["valid"])
    return dict(schema="dodge_report_v1",opportunities=base["eligible"],training_opportunities=train["eligible"],
        controls=base["controls"],attempts=after["attempts"],confirmed=after["confirmed"],
        false_reactions=after["false_reactions"],late=after["late"],insufficient_stamina=after["insufficient_stamina"],
        mastery=min(protocol["mastery_cap"],verified*protocol["mastery_per_verified"]) if delivered else 0,
        delivered=delivered,promoted=accepted,reason=reason,before=base,after=after,rule=rule,
        paired=gains,evidence_digest=digest(rows),policy_checksum=candidate["checksum"],protocol_digest=digest(protocol))


def run_block(snapshot,hero_id,protocol,state):
    """Deterministic block: no clock/input leakage; selection ends before sealed access."""
    v2=protocol.get("exercise")==timed.EXERCISE
    expected=digest(lesson_protocol(snapshot,protocol.get("retry",0))) if v2 else _protocol_digest()
    if type(hero_id) is not int or snapshot["hero_id"]!=hero_id or digest(protocol)!=expected:
        raise ValueError("TRAINING_BINDING_INVALID")
    binding=digest([snapshot,hero_id,expected])
    if state is None:
        state=dict(binding=binding,next_block=0,complete=False,rows=[],candidate=None,report=None)
    if state.get("binding")!=binding or state["complete"] or state["next_block"]*BLOCK!=len(state["rows"]):
        raise ValueError("TRAINING_CONTINUATION_INVALID")
    if len(state["rows"])>=len(protocol["episodes"]):
        raise ValueError("TRAINING_BLOCK_LIMIT")
    result=dict(state,rows=list(state["rows"]))
    start=result["next_block"]*BLOCK
    if start==TRAIN:
        fit_digest=digest(result["rows"])
        if v2:
            result["models"]=[timed.fit(result["rows"],hero_id,fit_digest,k,expected) for k in protocol["thresholds"]]
        else:
            result["models"]=[_fit(result["rows"],hero_id,fit_digest,k) for k in (0,8)]
    if start>=TRAIN+SELECT:
        if not validate_policy(result.get("candidate"),hero_id) or result["candidate"]["checksum"]!=result["seal"]:
            raise ValueError("TRAINING_CANDIDATE_NOT_SEALED")
    for spec in protocol["episodes"][start:start+BLOCK]:
        calls=[("base","baseline",None)]
        if spec["split"]=="train":
            calls.append(("explore","explore",None))
        elif spec["split"]=="selection":
            calls.extend([("v0","candidate",result["models"][0]),("v1","candidate",result["models"][1])])
        else:
            rule = timed.ARMS[protocol["comparator"]] if v2 else "rule"
            calls.extend([("rule",rule,None),("after","candidate",result["candidate"])])
        result["rows"].append(_episode_set(drill_initial(snapshot,spec),spec,calls))
    if len(result["rows"])==TRAIN+SELECT:
        selection=result["rows"][TRAIN:]
        scores=[_selection_score(selection,key) for key in ("v0","v1")]
        index=int(scores[1]>scores[0])
        result.update(selection_scores=scores,candidate=result.pop("models")[index],selected=index)
        result["seal"]=result["candidate"]["checksum"]
    result["next_block"]+=1
    result["complete"]=result["next_block"]==protocol["blocks"]
    if result["complete"]:
        result["report"]=_report(result["rows"],result["candidate"],protocol)
    return result
