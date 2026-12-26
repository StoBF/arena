"""Offline-only checks of authenticated job exports. No DB, API, worker, or re-settlement."""
import argparse
from collections import Counter
import hashlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

OUT=Path(__file__).resolve().parent
S3=OUT.parent/'stage3-20261219'
SERVER=OUT.parents[1]/'Server'
sys.path.insert(0,str(SERVER))
os.environ.update(APP_ENV='testing',DATABASE_URL='postgresql+asyncpg://offline@127.0.0.1:1/disabled_test',
                  JWT_SECRET_KEY=secrets.token_hex(32))


def load(p):
    return json.loads(p.read_bytes())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def persist(p,record):
    raw=json.dumps(record,ensure_ascii=False,allow_nan=False,indent=2).encode()
    if p.exists():
        assert json.loads(p.read_bytes())==record,"preserve distinct observations under a new --output label"
    else:
        p.write_bytes(raw)


def use_original_kernel():
    # Two maintained model files and the kernel's drill-arm allow-list were
    # upgraded. Require byte-for-byte matches to ALL historic source digests.
    import app.services.combat_v2 as combat
    original=load(OUT/'trace-kernel-hashes.json')
    for key,h in original.items():
        path=SERVER/'app'/key
        if key in ('services/combat_v2/dodge_policy.py','services/combat_v2/dodge_learning.py',
                   'services/combat_v2/simulation_kernel.py'):
            path=OUT/('trace-original-'+path.name+'.txt')
        assert sha(path)==h,key
    for name in ('dodge_policy','dodge_learning','simulation_kernel'):
        full='app.services.combat_v2.'+name
        assert full not in sys.modules
        path=OUT/('trace-original-'+name+'.py.txt')
        loader=SourceFileLoader(full,str(path))
        mod=module_from_spec(spec_from_loader(full,loader))
        sys.modules[full]=mod
        loader.exec_module(mod)
        setattr(combat,name,mod)


