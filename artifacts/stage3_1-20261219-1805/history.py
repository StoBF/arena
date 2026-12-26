"""Run the unchanged real Godot replay reader against saved public envelopes.

No API, game DB, new simulation, source changes or shell input. The private
old-job record is used only to compare its public manifest in Python. Never
pass its private payload to Godot, and never reconstruct absent events.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

OUT = Path(__file__).resolve().parent
S3 = OUT.parent / "stage3-20261219"
S2 = OUT.parent / "stage2-20261218"
ROOT = OUT.parents[1]
GODOT = ROOT / ".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"
READER = ROOT / "client/tests/test_stage2_replay.gd"
TIMEOUT = 220
TARGETS = {
    "fresh": [OUT/f"battle-{i}.json" for i in range(4,8)],
    "core": [S2/"old-kernel.json", S2/"replay-arena-5b9bd2c6.json", S3/"battle-2.json"],
    "sale": [S3/"battle-1.json", S3/"battle-3.json"],
    "raid": [S2/"replay-full-raid-a35bfe32.json", S2/"replay-legacy-raid-b1c6c935.json"],
    "five": [S2/"replay-arena-five-89e83d3c.json"],
    "baseline": [S3/"baseline-replay.json"],
    "prechange": [S3/"baseline-replay.json", S3/"old-replay.json"],
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return digest(json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",",":")).encode())


def identify(path):
    raw = read(path)
    manifest = raw["manifest"]
    initial = manifest["initial_state"]
    events, checkpoints = raw["events"], raw["checkpoints"]
    assert manifest["battle_uuid"] == initial["battle_uuid"]
    assert manifest["event_count"] == len(events) and len(events) > 0 and len(checkpoints) > 0
    assert [row["seq"] for row in events] == list(range(len(events)))
    assert not any(key in path.read_bytes() for key in (b'"physical_sources"', b'"duel_learning"', b'"profile_pin"'))
    proof = dict(source=path.relative_to(ROOT).as_posix(), fixture=path.name, file_sha256=digest(path.read_bytes()),
                 mode=initial["mode"], battle_uuid=manifest["battle_uuid"], manifest_sha256=canonical(manifest),
                 public_checksum=canonical(raw), events=len(events), checkpoints=len(checkpoints),
                 event_order_sha256=digest("\n".join(f"{r['seq']}|{r['tick']}|{r['event_type']}" for r in events).encode()),
                 actor_count=len(initial["participants"]))
    if path in (S2/"replay-arena-5b9bd2c6.json", S3/"old-replay.json"):
        proof["verified_against"] = ["old-job.json", "../stage2-20261218/replay-arena-d908cb62.json"]
        assert read(S3/"old-job.json")["manifest"] == manifest
        assert canonical(read(S2/"replay-arena-5b9bd2c6.json")) == proof["public_checksum"]
        assert canonical(read(S2/"replay-arena-d908cb62.json")) == proof["public_checksum"]
        assert all(read(S2/name)["public_checksum"] == proof["public_checksum"]
                   for name in ("proof-arena-9ff684d2.json","proof-arena-c0ede9d5.json"))
    if path == S3/"baseline-replay.json":
        proof["verified_against"] = ["baseline-job.json", "prechange-job.json"]
        for name in proof["verified_against"]:
            assert read(S3 / name)["manifest"] == manifest
    return proof


def run(key):
    files = TARGETS[key]
    folder = OUT / f"history-{key}-{time.time_ns()}"
    folder.mkdir()
    assert all(f.resolve().parent in {S2,S3,OUT} and f.is_file() for f in files)
    metadata = [identify(f) for f in files]
    env = {k:v for k,v in os.environ.items() if not k.startswith(("ARENA_", "MVP_", "PG", "DATABASE_", "JWT_"))}
    for scope in ("APPDATA","LOCALAPPDATA"):
        subdir = folder/scope
        subdir.mkdir()
        env[scope] = str(subdir)
    config = folder/"loopback.json"
    config.write_text(json.dumps({"profile":"custom","ip":"127.0.0.1","http_port":1,"ws_port":1,"use_https":False}))
    env.update(ARENA_DEMO_CONFIG=str(config),ARENA_STAGE2_OUTPUT=str(folder),
               ARENA_STAGE2_REPLAYS=json.dumps([str(f) for f in files]),ARENA_STAGE2_RUN="history")
    command = [str(GODOT), "--headless", "--path",str(ROOT/"client"),"--log-file",str(folder/"godot.log"),
               "--quit-after","12000","--script","res://tests/test_stage2_replay.gd"]
    print(folder.name,flush=True)
    then = time.monotonic()
    try:
        p = subprocess.run(command,cwd=ROOT/"client",env=env,capture_output=True,timeout=TIMEOUT)
        output = (p.stdout+p.stderr).decode("utf-8","replace")
        code = p.returncode
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or b"").decode("utf-8","replace") + "\nGodot QA timed out"
        code = -1
    elapsed = round(time.monotonic()-then,3)
    output = re.sub(r"eyJ[\w-]+\.[\w-]+\.[\w-]+","[redacted]",output)
    (folder/"stdout.log").write_text(output,encoding="utf-8")
    errors = [l for l in output.splitlines() if any(t in l for t in
              ("SCRIPT ERROR","Parse Error","Compile Error","ObjectDB","ERROR:","timed out"))]
    checks = read(folder/"checks.json") if (folder/"checks.json").is_file() else {}
    rec = dict(replay_scope=key,method="Godot headless, existing loader and controller; no live writes or rendered pixels",
               command=command,invocation=f"artifacts/stage3_1-20261219-1805/history.py {key}",reader_sha256=digest(READER.read_bytes()),
               exit_code=code,wall_s=elapsed,timeout_s=TIMEOUT,sources=metadata,checks=checks.get("checks"),
               failures=checks.get("failures",[]),errors=errors[:15],cache_reopens_per_file=2)
    if "REQUEST #" in output:
        errors.append("Unexpected request")
        rec["errors"]=errors[:15]
    actual = checks.get("files",[])
    matches = len(actual)==len(metadata) and all(all(row[k]==source[k] for k in row if k!="final_sha256")
        for row,source in zip(actual,metadata))
    rec["compared_input_hashes_event_order_counts_and_actors"]=matches
    rec["passes"] = [s for s in output.splitlines() if s.startswith("[Stage2History]")]
    rec["passed"]=code==0 and not errors and not rec["failures"] and matches and bool(rec["checks"])
    (folder/"RESULT.json").write_text(json.dumps(rec,indent=2,ensure_ascii=False),encoding="utf-8")
    print({k:rec[k] for k in ("passed","checks","exit_code","wall_s","errors")},flush=True)
    return rec["passed"]


def compare_receipts():
    # Keep every run including timeouts. Separately identify the last successful
    # observation of each public file; do not sum overlapping case counts.
    archive = {}
    for path in sorted(S2.glob("views-history-*/RESULT.json")):
        old = read(path)
        if old.get("passed"):
            for entry in old["checks_file"]["files"]:
                archive[entry["file_sha256"]] = (path, entry)
    seen = {}
    cases = []
    runs = []
    for path in sorted(OUT.glob("history-*/RESULT.json")):
        result = read(path)
        runs.append({k:result[k] for k in ("replay_scope","checks","wall_s","passed","timeout_s")}
                    | {"receipt":str(path.relative_to(OUT).as_posix())})
        if not result["passed"]:
            continue
        rows = read(path.parent/"checks.json")["files"]
        for expected, actual in zip(result["sources"], rows, strict=True):
            proof = {k:actual[k] for k in ("fixture","battle_uuid","events","checkpoints","actor_count",
                                           "event_order_sha256","final_sha256","file_sha256")}
            if actual["file_sha256"] in archive:
                prior, row = archive[actual["file_sha256"]]
                assert all(row[field] == actual[field] for field in proof)
                proof["compared_equal_to"] = prior.relative_to(ROOT).as_posix()
            public = expected["public_checksum"]
            if public in seen:
                row = seen[public]
                assert all(actual[k]==row[k] for k in ("event_order_sha256","final_sha256","battle_uuid","events","checkpoints"))
                proof["same_public_recording_as"] = row["fixture"]
            seen[public] = actual
            cases.append(proof)
    summary = {"method":"Unchanged Godot loader + controller, headless, two openings each, no OS gestures, no database, no progress",
               "runs":runs,"cases":cases,"distinct_public_recordings":len(seen),
               "stage2_timeout":"views-history-1366x768-1797617257403638600: only startup was logged. Cause not proven. The original 220s ceiling is preserved, no reduced playback.",
               "scope":"Matching public evidence does not establish equality of private policy/profile payloads."}
    print({"runs":len(runs),"distinct_public_recordings":len(seen)})
    (OUT/"history-index.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")


if __name__=="__main__":
    if sys.argv[1]=="index":
        compare_receipts()
    else:
        raise SystemExit(0 if run(sys.argv[1]) else 1)
