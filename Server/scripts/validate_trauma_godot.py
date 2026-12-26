"""New natural injury replay checks plus the 16 validated legacy checks."""
import json
import os
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[2]
ART=ROOT/"artifacts"
GODOT=ROOT/".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"


def main():
    previous=json.loads((ART/"hit-location-validation/godot.json").read_text())
    cases=[(r["script"],r["replay"]) for r in previous]
    cases += [("test_trauma_replay_console.gd",f"trauma-validation/armor-demo-{i}.json") for i in range(8)]
    cases += [("test_trauma_player_ui.gd","trauma-validation/armor-demo-0.json")]
    rows=[]
    for i,(script,replay) in enumerate(cases):
        assert (ART/replay).is_file()
        log=ART/f"trauma-godot-{i:02}.log"
        with log.open("w",encoding="utf-8") as out:
            p=subprocess.run([str(GODOT),"--headless","--path",str(ROOT/"client"),"--script","res://tests/combat_replay/"+script],
                env={**os.environ,"ARENA_REPLAY_JSON":str(ART/replay)},stdout=out,stderr=subprocess.STDOUT,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW)
        text=log.read_text(encoding="utf-8")
        assert p.returncode==0 and "SCRIPT ERROR" not in text and "] PASS" in text,log
        row=dict(script=script,replay=replay,log=log.name,result=next(line for line in text.splitlines() if "] PASS" in line))
        rows.append(row)
        (ART/"trauma-validation/godot.json").write_text(json.dumps(rows,indent=2))
        print(row["result"],flush=True)


if __name__=="__main__":main()