def verify_job(x, index, hero_id):
    from app.services.battle_execution.contract import checksum, validate_contract
    from app.services.combat_v2.dodge_policy import digest,validate_policy
    payload,body=x["payload"],x["artifact"]["body"]
    validate_contract(payload,require_current_source=False)
    assert x["artifact_checksum"]==checksum(body)
    assert x["input_checksum"]==checksum(payload)==body["input_checksum"]
    assert x["source_sha256"]==payload["source_identity"]["sha256"]==body["source_sha256"]
    sim=body["simulation_result"]
    init=payload["initial_state"]
    assert sim["battle_uuid"]==x["battle_uuid"]==init["battle_uuid"]==payload["battle_uuid"]
    assert init["room_id"]==x["room_id"] and init["mode"]=="one_v_one"
    assert x["generation"]>0 and len(init["participants"])==2 and init["snapshot_checksum"]
    assert digest(sim["events"])==x["events_sha256"]
    assert digest(sim["final_combatant_states"])==x["terminal_sha256"]
    if x["prefix"]:
        assert checksum(x["prefix"])==x["prefix_checksum"] and x["prefix"]==sim["events"][:len(x["prefix"])]
    source=next(s for s in payload["physical_sources"] if s["hero_id"]==hero_id)
    participant=next(p for p in init["participants"] if p["hero_id"]==hero_id)
    seat=payload.get("duel_learning",{}).get("actors",{}).get(str(hero_id))
    if seat:
        assert source["owner_id"]==participant["user_id"]==seat["owner"]
        assert source["owner_epoch"]==seat["epoch"]
        if seat["artifact"]:
            assert seat["revision"]>0 and validate_policy(seat["artifact"],hero_id)
    historical=x["run"]=="original"
    bounded=body.get("dodge_counters",{}).get(str(hero_id),{})
    if historical:
        old=load(OUT/'trace-kernel-hashes.json')
        assert all(payload["source_identity"]["files"][k]==h for k,h in old.items())
        duel=load(S3/f'duel-{index-1}.json')
        outer=load(S3/('live-duels-1797693907602345000.json' if index<3 else 'live-market-1797694084151523700.json'))
        replay=load(S3/f'battle-{index}.json')
        assert outer['passed'] and duel in outer['duels'] and x["origin"][0]==outer['database']
        assert duel["room"]==x["room_id"] and duel["battle"]==x["battle_uuid"]
        assert duel["generation"]==x["generation"] and duel["decision"]==bounded
        assert (duel['actor'],duel['epoch'])==(seat['owner'],seat['epoch'])
        assert duel['replay']==digest(replay) and replay["manifest"]["initial_state"]==init
        assert replay["events"]==sim["events"]
        assert seat["artifact"]==load(S3/'learning-evaluation-1/candidate.json')["candidate"]
        if index==2:
            aba=load(S3/'committed-aba-1797694823900911600.json')
            assert aba["battle"]==x["battle_uuid"] and aba["original"]==x["input_checksum"]
            assert aba["runs"][1]["events"]==checksum(sim["events"])
            assert aba["runs"][1]["terminal"]==checksum(sim["final_combatant_states"])
            assert aba["before"]==aba["after"]
    witnesses={f:bounded[f] for f in ("sample","example") if bounded.get(f)}
    return dict(identity={k:x[k] for k in ("run","job_id","room_id","battle_uuid","input_checksum",
                    "source_sha256","generation","artifact_checksum","events_sha256","terminal_sha256","prefix_checksum")},
                snapshot=init["snapshot_checksum"],participant=participant["combatant_id"],
                prefix_events=len(x["prefix"] or []),hero_id=hero_id,epoch=source["owner_epoch"],
                owner=source["owner_id"],revision=seat["revision"] if seat else 0,
                policy_checksum=seat["artifact"]["checksum"] if seat and seat["artifact"] else None,
                historical=historical,verified_public_replay=duel["replay"] if historical else None,
                original_bounded=witnesses,original_counts={k:v for k,v in bounded.items() if k not in witnesses},
                original_observation_truncated=(body.get("observation") or {}).get("truncated"),
                source_trace_count=len({w["attack_seq"] for w in witnesses.values() if w.get("start")}))


def simulate(payload,hero,run,*,traced,suppress=None,baseline=False):
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    from app.services.combat_v2.observation import CombatObservation
    from app.schemas.combat_v2_replay import InitialBattleState
    from tests.stage3_1_trace import install_trace, _rng
    from app.services.combat_v2.dodge_policy import digest
    initial=InitialBattleState.model_validate(payload['initial_state'])
    k=CombatV2SimulationKernel(max_ticks=payload['parameters']['max_ticks'])
    k.dodge_support={int(h):cells for h,cells in payload.get('duel_learning',{}).get('legacy_cells',{}).items()}
    k.dodge_policies={int(h):seat["artifact"] for h,seat in payload.get('duel_learning',{}).get('actors',{}).items()
                      if seat["artifact"] and not (baseline and int(h)==hero)}
    bounded=CombatObservation()
    k.observation=bounded
    if traced:
        trace=install_trace(k,run=run,hero_id=hero,suppress=suppress)
    else:
        # Capture state at existing entry and end boundaries, without adding any
        # decision or ledger callback. No new call to random() anywhere.
        state={}
        original=k._process_tick
        def remember(ctx):
            if not state:state["initial"]=_rng(ctx)
            original(ctx)
            state["context"]=ctx
        k._process_tick=remember
    result=k.run_battle(initial,enable_decision_trace=payload["parameters"]["enable_decision_trace"])
    raw=result.model_dump(mode="json",exclude={"decision_trace"})
    raw["decision_trace"]=None
    if traced:
        diagnostic=trace.export(result)
    else:
        state["terminal"]=_rng(state.pop("context"))
        diagnostic=dict(rng=state)
    return raw,diagnostic,k.dodge_counters,bounded.export()


