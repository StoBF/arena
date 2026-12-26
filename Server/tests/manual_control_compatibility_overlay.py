"""Build and verify an honestly reconstructed mixed-installation source test.

There is no captured target-laptop installation here. The baseline uses real
current production source, real older Git HEAD config/env, and omitted managed
helpers. Only the exact published individual-file overlay repairs that baseline.
No env/database/uploads/runtime/test source or archive is copied from production.
"""
from __future__ import annotations

from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


WORKSPACE = Path(__file__).resolve().parents[2]
SOURCE_LAUNCHER = WORKSPACE / "ARENA_SERVER_ONE_LUNCHER"
SOURCE_SERVER = WORKSPACE / "Server"
FIXTURE = SOURCE_SERVER / "test-results/compatibility-overlay-20261213"
INSTALLATION = FIXTURE / "previous-installation"
LAUNCHER = INSTALLATION / "ARENA_SERVER_ONE_LUNCHER"
SERVER = INSTALLATION / "Server"
sys.path.insert(0, str(SOURCE_LAUNCHER / "scripts"))
from server_control.deployment import inventory, replacement_files

OMIT = {"app/services/control_center_prepare.py", "app/services/control_center_startup.py", "app/routers/control_center.py"}
SAFE_EXTENSIONS = {".py", ".json", ".html", ".css", ".js", ".png", ".svg", ".sql", ".ini"}
EXCLUDE_PARTS = {"__pycache__", ".venv", "venv", ".vscode", "tests", "test-results", "logs", "uploads"}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(name, value):
    (FIXTURE / name).write_text(json.dumps(value, ensure_ascii=True, indent=2), encoding="utf-8")


def copy(source, destination):
    if not destination.resolve().is_relative_to(INSTALLATION.resolve()):
        raise RuntimeError("Refuse copy outside the owned reconstructed installation")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def clean_environment():
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE",
               "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH", "NUMBER_OF_PROCESSORS",
               "PROCESSOR_ARCHITECTURE", "OS"}
    result = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    result.update(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://fixture:isolated-overlay-marker@127.0.0.1:52783/compatibility_overlay_test",
                  JWT_SECRET_KEY="isolated-overlay-jwt-never-authenticates-anywhere", HOST="127.0.0.1", PORT="52786",
                  REDIS_URL="", RUN_ALEMBIC_ON_STARTUP="false", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
                  ARENA_CONTROL_MANAGED="true", ARENA_CONTROL_BACKEND_ROOT=str(SERVER))
    return result


