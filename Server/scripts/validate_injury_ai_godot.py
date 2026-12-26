"""Existing 25 replay checks plus authoritative injury-aware combat replays."""
import json
import os
import sys
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[2]
ART=ROOT/"artifacts"
GODOT=ROOT/".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"


def main():
    previous=json.loads((ART/"trauma-validation/godot.json").read_text())
    cases=[(r["script"],r["replay"]) for r in previous]
    examples=json.loads((ART/"injury-ai-validation/examples.json").read_text())
    replays=sorted({"injury-ai-validation/"+r["replay"]+".json" for r in examples.values()})
    cases += [("test_trauma_replay_console.gd",r) for r in replays]
    cases += [("test_trauma_player_ui.gd","injury-ai-validation/"+examples["severe_attack"]["replay"]+".json")]
    rows=[]
    if "--opportunities" in sys.argv:
        rows=json.loads((ART/"injury-ai-validation/godot.json").read_text())
        assert [(r["script"],r["replay"]) for r in rows[:len(cases)]]==cases
        for folder,keys in (("injury-ai-opportunities",("head_guard_instead_parry","arms_chain_decline")),("injury-ai-shortreach",("legs_movement",))):
            samples=json.loads((ART/folder/"examples.json").read_text())
            for key in keys:cases.append(("test_trauma_replay_console.gd",folder+"/"+samples[key]["replay"]+".json"))
        if "--separated-pairs" in sys.argv:
            folder="injury-ai-vulnerable-pairs"
            sample=json.loads((ART/folder/"examples.json").read_text())["legs_chase"]
            cases.append(("test_trauma_replay_console.gd",folder+"/"+sample["replay"]+".json"))
        assert len(rows)<=len(cases)
    for i,(script,replay) in enumerate(cases):
        if i<len(rows):continue
        assert (ART/replay).is_file()
        log=ART/f"injury-ai-godot-{i:02}.log"
        with log.open("w",encoding="utf-8") as out:
            p=subprocess.run([str(GODOT),"--headless","--path",str(ROOT/"client"),"--script","res://tests/combat_replay/"+script],
                env={**os.environ,"ARENA_REPLAY_JSON":str(ART/replay)},stdout=out,stderr=subprocess.STDOUT,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW)
        text=log.read_text(encoding="utf-8")
        assert p.returncode==0 and "SCRIPT ERROR" not in text and "] PASS" in text,log
        row=dict(script=script,replay=replay,log=log.name,result=next(line for line in text.splitlines() if "] PASS" in line))
        rows.append(row)
        (ART/"injury-ai-validation/godot.json").write_text(json.dumps(rows,indent=2))
        print(row["result"],flush=True)


if __name__=="__main__":main()