def metrics(sim,participant,team):
    from app.services.combat_v2.dodge_policy import digest
    hits=[e for e in sim['events'] if e['event_type']=='DAMAGE']
    outgoing=sum(e['payload']['amount'] for e in hits if e['actor_combatant_id']==participant)
    incoming=sum(e['payload']['amount'] for e in hits if participant in e['target_ids'])
    return dict(events=len(sim["events"]),event_digest=digest(sim["events"]),
                terminal_digest=digest(sim["final_combatant_states"]),ticks=sim["total_ticks"],
                end=sim["end_reason"],win=sim["winner_team"]==team,damage_in=incoming,damage_out=outgoing)


def compare(row, control, sim, other):
    from app.services.combat_v2.dodge_policy import digest
    decision=next(x for x in row["frames"] if x.get("choice")=="dodge")
    peer=next((x for x in control["frames"] if x["tick"]==decision["tick"]),{})
    prefix=decision["prefix_length"]
    matched=all(decision[k]==peer.get(k) for k in ("state_sha256","rng_sha256","prefix_length","view"))
    before=sim["events"][:prefix]
    assert matched and before==other["events"][:prefix]
    outcome,alt=row["outcome"],control["outcome"]
    corresponding=bool(outcome and alt and outcome.get("hit_key") and
        all(outcome[k]==alt.get(k) for k in ("hit_key","hit_roll","tick")))
    assert not control["start"] or not control["start"]["policy"]
    confirmed=bool(corresponding and outcome["causal"] and alt["damage"]>0)
    return dict(attack_seq=row["attack_seq"],prefix_length=prefix,prefix_sha256=digest(before),
                prechoice_state_and_rng_equal=matched,same_contact_draw=corresponding,
                alternative=alt,alternative_choice=control["choice"],
                ambiguous=not corresponding,confirmed=confirmed,
                prevented=alt["damage"] if confirmed else 0,
                diagnosis=("unmatched_contact" if not corresponding else
                    "causal_save" if confirmed else "paid_failure" if outcome["damage"] else
                    "passive_dodge" if alt["event"]=="DODGE" else "natural_miss" if alt["event"]=="MISS"
                    else "other_nonsave"))


