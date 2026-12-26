"""Recompute diagnostics from saved replays without simulating combat again."""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from scripts.validate_injury_ai import telemetry

ROOT=Path(__file__).resolve().parents[2]
ART=ROOT/"artifacts"


def audit(folder):
    out=ART/folder
    plan=json.loads((out/"plan.json" if (out/"plan.json").exists() else ART/"injury-ai-baseline/plan.json").read_text())
    rows=[];examples={};groups=defaultdict(Counter)
    for case in plan:
        data=json.loads((out/(case["name"]+".json")).read_text())
        assert data["initial_state"]==case["initial_state"]
        metrics,samples=telemetry(data,case["name"])
        rows.append(dict(name=case["name"],end_reason=data["end_reason"],ticks=data["total_ticks"],**metrics))
        for k,v in samples.items():examples.setdefault(k,v)
        for k,v in metrics["by_zone_severity_category"].items():groups[k].update(v)
    counts=sum((Counter(r["counts"]) for r in rows),Counter())
    survival=[t for r in rows for t in r["survival_ticks_after_injury"]]
    intervals=[r["minimum_injury_hold_interval_ticks"] for r in rows if r["minimum_injury_hold_interval_ticks"] is not None]
    result=dict(battles=len(rows),end_reasons=dict(Counter(r["end_reason"] for r in rows)),
        counts=dict(counts),by_zone_severity_category=dict(groups),
        damage_after_injury=sum(r["damage_after_injury"] for r in rows),
        survival_ticks_after_injury=dict(count=len(survival),mean=sum(survival)/max(1,len(survival)),max=max(survival,default=0)),
        actions_after_severe_injury=dict(sum((Counter(r["actions_after_severe_injury"]) for r in rows),Counter())),
        max_no_damage_gap_after_injury=max(r["max_no_damage_gap_after_injury"] for r in rows),
        max_consecutive_defensive_actions_after_injury=max(r["max_consecutive_defensive_actions_after_injury"] for r in rows),
        longest_injury_driven_disengage_loop=max(r["longest_injury_driven_disengage_loop"] for r in rows),
        minimum_injury_hold_interval_ticks=min(intervals,default=None))
    for name,value in (("tactics",rows),("examples",examples),("telemetry-summary",result)):
        (out/(name+".json")).write_text(json.dumps(value,indent=2))
    print(folder,json.dumps(result,default=dict),flush=True)


if __name__=="__main__":
    import sys
    frozen=ART/"injury-ai-baseline"
    for name,digest in json.loads((frozen/"replay-hashes.json").read_text()).items():
        assert hashlib.sha256((frozen/name).read_bytes()).hexdigest()==digest,name
    for name,digest in json.loads((ART/"injury-ai-validation/test-source-hashes.json").read_text()).items():
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,name
    for folder in sys.argv[1:] or ["injury-ai-validation","injury-ai-opportunities"]:audit(folder)
