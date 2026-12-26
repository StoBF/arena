"""Read-only reduction for the locked paired-stat lane. No server, SQL or kernel imports."""
from __future__ import annotations

import ast
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
from statistics import median, mean
import sys

SERVER=Path(__file__).resolve().parents[1]
COHORTS=("stage3.2","stage3.3","dose")
PRIMARY=("HLT","STA","DEF","VIS","SPD","AGI","LCK","WIL")
FRAME = ["tick", "visible", "distance_cm", "remaining_to_contact", "reaction_delay",
         "sta_before_defense", "can_guard", "can_dodge", "guard_active", "parry",
         "own_phase", "own_recovery_exclusive", "own_start_seq", "control",
         "cooldown_exclusive", "decision", "active_dodge_exclusive", "defense_event_count"]
PROPOSAL = ["tick", "actor", "target", "reason", "distance_cm", "reach_cm",
            "next_basic", "phase", "until", "sta", "variant_if_chosen", "required_if_chosen",
            "start_seq_if_committed", "ordinal_in_actor_order"]
FLOW = ["seq","tick","actor","reason","delta_sta","before","after"]


def read(p):
    return json.loads(p.read_bytes())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def static(file, keys):
    wanted=set(keys.split())
    tree=ast.parse((SERVER/file).read_text(encoding="utf-8-sig"))
    constants={}
    for node in tree.body:
        if isinstance(node,(ast.Assign,ast.AnnAssign)):
            lhs=node.target if isinstance(node,ast.AnnAssign) else node.targets[0]
            if isinstance(lhs,ast.Name) and lhs.id in wanted:
                constants[lhs.id]=ast.literal_eval(node.value)
    assert set(constants)==wanted
    return constants


def constants():
    return dict(generation=static("app/core/generation_config.py",
            "BASE_STAT_RANGE GENERATION_VERSION ROLE_STAT_SCORING ROLE_SKILL_SCORING ROLE_COEFF_SCORING SECONDARY_ROLE_MIN_RATIO"),
        item_mapping=static("app/core/item_stat_map.py","ITEM_BONUS_STAT_MAP"),
        defense=static("app/services/combat_v2/defense_config.py",
            "ATTACK_STARTUP_TICKS ATTACK_RECOVERY_TICKS ATTACK_ACTIVE_TICKS GUARD_MIN_STAMINA "
            "GUARD_ENTER_COST GUARD_DRAIN_PER_TICK DODGE_ATTEMPT_COST DODGE_WINDOW_TICKS DODGE_COOLDOWN_TICKS "
            "DODGE_EVASION_MULTIPLIER"),
        stamina=static("app/services/combat_v2/stamina_runtime.py",
            "MOVE_COST_PER_100CM JAB_COST CROSS_COST HOOK_COST HEAVY_COST TIRED_LIGHT_COST COUNTER_PUNCH_COST "
            "REST_DELAY_AFTER_ATTACK_TICKS REST_DELAY_AFTER_MOVE_TICKS IDLE_REGEN_PER_TICK "
            "GUARD_REGEN_PER_TICK RETREAT_REGEN_PER_TICK"),
        cadence=static("app/services/combat_v2/stat_formulas.py",
            "ROLE_BASIC_ATTACK_BASE_INTERVAL_TICKS BASIC_ATTACK_INTERVAL_MIN_TICKS BASIC_ATTACK_INTERVAL_MAX_TICKS "
            "MOVE_SPEED_MIN_CM_PER_TICK MOVE_SPEED_MAX_CM_PER_TICK BASIC_MELEE_ATTACK_RANGE_CM"),
        chains=static("app/services/combat_v2/chain_config.py",
            "CHAIN_STAMINA_MODIFIER CHAIN_MIN_RECOVERY_TICKS MAX_CHAIN_DEPTH CHAIN_WINDOW_TICKS"),
        counters=static("app/services/combat_v2/counter_runtime.py",
            "COUNTER_RANGE_MARGIN_CM COUNTER_WINDOW_TICKS COUNTER_COOLDOWN_TICKS COUNTER_CONSUMES_BASIC_COOLDOWN"))