def execute(path,label,hero_id,index,analyse):
    from app.services.combat_v2.dodge_policy import digest
    x=load(path)
    p=x["payload"]
    body=x["artifact"]["body"]
    if hero_id is None:
        hero_id=next((int(hid) for hid,seat in p.get("duel_learning",{}).get("actors",{}).items()
                        if seat["artifact"]),p["initial_state"]["participants"][0]["hero_id"])
    valid=verify_job(x,index,hero_id)
    run=f"{x['run']}-{index}"
    plain,rng,counters,obs=simulate(p,hero_id,run,traced=False)
    armed,t,counts,obs2=simulate(p,hero_id,run,traced=True)
    assert plain==armed==body["simulation_result"]
    assert counts==counters==body.get("dodge_counters",{})
    assert obs==obs2==body["observation"]
    assert t["rng"]==rng["rng"]
    if str(hero_id) in counts:
        assert all(t["totals"][k]==counts[str(hero_id)][k] for k in ("opportunities","attempts","confirmed"))
    saved=valid["original_bounded"]
    eligible=[r for r in t["rows"] if r["eligible"]]
    attempts=[r for r in eligible if r["start"] and r["start"]["policy"]]
    for key,w in saved.items():
        row=next(r for r in eligible if r["attack_seq"]==w["attack_seq"])
        assert all(w[k]==row[k] for k in ("view","active_tick","signal_tick","decision_tick","choice","reaction_delay","source","target"))
        for k in ("start","outcome"):
            if w.get(k):assert all(row[k][n]==v for n,v in w[k].items())
    for row in attempts:
        seq=row["attack_seq"]
        alt,tr,*_=simulate(p,hero_id,run+"-without-"+str(seq),traced=True,suppress=seq)
        control=next(r for r in tr["rows"] if r["attack_seq"]==seq)
        row["paired"]=compare(row,control,armed,alt)
        row["trace_origin"]="original_sample" if any(w["attack_seq"]==seq for w in saved.values()) else "reconstructed"
    who=next(s for s in p["initial_state"]["participants"] if s["hero_id"]==hero_id)
    m=metrics(armed,t["combatant"],who["team_id"])
    if analyse:
        base1,_,_,_=simulate(p,hero_id,run+"-A",traced=False,baseline=True)
        base2,_,_,_=simulate(p,hero_id,run+"-A2",traced=False,baseline=True)
        assert base1==base2
        m=dict(A=metrics(base1,t["combatant"],who["team_id"]),B=m,
               A2=metrics(base2,t["combatant"],who["team_id"]),restored=True)
    record=dict(**valid,job_export=path.name,job_export_sha256=sha(path),original_events_and_terminal_equal=True,
        trace_on_off_identical=True,bounded_observation_equal=True,run_key=t["run"],
        rng=t["rng"],metric=m,totals=t["totals"],truncated=t["truncated"],rows=t["rows"])
    dst=OUT/f'trace-{label}-{index}.json'
    persist(dst,record)
    print(dst.name,record["totals"],flush=True)
    return {k:v for k,v in record.items() if k!="rows"}|dict(raw=dst.name,raw_sha256=sha(dst),opportunities=eligible)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("label")
    parser.add_argument("--hero",type=int)
    parser.add_argument("--aba",action="store_true")
    parser.add_argument("--current",action="store_true")
    parser.add_argument("--output")
    args=parser.parse_args()
    label=args.output or args.label+("-current" if args.current else "")
    assert re.fullmatch(r'[a-z0-9_-]+',label) and re.fullmatch(r'[a-z0-9_-]+',args.label)
    original=args.label=="original"
    if original and not args.current:
        use_original_kernel()
    paths=sorted(OUT.glob(args.label+"-job-*.json"),key=lambda p:int(p.stem.split("-")[-1]))
    assert paths and (not original or len(paths)==3)
    records=[execute(path,label,args.hero,int(path.stem.split("-")[-1]),args.aba) for path in paths]
    unique={(row["run"],row["battle"],row["target"],row["attack_seq"]):row
            for doc in records for row in doc["opportunities"]}
    assert len(unique)==sum(r["totals"]["opportunities"] for r in records)
    actual=[row for row in unique.values() if row.get("paired")]
    if original:
        assert [len(r["opportunities"]) for r in records]==[1,2,3]
        assert [r["totals"]["attempts"] for r in records]==[0,2,3]
        assert len(actual)==5 and not any(row["paired"]["confirmed"] for row in actual)
        for attack, tick, event, damage in ((302,104,"DAMAGE",7),(182,65,"DODGE",0)):
            row=next(r for r in actual if r["attack_seq"]==attack)
            assert row["start"]["tick"]==tick and row["start"]["until_exclusive"]==tick+2
            assert row["outcome"]["tick"]==tick+1 and row["outcome"]["in_window"]
            assert row["outcome"]["event"]==event and row["outcome"]["damage"]==damage
    summary=dict(mode="archived v1 model and identical kernel" if original and not args.current else "current implementation",
        authority="read-only committed inputs; diagnostic replays never settle",natural_fights=len(records),
        deduplication=["run","battle","target","attack_seq"],opportunities=len(unique),attempts=len(actual),
        saved_distinct=sum(r["source_trace_count"] for r in records),reconstructed=sum(r["trace_origin"]=="reconstructed" for r in actual),
        confirmed=sum(row["paired"]["confirmed"] for row in actual),
        ambiguous=sum(row["paired"]["ambiguous"] for row in actual),
        diagnoses=dict(Counter(row["paired"]["diagnosis"] for row in actual)),records=records)
    persist(OUT/f"attribution-{label}.json",summary)
    print({k:v for k,v in summary.items() if k!="records"},flush=True)


if __name__=="__main__":
    main()
