"""Headless presentation checks; bounded process timeout preserves diagnostic logs."""
import json
import os
from pathlib import Path
import subprocess
ROOT=Path(__file__).resolve().parents[2]
ART=ROOT/"artifacts"
GODOT=ROOT/".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"


def main():
    cases=[("test_hit_location_replay_console.gd",f"hit-location-validation/armor-demo-{i}.json") for i in range(8)]
    cases.extend([
        ("test_hit_location_player_ui.gd","hit-location-validation/armor-demo-0.json"),
        ("test_impact_replay_console.gd","combat-v2-impact-replay.json"),
        ("test_knockdown_replay_console.gd","combat-v2-knockdown-replay.json"),
        ("test_active_defense_replay_console.gd","combat-v2-defense-ai-replay.json"),
        ("test_parry_replay_console.gd","parry-validation/counter_defender-02-replay.json"),
        ("test_recovery_replay_console.gd","hit-location-validation/armor-demo-0.json"),
        ("test_chain_replay_console.gd","hit-location-validation/armor-demo-0.json"),
        ("test_chain_player_ui.gd","chain-validation/counter_defender-02-replay.json"),
    ])
    start=int(os.environ.get("ARENA_GODOT_START", "0"))
    rows=json.loads((ART/"hit-location-validation/godot.json").read_text())[:start] if start else []
    for i,(script,replay) in enumerate(cases):
        if i<start:continue
        assert (ART/replay).is_file(), "Replay generation must complete first: "+replay
        log=ART/f"hit-location-godot-{i:02}.log"
        env={**os.environ,"ARENA_REPLAY_JSON":str(ART/replay)}
        with log.open("w",encoding="utf-8") as out:
            result=subprocess.run([str(GODOT),"--headless","--path",str(ROOT/"client"),"--script","res://tests/combat_replay/"+script],env=env,stdout=out,stderr=subprocess.STDOUT,timeout=180,creationflags=subprocess.CREATE_NO_WINDOW)
        text=log.read_text(encoding="utf-8")
        assert result.returncode==0 and "SCRIPT ERROR" not in text and "] PASS" in text,log
        row=dict(script=script,replay=replay,log=log.name,result=next(line for line in text.splitlines() if "] PASS" in line))
        rows.append(row);(ART/"hit-location-validation/godot.json").write_text(json.dumps(rows,indent=2));print(row["result"],flush=True)

if __name__=="__main__":main()
