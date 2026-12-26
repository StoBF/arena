"""Validate persisted authority, hash selections and soft-effect bounds without rerunning AI."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from app.services.combat_v2 import hit_location_config as C
ROOT=Path(__file__).resolve().parents[2]/"artifacts"
OUT=ROOT/"hit-location-validation"


def main():
    counts=Counter()
    for path in sorted(OUT.glob("*.json")):
        if not (path.name.startswith("roles-") or path.name.startswith("armor-demo-")):continue
        data=json.loads(path.read_text());state=data["initial_state"];seqs={};last_effect={};last_damage={}
        for e in data["events"]:
            p=e["payload"];kind=e["event_type"];actor=e["actor_combatant_id"];tick=e["tick"]
            if kind=="ATTACK_START" and p.get("attack_type")=="basic":seqs[actor]=e["seq"]
            if kind in {"MISS","DODGE","PARRY"}:assert "hit_zone" not in p
            if kind=="ATTACK" and "hit_zone" in p:
                variant=p["attack_variant"].removeprefix("basic_")
                key=f"{state['seed_fingerprint']}|{state['battle_uuid']}|{tick}|{actor}|{p['target_id']}|{seqs.get(actor)}|{variant}|hit_location"
                roll=int.from_bytes(hashlib.sha256(key.encode()).digest()[:8],"big")/2**64
                assert roll==p["hit_zone_roll"],(path,e["seq"])
                cutoff=roll*sum(p["hit_zone_weights"].values());zone=C.ZONES[-1]
                for z in C.ZONES:
                    cutoff-=p["hit_zone_weights"][z]
                    if cutoff<0:zone=z;break
                assert zone==p["hit_zone"]
                counts["verified_independent_hashes"]+=1
                counts["chain_contacts"]+=int(p.get("chain_depth")==2)
            if kind=="DAMAGE":last_damage[(actor,p["target_id"])]=e
            if kind=="DEBUFF_APPLIED" and p.get("localized_effect"):
                key=(p["target_id"],p["hit_zone"])
                assert tick-last_effect.get(key,-1000)>=C.LOCALIZED_COOLDOWN_TICKS
                assert p["expires_at_tick"]==tick+C.LOCALIZED_DURATION_TICKS
                assert not p.get("control_state")
                hit=last_damage[(actor,p["target_id"])]
                assert hit["tick"]==tick and hit["payload"]["outcome"]=="hit" and hit["payload"]["remaining_hp"]>0
                assert hit["payload"]["hit_zone"]==p["hit_zone"]
                last_effect[key]=tick;counts["bounded_effects"]+=1
            if kind=="HIT_REACTION" and p["applied_knockback_cm"]:
                moves=[m for m in data["events"][:e["seq"]] if m["tick"]==tick and m["event_type"]=="MOVE" and m["actor_combatant_id"]==p["target_id"] and m["payload"].get("movement_reason")=="forced_knockback"]
                assert moves and moves[-1]["payload"]["to"]==p["to_position"]
                counts["authoritative_forced_moves"]+=1
        counts["replays"]+=1
    baseline=json.loads((ROOT/"hit-location-rarity/baseline-hashes.json").read_text())
    unchanged={}
    for filename in ("stat_formulas.py","defense_config.py","parry_config.py","chain_config.py","recovery_config.py"):
        p=Path("app/services/combat_v2")/filename
        if not p.is_file():continue
        key=next(key for key in baseline if key.replace("\\","/").endswith("/"+filename))
        unchanged[filename]=hashlib.sha256(p.read_bytes()).hexdigest()==baseline[key]
        assert unchanged[filename],filename
    result=dict(**counts,violations=0,unchanged_tuning=unchanged)
    (OUT/"event-invariants.json").write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=="__main__":main()
