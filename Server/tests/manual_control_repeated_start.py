"""Attach a second real controller to the marked GUI acceptance server.

No STOP/RESTART, process termination or context cleanup is performed. Guards
require the exact known disposable GUI database, existing healthy API and
matching registry target before the one repeated START is allowed to execute.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import urllib.request
from unittest.mock import patch

import psutil

WORKSPACE = Path(__file__).resolve().parents[2]
LAUNCHER = WORKSPACE / "ARENA_SERVER_ONE_LUNCHER"
sys.path.insert(0, str(LAUNCHER / "scripts"))
from server_control.runtime import ControlRuntime, sanitize


def fixture_module():
    spec = importlib.util.spec_from_file_location("owned_acceptance_fixture", WORKSPACE / "Server/tests/manual_control_startup_pg15.py")
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    fixture.checked_root()
    return fixture


def registry():
    return json.loads((LAUNCHER / "artifacts/server-control-center/runtime/.private/managed-api.json").read_text(encoding="utf-8"))


def process_identity(record):
    parent = psutil.Process(record["pid"])
    if parent.create_time() != record["created"] or parent.exe() != record["executable"]:
        raise RuntimeError("Private managed registry process identity changed")
    children = parent.children(recursive=True)
    return {"pid": parent.pid, "created": parent.create_time(), "executable": parent.exe(),
            "tree_pids": sorted({parent.pid, *(child.pid for child in children)})}


def listeners(ports):
    return sorted([{"address": connection.laddr.ip, "port": connection.laddr.port, "pid": connection.pid}
                   for connection in psutil.net_connections(kind="inet")
                   if connection.status == psutil.CONN_LISTEN and connection.laddr.port in ports],
                  key=lambda value: (value["port"], value["address"], value["pid"] or -1))


def health(port):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}/health/ready", timeout=5) as response:
        status, body = response.status, json.loads(response.read())
    if status != 200 or body.get("status") != "ready" or body.get("ready") is not True or body.get("code") != "READY":
        raise RuntimeError("Existing marked GUI API is not READY; repeated START was not authorized by this helper")
    return {"status_code": status, "body": body}


def backups(directory, database):
    return {str(path): {"size": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in directory.glob(database + "-*.sql")}


def run():
    fixture = fixture_module()
    output = fixture.ROOT / "gui-repeated-start-real.json"
    if output.exists():
        raise RuntimeError("Repeated START evidence already exists; preserve the prior run")
    initial = registry()
    target = initial.get("target") or {}
    if target.get("port") != fixture.API_PORT or target.get("host") != "127.0.0.1" or (target.get("database") or {}).get("name") != fixture.GUIDB:
        raise RuntimeError("Private managed registry selects another target; no START performed")
    if Path(target.get("backend_root", "")).resolve() != fixture.SERVER.resolve():
        raise RuntimeError("Registry backend path differs from the owned fixture")
    before_process = process_identity(initial)
    before_health = health(fixture.API_PORT)
    before_listeners = listeners({fixture.PORT, fixture.API_PORT})
    if not any(row["port"] == fixture.API_PORT for row in before_listeners) or any(row["pid"] not in before_process["tree_pids"] for row in before_listeners if row["port"] == fixture.API_PORT):
        raise RuntimeError("Existing API listener belongs to another process")
    with closing(fixture.connect(fixture.GUIDB, readonly=True)):
        pass
    before_pg_pid = int((fixture.DATA / "postmaster.pid").read_text(encoding="utf-8").splitlines()[0])
    before_sql = fixture.snapshot(fixture.GUIDB)
    if before_sql["revisions"] != ["0057_chat_contacts"]:
        raise RuntimeError("GUI fixture is not at the expected completed acceptance revision; do not start")
    before_backups = backups(LAUNCHER / "artifacts/server-control-center/runtime/database-backups", fixture.GUIDB)
    environment = fixture.env(fixture.GUIDB)
    environment.update(ARENA_POSTGRES_HOME=str(fixture.PG.parent), ARENA_POSTGRES_DATA=str(fixture.DATA))
    started = False
    with patch.dict(os.environ, environment, clear=True):
        controller = ControlRuntime(LAUNCHER)
        controller.python = Path(sys.executable)
        controller.discover()  # Read-only actual backend interpreter/config probe.
        if controller._target() != target:
            raise RuntimeError("Second controller target differs from live registry; no START/STOP performed")
        # A final real identity/health observation immediately precedes START.
        if process_identity(registry()) != before_process:
            raise RuntimeError("Live API identity changed during read-only guards")
        health(fixture.API_PORT)
        started = True
        result = controller.start()
        preflight = controller.preflight(include_database=True)
        after_progress = controller.progress()
        second_controller_process = controller._process
    # Deliberately leave this attached controller and the GUI-owned API alive.
    after_registry = registry()
    after_process = process_identity(after_registry)
    after_pg_pid = int((fixture.DATA / "postmaster.pid").read_text(encoding="utf-8").splitlines()[0])
    after_listeners = listeners({fixture.PORT, fixture.API_PORT})
    after_health = health(fixture.API_PORT)
    after_sql = fixture.snapshot(fixture.GUIDB)
    after_backups = backups(LAUNCHER / "artifacts/server-control-center/runtime/database-backups", fixture.GUIDB)
    preparation = result.get("preparation") or {}
    checks = {row["name"]: row for row in preflight.get("checks", [])}
    assertions = {
        "actual_repeated_start_ok": result.get("ok") is True,
        "same_server_reused": result.get("reused") is True,
        "second_controller_created_no_api_process": second_controller_process is None,
        "api_process_tree_unchanged": before_process == after_process,
        "postgres_pid_unchanged": before_pg_pid == after_pg_pid,
        "listeners_unchanged": before_listeners == after_listeners,
        "zero_new_or_changed_backup": before_backups == after_backups,
        "zero_migrations": preparation.get("migrated_revisions") == [],
        "plan_only": preparation.get("plan_only") is True,
        "same_sql_records_revision": json.dumps(before_sql) == json.dumps(after_sql),
        "readiness_contract_200_ready": after_health["status_code"] == 200 and after_health["body"].get("code") == "READY",
        "full_preflight_dependencies_ok": checks.get("dependencies", {}).get("ok") is True,
    }
    receipt = {"captured_utc": datetime.now(timezone.utc).isoformat(),
               "environment": "real second ControlRuntime on Windows PostgreSQL 15.18 fixture; not target laptop",
               "input_method": "scripted ControlRuntime.start; existing GUI and its API left running",
               "assertions": assertions, "before": {"process": before_process, "postgres_pid": before_pg_pid,
                    "listeners": before_listeners, "sql": before_sql, "backups": before_backups, "health": before_health},
               "after": {"process": after_process, "postgres_pid": after_pg_pid, "listeners": after_listeners,
                    "sql": after_sql, "backups": after_backups, "health": after_health},
               "start": result, "preflight": preflight, "progress_after_preflight": after_progress,
               "no_stop_or_restart_called": True}
    # Public runtime receipts never contain the private monitor token or DB URL.
    rendered = json.dumps(receipt, ensure_ascii=True, indent=2)
    credentials = fixture.private()
    for secret in (initial["token"], credentials["password"], credentials["jwt_secret"]):
        if secret and secret in rendered:
            raise RuntimeError("Refuse to persist a public receipt containing credentials")
    output.write_text(rendered, encoding="utf-8")
    if not all(assertions.values()):
        raise RuntimeError("Repeated START assertion failed; public receipt retained: " + str(output))
    print(json.dumps({"ok": True, "assertions": assertions, "api_parent_pid": after_process["pid"],
                      "postgres_pid": after_pg_pid, "evidence": str(output)}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    run()
