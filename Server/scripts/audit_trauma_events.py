"""Rebuild final trauma and severity from persisted contact/event provenance."""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from scripts.audit_shadow_trauma import rows_from_replay
from app.services.combat_v2 import trauma_config as C

ROOT=Path(__file__).resolve().parents[2]
ART=ROOT/"artifacts"
OUT=ART/"trauma-validation"


def main():
    paths=sorted(OUT.glob("roles-*.json"))+sorted(OUT.glob("armor-demo-*.json"))
    assert len(paths)==62
    counts=Counter()
    groups=defaultdict(Counter)
    for path in paths:
        data=json.loads(path.read_text()); totals=defaultdict(float); injuries={}; event_totals={}
        for row in rows_from_replay(data,path.stem):
            key=(row["target"],row["zone"])
            totals[key]=round(min(C.TRAUMA_CAP,totals[key]+row["trauma_added"]),6)
            counts["independently_recomputed_contacts"]+=1
        for e in data["events"]:
            p=e["payload"];kind=e["event_type"]
            if kind in {"MISS","DODGE","PARRY"}:assert "trauma_added" not in p
            if kind=="TRAUMA_CHANGED":
                key=(p["target_id"],p["hit_zone"])
                assert p["trauma_before"]==event_totals.get(key,0)
                assert 0<=p["trauma_added"]<=C.SINGLE_HIT_CAP
                assert p["trauma_after"]==round(min(C.TRAUMA_CAP,p["trauma_before"]+p["trauma_added"]),6)
                event_totals[key]=p["trauma_after"]
                counts["technical_deltas"]+=1
            if kind in {"INJURY_APPLIED","INJURY_WORSENED"}:
                key=(p["target_id"],p["hit_zone"])
                previous=injuries.get(key)
                assert p["previous_severity"]==previous
                assert (kind=="INJURY_APPLIED")==bool(previous is None)
                rank=C.SEVERITIES.index(p["severity"])
                assert previous is None or rank>C.SEVERITIES.index(previous)
                assert p["trauma_after"]>=C.THRESHOLDS[rank]
                assert 0<=p["injury_penalty"]<=C.MAX_INJURY_PENALTY
                injuries[key]=p["severity"]
                counts[kind]+=1
                for field in ("hit_zone","attack_variant","armor_protection","blocked","critical"):
                    groups[field+":"+str(p[field])][p["severity"]]+=1
        for state in data["final_combatant_states"]:
            cid=state["combatant_id"]
            assert state["zone_trauma"]=={z:totals[(cid,z)] for z in C.ZONES},path
            assert state["injuries"]=={z:injuries[(cid,z)] for z in C.ZONES if (cid,z) in injuries},path
        for row in data["decision_trace"]["rows"]:
            if row.get("reason")=="trauma_resolution":
                assert {"trauma_before","trauma_after","trauma_impact_component","injury_threshold_crossed"}<=row["raw_payload"].keys()
    frozen=json.loads((ART/"trauma-shadow/source-hashes.json").read_text())
    assert all(hashlib.sha256((ART/"hit-location-validation"/name).read_bytes()).hexdigest()==h for name,h in frozen.items())
    old=json.loads((ART/"hit-location-rarity/baseline-hashes.json").read_text())
    unchanged=["stat_formulas.py","defense_config.py","parry_config.py","chain_config.py"]
    for name in unchanged:
        key="app\\services\\combat_v2\\"+name
        assert hashlib.sha256((ROOT/"Server"/key).read_bytes()).hexdigest()==old[key]
    result=dict(replays=len(paths),violations=0,**counts,injuries_by=dict(groups),
                frozen_shadow_sources_unchanged=True,global_configs_unchanged=unchanged)
    (OUT/"event-invariants.json").write_text(json.dumps(result,indent=2))
    print(json.dumps(result))


if __name__=="__main__":main()
