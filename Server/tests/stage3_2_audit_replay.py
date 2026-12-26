"""Replay only the old decision witnesses; never fit a model or call a publisher.

Run from repository root with --source pointing at the preserved 3.1 receipts.
The output directory must be separate. No Python from the evidence is executed.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import secrets
import sys
import time
from datetime import datetime, timezone


def ordinary(hero, opponent, side, room):
    from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder, _traversal_capabilities
    from app.services.combat_v2.runtime_models import CombatantSnapshot
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.anatomy_policy import ZONES
    builder = CombatSnapshotBuilder(None, arena_id="signal_ring_v1")
    participants = []
    order = (hero, opponent) if side == "a" else (opponent, hero)
    for data, team in zip(order, ("a", "b")):
        base = CombatantSnapshot.model_validate(data)
        pos = builder._assign_spawn("one_v_one", team_id=team, slot_index=0, team_size=1)
        participants.append(base.model_copy(update=dict(team_id=team,
            combatant_id=f"{team}-0-hero-{base.hero_id}", spawn_x_cm=pos.x_cm, spawn_z_cm=pos.z_cm,
            spawn_facing_deg=pos.facing_deg)))
    args = dict(mode="one_v_one",room_id=room,arena_id=builder.arena_id,arena_checksum=builder.arena_checksum,
        arena_version=builder.arena_version,tick_rate=10,sim_version=builder.sim_version,
        team_directives={"a":{},"b":{}},participants=participants,
        required_capabilities=_traversal_capabilities(builder.arena_id,"one_v_one"))
    checksum = builder._generate_snapshot_checksum(**args)
    seed = builder._generate_seed_fingerprint(room_id=room,snapshot_checksum=checksum,sim_version=builder.sim_version)
    uid = builder._generate_battle_uuid(room_id=room,snapshot_checksum=checksum,seed_fingerprint=seed)
    return InitialBattleState(**args,team_a_user_ids=[order[0]["user_id"]],team_b_user_ids=[order[1]["user_id"]],
        battle_uuid=uid,snapshot_checksum=checksum,seed_fingerprint=seed,anatomy_version=2,zone_order=list(ZONES),
        schema_version=2,replay_schema_version=2,event_schema_version=2,checkpoint_schema_version=2)


def blockers(a, tick):
    from app.services.combat_v2.stamina_runtime import can_spend_stamina
    from app.services.combat_v2 import defense_config as rules
    # Mirror individual production predicates separately; assert agreement below.
    flags = dict(dead=a.hp<=0 or a.state=="dead" or a.is_downed,parry=a.parry_target_id is not None,
        parry_recovery=tick<a.parry_recovery_until_tick,stun=a.control_state=="stun",
        stagger=tick<a.hit_stagger_until_tick,knockdown=tick<a.knockdown_recovery_until_tick,
        guard_lock=tick<a.guard_lockout_until_tick,cast=a.current_cast_skill_id is not None,
        attack_startup=a.attack_phase=="startup",attack_active=a.attack_phase=="active",
        attack_recovery=tick<a.attack_recovery_until_tick,active_dodge=tick<a.dodge_until_tick,
        stamina=a.stamina<rules.GUARD_MIN_STAMINA,posture=a.posture_current<=0,
        active_guard=a.guard_active,cooldown=tick<a.dodge_cooldown_until_tick,
        spend_denied=not can_spend_stamina(a,rules.DODGE_ATTEMPT_COST))
    return [k for k,v in flags.items() if v]


def short(initial, arm, policy, ticks, traced):
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    from app.services.combat_v2.dodge_policy import digest
    from tests.stage3_1_trace import install_trace
    kernel=CombatV2SimulationKernel(max_ticks=ticks)
    hid=initial.participants[0].hero_id
    kernel.drill_arm=arm
    kernel.dodge_policies={hid:policy}
    if traced:
        trace=install_trace(kernel,run=initial.battle_uuid+":"+arm,hero_id=hid)
    result=kernel.run_battle(initial)
    events=[e.model_dump(mode="json") for e in result.events]
    terminal=digest([r.model_dump(mode="json") if hasattr(r,"model_dump") else r
                     for r in result.final_combatant_states])
    counts=kernel.dodge_counters[str(hid)]
    receipt=dict(event_digest=digest(events),terminal=terminal,attempts=counts["attempts"],
                 confirmed=counts["confirmed"],unknown=counts["unknown"])
    if not traced:
        return receipt
    logs=trace.export(result)
    entry,=[r for r in logs["rows"] if r["eligible"]]
    frames=[f for f in entry["frames"] if "choice" in f]
    for f in frames:
        f["prefix_sha256"]=digest(events[:f["prefix_length"]])
    return dict(measured=receipt,frames=frames,seq=entry["attack_seq"],start=entry["start"],
                outcome=entry["outcome"],rng=logs["rng"],truncated=logs["truncated"])


def natural(initial, hero_id, room, archived):
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    from app.services.combat_v2.dodge_policy import digest
    from tests.stage3_1_trace import install_trace
    kernel=CombatV2SimulationKernel()
    trace=install_trace(kernel,run=str(room)+"-baseline",hero_id=hero_id)
    signal=trace.signal
    frames={}
    def watch(**kw):
        signal(**kw)
        a,t=kw["actor"],kw["tick"]
        denied=blockers(a,t)
        assert bool(denied)==(not kw["dodge"])
        frames.setdefault(kw["attack"].seq,[]).append(dict(
            tick=t,phase=a.attack_phase,release=a.attack_recovery_until_tick,
            locks=denied,posture=a.posture_current))
    trace.signal=watch
    result=kernel.run_battle(initial)
    log=trace.export(result)
    assert log==archived["observed"],room
    assert digest([e.model_dump(mode="json") for e in result.events])==archived["record"]["event_hash"]
    assert digest([s.model_dump(mode="json") if hasattr(s,"model_dump") else s
                   for s in result.final_combatant_states])==archived["record"]["terminal"]
    return dict(room=room,baseline_equal=True,locks=frames)


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    args=argparse.ArgumentParser()
    args.add_argument("--source",type=Path,required=True)
    args.add_argument("--out",type=Path,required=True)
    opt=args.parse_args()
    src=opt.source.resolve()
    out=opt.out.resolve()
    assert src!=out and src not in out.parents
    out.mkdir(exist_ok=True,parents=True)
    get=lambda name:json.loads((src/name).read_bytes())
    # Historical diagnosis, not a new experiment: consume the complete predefined
    # set of witnesses and all 14 unmodified ordinary baselines exactly once.
    limits=dict(input_sha256=hashlib.sha256((src/"experiment-protocol.json").read_bytes()).hexdigest(),
        short="All sealed candidate actions, all observed early opportunities, all exclusions; both arms with and without trace.",
        ordinary="All 14 historical baseline rooms only, diagnostic action-lock replay; no fitting or evaluation.",
        max_short_rows=100,max_baselines=14,processes=1,wall_seconds=500,cpu_seconds=160)
    plan=out/"audit-replay-plan.json"
    if plan.exists():
        assert json.loads(plan.read_bytes())==limits
    else:
        plan.write_text(json.dumps(limits,indent=2),encoding="utf-8")
    os.environ.update(APP_ENV='testing',DATABASE_URL='postgresql+asyncpg://offline@127.0.0.1:1/disabled_test',
                      JWT_SECRET_KEY=secrets.token_hex(32))
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from app.services.combat_v2.dodge_learning import drill_initial, digest, lesson_protocol
    heroes=get("experiment-heroes.json")
    study=get("experiment-protocol.json")
    assert digest(study)==get("experiment-lock.json")["protocol"]
    assert [digest(h) for h in heroes]==study["snapshots_sha256"]
    begin=time.monotonic()
    cpu=time.process_time()
    def save(name, value):
        path=out/("audit-"+name+".json")
        if path.exists():
            assert json.loads(path.read_bytes())==value
        else:
            path.write_text(json.dumps(value,ensure_ascii=False,separators=(',',':')),encoding="utf-8")
    def check_time():
        if time.monotonic()-begin>limits["wall_seconds"] or time.process_time()-cpu>limits["cpu_seconds"]:
            raise TimeoutError("diagnostic ceiling; retain partial records")
    count=0
    for i in range(10,17):
        root=f"experiment-lessons/{i}/"
        pairs=get(root+"pairs.json")
        policy=get(root+"seal.json")["candidate"]
        plan=get(root+"curriculum.json")
        assert lesson_protocol(heroes[i])==plan
        proofs=[]
        for j,r in enumerate(pairs):
            detail=r["base"]["detail"]
            if r["split"]!="sealed" or not (r["after"]["attempts"] or not r["valid"]
                    or (detail and detail["active_tick"]-detail["opportunity_tick"]==1)):
                continue
            count+=1
            assert count<=limits["max_short_rows"]
            check_time()
            initial=drill_initial(heroes[i],plan["episodes"][j])
            assert digest(initial.model_dump(mode="json"))==r["input_digest"]
            item=dict(index=i,episode=j,input=r["input_digest"])
            ticks=8 if r["pattern"] in ("step","approach") else 6
            for key,arm,p in (("after","candidate",policy),("rule","rule_contact",None)):
                checked=short(initial,arm,p,ticks,True)
                plain=short(initial,arm,p,ticks,False)
                assert plain==checked["measured"]
                assert all(plain[k]==r[key][k] for k in ("event_digest","attempts","confirmed","unknown"))
                item[key]=checked
            proofs.append(item)
        save(f"short-{i}",proofs)
        print("short",i,len(proofs),flush=True)
    assert len(study["final"])==limits["max_baselines"]
    for spec in study["final"]:
        check_time()
        room=spec["room"]
        h=heroes[spec["hero"]]
        initial=ordinary(h,heroes[spec["opponent"]],spec["side"],room)
        old=get(f"experiment-final/{room}-baseline.json")
        assert old["record"]["snapshot"]==initial.snapshot_checksum
        data=natural(initial,h["hero_id"],room,old)
        save(f"room-{room}",data)
        print("room",room,len(data["locks"]),flush=True)
    receipt=dict(utc=datetime.now(timezone.utc).isoformat(),short_rows=count,short_runs=count*4,
                 ordinary=14,cpu=time.process_time()-cpu,wall=time.monotonic()-begin)
    save("replay-time-"+str(time.time_ns()),receipt)
    print(receipt)


if __name__=="__main__":
    main()
