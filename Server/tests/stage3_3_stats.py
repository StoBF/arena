"""Offline-only two-participant projection and root-input experiments, version 3.3/2.

No account, SQL client, publisher, player action, choice override or training owner.
Archived natural inputs are replayed elsewhere. Mechanics have their own identities,
fixed exogenous noise tapes, validated arena footprints and no admission route.
"""
from __future__ import annotations

from collections import Counter
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
from statistics import mean, median
import sys
import time
from types import SimpleNamespace as NS
from uuid import NAMESPACE_URL, uuid5

SERVER = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(SERVER))
    os.environ.update(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://offline@127.0.0.1:1/disabled_test",
        JWT_SECRET_KEY=secrets.token_hex(32), REDIS_URL="", ARENA_TRAINING_ENABLED="false",
        ARENA_LEARNED_DODGE_ENABLED="false", RUN_ALEMBIC_ON_STARTUP="false")

from app.core.generation_config import ROLE_STAT_SCORING, ROLE_SKILL_SCORING, ROLE_COEFF_SCORING, SECONDARY_ROLE_MIN_RATIO
from app.core.item_stat_map import ITEM_BONUS_STAT_MAP
from app.services.combat_v2 import defense_config as defense, stamina_runtime as stamina
from app.services.combat_v2.dodge_policy import digest
from app.services.combat_v2.hero_combat_input import PRIMARY_KEYS, PVP_LEGACY
from app.services.combat_v2.hero_profile import preview_snapshot, primary_stats
from app.services.combat_v2.stat_formulas import compute_hit_chance, compute_effective_mitigation_pct
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.services.item_eligibility import require_equippable_instance
from app.schemas.combat_v2_replay import InitialBattleState
from tests.stage3_2_exchange import ordinary

VERSION = "stats_roots_1v1_v3_3_rev2"
PRIOR = SERVER.parent / "artifacts/stage3_2-20261219-1954"
DERIVED = ("max_hp", "starting_hp", "starting_stamina", "accuracy", "evasion", "critical_chance_pct",
           "critical_resistance_pct", "armor_efficiency", "trauma_resistance_pct", "recovery_speed",
           "initiative", "vision_range_cm", "attack_power", "move_speed_cm_per_tick",
           "basic_attack_range_cm", "basic_attack_interval_ticks", "preferred_range_cm", "occupancy_radius_cm")
PRIMARY = dict(zip(PRIMARY_KEYS, ("HLT", "STA", "DEF", "VIS", "SPD", "AGI", "LCK", "WIL")))
BASE = dict(health=100, stamina=100, defense=10, vision=10, speed=14, agility=9, luck=5, willpower=5)
TIERS = {"equal":BASE, "lower":dict(zip(PRIMARY_KEYS,(84,80,6,6,8,7,3,4))),
         "higher":dict(zip(PRIMARY_KEYS,(124,118,14,14,15,14,7,9)))}
# Alter only one root relative to the stated reference. Tiers are separately marked.
CASES = {
    "equal":{}, "spd":{"speed":15}, "agi":{"agility":10}, "vis":{"vision":11},
    "sta":{"stamina":108}, "hlt":{"health":110}, "def":{"defense":12}, "quality":{"Q":2},
    "weapon":{"gear":"weapon"}, "weapon_agi":{"gear":"weapon_agi"},
    "agi_weapon":{"agility":10,"gear":"weapon_agi"}, "matched":{"gear":"weapon_agi","paired":True},
    "helmet_sta":{"gear":"helmet_sta"}, "helmet_def":{"gear":"helmet_def"},
    "role":{"role":"VANGUARD"}, "distance129":{"gap":129}, "distance131":{"gap":131},
}
REFERENCE = {"weapon_agi":"weapon","agi_weapon":"agi","matched":"weapon_agi"}
GEAR = {"weapon":("weapon",{}),"weapon_agi":("weapon",{"bonus_agility":1}),
        "helmet_sta":("helmet",{"bonus_strength":5,"bonus_endurance":3}),
        "helmet_def":("helmet",{"bonus_defense":2})}