SOURCES={
    "generation": "app/services/hero_generation.py:_score_roles,_assign_roles,generate_hero; app/core/generation_config.py. Unfiltered initial allocation and successful generation layers before assigning roles. Attribute component + 10×family_count×family_weight + 20×coefficient×coefficient_weight; round per role to 2 decimals, descending stable sort in declared order VANGUARD, STRIKER, CONTROLLER, SUPPORT, TRANSFER. First wins ties, second requires >=60% of first. No available catalog skills here. Rounded snapshot coefficients may differ from stored coefficients; row score controls.",
    "projection": "combat_v2/hero_combat_input.py:capture_hero_combat_input → hero_combat_resolver.py:LegacyPvpProjection → app/core/derived_stats.py:compute_derived. For these complete positive inputs use effective stat columns. Missing primary role defaults to VANGUARD. Q counts successful generator layers, not a level earned by winning, XP or perk grade. The hypothetical Q-only fixture is an input control, not a claim that two independently generated heroes had equal stats.",
    "types": "HLT health, STA stamina, DEF defense, VIS vision, SPD speed, AGI agility, LCK luck, WIL willpower. HeroStats has no intellect. Item.bonus_intelligence -> WIL, bonus_strength and bonus_endurance both -> STA. No catalog abilities or perks in this cohort. Battle XP, mastery and adopted policy are not coefficients of the primary or derived arithmetic.",
    "HP": "HLT + 2 DEF + 3 WIL + 5 Q for these inputs (no override or HP perks); starts at max. STA starts and caps at base (not effective gear total) under pvp_legacy_r1_5.",
    "initiative": "3 SPD + 2 AGI + VIS + Q. simulation_context.py:from_initial_state sorts (-initiative, team_id, slot_index, combatant_id); equal initiative goes to a even when enrollment swaps. Temporal initiative effects are separate and do not rewrite this order.",
    "accuracy": "int(3 VIS + AGI + .5 LCK + .5 Q); evasion int(3 AGI + SPD + .5 LCK + .5 Q). stat_formulas.py:compute_hit_chance = clamp(.65 + (attacker accuracy − defender evasion × current multiplier)/200 + skill bonus, .10,.95), rounded 6. hit_if_unmodified ignores movement/dodge bonuses. damage_resolution.py:resolve_direct_damage computes actual attack, hit then dodge/miss bands, defense, crit and mitigation. No custom roll.",
    "mitigation": "derived armor = round(1-exp(-.005*(3 DEF+.05 HLT+.5 WIL)),4). stat_formulas.compute_effective_mitigation_pct for plain direct hit adds base DEF/(base DEF+120) to armor, cap .85; equipped defense contributes to armor, not base DEF again. Guard/parry or a miss may change or nullify damage.",
    "power": "stat_formulas.py:compute_attack_power clamp(2+floor(effective_STA/12),3,48), independent of remaining STA. Boss, skills, injuries or extra effects are not controlled roots here.",
    "motion": "round(18+1.8 SPD+.8 AGI), clamp 15..80 cm/tick. This is snapshot speed, not actual delta through collision and stance. Basic melee range 130 cm for every role. No direct weapon reach field in these projections. Counter range is 160. Test initial gaps 129/130/131, never edit runtime distance.",
    "sight": "stat_coupling.py:compute_vision_range_cm max(150,55×VIS) for vision requirements. perception_runtime.py:build_perception_profile clamps 600+35×VIS+5×AGI to 400..1800 cm with 180 cm close awareness. Physical visibility also depends on line of sight. guard_runtime.py uses AGI base+equipment+flat perk, VIS base for delay clamp(3-floor((AGI+VIS)/20),1,3) ticks. Eligibility also requires available state and priority.",
    "timing": "simulation_kernel.py:_resolve_basic_attack checks gate and next tick, spends via stamina_runtime.spend_stamina then schedules startup and sets next_basic_attack_tick = tick+max(profile_interval,startup+active+recovery). Profile interval = clamp(role_baseline - floor((effective_SPD+effective_AGI)/12),6,22). Windup and natural recovery come from defense_config by variant, not speed or recovery_speed. Chain authorization may ignore ordinary cadence. A counter has 0 startup.",
    "phase": "simulation_kernel.py:_process_tick handles perception, guard/parry, due contacts, authorized chains, recovery observations, then each actor's stamina regen and ordinary actions in initiative order. stamina_runtime.py caps restores at innate STA, delays 8 ticks after attack/skill/counter and 3 after movement. Ordinary regeneration active .9, guard .5, retreat with distance gain .2 STA/tick. recovery_speed is not this rate.",
    "stats": "Each initial actor has no prior action or cast lock. Actual action phases, STA and windups are dynamic; see frames and proposals. For canonical replays, consult the other timeline lane keyed by immutable input and participant."
}


