"""Isolated Godot QA: loopback only, optional off-screen GL SubViewport capture."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
GODOT = ROOT / ".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"
LEGACY = {"market":"test_marketplace_ui.tscn","result":"test_pvp_reward_presentation.tscn",
          "execution":"test_battle_execution_status.gd","hero":"test_playable_experience.tscn"}


def run(mode, size):
    assert mode in ("live", "contract", "layout", "render") or mode in LEGACY
    assert size in ("1366x768", "1920x1080")
    env = {k: v for k,v in os.environ.items()
           if not k.startswith(("ARENA_", "MVP_", "PG", "DATABASE_", "JWT_"))}
    port = 1
    action = "read"
    if mode == "live":
        for key in ("ARENA_QA_PORT", "ARENA_QA_TOKEN", "ARENA_QA_USER", "ARENA_QA_HERO"):
            env[key] = os.environ[key]
        port = int(env["ARENA_QA_PORT"])
        assert 1024 < port < 65536 and port not in (5432, 8081, 55432, 52783)
        action = os.getenv("ARENA_QA_LESSON_ACTION", "read")
        assert action in ("read", "accept", "cancel", "report", "active")
    live_frame = mode == "live" and os.getenv("ARENA_QA_CAPTURE") == "1"
    if live_frame and action != "report":
        raise ValueError("Live GPU capture is read-only and requires ARENA_QA_LESSON_ACTION=report")
    offscreen = mode == "render" or live_frame
    env["ARENA_QA_CAPTURE"] = "1" if live_frame else "0"
    case = OUT / f"lessons-{mode}-{action}-{size}-{time.time_ns()}"
    case.mkdir()
    for key in ("APPDATA", "LOCALAPPDATA"):
        path = case / key
        path.mkdir()
        env[key] = str(path)
    config = case / "loopback.json"
    config.write_text(json.dumps({"profile":"custom", "ip":"127.0.0.1",
                                   "http_port":port, "ws_port":port, "use_https":False}))
    env.update(ARENA_DEMO_CONFIG=str(config), ARENA_STAGE3_OUTPUT=str(case),
               ARENA_STAGE3_RUN=mode, ARENA_STAGE3_SIZE=size, ARENA_QA_LESSON_ACTION=action)
    target = LEGACY.get(mode, "test_stage3_lesson.tscn")
    startup = None
    if offscreen:
        # No desktop capture, focus manipulation, audio or OS input. Only
        # the test's own off-screen SubViewport is rendered and read back.
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        command = [str(GODOT.with_name("Godot_v4.5-stable_win64.exe")), "--windowed",
                   "--position", "-12000,-12000", "--resolution", "256x192", "--single-window",
                   "--disable-render-loop", "--audio-driver", "Dummy",
                   "--rendering-method", "gl_compatibility"]
    else:
        command = [str(GODOT), "--headless"]
    command += ["--path", str(ROOT / "client"), "--log-file", str(case / "godot.log")]
    if target.endswith(".gd"):
        command.append("--script")
    command.append("res://tests/"+target)
    print(case.name, flush=True)
    try:
        p = subprocess.run(command, cwd=ROOT / "client", env=env, capture_output=True, timeout=220,
                           startupinfo=startup)
        content = (p.stdout + p.stderr).decode("utf-8", "replace")
        code = p.returncode
    except subprocess.TimeoutExpired as exc:
        content = (exc.stdout or b"").decode("utf-8", "replace") + "\nGodot QA timed out"
        code = -1
    def clean(value):
        if env.get("ARENA_QA_TOKEN"):
            value = value.replace(env["ARENA_QA_TOKEN"], "[redacted]")
        return re.sub(r"eyJ[\w-]+\.[\w-]+\.[\w-]+|lesson-only-controlled|controlled-market-token|controlled-refresh|controlled-token", "[redacted]", value)
    content = clean(content)
    log = case / "godot.log"
    if log.exists():
        logged = clean(log.read_text(encoding="utf-8", errors="replace"))
        log.write_text(logged, encoding="utf-8")
        if offscreen:
            content += "\n" + logged
    (case / "stdout.log").write_text(content, encoding="utf-8")
    cert = [l for l in content.splitlines() if l.strip()=="ERROR: Failed to read the root certificate store."]
    errors = [l for l in content.splitlines() if l not in cert and any(k in l for k in (
        "SCRIPT ERROR", "Parse Error", "Compile Error", "ObjectDB", "ERROR:", "timed out"))]
    receipt = dict(command=command, mode=mode, action=action, size=size, exit=code, ssl_store=cert,
                   errors=errors[:12], provider="Godot Input.parse_input_event; headless, no native or visual proof")
    if (case / "checks.json").is_file():
        receipt.update(json.loads((case / "checks.json").read_text(encoding="utf-8")))
    if offscreen:
        receipt["provider"] = "Godot GL SubViewport, scripted press, controlled server replies; no desktop or physical input"
        receipt["captures"] = sorted(p.name for p in case.glob("*.png"))
        if live_frame:
            receipt["provider"] = "Godot GL SubViewport, scripted press, authenticated loopback API report; no desktop or physical input"
            if receipt["captures"] != ["live-report.png"]:
                errors.append("Authenticated report capture missing")
                receipt["errors"] = errors[:12]
        elif len(receipt["captures"]) != 12:
            errors.append("Expected 4 real captures for each of 3 locales")
            receipt["errors"] = errors[:12]
    if mode in LEGACY:
        counts = re.findall(r"(?:assertions|checks)=(\d+) failures=(\d+)", content)
        if counts:
            receipt.update(checks=int(counts[-1][0]),failures=int(counts[-1][1]))
    receipt["passed"] = code == 0 and not errors and receipt.get("checks",0)>0 and not receipt.get("failures")
    (case / "RESULT.json").write_text(json.dumps(receipt, indent=2, ensure_ascii=False), encoding="utf-8")
    print({k: receipt.get(k) for k in ("exit","passed","checks","errors","observed")}, flush=True)
    return receipt["passed"]


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "regression":
        raise SystemExit(0 if all([run(key,"1366x768") for key in LEGACY]) else 1)
    sizes = sys.argv[2:] or (["1366x768", "1920x1080"] if mode in ("layout","render") else ["1366x768"])
    raise SystemExit(0 if all([run(mode,size) for size in sizes]) else 1)
