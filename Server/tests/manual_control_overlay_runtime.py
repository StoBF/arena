"""Real lifecycle acceptance of the exact published individual-file overlay.

Existing BAT discovery is separate evidence. All START/STOP/RESTART actions
here are explicitly SCRIPTED calls to the very same overlaid ControlRuntime.
No alternate launcher, production source edit, archive or PostgreSQL stop.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
import urllib.request

import psutil

WORKSPACE = Path(__file__).resolve().parents[2]
ROOT = WORKSPACE / "Server/test-results/compatibility-overlay-20261213"
INSTALLATION = ROOT / "previous-installation"
LAUNCHER = INSTALLATION / "ARENA_SERVER_ONE_LUNCHER"
SERVER = INSTALLATION / "Server"


def fixture_module():
    spec = importlib.util.spec_from_file_location("overlay_owned_fixture", WORKSPACE / "Server/tests/manual_control_startup_pg15.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.checked_root()
    return module


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def listeners(port):
    return sorted([{"address": value.laddr.ip, "port": value.laddr.port, "pid": value.pid}
                   for value in psutil.net_connections(kind="inet")
                   if value.status == psutil.CONN_LISTEN and value.laddr.port == port],
                  key=lambda value: (value["address"], value["pid"] or -1))


def run(run_id="20261213"):
    global ROOT, INSTALLATION, LAUNCHER, SERVER
    if run_id not in {"20261213", "20261214"}:
        raise RuntimeError("This fixture only owns explicitly named acceptance databases")
    ROOT = WORKSPACE / ("Server/test-results/compatibility-overlay-" + run_id)
    INSTALLATION = ROOT / "previous-installation"
    LAUNCHER, SERVER = INSTALLATION / "ARENA_SERVER_ONE_LUNCHER", INSTALLATION / "Server"
    sys.path.insert(0, str(LAUNCHER / "scripts"))
    from server_control.runtime import ControlRuntime
    f = fixture_module()
    if run_id == "20261214":
        f.OVERLAYDB, f.OVERLAYRESTORE = f.NEXT_OVERLAYDB, f.NEXT_OVERLAYRESTORE
        f.OVERLAY_API_PORT = f.NEXT_OVERLAY_API_PORT
    output = ROOT / "RUNTIME_RESULT.json"
    if output.exists():
        raise RuntimeError("Overlay runtime acceptance already has evidence; preserve the first run")
    proof = json.loads((ROOT / "RESULT.json").read_text(encoding="utf-8"))
    if proof.get("ok") is not True or proof.get("replacement_count") != len(proof.get("replacement_files") or {}):
        raise RuntimeError("Exact overlay source proof is missing")
    for relative, expected in proof["replacement_files"].items():
        path = (INSTALLATION / relative).resolve()
        if not path.is_relative_to(INSTALLATION.resolve()) or sha(path) != expected:
            raise RuntimeError("An overlaid source file changed after the exact-copy test: " + relative)
    if not Path(sys.modules["server_control.runtime"].__file__).resolve().is_relative_to(LAUNCHER.resolve()):
        raise RuntimeError("This helper did not import the exact overlaid ControlRuntime")
    if listeners(f.OVERLAY_API_PORT) or not f.is_free(f.OVERLAY_API_PORT):
        raise RuntimeError("Overlay API port is occupied; do not create an alternate instance")
    initial = f.snapshot(f.OVERLAYDB)
    if initial["revisions"] != ["0053_recipe_widget_policy"]:
        raise RuntimeError("Fresh owned overlay database is not at revision 0053")
    with closing(f.connect(f.OVERLAYDB, readonly=True)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT current_database(),inet_server_port(),current_setting('data_directory'),system_identifier::text,version() FROM pg_control_system()")
        name, port, data, system_id, version = cursor.fetchone()
    pg_pid = int((f.DATA / "postmaster.pid").read_text(encoding="utf-8").splitlines()[0])
    with closing(f.connect(f.OVERLAYRESTORE, readonly=True)) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema')")
        if cursor.fetchone()[0]:
            raise RuntimeError("Owned restore database is not empty; no reset or restore performed")
    backup_directory = LAUNCHER / "artifacts/server-control-center/runtime/database-backups"
    initial_backups = sorted(str(path) for path in backup_directory.glob(f.OVERLAYDB + "-*.sql"))
    if initial_backups:
        raise RuntimeError("Unexpected earlier overlay backups; preserve and inspect before acceptance")
    receipt = {"baseline": "reconstructed mixed installation, actual laptop baseline unavailable",
               "input_method": "SCRIPTED same overlaid ControlRuntime; actual BAT discovery is separate evidence",
               "started_utc": datetime.now(timezone.utc).isoformat(), "sql_identity": {
                   "database": name, "port": port, "data_directory": data, "system_identifier": system_id,
                   "server_version": version, "postmaster_pid": pg_pid},
               "before": initial, "source_proof": str(ROOT / "RESULT.json"), "steps": [],
               "no_postgresql_stop_called": True}

    def persist():
        rendered = json.dumps(receipt, ensure_ascii=True, indent=2)
        secrets = f.private()
        sensitive = [secrets["password"], secrets["jwt_secret"]]
        registry_path = LAUNCHER / "artifacts/server-control-center/runtime/.private/managed-api.json"
        if registry_path.exists():
            sensitive.append(json.loads(registry_path.read_text(encoding="utf-8")).get("token"))
        if any(value and value in rendered for value in sensitive):
            raise RuntimeError("Refuse to persist credentials in public overlay evidence")
        output.write_text(rendered, encoding="utf-8")

    def pg_same():
        return int((f.DATA / "postmaster.pid").read_text(encoding="utf-8").splitlines()[0]) == pg_pid

    def observed_ready(label, result):
        step = {"label": label, "utc": datetime.now(timezone.utc).isoformat(), "result": result,
                "postgres_pid_unchanged": pg_same()}
        receipt["steps"].append(step)
        persist()
        if result.get("ok") is not True:
            raise RuntimeError("Overlaid runtime failed; its original result is preserved: " + str(output))
        registry = json.loads((LAUNCHER / "artifacts/server-control-center/runtime/.private/managed-api.json").read_text(encoding="utf-8"))
        target = registry.get("target") or {}
        if target.get("port") != f.OVERLAY_API_PORT or (target.get("database") or {}).get("name") != f.OVERLAYDB or Path(target.get("backend_root", "")).resolve() != SERVER.resolve():
            raise RuntimeError("Managed registry selected a foreign target")
        parent = psutil.Process(registry["pid"])
        if parent.create_time() != registry["created"] or parent.exe() != registry["executable"]:
            raise RuntimeError("Managed process identity changed during observation")
        tree = [parent, *parent.children(recursive=True)]
        tree_pids = {value.pid for value in tree}
        actual_listeners = listeners(f.OVERLAY_API_PORT)
        step["process"] = {"parent_pid": parent.pid, "tree_pids": sorted(tree_pids), "os_process_count": len(tree),
                           "executable": parent.exe()}
        step["listeners"] = actual_listeners
        step["one_logical_api"] = bool(actual_listeners) and all(value["pid"] in tree_pids for value in actual_listeners)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{f.OVERLAY_API_PORT}/health/ready", timeout=5) as response:
            step["health"] = {"status_code": response.status, "body": json.loads(response.read())}
        request = urllib.request.Request(f"http://127.0.0.1:{f.OVERLAY_API_PORT}/control-center/status", headers={"Authorization": "Bearer " + registry["token"]})
        with opener.open(request, timeout=5) as response:
            status = json.loads(response.read())
        step["monitor"] = {key: status.get(key) for key in ("identity", "startup", "startup_complete", "shutdown_in_progress")}
        health = step["health"]
        step["strict_ready"] = health["status_code"] == 200 and health["body"].get("status") == "ready" and health["body"].get("ready") is True and health["body"].get("code") == "READY"
        tasks = (status.get("startup") or {}).get("tasks") or {}
        step["required_tasks_running"] = all(tasks.get(key, {}).get("present") is True and tasks[key].get("done") is False
                                              for key in ("cleanup_task", "auctions_task", "crafting_task"))
        persist()
        if not all(step[key] for key in ("postgres_pid_unchanged", "one_logical_api", "strict_ready", "required_tasks_running")):
            raise RuntimeError("A real API/task/ownership observation failed; original evidence preserved")
        print(json.dumps({"phase": label, "ready": True, "api_parent_pid": parent.pid, "postgres_pid": pg_pid}), flush=True)
        return step

    environment = f.env(f.OVERLAYDB)
    environment.update(ARENA_POSTGRES_HOME=str(f.PG.parent), ARENA_POSTGRES_DATA=str(f.DATA))
    controllers = []
    with patch.dict(os.environ, environment, clear=True):
        controller = ControlRuntime(LAUNCHER)
        controllers.append(controller)
        first_result = controller.start()
        first = observed_ready("upgrade_0053_same_start", first_result)
        prepared = first_result.get("preparation_state") or {}
        if prepared.get("revision_before") != "0053_recipe_widget_policy" or prepared.get("revision_after") != "0057_chat_contacts" or len(prepared.get("migrated_revisions") or []) != 4:
            raise RuntimeError("First START did not report the actual four-revision forward upgrade")
        backup = Path(prepared.get("backup_path") or "")
        if not backup.is_file() or backup.resolve().is_relative_to(f.DATA.resolve()):
            raise RuntimeError("First START did not retain a valid backup outside PGDATA")
        after = f.snapshot(f.OVERLAYDB)
        same_rows = json.dumps(initial["users"]) == json.dumps(after["users"]) and json.dumps(initial["representative_rows"]) == json.dumps(after["representative_rows"])
        if not same_rows or after["revisions"] != ["0057_chat_contacts"]:
            raise RuntimeError("Upgrade did not preserve representative records/revision")
        receipt.update(after_upgrade=after, representative_rows_preserved=same_rows,
                       backup={"path": str(backup), "size": backup.stat().st_size, "sha256": sha(backup)})
        persist()
        f.command("restore-overlay-runtime-backup", [f.PG / "psql.exe", "--no-password", "--set", "ON_ERROR_STOP=1", "--file", backup], environment=f.env(f.OVERLAYRESTORE), timeout=90)
        restored = f.snapshot(f.OVERLAYRESTORE)
        restored_ok = (restored["revisions"] == initial["revisions"] and json.dumps(restored["users"]) == json.dumps(initial["users"])
                       and json.dumps(restored["representative_rows"]) == json.dumps(initial["representative_rows"]))
        receipt.update(restored_backup=restored, restored_backup_matches_original=restored_ok)
        persist()
        if not restored_ok:
            raise RuntimeError("Full SQL backup did not restore the original 0053 data/revision")
        additional = [ControlRuntime(LAUNCHER), ControlRuntime(LAUNCHER)]
        controllers.extend(additional)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda value: value.start(), additional))
        for index, result in enumerate(results):
            repeated = observed_ready("concurrent_start_" + str(index + 1), result)
            plan = result.get("preparation") or {}
            if result.get("reused") is not True or additional[index]._process is not None or repeated["process"]["parent_pid"] != first["process"]["parent_pid"] or plan.get("migrated_revisions") != [] or plan.get("backup_path"):
                raise RuntimeError("Concurrent START did not reuse the one existing API without mutations")
        old_process = controller._process
        stopped = controller.stop()
        stop_step = {"label": "stop_after_concurrent_start", "result": stopped, "exit_code": old_process.returncode,
                     "postgres_pid_unchanged": pg_same(), "api_listener_absent": not listeners(f.OVERLAY_API_PORT)}
        receipt["steps"].append(stop_step)
        persist()
        if stopped.get("ok") is not True or stop_step["exit_code"] != 0 or not stop_step["api_listener_absent"]:
            raise RuntimeError("Normal STOP did not finish its owned API cleanly")
        after_stop = controller.start()
        observed_ready("start_after_stop", after_stop)
        second_process = controller._process
        restarted = controller.restart()
        restart = observed_ready("restart", restarted)
        restart["previous_exit_code"] = second_process.returncode
        final_process = controller._process
        final_stop = controller.stop()
        final_exit = final_process.returncode
        final_backups = sorted(str(path) for path in backup_directory.glob(f.OVERLAYDB + "-*.sql"))
        final_rows = f.snapshot(f.OVERLAYDB)
        receipt.update(final_stop=final_stop, final_exit_code=final_exit, final_api_listener_absent=not listeners(f.OVERLAY_API_PORT),
                       postgres_pid_unchanged=pg_same(), final_backups=final_backups,
                       only_one_backup_created=final_backups == [str(backup)], final_rows=final_rows,
                       no_extra_migrations_after_first=all((value.get("preparation_state") or {}).get("migrated_revisions") == [] for value in (after_stop, restarted)))
        receipt["ok"] = (final_stop.get("ok") is True and final_exit == 0 and second_process.returncode == 0
                         and receipt["final_api_listener_absent"] and receipt["postgres_pid_unchanged"]
                         and receipt["only_one_backup_created"] and receipt["no_extra_migrations_after_first"]
                         and json.dumps(final_rows) == json.dumps(after))
        persist()
        if not receipt["ok"]:
            raise RuntimeError("Final overlaid lifecycle acceptance failed; original results preserved")
    print(json.dumps({"ok": True, "input_method": receipt["input_method"], "revision_before": initial["revisions"],
                      "revision_after": after["revisions"], "backup_restored_original": restored_ok,
                      "concurrent_starts_reused_one_api": True, "all_owned_api_exit_codes": [old_process.returncode, second_process.returncode, final_exit],
                      "final_api_stopped": True, "postgres_left_running": True, "postgres_pid": pg_pid,
                      "evidence": str(output)}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", choices=("20261213", "20261214"), default="20261213")
    run(parser.parse_args().run_id)
