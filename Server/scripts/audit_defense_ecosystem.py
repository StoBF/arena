"""Predeclared factorial sample; never select seeds by observed outcomes."""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from scripts.audit_defense_matrix import fixture

OUT=Path(__file__).resolve().parents[2]/"artifacts"/"chain-defense-audit"
ROLES=("STRIKER","VANGUARD","SUPPORT")
KEYS="ordinary_hits misses dodges normal_blocks perfect_blocks parry_opportunities parry_attempts parry_successes parry_failures guard_breaks knockdowns counters punish_opportunities punish_attempts punish_hits".split()

class AuditKernel(CombatV2SimulationKernel):
    def __init__(self):
        super().__init__(max_ticks=800)
        self.counts=Counter();self.groups=defaultdict(lambda:defaultdict(Counter));self.guard_ticks=0;self.alive_ticks=0;self.streak=0;self.longest_streak=0;self.last_damage=0;self.longest_gap=0;self.damage_events=0;self.parry_cost=0
    def _process_tick(self,c):
        before=len(c.events)
        self.guard_ticks+=sum(a.hp>0 and a.guard_active for a in c.combatants_by_id.values())
        self.alive_ticks+=sum(a.hp>0 for a in c.combatants_by_id.values())
        super()._process_tick(c)
        for e in c.events[before:]:
            k=e.event_type.value;p=e.payload
            if k=="STAMINA_SPENT" and p.get("reason")=="parry":self.parry_cost+=p.get("amount",0)
            if k=="DAMAGE" and p.get("amount",0)>0:
                self.damage_events+=1;self.longest_gap=max(self.longest_gap,c.current_tick-self.last_damage);self.last_damage=c.current_tick
            key={"PARRY_START":"parry_attempts","PARRY":"parry_successes","PARRY_FAILED":"parry_failures","GUARD_BREAK":"guard_breaks","KNOCKDOWN":"knockdowns","COUNTER_ATTACK":"counters"}.get(k)
            if k=="ATTACK" and p.get("attack_type")=="basic":
                key={"hit":"ordinary_hits","miss":"misses","dodge":"dodges","block":"normal_blocks","perfect_block":"perfect_blocks"}.get(p.get("outcome"))
            if not key:continue
            self.counts[key]+=1
            defensive=key in {"dodges","normal_blocks","perfect_blocks","parry_successes"}
            if key in {"ordinary_hits","misses","dodges","normal_blocks","perfect_blocks","parry_successes"}:
                self.streak=self.streak+1 if defensive else 0;self.longest_streak=max(self.longest_streak,self.streak)
            sid=p.get("source_id",e.actor_combatant_id) if k=="PARRY" else e.actor_combatant_id
            tid=p.get("target_id",e.target_ids[0] if e.target_ids else sid)
            if k in {"PARRY_START","PARRY_FAILED"}:sid,tid=tid,sid
            source=c.combatants_by_id.get(sid);target=c.combatants_by_id.get(tid)
            if source and target:
                dimensions={"variant":p.get("attack_variant",source.last_basic_attack_variant or "unknown"),"attacker_archetype":source.snapshot.primary_role,"defender_archetype":target.snapshot.primary_role,"agility_band":str(target.snapshot.agility_base),"stamina_band":"low" if target.stamina/max(1,target.snapshot.stamina_base)<.35 else "mid" if target.stamina/max(1,target.snapshot.stamina_base)<.65 else "high"}
                for name,value in dimensions.items():self.groups[name][value][key]+=1

def main():
    OUT.mkdir(exist_ok=True)
    files=list(Path("app/services/combat_v2").glob("*.py"))
    (OUT/"baseline-hashes.json").write_text(json.dumps({str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in files},indent=2))
    rows=[]
    for ai,ar in enumerate(ROLES):
      for di,dr in enumerate(ROLES):
       for band,(agility,stamina) in enumerate(((10,60),(30,120),(50,180))):
        for seed in range(2):
         name=f"roles-{ai}{di}-band-{band}-seed-{seed}"
         state=fixture("fast_vs_fast","ecosystem-"+name)
         actors=[a.model_copy(update={"primary_role":role,"max_hp":300,"starting_hp":300,"attack_power":24,"agility_base":agility,"vision_base":20,"stamina_base":stamina,"starting_stamina":stamina,"evasion":60,"basic_attack_interval_ticks":8}) for a,role in zip(state.participants,(ar,dr))]
         state=state.model_copy(update={"participants":actors})
         k=AuditKernel();r=k.run_battle(state,enable_decision_trace=True)
         trace=r.decision_trace.to_dict()["rows"]
         for reason,flag,key in (("parry_decision","parry_available","parry_opportunities"),("recovery_response","punish_window_available","punish_opportunities")):
          unique=set()
          for row in trace:
           p=row.get("raw_payload") or {}
           if row.get("reason")==reason and p.get(flag):unique.add((row["actor"],row.get("target"),p.get("attack_seq",p.get("target_recovery_until_tick"))))
          k.counts[key]=len(unique)
         k.counts["punish_attempts"]=sum(row.get("reason")=="recovery_response" and (row.get("raw_payload") or {}).get("chosen_action")=="punish_attack" for row in trace)
         k.counts["punish_hits"]=sum(row.get("reason")=="punish_resolved" and (row.get("raw_payload") or {}).get("punish_success",False) for row in trace)
         row=dict(name=name,ticks=r.total_ticks,end_reason=r.end_reason,counts={key:k.counts[key] for key in KEYS},groups={n:dict(g) for n,g in k.groups.items()},guard_ticks=k.guard_ticks,alive_ticks=k.alive_ticks,parry_cost=k.parry_cost,damage_events=k.damage_events,longest_no_damage_exchange=max(k.longest_gap,r.total_ticks-k.last_damage),consecutive_defensive_resolutions=k.longest_streak)
         rows.append(row)
         data=r.model_dump(mode="json",exclude={"decision_trace"});data.update(initial_state=state.model_dump(mode="json"),decision_trace=r.decision_trace.to_dict())
         (OUT/(name+".json")).write_text(json.dumps(data))
         (OUT/"matrix.json").write_text(json.dumps(rows,indent=2))
         print(name,r.total_ticks,dict(k.counts),flush=True)
    counts=Counter();groups=defaultdict(lambda:defaultdict(Counter))
    for row in rows:
     counts.update(row["counts"])
     for n,g in row["groups"].items():
      for v,c in g.items():groups[n][v].update(c)
    resolved=sum(counts[k] for k in ("ordinary_hits","misses","dodges","normal_blocks","perfect_blocks","parry_successes"))
    assert resolved>=500,resolved
    summary=dict(battles=len(rows),resolved_melee_attacks=resolved,counts=dict(counts),groups={n:dict(g) for n,g in groups.items()},defensive_action_rate=sum(counts[k] for k in ("dodges","normal_blocks","perfect_blocks","parry_successes"))/resolved,consecutive_defensive_resolutions=max(r["consecutive_defensive_resolutions"] for r in rows),longest_no_damage_exchange=max(r["longest_no_damage_exchange"] for r in rows),average_damage_events_per_100_ticks=sum(100*r["damage_events"]/r["ticks"] for r in rows)/len(rows),average_guard_uptime=sum(r["guard_ticks"]/max(1,r["alive_ticks"]) for r in rows)/len(rows),average_parry_stamina_cost_per_battle=sum(r["parry_cost"] for r in rows)/len(rows),average_posture_breaks_per_battle=counts["guard_breaks"]/len(rows))
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary),flush=True)

if __name__=="__main__":main()
