"""Preserve previous gates and check newly measured production replays."""
import json
import os
from pathlib import Path
import subprocess
from scripts.audit_trauma_distribution import ROOT,OUT


def main():
    art=ROOT/"artifacts"
    prior=json.loads((art/"injury-ai-validation/godot.json").read_text())
    cases=[(r["script"],art/r["replay"]) for r in prior]
    replays=sorted((OUT/"replays").glob("distribution-*.json"))
    assert len(replays)>=12
    cases.extend(("test_trauma_replay_console.gd",p) for p in replays)
    ui=next(p for p in replays if any(e["event_type"]=="INJURY_WORSENED" for e in json.loads(p.read_text())["events"]))
    cases.append(("test_trauma_player_ui.gd",ui))
    godot=ROOT/".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"
    rows=[]
    for i,(script,replay) in enumerate(cases):
        log=OUT/f"godot-{i:02}.log"
        with log.open("w",encoding="utf-8") as out:
            proc=subprocess.run([str(godot),"--headless","--path",str(ROOT/"client"),"--script","res://tests/combat_replay/"+script],
                env={**os.environ,"ARENA_REPLAY_JSON":str(replay)},stdout=out,stderr=subprocess.STDOUT,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW)
        text=log.read_text(encoding="utf-8")
        assert proc.returncode==0 and "SCRIPT ERROR" not in text and "] PASS" in text,log
        row=dict(script=script,replay=str(replay.relative_to(art)),result=next(x for x in text.splitlines() if "] PASS" in x))
        rows.append(row);(OUT/"godot.json").write_text(json.dumps(rows,indent=2));print(i,row["result"],flush=True)


if __name__=="__main__":main()