def read(p):
    return json.loads(p.read_bytes())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write(p, value):
    body = json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
    if p.exists():
        if p.read_bytes()!=body:
            raise RuntimeError(f"Existing measurement would change: {p.name}")
    else:
        with p.open('xb') as f:
            f.write(body)
    return sha(p)


def role_evidence(raw, meta):
    """Use the generation columns, not recommendations based on post-gear values."""
    pure = {r:round(sum(raw[k+"_base"]*w for k,w in weights.items()),2)
            for r,weights in ROLE_STAT_SCORING.items()}
    assert not raw["skills"] and not raw["equipment_bonus"] or (
        not raw["skills"] and not any(raw["equipment_bonus"].values()))
    assert pure == meta["attribute_score"]
    scores=meta["role_score"]
    keys=list(ROLE_STAT_SCORING)
    rank=sorted(keys,key=lambda role:-scores[role])
    second=rank[1] if scores[rank[1]]>=scores[rank[0]]*SECONDARY_ROLE_MIN_RATIO else None
    assert (rank[0],second)==(raw['primary_role'],raw.get('secondary_role'))
    projected={r:round(pure[r]+20*sum(w*raw["passive_modifiers"][k]
                     for k,w in ROLE_COEFF_SCORING.get(r,{}).items()),2) for r in keys}
    return dict(hero_id=raw["hero_id"],alias=meta["alias"],enrollment=meta["enrollment"],base=pure,
        attribute_winner=max(keys,key=pure.__getitem__),skill_score=0,coeff_part={r:round(scores[r]-pure[r],2) for r in keys},
        recomputed_from_snapshot=projected,max_rounding_difference=max(abs(projected[r]-scores[r]) for r in keys),
        score=scores,ordered_roles=rank,assigned=[rank[0],second],tie=scores[rank[0]]==scores[rank[1]],
        Q=meta["Q"],source=meta["quality_source"])


def roots(hid, stats, quality=1, role="SUPPORT", gear=None):
    """No mutation after projection. The fixture mimics the service's loaded ORM relationships."""
    items=[]
    desc=[]
    if gear:
        slot,bonuses=GEAR[gear]
        item=NS(id=500+list(GEAR).index(gear),type="weapon" if slot=="weapon" else "helmet",
            slot_type=slot,combat_metadata={},**{k:bonuses.get(k,0) for k in ITEM_BONUS_STAT_MAP})
        inst=NS(template_item_id=item.id,stack_qty=1)
        require_equippable_instance(item,inst,slot)
        items.append(NS(slot=slot,item=item,item_instance_id=800+hid))
        desc.append(dict(template=item.id,slot=slot,bonus=bonuses))
    hero=NS(id=hid,owner_id=hid,name=f"Control-{hid}",stats=NS(**stats),primary_role=role,secondary_role=None,
        hero_generation_level=quality,max_hp_override=None,equipment_items=items,skills=[],tags=[],perks=[])
    snap=preview_snapshot(hero,PVP_LEGACY).model_dump(mode="json")
    meta=dict(hero_id=hid,alias=f"C{hid}",database=None,owner_epoch=None,Q=quality,quality_source="fixture_root_not_earned",
              generation_version=None,layers=None,layer_count=None,stats=stats,current_hp=snap['starting_hp'],
              battle_xp=0,mastery=0,samples=0,policy_revision=0,prior_lessons=0,equipped=desc,perks=[],skills=[])
    return snap,meta


def fighters(case):
    values=CASES.get(case,{})
    stats={k:values.get(k,v) for k,v in BASE.items()}
    left=roots(601, stats, values.get("Q",1), values.get("role","SUPPORT"), values.get("gear"))
    right=roots(602,TIERS.get(case,BASE),gear=values.get("gear") if values.get("paired") else None)
    return left,right


