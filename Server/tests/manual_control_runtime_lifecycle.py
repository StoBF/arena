"""Scripted real STOP/START/RESTART acceptance for one marked GUI test API.

This never stops PostgreSQL. All operations are the existing ControlRuntime
methods; no kill, fallback server, fixture database change or handler bypass.
"""
from __future__ import annotations

from datetime import datetime, timezone
import argparse
import json
import os
from pathlib import Path
import sys
import threading
from unittest.mock import patch

import psutil

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import manual_control_repeated_start as helpers
from server_control.runtime import ControlRuntime


def run(from_confirmed_stopped=False):
    fixture = helpers.fixture_module()
    output = fixture.ROOT / "gui-runtime-lifecycle-real.json"
    if output.exists():
        raise RuntimeError("Lifecycle evidence already exists; preserve the prior run")
    initial = helpers.registry()
    target = initial.get("target") or {}
    if target.get("port") != fixture.API_PORT or target.get("host") != "127.0.0.1" or (target.get("database") or {}).get("name") != fixture.GUIDB:
        raise RuntimeError("Only the marked GUI acceptance server may be controlled")
    if Path(target.get("backend_root", "")).resolve() != fixture.SERVER.resolve():
        raise RuntimeError("Registry backend path differs from owned test backend")
    initial_observation = {"registered_parent_pid": initial["pid"], "registered_process_exists": psutil.pid_exists(initial["pid"])}
    if from_confirmed_stopped:
        initial_observation["api_listener_absent"] = not any(row["port"] == fixture.API_PORT for row in helpers.listeners({fixture.API_PORT}))
        if initial_observation["registered_process_exists"] or not initial_observation["api_listener_absent"] or not fixture.is_free(fixture.API_PORT):
            raise RuntimeError("Stopped-state guard is not conclusive; no lifecycle action performed")
        initial_observation["preceding_gui_stop"] = "Normal GUI-issued STOP logged at 2026-12-13T12:06:05+01:00; input source unconfirmed"
    else:
        helpers.process_identity(initial)
        helpers.health(fixture.API_PORT)
    before_sql = fixture.snapshot(fixture.GUIDB)
    if before_sql["revisions"] != ["0057_chat_contacts"]:
        raise RuntimeError("Marked GUI database is not at the completed acceptance revision")
    initial_pg = int((fixture.DATA / "postmaster.pid").read_text(encoding="utf-8").splitlines()[0])
    backup_directory = helpers.LAUNCHER / "artifacts/server-control-center/runtime/database-backups"
    before_backups = helpers.backups(backup_directory, fixture.GUIDB)
    receipt = {"captured_utc": datetime.now(timezone.utc).isoformat(),
               "environment": "real Windows PostgreSQL 15.18 disposable fixture, not laptop",
               "input_method": "scripted existing ControlRuntime lifecycle; no native GUI clicks claimed",
               "initial_postgres_pid": initial_pg, "initial_observation": initial_observation,
               "steps": [], "no_postgresql_stop_called": True}

    def persist():
        rendered = json.dumps(receipt, ensure_ascii=True, indent=2)
        private = fixture.private()
        record = helpers.registry()
        for secret in (record.get("token"), initial.get("token"), private["password"], private["jwt_secret"]):
            if secret and secret in rendered:
                raise RuntimeError("Refuse to persist credentials in public lifecycle receipt")
        output.write_text(rendered, encoding="utf-8")

    def pg_unchanged():
        return int((fixture.DATA / "postmaster.pid").read_text(encoding="utf-8").splitlines()[0]) == initial_pg

    def launched(label, result, controller):
        record = helpers.registry()
        process = helpers.process_identity(record)
        listeners = helpers.listeners({fixture.PORT, fixture.API_PORT})
        api_listeners = [row for row in listeners if row["port"] == fixture.API_PORT]
        prepared = result.get("preparation_state") or {}
        observed_health = helpers.health(fixture.API_PORT)
        step = {"label": label, "utc": datetime.now(timezone.utc).isoformat(), "result": result,
                "process": process, "listeners": listeners, "health": observed_health,
                "postgres_pid_unchanged": pg_unchanged(),
                "one_logical_api": bool(api_listeners) and all(row["pid"] in process["tree_pids"] for row in api_listeners),
                "zero_new_or_changed_backups": helpers.backups(backup_directory, fixture.GUIDB) == before_backups,
                "zero_migrations": prepared.get("migrated_revisions") == [],
                "sql_unchanged": json.dumps(fixture.snapshot(fixture.GUIDB)) == json.dumps(before_sql)}
        receipt["steps"].append(step)
        persist()
        if not result.get("ok") or not all(step[key] for key in ("postgres_pid_unchanged", "one_logical_api",
                                      "zero_new_or_changed_backups", "zero_migrations", "sql_unchanged")):
            raise RuntimeError("Launch acceptance failed; original result preserved in " + str(output))
        return controller._process

    environment = fixture.env(fixture.GUIDB)
    environment.update(ARENA_POSTGRES_HOME=str(fixture.PG.parent), ARENA_POSTGRES_DATA=str(fixture.DATA))
    with patch.dict(os.environ, environment, clear=True):
        controller = ControlRuntime(helpers.LAUNCHER)
        controller.python = Path(sys.executable)
        controller.discover()
        if controller._target() != target:
            raise RuntimeError("Second controller target differs; no STOP/START/RESTART performed")
        peer_exit = {}
        if from_confirmed_stopped:
            initial_start = controller.start()
            initial_process = launched("start_from_confirmed_stopped", initial_start, controller)
            stopped = controller.stop()
            peer_exit["code"] = initial_process.returncode if initial_process else None
            stop_label = "stop_first_scripted_start"
        else:
            attached = controller.start()
            if not attached.get("ok") or not attached.get("reused") or controller._process is not None:
                raise RuntimeError("Could not attach the exact healthy marked GUI API; no STOP performed")
            peer = psutil.Process(initial["pid"])
            def wait_peer():
                try:
                    peer_exit["code"] = peer.wait(timeout=60)
                except Exception as exc:
                    peer_exit["error"] = type(exc).__name__
            waiter = threading.Thread(target=wait_peer, name="acceptance-exit-code", daemon=True)
            waiter.start()
            stopped = controller.stop()
            waiter.join(timeout=3)
            stop_label = "stop_original_gui_api"
        stop_step = {"label": stop_label, "utc": datetime.now(timezone.utc).isoformat(),
                     "result": stopped, "exit": dict(peer_exit), "postgres_pid_unchanged": pg_unchanged(),
                     "api_listener_absent": not any(row["port"] == fixture.API_PORT for row in helpers.listeners({fixture.API_PORT}))}
        receipt["steps"].append(stop_step)
        persist()
        if not stopped.get("ok") or not stop_step["api_listener_absent"] or not stop_step["postgres_pid_unchanged"]:
            raise RuntimeError("Normal peer STOP failed; preserved in " + str(output))
        first = controller.start()
        first_process = launched("start_after_stop", first, controller)
        restarted = controller.restart()
        first_exit = first_process.returncode if first_process else None
        second_process = launched("restart", restarted, controller)
        receipt["steps"][-1]["previous_owned_process_exit_code"] = first_exit
        last_stop = controller.stop()
        last_exit = second_process.returncode if second_process else None
        last_step = {"label": "final_stop", "utc": datetime.now(timezone.utc).isoformat(),
                     "result": last_stop, "exit_code": last_exit, "postgres_pid_unchanged": pg_unchanged(),
                     "api_listener_absent": not any(row["port"] == fixture.API_PORT for row in helpers.listeners({fixture.API_PORT}))}
        receipt["steps"].append(last_step)
        receipt["final_backups_unchanged"] = helpers.backups(backup_directory, fixture.GUIDB) == before_backups
        receipt["final_sql_unchanged"] = json.dumps(fixture.snapshot(fixture.GUIDB)) == json.dumps(before_sql)
        receipt["ok"] = (last_stop.get("ok") is True and last_exit == 0 and first_exit == 0
                         and last_step["api_listener_absent"] and last_step["postgres_pid_unchanged"]
                         and receipt["final_backups_unchanged"] and receipt["final_sql_unchanged"])
        persist()
        if not receipt["ok"]:
            raise RuntimeError("Final lifecycle assertion failed; preserved in " + str(output))
    print(json.dumps({"ok": True, "input_method": receipt["input_method"], "final_api_stopped": True,
                      "postgres_pid": initial_pg, "postgres_left_running": True,
                      "peer_exit": peer_exit, "owned_exit_codes": [first_exit, last_exit], "evidence": str(output)}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-confirmed-stopped", action="store_true")
    run(parser.parse_args().from_confirmed_stopped)