def vector(card):
    x={**card["derived"],**{k:card[k] for k in ("Q","delay","initial_order_index","hit_if_unmodified","mitigation_if_unmodified")},
       **{k+"_"+axis:value for k,values in card["stats"].items() for axis,value in values.items()},
       "max_sta":card["STA"][1]}
    for key in PRIMARY:
        z=card["stats"][key]
        assert z["base"]+z["equipment"]+z["perks"]==z["effective"]
    h,t,d,v,s,a,l,w=(card["stats"][k]["effective"] for k in PRIMARY)
    q=card["Q"]
    assert x["initiative"]==3*s+2*a+v+q
    assert x["max_hp"]==h+2*d+3*w+5*q
    assert x["accuracy"]==int(3*v+a+.5*l+.5*q) and x["evasion"]==int(3*a+s+.5*l+.5*q)
    assert x["attack_power"]==min(48,max(3,2+t//12))
    assert x["move_speed_cm_per_tick"]==min(80,max(15,round(18+1.8*s+.8*a)))
    assert card["STA"][0]==card["STA"][1]==card["stats"]["STA"]["base"]
    assert x["basic_attack_range_cm"]==130
    assert x["vision_range_cm"]==max(150,55*v)
    x["perception_cm"]=min(1800,max(400,600+35*v+5*a))
    assert x["delay"]==min(3,max(1,3-(a+card["stats"]["VIS"]["base"])//20))
    return x


def delta(a,b):
    return {k:round(b[k]-v,7) for k,v in a.items() if isinstance(v,(int,float)) and isinstance(b[k],(int,float)) and v!=b[k]}


def actor_totals(data,card,other):
    actor=card["participant"]
    a=data["actors"][actor]
    b=data["actors"][other["participant"]]
    rows=[r for r in data["attacks"] if r["actor"]==actor]
    assert len(rows)==a["starts"] and a["damage"]==sum(r["damage"] for r in rows)
    costs=defaultdict(float)
    for _,_,cid,r,cost,_,_ in data["stamina"]:
        if cid==actor:
            costs[r]+=cost
    paid=-sum(v for v in costs.values() if v<0)
    restored=sum(v for v in costs.values() if v>0)
    assert abs(card["STA"][0]+restored-paid-a["end_sta"])<.05
    dodge=-costs.get("dodge_attempt",0)
    return dict(starts=a["starts"],basic=a["basic"],chain=a["chain"],counter=a["counter"],
        completed=a["complete"],landed=a["landed"],damaging=a["damaging"],
        outgoing=a["damage"],incoming=b["damage"],paid=round(paid,6),regen=round(restored,6),dodge=dodge,
        net_hp_after_active_sta=a["damage"]-b["damage"]-.02*dodge,
        ordinary_starts=a["basic"]-a["chain"],first_swing=a["first_swing"],first_damage=a["first_damage"],
        locks=a["locked_ticks"],available=a["available_ticks"],
        won=(int(card["side"]==data["win"]) if data["run"].startswith("tier-") else None),
        elapsed_ticks=data["ticks"],unknown=sum(r["outcome"] in ("unknown","truncated") for r in rows))


def reduce(path):
    plan=read(path/"stats-protocol.json")
    assert sha(path/"stats-protocol.json")==(path/"stats-protocol.sha256").read_text().split()[0]
    assert sha(path/"stats-projections.json")==plan["projection_hash"]
    assert all(sha(SERVER/k)==h for k,h in plan["files"].items())
    table=read(path/"stats-projections.json")
    rosters=table["cohorts"]
    assert all(digest(rosters[k])==plan["populations"][k] for k in COHORTS)
    timing=read(path/"stats-timing.json")
    assert timing["count"]==len(plan["trials"])==plan["budget"]["calls"]
    assert timing["cpu_s"]<plan["budget"]["cpu_s"] and timing["wall_s"]<plan["budget"]["wall_s"]
    for k in COHORTS:
        for comparison in rosters[k]["pairs"]:
            a,b=[vector(comparison[f]) for f in ("student","opponent")]
            comparison["opponent_minus_student"]["perception_cm"]=b["perception_cm"]-a["perception_cm"]
            for field in ("student","opponent"):
                comparison[field]["perception_cm"]=vector(comparison[field])["perception_cm"]
    runs={}
    cols=set()
    group=defaultdict(list)
    evidence={}
    for spec in plan["trials"]:
        name=spec['run']
        p=path/"stats-runs"/(name+".json")
        data=read(p)
        evidence[p.name]=sha(p)
        projection=table["mechanical"][name]
        assert spec["input"]==data["input"]==projection["input"]
        assert data["order"]==projection["initiative_order"] and data["battle"]==projection["battle"]
        assert len(data["actors"])==2 and all(len(r)==len(FLOW) for r in data["stamina"])
        assert all(len(r)==len(PROPOSAL) for r in data["proposals"])
        assert all(len(f)==len(FRAME) for r in data["attacks"] for f in r["frames"])
        assert all(r["cost"]==next(-f[4] for f in data["stamina"] if f[0]==r["charge"]) for r in data["attacks"])
        for r in data["attacks"]:cols.update(r)
        a,b=projection["student"],projection["opponent"]
        for fighter in (a,b):
            fighter["perception_cm"]=vector(fighter)["perception_cm"]
        projection['opponent_minus_student']['perception_cm']=b["perception_cm"]-a["perception_cm"]
        sa,sb=actor_totals(data,a,b),actor_totals(data,b,a)
        assert sa['outgoing']==sb['incoming'] and sa['incoming']==sb['outgoing']
        record=dict(projection=projection,student=sa,opponent=sb,log=data)
        runs[name]=record
        group[(spec["lane"],spec["case"])].append(name)
    cols=sorted(cols)
    for r in runs.values():
        trace=r["log"]
        trace["attacks"]=[[a.get(k) for k in cols] for a in trace["attacks"]]
    all_pairs={}
    for s in plan["trials"]:
        anchor=f"{s['lane']}-{s['index']}-{s['side']}-{s['reference']}"
        ref,trial=runs[anchor],runs[s["run"]]
        assert ref["projection"]["battle"]==trial["projection"]["battle"]
        assert ref["projection"]["seed"]==trial["projection"]["seed"]
        trial["reference"]=anchor
        trial["changes_from_reference"]={key:{
            "projection":delta(vector(ref["projection"][key]),vector(trial["projection"][key])),
            "outcome":delta(ref[key],trial[key])} for key in ("student","opponent")}
        trial["changes_from_reference"]["initial_gap_cm"]=trial["projection"]["distance_cm"]-ref["projection"]["distance_cm"]
    for (lane,case),names in group.items():
        assert len(names)==4
        totals=[runs[n]["student"] for n in names]
        h={k:round(mean(r[k] for r in totals),6) for k in totals[0] if all(r[k] is not None for r in totals)}
        by_side={side:[r for r in names if runs[r]["projection"]["student"]["side"]==side] for side in "ab"}
        matched={}
        for k in ("outgoing","incoming","net_hp_after_active_sta","starts","paid","elapsed_ticks"):
            differences=[runs[n]["student"][k]-runs[runs[n]["reference"]]["student"][k] for n in names]
            matched[k]=dict(deltas=differences,mean=round(mean(differences),6),
                leave_first_tape_out=mean(differences[2:]),leave_second_tape_out=mean(differences[:2]))
        all_pairs[lane+":"+case]=dict(names=names,n=len(names),tapes=2,side_runs=by_side,
            mean=h,paired=matched,wins=sum(r["won"] for r in totals) if lane=="tier" else None,
            total={k:sum(r[k] for r in totals) for k in ("starts","completed","landed","damaging","chain","outgoing","incoming")})
    return dict(schema="stage3_3_stats_paired_v2",protocol=plan,protocol_sha256=sha(path/"stats-protocol.json"),
        strata=all_pairs,rosters=rosters,experiments=runs,formulas=SOURCES,constants=constants(),
        timing=timing,evidence_sha256=evidence,
        columns=dict(attacks=cols,frames=FRAME,stamina=FLOW,proposals=PROPOSAL,
            identity="cohort/run + database or mechanical + hash of complete input + participant + hero_id + owner_epoch. IDs never shared between histories. Enrollment starts at zero.",
            attacks_join="run + actor + generic ATTACK_START seq binds charge, proposal, contact and final resolution. Null represents absent or unresolved. Cost is positive; STA ledger debits are negative.",
            actor_totals="Basic includes legal chains but not separate counter starts. Hits count direct hit resolutions, including mitigation to zero. Ratio denominator zero is null. Common mechanical horizon [0,48) truncated; no wins reported for these. Tier fights have normal terminal conditions.",
            units="HP or STA units, tick_rate=10/s, ranges and positions in cm, speed cm/tick, facing in degrees, vision/initiative/accuracy/evasion/attack power in native points. Crit/resistance in %, armor/mitigation/chance in fractions. All paired deltas are treatment minus reference, unlike opponent_minus_student.",
            clocks="First seen and first legal delay are distinct. Delay in ticks; the frames carry actual observability. Scheduled recovery may be superseded by a legal chain. The runtime snapshot has no earned hero level or intellect.",
            absent="Null means not defined, not supplied or not observed. [] empty collection. No statistics, profile or trial borrowed between learner IDs. Controlled heroes have synthetic Q and no epoch or generation history."),
        scope="Only mechanism trials simulated here. Historical, prospective and dose pair statistics have canonical ordinary inputs but no duplicate simulations; join to strike and dose lanes by hash. H1 resale and v2 rejected fixture are separate histories. No attack, learner fit or intervention introduced here.",
        limits=["Only one artificial focal learner and one matched template per tier; the two seed pairs and sides are not four independent learners. Root controls are descriptive, no population uncertainty from repeated clones.",
            "Lower and higher change a declared vector of innate opponent stats, NOT a single-root effect. Q-only is a recomputed mechanical projection, not an earned progression effect. HP and stamina are based on legitimate base inputs, never patched independently of derived dependents.",
            "No independent weapon-range or initiative override exists for the unchanged legacy projection. Equal profile and side-swapping test priority; changing SPD or Q also changes other derived values. Reach controls vary legal initial separation, not the 130 cm rule.",
            "The same tape number fixes seed and battle in controls but mirrored team/participant labels enter keyed rolls; no across-side immediate roll identity assumed. Natural pairs keep their canonical fully derived seeds.",
            "No learned policy or XP changes trial stats. Policy reversals and clustered learner/opponent outcome inference belong to dedicated charge/strike and dose arms. No approval or efficacy inferred from rows here."])


def main():
    directory=Path(sys.argv[1]).resolve()
    assert directory.parent==SERVER.parent/"artifacts" and directory.name.startswith("stage3_3_v2-")
    data=reduce(directory)
    dest=directory/"stats.json"
    raw=json.dumps(data,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
    if dest.exists():
        assert dest.read_bytes()==raw
    else:
        with dest.open("xb") as f:f.write(raw)
    print("verified",len(data["experiments"]),len(raw),sha(dest))


if __name__=="__main__":
    main()
