"""Windows SCM ownership regressions: no live service, process, port or database access."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ARENA_SERVER_ONE_LUNCHER/scripts"))
from server_control import postgres

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows SCM ownership proof")
SELECTED_PORT = 51980
SERVICE_PORT = 55432


@pytest.fixture
def scm(tmp_path, monkeypatch):
    selected = tmp_path / "selected" / "data"
    other = tmp_path / "other service" / "data"
    binary = other.parent / "bin"
    for path in (selected, other, binary):
        path.mkdir(parents=True)
    ctl, master = binary / "pg_ctl.exe", binary / "postgres.exe"
    ctl.touch()
    master.touch()
    pid_file = other / "postmaster.pid"
    lines = ["5224", str(other), "1797751000", str(SERVICE_PORT), "", "localhost", "0 0", "ready   "]
    pid_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    service = dict(name="postgresql-fixture", display_name="PostgreSQL fixture", pid=3924,
                   status="running", start_type="automatic", executable=str(ctl), data_directory=str(other))

    def row(pid, parent, created, exe):
        return dict(pid=pid, parent_pid=parent, created=created, name=exe.name,
                    executable=str(exe), data_directory=None, inspection_error="AccessDenied")

    processes = [row(3924, 800, 1797750998.5, ctl), row(5224, 3924, 1797751000.2, master),
                 row(5712, 5224, 1797751001.1, master), row(5812, 5224, 1797751001.2, master)]
    inventory = dict(errors=[], services=[service], processes=processes,
                     listeners=[dict(host="127.0.0.1", port=SERVICE_PORT, pid=5224)])
    live = {r["pid"]: deepcopy(r) for r in processes}

    def process(pid):
        if pid not in live:
            raise postgres.psutil.NoSuchProcess(pid)
        p = live[pid]
        if p.get("unreadable"):
            raise postgres.psutil.AccessDenied(pid)
        return SimpleNamespace(pid=pid, is_running=lambda: p.get("running", True),
                               ppid=lambda: p["parent_pid"], name=lambda: p["name"],
                               create_time=lambda: p["created"], exe=lambda: p["executable"])

    current = dict(pid=3924, status="running", binpath=f'"{ctl}" runservice -D "{other}"')

    def lookup(name):
        assert name == service["name"]
        return SimpleNamespace(as_dict=lambda: current.copy())

    def data_directory(argv, *args, **kwargs):
        assert Path(argv[0]) == master
        assert list(argv[1:4]) == ["-C", "data_directory", "-D"]
        assert Path(argv[4]) == Path(service["data_directory"])
        return str(other)

    monkeypatch.setattr(postgres.psutil, "Process", process)
    monkeypatch.setattr(postgres.psutil, "win_service_get", lookup)
    monkeypatch.setattr(postgres, "_command", data_directory)
    return SimpleNamespace(selected=selected, other=other, file=pid_file, lines=lines, current=current,
                           service=service, inventory=inventory, processes=processes, live=live)


def test_unrelated_verified_running_scm_tree_is_not_the_stopped_target(scm):
    before = scm.file.read_bytes()
    assert postgres._stopped_inventory_blocker(scm.inventory, scm.selected, SELECTED_PORT) is None
    assert postgres._stopped_inventory_blocker(scm.inventory, scm.selected)
    assert postgres._stopped_inventory_blocker(scm.inventory, scm.other, SELECTED_PORT)
    assert scm.file.read_bytes() == before and not (scm.selected / "postmaster.pid").exists()


def test_service_config_redirecting_to_selected_pgdata_is_not_unrelated(scm, monkeypatch):
    monkeypatch.setattr(postgres, "_command", lambda *a, **k: str(scm.selected))
    assert postgres._stopped_inventory_blocker(scm.inventory, scm.selected, SELECTED_PORT)


@pytest.mark.parametrize("change", ["pid", "status", "binpath"])
def test_changed_service_during_proof_blocks(scm, change):
    scm.current[change] = {"pid": 6200, "status": "stopped",
                           "binpath": f'"{scm.service["executable"]}" runservice -D "{scm.selected}"'}[change]
    assert postgres._stopped_inventory_blocker(scm.inventory, scm.selected, SELECTED_PORT)


@pytest.mark.parametrize("fault", [
    "inventory_denied", "unregistered", "stopped_service", "wrong_scm_pid", "unknown_data",
    "selected_data", "other_error", "missing_exe", "extra_unknown", "selected_starting",
    "wrong_listener_owner", "no_listener", "missing_pidfile",
])
def test_independent_inventory_ambiguity_still_blocks(scm, fault):
    inventory = scm.inventory
    if fault == "inventory_denied":
        inventory["errors"].append("SCM: AccessDenied")
    elif fault == "unregistered":
        inventory["services"].clear()
    elif fault == "stopped_service":
        scm.service["status"] = "stopped"
    elif fault == "wrong_scm_pid":
        scm.service["pid"] = 8100
    elif fault == "unknown_data":
        scm.service["data_directory"] = None
    elif fault == "selected_data":
        scm.service["data_directory"] = str(scm.selected)
    elif fault == "other_error":
        scm.processes[-1]["inspection_error"] = "NoSuchProcess"
    elif fault == "missing_exe":
        scm.processes[1]["executable"] = None
    elif fault == "extra_unknown":
        scm.processes.append(dict(scm.processes[-1], pid=6000, parent_pid=9999))
    elif fault == "selected_starting":
        row = dict(scm.processes[1], pid=6001, parent_pid=9999, data_directory=str(scm.selected))
        del row["inspection_error"]
        scm.processes.append(row)
    elif fault == "wrong_listener_owner":
        inventory["listeners"][0]["pid"] = 5712
    elif fault == "no_listener":
        inventory["listeners"].clear()
    elif fault == "missing_pidfile":
        # Point at another private directory without creating or deleting a lock.
        empty = scm.other.parent / "empty"
        empty.mkdir()
        scm.service["data_directory"] = str(empty)
    assert postgres._stopped_inventory_blocker(inventory, scm.selected, SELECTED_PORT)


@pytest.mark.parametrize(("line", "replacement"), [
    (0, "9876"), (1, "wrong_data"), (2, "1797750990"), (3, "55431"), (7, "starting"),
])
def test_service_pidfile_must_prove_the_exact_ready_postmaster(scm, line, replacement):
    scm.lines[line] = replacement
    scm.file.write_text("\n".join(scm.lines) + "\n", encoding="utf-8")
    assert postgres._stopped_inventory_blocker(scm.inventory, scm.selected, SELECTED_PORT)


@pytest.mark.parametrize("pid", [3924, 5224, 5712])
@pytest.mark.parametrize("change", ["created", "executable", "gone", "unreadable"])
def test_fresh_identity_recheck_must_match_every_process(scm, pid, change):
    if change == "created":
        scm.live[pid]["created"] += 30
    elif change == "executable":
        scm.live[pid]["executable"] = str(scm.selected / Path(scm.live[pid]["executable"]).name)
    elif change == "gone":
        del scm.live[pid]
    else:
        scm.live[pid]["unreadable"] = True
    assert postgres._stopped_inventory_blocker(scm.inventory, scm.selected, SELECTED_PORT)


@pytest.mark.parametrize("pid", [5224, 5712])
def test_different_parent_during_recheck_cannot_establish_membership(scm, pid):
    scm.live[pid]["parent_pid"] = 9011
    assert postgres._stopped_inventory_blocker(scm.inventory, scm.selected, SELECTED_PORT)


def test_foreign_listener_on_selected_port_still_blocks_final_launch(scm, monkeypatch, tmp_path):
    # Non-PG listeners are intentionally checked by start_existing's _port_listeners,
    # not by the SCM proof over the PostgreSQL-only inventory.
    config = {"postgres_data": str(scm.selected), "postgres_home": str(scm.selected.parent),
              "database": dict(kind="postgresql", host="127.0.0.1", port=SELECTED_PORT, name="arena_fixture_test")}
    identity = {"data_directory": str(scm.selected), "port": SELECTED_PORT}
    diagnosis = dict(configured_cluster=dict(valid=True, eligible=True, approval_identity=identity),
                     services=scm.inventory["services"], observation={"status": "STOPPED"})
    (tmp_path / "postgres-approved.json").write_text(json.dumps(
        {"version": 1, "operator_approved": True, "identity": identity}), encoding="utf-8")
    checked = []

    def final_listeners(host, port):
        checked.append((host, port))
        return [{"host": host, "port": port, "pid": 9011}]

    monkeypatch.setattr(postgres, "diagnose", lambda *_: deepcopy(diagnosis))
    monkeypatch.setattr(postgres, "_inventory", lambda: deepcopy(scm.inventory))
    monkeypatch.setattr(postgres, "_port_listeners", final_listeners)
    monkeypatch.setattr(postgres, "observe", lambda *_: {"status": "ERROR", "reason": "foreign listener"})
    monkeypatch.setattr(postgres, "_captured_command", lambda *a, **k: pytest.fail("unexpected launch"))
    result = postgres.start_existing(tmp_path, config, tmp_path)
    assert checked == [("127.0.0.1", SELECTED_PORT)]
    assert result["status"] == "BLOCKED" and not result["attempted"] and not result["started"]
    assert "foreign listener" in result["reason"]
