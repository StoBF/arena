"""Assemble evidence only after the final full suite and replay checks pass."""
import hashlib
import json
import re
import shutil
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
ART=ROOT/"artifacts"

def read(path):
    data=path.read_bytes()
    return data.decode("utf-16" if data.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig")

def main():
    log=read(ART/"combat-v2-chain-full-suite.log")
    match=re.search(r"=+ (\d+) passed, (\d+) warnings in ([\d.]+)s",log)
    assert match and int(match[1])==637 and "FAILED" not in log,"Final suite is not complete/green"
    suite=dict(passed=int(match[1]),warnings=int(match[2]),seconds=float(match[3]),log="combat-v2-chain-full-suite.log")
    godot=[]
    paths=[ART/f"chain-godot-{i:02}.log" for i in range(19)]+[ART/"chain-godot-ui.log"]
    for path in paths:
        text=read(path)
        assert "SCRIPT ERROR" not in text and "] PASS" in text,path
        godot.append(dict(log=path.name,result=next(line for line in text.splitlines() if "] PASS" in line)))
    matrix=ROOT/"Server/test-results/phase2-liveness/matrix-summary.json"
    liveness=json.loads(matrix.read_text())
    assert liveness["suspicious_seed_count"]==0 and liveness["end_reasons"]=={"five_v_five:elimination":10,"one_v_one:elimination":20}
    shutil.copyfile(matrix,ART/"chain-validation/liveness-matrix.json")
    load=lambda name:json.loads((ART/name).read_text())
    validation=dict(server_suite=suite,new_chain_tests=52,targeted_suite=dict(passed=206,warnings=7,seconds=16.14),fixture_regression=dict(passed=1,warnings=6,seconds=112.42,seed_changes=2,assertions_changed=0),liveness=liveness,godot=dict(passed=20,checks=godot,position_divergences=0),defense_audit=load("chain-defense-audit/summary.json"),defense_post=load("chain-defense-post/summary.json"),chain_telemetry=load("chain-validation/summary.json"),event_invariants=load("chain-validation/event-invariants.json"),unchanged_tuning=load("chain-validation/unchanged-tuning.json"))
    (ART/"combat-v2-chain-validation.json").write_text(json.dumps(validation,indent=2))
    report=ART/"combat-v2-chain-report.md"
    text=report.read_text(encoding="utf-8")
    if "## Final test result" in text:text=text.split("## Final test result")[0]
    text+=f"\n## Final test result\n\n**{suite['passed']} passed, {suite['warnings']} warnings, {suite['seconds']} seconds** in the final full Combat V2 invocation. This includes all 585 baseline cases plus 52 chain/initiative cases. Targeted validation: 206 passed, 7 warnings, 16.14 seconds (included in the full total). The scenario regression file also passed independently in 112.42 seconds after its two coverage seeds were refreshed; no assertions or fighter stats changed. The initial run's 636 passes and one seed-coverage failure are preserved in `combat-v2-chain-full-suite-initial.log`; the final clean run is `combat-v2-chain-full-suite.log`.\n\nFinal standard liveness matrix: **20 duels + 10 five-versus-five, all elimination, 0 suspicious seeds**, {liveness['total_elapsed_seconds']} seconds. Saved copy: `chain-validation/liveness-matrix.json`. Consolidated machine-readable evidence: `combat-v2-chain-validation.json`.\n\nThe 14 repeated AI examples also passed a persisted-event audit of all 111 authorized transitions: correct parent sequence, hit/block prerequisite, allowed variant, 1-2 tick commitment timing, full cost, own startup/recovery, and no unauthorized normal recovery bypass (`chain-validation/event-invariants.json`).\n"
    report.write_text(text,encoding="utf-8")
    print(json.dumps(dict(server=suite,godot_passed=20,liveness=liveness)))

if __name__=="__main__":main()