def project(case, side, tape, lane):
    """Controls keep exogenous RNG identity fixed; never rewrite a published job or event."""
    (a,ma),(b,mb)=fighters(case)
    # Ordinary room geometry; targeted controls use the same arena with contact spawns.
    generated=ordinary(a,b,dict(room=tape["room"],side=side))
    fields=generated.model_dump(mode="python")
    if lane=="mechanical":
        gap=CASES[case].get("gap",130)
        for i,p in enumerate(fields["participants"]):
            p.update(spawn_x_cm=-(gap//2) if i==0 else gap-gap//2,spawn_z_cm=0,spawn_facing_deg=180*i)
    from app.services.combat_v2.runtime_models import CombatantSnapshot
    participants=[CombatantSnapshot.model_validate(p) for p in fields["participants"]]
    keys=("mode","room_id","arena_id","arena_checksum","arena_version","tick_rate","sim_version","team_directives","required_capabilities")
    config={k:fields[k] for k in keys}
    fields.update(snapshot_checksum=CombatSnapshotBuilder(None,arena_id="signal_ring_v1")._generate_snapshot_checksum(
                  participants=participants,**config),seed_fingerprint=tape["seed"],battle_uuid=tape["battle"])
    state=InitialBattleState.model_validate(fields)
    assert state.mode=="one_v_one" and state.combat_profile is None
    return state,{601:ma,602:mb}


def actor_card(snapshot, opponent, meta, ctx):
    p=primary_stats(snapshot)
    totals={k:r["effective"] for k,r in p.items()}
    generation=snapshot.initiative-3*totals["speed"]-2*totals["agility"]-totals["vision"]
    assert generation==meta["Q"] and snapshot.hero_id==meta["hero_id"]
    assert snapshot.max_hp==totals["health"]+2*totals["defense"]+3*totals["willpower"]+5*generation
    assert snapshot.starting_hp==snapshot.max_hp and snapshot.starting_stamina==snapshot.stamina_base
    runtime=ctx.combatants_by_id[snapshot.combatant_id]
    first={k:getattr(runtime,k,None) for k in ("attack_phase","attack_recovery_until_tick","next_basic_attack_tick",
                 "dodge_until_tick","dodge_cooldown_until_tick","guard_lockout_until_tick","guard_active",
                 "parry_recovery_until_tick","stamina_regen_blocked_until_tick")}
    timing=max(1,min(3,3-(snapshot.agility_base+snapshot.equipment_bonus.get("agility",0)+
                     snapshot.perk_bonus.get("agility",0)+snapshot.vision_base)//20))
    return dict(alias=meta["alias"],hero_id=snapshot.hero_id,owner_epoch=meta["owner_epoch"],database=meta["database"],
        participant=snapshot.combatant_id,opponent=opponent.combatant_id,side=snapshot.team_id,
        spawn_cm_deg=[snapshot.spawn_x_cm,snapshot.spawn_z_cm,snapshot.spawn_facing_deg],
        role=[snapshot.primary_role,snapshot.secondary_role],
        stats={PRIMARY[k]:r for k,r in p.items()},intellect=None,
        derived={k:getattr(snapshot,k) for k in DERIVED},
        HP=[runtime.hp,snapshot.max_hp],STA=[runtime.stamina,stamina.stamina_max(runtime)],
        Q=generation,quality_source=meta["quality_source"],generation_version=meta["generation_version"],
        layer_count=meta["layer_count"],successful_layers=meta.get("successful_layers"),earned_level=None,
        battle_xp=meta["battle_xp"],mastery=meta["mastery"],prior_lessons=meta["prior_lessons"],
        samples=meta["samples"],policy_revision=meta["policy_revision"],equipment=meta["equipped"],
        armor=[x for x in meta["equipped"] if x["slot"]!="weapon"],
        weapon=next((x for x in meta["equipped"] if x["slot"]=="weapon"),None),
        skills=meta["skills"],perks=meta["perks"],injuries=dict(snapshot.injuries),
        passive_modifiers=dict(snapshot.passive_modifiers),tags=list(snapshot.tag_codes),active_effects_at_spawn=[],
        order={k:getattr(snapshot,k) for k in ("order_stance","order_primary_action","order_primary_target",
                  "order_fallback_rule","order_reactive_trigger","team_directive")},
        locks_at_spawn=first,delay=timing,initial_order_index=ctx.ordered_combatant_ids.index(snapshot.combatant_id),
        hit_if_unmodified=compute_hit_chance(snapshot,opponent),
        mitigation_if_unmodified=compute_effective_mitigation_pct(target_snapshot=snapshot))


def diff(a,b):
    return {k:b[k]-a[k] for k in a if type(a[k]) in (int,float) and type(b[k]) in (int,float)}


def numeric(card):
    return {**card["derived"],**{k:card[k] for k in ("Q","delay","initial_order_index",
            "hit_if_unmodified","mitigation_if_unmodified")},
            **{k+"_"+axis:value for k,values in card["stats"].items() for axis,value in values.items()},
            "max_sta":card["STA"][1]}


def pair(state, student, meta, cohort, label):
    actors=state.participants
    assert len(actors)==2 and len({p.hero_id for p in actors})==2
    actor=next(p for p in actors if p.hero_id==student)
    other=next(p for p in actors if p.hero_id!=student)
    ctx=SimulationContext.from_initial_state(state)
    a=actor_card(actor,other,meta[actor.hero_id],ctx)
    b=actor_card(other,actor,meta[other.hero_id],ctx)
    return dict(cohort=cohort,case=label,input=digest(state.model_dump(mode="json")),snapshot=state.snapshot_checksum,
        battle=state.battle_uuid,room=state.room_id,seed=state.seed_fingerprint,rules=PVP_LEGACY,tick_rate=state.tick_rate,
        distance_cm=math.hypot(actor.spawn_x_cm-other.spawn_x_cm,actor.spawn_z_cm-other.spawn_z_cm),
        initiative_order=ctx.ordered_combatant_ids,student=a,opponent=b,opponent_minus_student=diff(numeric(a),numeric(b)))


def tables(path, cohort):
    archived=cohort=="stage3.2"
    source=PRIOR/"development-heroes.json" if archived else path/"roster.json"
    snaps=read(source)
    metadata=read(path/("archived-meta.json" if archived else "roster-meta.json"))
    assert len(snaps)==len(metadata)==12
    actors={row['hero_id']:row for row in metadata}
    roles=[]
    for a,m in zip(snaps,metadata,strict=True):
        assert digest(a)==m["snapshot_digest"]
        assert sum(l['success'] for l in m['layers'])==m['Q']
        roles.append(role_evidence(a,m))
    group="dose" if cohort=="dose" else "natural"
    base=32000000 if archived else 333000 if group=="dose" else 3320000
    pairs=[]
    for i in range(3 if group=="dose" else 6):
        for j in (0,1):
            o=9+(i+j)%3 if group=="dose" else 6+(i+j)%6
            label=f"room-{i}-{j}"
            spec=dict(room=base+2*i+j,side="ab"[j])
            initial=ordinary(snaps[i],snaps[o],spec)
            row=pair(initial,snaps[i]["hero_id"],actors,cohort,label)
            row.update(student_index=i,opponent_index=o)
            if archived:
                receipt=read(PRIOR/"exchange-raw"/(label+"-ordinary.json"))
                assert row["input"]==receipt["input"] and row["battle"]==receipt["battle"]
                row["baseline"]=receipt["totals"]
            pairs.append(row)
    result=dict(roles=roles,metadata=metadata,pairs=pairs,
        roster_sha256=sha(source),higher_Q=sum(v["opponent_minus_student"]["Q"]<0 for v in pairs),
        equal_Q=sum(v["opponent_minus_student"]["Q"]==0 for v in pairs),
        lower_Q=sum(v["opponent_minus_student"]["Q"]>0 for v in pairs),
        higher_Q_and_HP=sum(v["opponent_minus_student"]["Q"]<0 and
                            v["opponent_minus_student"]["max_hp"]<0 for v in pairs),
        student_higher_accuracy=sum(v["opponent_minus_student"]["accuracy"]<0 for v in pairs),
        primary_roles=dict(Counter(r['assigned'][0] for r in roles)),secondary_roles=dict(Counter(str(r['assigned'][1]) for r in roles)),
        attribute_winners=dict(Counter(r["attribute_winner"] for r in roles)))
    if archived:
        assert result["attribute_winners"]["VANGUARD"]==10
        assert [x['Q'] for x in roles]==[4,1,1,2,2,2,1,1,1,2,1,1]
        assert [result[k] for k in ("higher_Q","equal_Q","lower_Q","higher_Q_and_HP","student_higher_accuracy")]==[7,4,1,7,11]
        assert all(r["assigned"]==["SUPPORT","VANGUARD"] for r in roles)
    return result


def trial_plan():
    cases=[]
    for lane, names, horizon, room in [("mechanical", CASES, 48, 3340000),
                                       ("tier", TIERS, None, 3341000)]:
        for i in range(2):
            # Two tapes; the same tape number is shared across sides.
            seed=digest([VERSION,lane,i])[:16]
            tape=dict(room=room+i,seed=seed,battle=str(uuid5(NAMESPACE_URL,VERSION+"-"+seed)))
            for side in "ab":
                for case in names:
                    key=f"{lane}-{i}-{side}-{case}"
                    cases.append(dict(lane=lane,case=case,side=side,index=i,run=key,tape=tape,horizon=horizon,
                                      reference=REFERENCE.get(case,"equal")))
    return cases


def prepare(path):
    # No simulation. Compute all inputs and expectations before the first tick.
    plan=read(path/"protocol.json")
    assert plan["schema"]=="0062_dodge_lesson"
    pairs={key:tables(path,key) for key in ("stage3.2","stage3.3","dose")}
    trials=trial_plan()
    frozen={}
    for spec in trials:
        state,meta=project(spec["case"],spec["side"],spec["tape"],spec["lane"])
        row=pair(state,601,meta,spec["lane"],spec["run"])
        spec["input"]=row["input"]
        frozen[spec["run"]]=row
        a,b=row["student"],row["opponent"]
        if spec["case"] in ("equal","matched"):
            assert a["derived"]==b["derived"]
            assert a["initial_order_index"]==int(spec["side"]=="b")
        if spec["case"]=="equal":
            assert a["delay"]==3 and a["derived"]["basic_attack_interval_ticks"]==18
        if spec["case"]=="spd":
            assert a["delay"]==3 and a["derived"]["basic_attack_interval_ticks"]==17
        if spec["case"] in ("agi","agi_weapon","weapon_agi"):
            assert a["delay"]==2
        if spec["case"]=="helmet_sta":
            assert a["STA"]==[100,100] and a["derived"]["attack_power"]==11
        if spec["case"]=="sta":
            assert a["STA"]==[108,108] and a["derived"]["attack_power"]==11
        if "gap" in CASES.get(spec["case"],{}):
            assert row["distance_cm"]==CASES[spec["case"]]["gap"]
    v=dict(version=VERSION,frozen=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        roots=BASE,tiers=TIERS,gear=GEAR,variants=CASES,trials=trials,
        budget=dict(cpu_s=180,wall_s=750,calls=len(trials),slots=1),
        populations={k:digest(x) for k,x in pairs.items()},
        methods="Controlled, non-signable InitialBattleState. Ordinal, side, input, participant and cohort identify a branch. Same tape (seed and UUID) for root comparisons, same proper snapshot checksum builder. Opposite sides have different team-scoped IDs and roll keys. No simulator state or contact roll changed. Natural pairs use fully generated seed and room via production snapshot builder.",
        tests="First clone and boundary controls; then 48 real kernel ticks and distinct full fights for tiers. No early choice, no observer-based policy. Same gear percentages, full HP and innate STA, no earned progress. Lower/higher are predefined multi-root stress tests, not a weighted strength parameter. Q-only is projection sensitivity, not a generated level-up.",
        thresholds=plan["threshold"],minimum_per_condition="2 tapes × 2 sides. Descriptive paired mechanics only, not independent learner inference. No new or old tactic is fitted; dose lane owns policy attribution.",
        stop="First error or bound: keep earlier records. Never vary seeds or substitute favorable arms. Missing combinations explicitly unavailable.",
        files={str(f.relative_to(SERVER)).replace(chr(92),"/"):sha(f) for f in [
            SERVER/"app/core/derived_stats.py",SERVER/"app/core/generation_config.py",
            SERVER/"app/core/item_stat_map.py",SERVER/"app/services/hero_generation.py",
            SERVER/"tests/stage3_2_exchange.py",
            *(SERVER/"app/services/combat_v2"/(name+".py") for name in
               ("hero_profile","hero_combat_resolver","stat_formulas","simulation_context",
                "simulation_kernel","damage_resolution","guard_runtime","stamina_runtime","defense_config"))]})
    write(path/"stats-projections.json",dict(cohorts=pairs,mechanical=frozen))
    v["projection_hash"]=sha(path/"stats-projections.json")
    lock=write(path/"stats-protocol.json",v)
    with (path/"stats-protocol.sha256").open("x") as f:
        f.write(lock+"  stats-protocol.json\n")
    print("LOCK",lock,len(trials),flush=True)


def run(path):
    from tests.stage3_3_strikes import install
    plan=read(path/"stats-protocol.json")
    assert sha(path/"stats-protocol.json")==(path/"stats-protocol.sha256").read_text().split()[0]
    assert sha(path/"stats-projections.json")==plan["projection_hash"]
    assert all(sha(SERVER/k)==h for k,h in plan["files"].items())
    assert plan["trials"] and len(plan["trials"])==plan["budget"]["calls"]
    outputs=path/"stats-runs"
    outputs.mkdir(exist_ok=True)
    time0=time.time_ns()
    wall=time.perf_counter()
    cpu=time.process_time()
    count=0
    try:
        for spec in plan["trials"]:
            dest=outputs/(spec["run"]+".json")
            if dest.exists():
                raise RuntimeError("Pre-existing data in this run")
            if time.perf_counter()-wall>=plan["budget"]["wall_s"] or time.process_time()-cpu>=plan["budget"]["cpu_s"]:
                raise RuntimeError("Predeclared mechanical budget exhausted")
            state,_=project(spec["case"],spec["side"],spec["tape"],spec["lane"])
            assert digest(state.model_dump(mode="json"))==spec["input"]
            kernel=CombatV2SimulationKernel(**({"max_ticks":spec["horizon"]} if spec["horizon"] else {}))
            view=install(kernel,run=spec["run"])
            then=time.perf_counter()
            tick=time.process_time()
            sim=kernel.run_battle(state)
            data=view.export(sim)
            data.update(input=spec["input"],cpu_s=time.process_time()-tick,wall_s=time.perf_counter()-then,
                public=digest([e.model_dump(mode="json") for e in sim.events]),
                terminal=digest(sim.model_dump(mode="json",exclude={"decision_trace"})["final_combatant_states"]))
            write(dest,data)
            count+=1
            if count%10==0:
                print(count,round(time.process_time()-cpu,2),round(time.perf_counter()-wall,2),flush=True)
    finally:
        write(path/"stats-timing.json",dict(count=count,started_ns=time0,finished_ns=time.time_ns(),
            cpu_s=time.process_time()-cpu,wall_s=time.perf_counter()-wall))
    print("complete",count,flush=True)


def cli():
    path=Path(sys.argv[2]).resolve()
    assert path.parent==SERVER.parent/"artifacts" and path.name.startswith("stage3_3_v2-")
    sys.path.insert(0,str(path))
    from workload import acquire
    action=sys.argv[1]
    if action=="freeze":
        acquire("stats-freeze")
        prepare(path)
    elif action=="run":
        acquire("stats-lane")
        run(path)
    else:
        raise ValueError(action)


if __name__=="__main__":
    cli()
