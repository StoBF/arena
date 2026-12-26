"""Freeze current-rule rarity measurements on the entire predeclared matrix."""
import json
from collections import Counter
from pathlib import Path
import scripts.audit_defense_ecosystem as ecosystem

OUT=Path(__file__).resolve().parents[2]/"artifacts"/"hit-location-rarity"

def main():
    if OUT.exists() and any(OUT.iterdir()):
        raise RuntimeError("Frozen pre-change audit already exists; choose a new output directory for another measurement.")
    ecosystem.OUT=OUT
    ecosystem.main()
    counts=Counter();by_case=[]
    for path in sorted(OUT.glob("roles-*.json")):
        data=json.loads(path.read_text());c=Counter();current={}
        for event in data["events"]:
            kind=event["event_type"];p=event["payload"];cid=event["actor_combatant_id"]
            if kind=="ATTACK_START":current[cid]=p
            if (kind=="ATTACK" and p.get("attack_type")=="basic") or kind=="PARRY":c["resolved_melee_attacks"]+=1
            if kind=="KNOCKDOWN":
                c["knockdowns"]+=1;c["chain_caused_knockdowns"]+=int(current.get(cid,{}).get("chain_depth")==2)
            if kind=="GUARD_BREAK":c["guard_breaks"]+=1;c["guard_break_"+p["reason"]]+=1
            if kind=="WALL_IMPACT":c["wall_impacts"]+=1
            if kind=="HIT_REACTION" and p.get("attack_variant","").removeprefix("basic_")=="heavy":
                c["heavy_hit_contacts"]+=1
                c["heavy_hit_reactions"]+=int(p["reaction"]!="none")
        for row in data["decision_trace"]["rows"]:
            p=row.get("raw_payload") or {}
            if row.get("reason")=="chain_decision" and p.get("chain_previous_outcome")=="block" and p.get("chain_window_available"):c["block_followup_opportunities"]+=1
        counts.update(c);by_case.append(dict(case=path.stem,counts=dict(c),end_reason=data["end_reason"]))
    for key in "knockdowns guard_breaks guard_break_posture_depleted guard_break_stamina_exhausted wall_impacts heavy_hit_contacts heavy_hit_reactions chain_caused_knockdowns block_followup_opportunities".split():counts.setdefault(key,0)
    result=dict(battles=len(by_case),counts=dict(counts),rates_per_1000={k:1000*counts[k]/counts["resolved_melee_attacks"] for k in ("knockdowns","guard_breaks","guard_break_posture_depleted","guard_break_stamina_exhausted")},cases=by_case,methodology="All 54 role-pair x agility/stamina-profile x seed cells; no outcome selection. Basic resolutions plus parry intercepts; counters counted separately by the underlying audit.")
    (OUT/"rarity-summary.json").write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)

if __name__=="__main__":main()
