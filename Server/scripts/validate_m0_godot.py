"""Rerun the established replay checks without rewriting previous evidence."""
import json, os, subprocess
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/m0-health-foundation"
rows = []
for index, case in enumerate(json.loads((ROOT / "artifacts/replay-compatibility-fix/godot.json").read_text())):
    env = dict(os.environ)
    if case["replay"]: env["ARENA_REPLAY_JSON"] = str(ROOT / "artifacts" / case["replay"])
    else: env.pop("ARENA_REPLAY_JSON", None)
    log = OUT / f"godot-{index:02}.log"
    with log.open("w", encoding="utf-8") as stream:
        try:
            run = subprocess.run([str(ROOT / ".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"),
                "--headless", "--path", str(ROOT / "client"), "--script", "res://tests/combat_replay/"+case["script"]],
                env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=180, creationflags=subprocess.CREATE_NO_WINDOW)
            code = run.returncode
        except subprocess.TimeoutExpired: code = -1
    output = log.read_text(encoding="utf-8")
    rows.append(dict(script=case["script"], replay=case["replay"], passed=code == 0 and "] PASS" in output and "SCRIPT ERROR" not in output,
                     exit_code=code, result=next((line for line in output.splitlines() if "] PASS" in line), "FAILED")))
    (OUT / "godot.json").write_text(json.dumps(rows, indent=2))
    print(index, rows[-1]["result"], flush=True)