def command(label, arguments, environment):
    result = subprocess.run([str(value) for value in arguments], cwd=SERVER, env=environment,
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines = result.stdout.splitlines()
    payload = None
    for line in reversed(lines):
        try:
            payload = json.loads(line)
            break
        except ValueError:
            pass
    if payload is None:
        # Native import exceptions remain visible, but never dump the private
        # test environment or a credential-bearing URL/traceback to the chat.
        from server_control.runtime import sanitize
        payload = {"error": sanitize(result.stderr), "json_result_missing": True}
    rendered = json.dumps({"exit_code": result.returncode, "result": payload}, ensure_ascii=True, indent=2)
    for secret in ("isolated-overlay-marker", "isolated-overlay-jwt-never-authenticates-anywhere"):
        if secret in rendered:
            raise RuntimeError("Refuse to persist a credential in an overlay receipt")
    (FIXTURE / (label + ".json")).write_text(rendered, encoding="utf-8")
    return result.returncode, payload


def run(run_id="20261213"):
    global FIXTURE, INSTALLATION, LAUNCHER, SERVER
    datetime.strptime(run_id, "%Y%m%d")
    if len(run_id) != 8 or not run_id.isdigit():
        raise RuntimeError("Invalid acceptance run identifier")
    FIXTURE = SOURCE_SERVER / ("test-results/compatibility-overlay-" + run_id)
    INSTALLATION = FIXTURE / "previous-installation"
    LAUNCHER, SERVER = INSTALLATION / "ARENA_SERVER_ONE_LUNCHER", INSTALLATION / "Server"
    if FIXTURE.exists():
        raise RuntimeError("Reconstructed fixture already exists; preserve the earlier baseline and results")
    if not FIXTURE.resolve().is_relative_to(SOURCE_SERVER / "test-results"):
        raise RuntimeError("Wrong fixture boundary")
    FIXTURE.mkdir(parents=True)
    write("OWNED_RECONSTRUCTED_INSTALLATION.json", {
        "purpose": "exact individual-file compatibility overlay test",
        "baseline": "reconstructed mixed installation, actual target laptop files unavailable",
        "source": "current maintained production source + real Git HEAD config/env, omitted managed helpers",
        "created_utc": datetime.now(timezone.utc).isoformat(), "installation": str(INSTALLATION),
        "sql_executed": False, "api_lifespan_started": False, "archives_created": False})
    copied = {}
    for source in (SOURCE_SERVER / "app").rglob("*"):
        if not source.is_file() or source.suffix not in SAFE_EXTENSIONS or any(part in EXCLUDE_PARTS for part in source.relative_to(SOURCE_SERVER).parts):
            continue
        relative = source.relative_to(SOURCE_SERVER).as_posix()
        if relative in OMIT:
            continue
        target = SERVER / relative
        copy(source, target)
        copied["Server/" + relative] = sha(target)
    for source in (SOURCE_SERVER / "migrations").rglob("*"):
        if source.is_file() and source.suffix in {".py", ".sql"} and "__pycache__" not in source.parts:
            relative = source.relative_to(SOURCE_SERVER).as_posix()
            copy(source, SERVER / relative)
            copied["Server/" + relative] = sha(SERVER / relative)
    resources = [SOURCE_SERVER / "config/game_config.yaml", SOURCE_SERVER / "alembic.ini",
                 SOURCE_SERVER / "requirements.txt", SOURCE_SERVER / "requirements-dev.lock"]
    resources += list((SOURCE_SERVER / "data/combat_v2/arenas").glob("*.json"))
    for source in resources:
        relative = source.relative_to(SOURCE_SERVER).as_posix()
        copy(source, SERVER / relative)
        copied["Server/" + relative] = sha(SERVER / relative)
    # Existing BAT and maintained launcher source are copied unchanged. There
    # is no new launcher implementation, venv/runtime bundle or installation.
    files = replacement_files(SOURCE_LAUNCHER, SOURCE_SERVER)
    for name, source in files.items():
        if name.startswith("ARENA_SERVER_ONE_LUNCHER/"):
            copy(source, INSTALLATION / name)
            copied[name] = sha(INSTALLATION / name)
    baseline = {}
    for relative in ("app/core/config.py", "migrations/env.py"):
        contents = subprocess.check_output(["git", "show", "HEAD:Server/" + relative], cwd=WORKSPACE)
        target = SERVER / relative
        target.write_bytes(contents)
        baseline["Server/" + relative] = {"source": "git HEAD:Server/" + relative, "sha256": sha(target)}
        copied["Server/" + relative] = sha(target)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=WORKSPACE, text=True).strip()
    write("BASELINE.json", {"label": "reconstructed mixed installation, not target-laptop snapshot", "git_commit": commit,
                            "older_source_blobs": baseline, "omitted_managed_helpers": sorted(OMIT), "files": copied})
    environment = clean_environment()
    code, old = command("before-overlay-contract", [sys.executable, "-B", LAUNCHER / "scripts/server_control/dependencies.py",
                                                   "--inspect", "--backend", SERVER], environment)
    if code == 0 or old.get("ok") is not False or old.get("dependencies_ok") is not True:
        raise RuntimeError("Reconstructed older source did not expose the expected source-compatibility failure")
    expected = inventory(SOURCE_LAUNCHER, SOURCE_SERVER)
    actual_inventory = json.loads((SOURCE_LAUNCHER / "COMPATIBILITY_FILES.json").read_text(encoding="utf-8"))
    if expected != actual_inventory:
        raise RuntimeError("Source inventory changed; refresh COMPATIBILITY_FILES.json before copying the exact list")
    overlay = {}
    for name, source in files.items():
        copy(source, INSTALLATION / name)
        overlay[name] = sha(INSTALLATION / name)
        if expected[name] is not None and overlay[name] != expected[name]:
            raise RuntimeError("An exact copied overlay file differs from its maintained source")
    preserved = {name: sha(INSTALLATION / name) == digest for name, digest in copied.items() if name not in files}
    if not all(preserved.values()):
        raise RuntimeError("Overlay changed unrelated baseline source/resources")
    code, current = command("after-overlay-contract", [sys.executable, "-B", LAUNCHER / "scripts/server_control/dependencies.py",
                                                       "--inspect", "--backend", SERVER], environment)
    if code or current.get("ok") is not True or not current.get("source_compatibility", {}).get("ok"):
        raise RuntimeError("Exact individual-file overlay failed its actual installed source contract")
    code, application = command("after-overlay-application-import", [sys.executable, "-B", LAUNCHER / "scripts/server_control/runner.py", "--check-imports"], environment)
    if code or application.get("ok") is not True or application.get("lifespan_started") is not False:
        raise RuntimeError("Exact overlay failed actual app.main import before lifespan")
    receipt = {"ok": True, "baseline_label": "reconstructed mixed installation, actual laptop baseline unavailable",
               "git_commit": commit, "baseline_blobs": baseline, "replacement_files": overlay,
               "copy_list_sha256": sha(SOURCE_LAUNCHER / "COMPATIBILITY_FILES.json"),
               "all_copied_hashes_match": True, "unrelated_source_resources_preserved": all(preserved.values()),
               "replacement_count": len(overlay), "preserved_baseline_count": len(preserved),
               "source_contract": current, "application_import": application,
               "normal_bat_entry_test": "NOT VERIFIED by this source-only helper; root owns real lifecycle acceptance",
               "sql_executed": False, "api_lifespan_started": False, "archives_created": False,
               "installation": str(INSTALLATION)}
    write("RESULT.json", receipt)
    print(json.dumps({"ok": True, "replacement_files": len(overlay), "unrelated_preserved": len(preserved),
                      "required_revision": current["source_compatibility"]["required_revision"],
                      "source_contract_ok": True, "application_import_ok": True, "installation": str(INSTALLATION),
                      "evidence": str(FIXTURE / "RESULT.json")}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default="20261213")
    run(parser.parse_args().run_id)
