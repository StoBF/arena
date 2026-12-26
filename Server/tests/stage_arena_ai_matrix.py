"""Fixed detached comparisons only. No jobs, settlement, DB, or training.

Run a suite (smoke, matrix, holdout) under the shared Arena heavy workload lock.
Every row binds the same immutable snapshot for both controllers. Public
commitments and confirmations remain distinct. No advantage is inferred solely
from the presence of a tactic label.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import sys
import time
from uuid import NAMESPACE_URL, uuid5

SERVER = Path(__file__).resolve().parents[1]
OUT = SERVER.parent / "artifacts/arena_playable_ai-20261221-01"
if __name__ == "__main__":
    sys.path.insert(0,str(SERVER))
    os.environ.update(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://offline@127.0.0.1:1/disabled_test",
        JWT_SECRET_KEY=secrets.token_hex(32), REDIS_URL="", ARENA_TRAINING_ENABLED="false",
        ARENA_LEARNED_DODGE_ENABLED="false", RUN_ALEMBIC_ON_STARTUP="false")

from app.services.arena_policy import _binding
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel, default_max_ticks_for_initial_state
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder, MODE_ARENA_IDS, _traversal_capabilities
from app.services.combat_v2.anatomy_policy import ZONES
from app.services.combat_v2.effect_runtime import can_basic_attack, current_basic_attack_range_cm, can_move
from app.services.combat_v2.guard_runtime import can_guard
from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost
from app.schemas.combat_v2_replay import InitialBattleState
from tests.stage3_3_stats import roots, BASE, TIERS


def digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
        allow_nan=False, separators=(",",":")).encode()).hexdigest()


def fixture(case="duel-even", seed=41000, *, tight=False):
    team = case.startswith("team")
    mirror = "mirror" in case
    mode = "five_v_five" if team else "one_v_one"
    builder = CombatSnapshotBuilder(None, arena_id=MODE_ARENA_IDS[mode])
    actors = []
    ids = {"a":[], "b":[]}
    count = 5 if team else 1
    roles = ("VANGUARD","SUPPORT","STRIKER","VANGUARD","STRIKER")
    for side in ("a","b"):
        original_a = (side == "a") != mirror
        sign = -1 if side == "a" else 1
        for slot in range(count):
            hid = (101 if original_a else 201) + slot
            stats = dict(TIERS["higher"] if "unequal" in case and not original_a else BASE)
            role = roles[slot] if team else "VANGUARD"
            if "unseen" in case:
                hid += 900
                stats.update(health=96+slot, stamina=99-2*slot, vision=12, agility=12-slot)
                role = roles[(slot+1)%count] if team else "STRIKER"
            if team:
                stats.update(speed=stats["speed"] - slot, defense=stats["defense"] + slot)
            raw,_ = roots(hid,stats,role=role)
            pose = builder._assign_spawn(mode,team_id=side,slot_index=slot,team_size=count)
            x,z = pose.x_cm,pose.z_cm
            if tight:
                x,z = sign*60,(slot-2)*165 if team else 0
            elif "obstacle" in case:
                x,z = (-520,-360) if original_a else (40,-360)
            elif "exposed" in case:
                x,z = sign * (110 if slot in (0,1) else 240), (slot-2)*135
                if slot==1 and original_a:
                    x=sign*30
                    raw["starting_hp"]=raw["max_hp"]//2
            elif "broken" in case and original_a:
                x,z = sign*(80+slot*80), (slot-2)*155
                if slot==0:
                    raw["starting_hp"]=12
            if original_a and "exhausted" in case:
                raw["starting_stamina"]=7
            if original_a and "injured" in case:
                raw["injuries"]={"RIGHT_ARM":"MODERATE"}
                raw["zone_trauma"]["RIGHT_ARM"]=52.0
            protect = (team and role in ("SUPPORT","VANGUARD")) or ("order-defense" in case and original_a)
            raw.update(team_id=side, combatant_id=f"{side}-{slot}-hero-{hid}", slot_index=slot,
                       spawn_x_cm=x, spawn_z_cm=z, spawn_facing_deg=0 if sign<0 else 180,
                       order_stance="defense" if protect else "attack", order_primary_action="basic_attack")
            snap=CombatantSnapshot.model_validate(raw)
            actors.append(snap)
            ids[side].append(snap.user_id)
    k=dict(mode=mode, room_id=seed, arena_id=builder.arena_id, arena_checksum=builder.arena_checksum,
        arena_version=builder.arena_version, tick_rate=10, sim_version=builder.sim_version,
        team_directives={"a":{},"b":{}}, participants=actors,
        required_capabilities=_traversal_capabilities(builder.arena_id,mode))
    checksum=builder._generate_snapshot_checksum(**k)
    # Pair across policy arms, order-only changes, and side mirrors. The
    # fixture's exogenous seed remains fixed; this is not admission to a room.
    return InitialBattleState(**k,team_a_user_ids=ids['a'],team_b_user_ids=ids['b'],
            battle_uuid=str(uuid5(NAMESPACE_URL,f"arena-matrix-{seed}")),snapshot_checksum=checksum,
            seed_fingerprint=hashlib.sha256(f"arena-seed-{seed}".encode()).hexdigest(),
            anatomy_version=2,zone_order=list(ZONES),schema_version=2,replay_schema_version=2,
            event_schema_version=2,checkpoint_schema_version=2)


def kind(e):
    return getattr(e.event_type,"value",e.event_type)


def run(initial, active=True, trace=False, limit=None):
    k=CombatV2SimulationKernel(max_ticks=limit or default_max_ticks_for_initial_state(initial))
    if active:
        k.arena_policy=_binding(initial,initial.mode)
    return k.run_battle(initial,enable_decision_trace=trace)


def replay_document(initial,result):
    """Call the same initial/final checkpoint and manifest builders as publication."""
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    from app.services.combat_v2.replay_versioning import evaluate_manifest_compatibility
    prep=CombatV2RoomBridge(None)._build_prepared_manifest(initial)
    writer=CombatV2SimulationPersistenceService(None)
    cps=writer._build_checkpoints(initial_state=initial,simulation_result=result)
    manifest=writer._build_completed_manifest(prepared_manifest=prep,simulation_result=result,
                                             checkpoints=cps).model_dump(mode="json")
    compat=evaluate_manifest_compatibility(manifest)
    assert compat.ok and cps[-1].tick==result.total_ticks and cps[-1].seq_after==len(result.events)
    return dict(room_id=initial.room_id, battle_uuid=initial.battle_uuid,
                manifest=manifest,compatibility=compat.as_dict(),
                events=[e.model_dump(mode="json") for e in result.events],
                checkpoints=[cp.model_dump(mode="json") for cp in cps])


def public_demo(initial,result,path):
    document=replay_document(initial,result)
    raw=json.dumps(document,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
    assert not any(token in raw for token in (b'"duel_learning"', b'"profile_pin"', b'"signed_key"', b'"private_inputs"'))
    with path.open('xb') as f:f.write(raw)
    return dict(path=path.name,sha256=hashlib.sha256(raw).hexdigest(),
                scope="detached, authentic kernel run; never persisted or submitted for settlement",
                checkpoint_indices=[(cp["tick"],cp["seq_after"]) for cp in document["checkpoints"]])


def report(initial, active, *, export=None, replay=False):
    import psutil
    from app.services.combat_v2.observation import CombatObservation
    start=time.monotonic()
    cpu=time.process_time()
    k=CombatV2SimulationKernel(max_ticks=default_max_ticks_for_initial_state(initial))
    if active:k.arena_policy=_binding(initial,initial.mode)
    k.observation=CombatObservation()
    data={s.combatant_id:Counter() for s in initial.participants}
    stats={s.combatant_id:dict(role=s.primary_role,hid=s.hero_id,stance=s.order_stance,team=s.team_id) for s in initial.participants}
    stalled=Counter()
    opportunities=set()
    original=k._process_tick
    def watch(ctx):
        positions={cid:(a.position_x_cm,a.position_z_cm) for cid,a in ctx.combatants_by_id.items()}
        original(ctx)
        for cid,actor in ctx.combatants_by_id.items():
            t=ctx.combatants_by_id.get(actor.current_target_id)
            if (t is None or t.hp<=0 or actor.hp<=0 or actor.is_downed or not can_move(actor,ctx.current_tick)
                 or actor.guard_active or actor.attack_phase!="idle" or actor.current_cast_skill_id
                 or actor.active_traversal is not None or actor.parry_target_id is not None):
                stalled[cid]=0
                continue
            if (positions[cid]==(actor.position_x_cm, actor.position_z_cm) and
                k._distance_cm(actor,t)>current_basic_attack_range_cm(actor)):
                stalled[cid]+=1
                data[cid]["max_stuck"]=max(stalled[cid],data[cid]["max_stuck"])
            else:stalled[cid]=0
    k._process_tick=watch
    legal=set()
    select=k._resolve_target
    def available(context,combatant,desired_target_id):
        chosen=select(context,combatant,desired_target_id)
        actor,tick=combatant,context.current_tick
        if tick>=actor.next_basic_attack_tick and can_basic_attack(actor,tick):
            from app.services.combat_v2.attack_variant_runtime import preview_basic_attack_variant
            for other in sorted(context.perception_runtime.seen_this_tick(actor,tick)):
                enemy=context.combatants_by_id[other]
                if enemy.hp<=0 or not k._basic_attack_ready_in_hard_range(context=context,attacker=actor,target=enemy):
                    continue
                cost=basic_attack_stamina_cost(preview_basic_attack_variant(
                    context=context,attacker=actor,target=enemy).variant)
                if actor.stamina>=cost:
                    legal.add((tick,actor.snapshot.combatant_id))
                    break
        return chosen
    k._resolve_target=available
    original_ready=k._resolve_basic_attack
    readiness=Counter()
    def ready(context,attacker,target,**kwargs):
        ctx,actor=context,attacker
        if not kwargs.get("chain_variant") and ctx.current_tick>=actor.next_basic_attack_tick and can_basic_attack(actor,ctx.current_tick):
            if k._basic_attack_ready_in_hard_range(context=ctx,attacker=actor,target=target):
                opportunities.add((ctx.current_tick,actor.snapshot.combatant_id))
                readiness[(ctx.current_tick,actor.snapshot.combatant_id)]=(
                    actor.stamina,actor.next_basic_attack_tick,actor.attack_recovery_until_tick,
                    sorted(actor.visible_target_ids),target.snapshot.combatant_id)
        return original_ready(ctx,actor,target,**kwargs)
    k._resolve_basic_attack=ready
    try:
        result=k.run_battle(initial)
    finally:
        del k._process_tick,k._resolve_basic_attack,k._resolve_target
    for tick,cid in opportunities:data[cid]["ready_basic_proposals"]+=1
    for tick,cid in legal:data[cid]["ordinary_ready_contacts"]+=1
    simulation_cpu=time.process_time()-cpu
    simulation_wall=time.monotonic()-start
    past={}
    contacts={}
    incoming={}
    examples=[]
    phases=Counter()
    protected={}
    locks={}
    for e in result.events:
        ev=kind(e)
        p=e.payload
        actor=e.actor_combatant_id
        target=e.target_ids[0] if e.target_ids else None
        reason=p.get("arena_tactic",{}).get("reason")
        phases[ev]+=1
        if ev=='TARGET_SPOTTED':contacts.setdefault('seen',e.tick)
        if actor not in data:continue
        row=data[actor]
        if ev=='ATTACK_START' and p.get('attack_type')=='basic':
            row['starts']+=1
            if p.get("authorized_chain_transition"):row["chain"]+=1
            contacts.setdefault("first_swing",e.tick)
            row['bad_reach']+=int(p['distance_to_target']>p['basic_attack_range_cm'])
            last=incoming.get(target)
            if last:
                attacked,at,prior=last
                if actor!=attacked and stats.get(attacked,{}).get('team')==stats[actor]['team'] and e.tick-at<=14:
                    row["aid_start"]+=1
                    protected[actor]=(target,attacked,prior,e.seq)
            incoming[actor]=target,p['active_tick'],e.seq
            proposal=readiness.get((e.tick,actor))
            if not p.get('authorized_chain_transition'):
                assert proposal and target in proposal[3] and target==proposal[4]
                assert proposal[0]>=p['stamina_spent_this_tick'] and e.tick>=max(proposal[1:3])
            assert abs(p['stamina_before_action']-p['stamina_after_action']-p['stamina_spent_this_tick'])<1e-5
            assert p['active_tick']==e.tick+p['startup_ticks']
            locks[actor]=(target,p["active_tick"],e.seq)
        if ev=="ATTACK" and p.get("attack_type")=="basic":
            assert locks[actor][:2]==(target,e.tick)
            row['completed']+=1
            if p.get("damage",0)>0:
                row['damage']+=p["damage"]
                contacts.setdefault("damage",e.tick)
                if reason=="screen_ally":row["screen_damage"]+=p["damage"]
                if actor in protected and protected[actor][0]==target:
                    row['aided_damage']+=p['damage']
            protected.pop(actor,None)
        if ev=='ATTACK_CANCELLED':
            row['cancelled']+=1
            protected.pop(actor,None)
        if ev=='STAMINA_SPENT':
            row['sta']+=p['amount']
            if p['reason']=='dodge_attempt':row['dodge_attempts']+=1
        if ev=='TARGET_LOCKED':
            if p.get('previous_target_id') and target!=p['previous_target_id'] and p['previous_target_id'] not in past:
                row['switches']+=1
        if ev in ('DEATH','DIED'):past[actor]=e.tick
        if ev in ('BLOCK','PERFECT_BLOCK') and target in data:data[target]['blocks']+=1
        if ev=='PARRY':row['parries']+=1
        if ev=='GUARD_ENTER':row['guard_attempts']+=1
        if ev=='PARRY_START':row['parry_attempts']+=1
        if ev=='DECISION_BLOCKED':
            row['blocked']+=1
            if (e.tick,actor) in legal:
                row['avoidable_blocked']+=1
        if ev=='ATTACK_START' and p.get('attack_type')=='counter':row['counters']+=1
        if ev in ('PARRY','PERFECT_BLOCK','BLOCK','PARRY_START','GUARD_ENTER','ATTACK_START','ATTACK','ATTACK_CANCELLED','TARGET_LOCKED','DEATH') or (ev=="MOVE" and reason):
            examples.append([e.tick,e.seq,ev,actor,target,reason,p.get('damage'),p.get('outcome'),p.get('attack_variant'),
                p.get('active_tick'),p.get('stamina_spent_this_tick'),p.get('arena_tactic',{}).get('attack_seq'),
                p.get('arena_tactic',{}).get('ally_id'),p.get('incoming_damage'),p.get('final_damage')])
    body=result.model_dump(mode='json',exclude={'decision_trace'})
    obs=k.observation.export()
    for r in obs["records"]:
        act=(r.get("outcome") or {}).get("credited_to")
        if act=="active_dodge":data[r["view"]["actor"]]["confirmed_dodge"]+=1
    extra={}
    if export is not None:
        extra["replay"]=public_demo(initial,result,export)
    if replay:
        # The real kernel is rerun from its immutable snapshot, exactly as
        # on worker takeover. The validator does not read decisions from this file.
        retraced=run(initial,active=active,trace=True)
        other=retraced.model_dump(mode="json",exclude={"decision_trace"})
        assert digest(body)==digest(other)
        extra["repeat_trace_enabled"]=dict(cpu=time.process_time()-cpu-simulation_cpu,
            events=len(retraced.events),ticks=retraced.total_ticks,digest=digest(other),equal=True)
    total=Counter()
    for c in data.values():total.update(c)
    total['max_stuck']=max(c['max_stuck'] for c in data.values())
    assert total["bad_reach"]==0 and total["completed"]+total["cancelled"]<=total["starts"]
    total["unresolved_end"]=total["starts"]-total["completed"]-total["cancelled"]
    return dict(cpu=simulation_cpu,wall=simulation_wall,peak=psutil.Process().memory_info().peak_wset,
          totals=dict(total),**extra,
          observation_truncated=obs["truncated"],duration_s=result.total_ticks/initial.tick_rate,
          digest=digest(body),winner=result.winner_team,end=result.end_reason,events=len(result.events),ticks=result.total_ticks,
          contacts=contacts,actors=stats,counts=data,cues=examples,by_event=phases)


def main():
    import msvcrt
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("suite",choices=["smoke","matrix","holdout"])
    parser.add_argument("--label",default="r1")
    parser.add_argument("--case",default=None)
    parser.add_argument("--duels-only",action="store_true")
    parser.add_argument("--teams-only",action="store_true")
    parser.add_argument("--export",action="store_true")
    parser.add_argument("--repeat",action="store_true")
    parser.add_argument("--batch",action="store_true",help="All scheduled cases in the chosen mode")
    a=parser.parse_args()
    plan=json.loads((OUT/"agent-a-plan.json").read_bytes())
    with (OUT/".heavy.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        todo=[(name,*v) for name,cases in plan["scenarios"].items() if a.batch or name==a.suite for v in cases]
        for group,case,seed in todo:
            if a.case and a.case!=case:continue
            if a.duels_only and not case.startswith('duel'):continue
            if a.teams_only and not case.startswith('team'):continue
            dest=OUT/f"a-{group}-{case}-{a.label}.json"
            if dest.exists():raise RuntimeError("Preserve earlier evidence")
            initial=fixture(case,seed)
            header=dict(scenario=case,seed=seed,identity=initial.battle_uuid,
                   snapshots=initial.model_dump(mode='json'),policy=_binding(initial,initial.mode),
                   columns="tick seq event actor target reason damage outcome variant due cost reference ally incoming final".split())
            for key,enabled in (('legacy',False),('selected',True)):
                export=OUT/f"offline-{case}-{key}-{a.label}.json" if a.export and case in ("duel-even","team-exposed") else None
                arm=header[key]=report(initial,enabled,export=export,replay=a.repeat and group=="smoke" and case in ("duel-even","team-exposed"))
                counts=arm["totals"]
                print(case,key,arm["winner"],arm["ticks"],arm["events"],round(arm["cpu"],2),dict(counts),flush=True)
            with dest.open('x',encoding='utf8') as out:json.dump(header,out,separators=(',',':'),ensure_ascii=False)
if __name__=="__main__":main()
