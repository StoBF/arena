"""Regression tests for the acceptance harness; no project settings, app, or database."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from tests import stage3_4a_budget as support


class FakeJob:
    def __init__(self, name=None):
        self.name = name
        self.used, self.active, self.total = 0, 1, 1

    def sample(self):
        return self.used, self.total, self.active

    def close(self):
        pass

    def cancel_probe(self):
        self.cancelled = True


@pytest.fixture
def rig(tmp_path, monkeypatch):
    class Bench:
        mono = 100
        spawned = []
        cooperative = True

        def budget(self, **kw):
            instance = support.Budget(tmp_path, **kw)
            instance.clock = lambda: self.mono
            return instance

    bench = Bench()

    class Child:
        returncode = None
        pid = 123

        def __init__(self, argv, **kwargs):
            self.stop = Path(kwargs["env"]["ARENA_QA_BUDGET_STOP"])
            bench.spawned.append(self)

        def communicate(self, timeout=None):
            if bench.cooperative and self.stop.exists():
                self.returncode = 0
            if self.returncode is None:
                bench.mono += timeout
                raise subprocess.TimeoutExpired("owned fixture", timeout)
            return b"private output", None

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = 124

    monkeypatch.setattr(support, "_Job", FakeJob)
    monkeypatch.setattr(support.subprocess, "Popen", Child)
    monkeypatch.setattr(support.time, "time", lambda: 1700000000 + bench.mono)
    return bench


def test_history_command_refused_with_38_78_seconds_remaining(rig):
    with rig.budget(cleanup_wall_s=15) as b:
        rig.mono += 5361.222
        row = b.run("history.py fresh", ["history.py", "fresh"], wall_s=220, cpu_s=45)
        assert row["before"]["remaining_wall_s"] == pytest.approx(38.778)
        assert row["status"] == "NOT RUN" and not rig.spawned
        assert b.finish()["budget_pass"]


@pytest.mark.parametrize("wall,cpu,reason", [(5220, 1, "wall_s"), (1, 1350, "cpu_s")])
def test_exact_edge_keeps_cleanup_and_does_not_spawn(rig, wall, cpu, reason):
    with rig.budget() as b:
        result = b.run("test", ["unused"], wall_s=wall, cpu_s=cpu)
        assert result["status"] == "NOT RUN" and reason in result["reason"]
        assert not rig.spawned


def test_pause_and_resume_charge_idle_and_cpu_once(rig):
    with rig.budget() as first:
        rig.mono += 25
        first.job.used = 23.5
        assert first.remaining() == first.remaining() == (5375, 1376.5)
    rig.mono += 12
    with rig.budget() as second:
        assert second.remaining() == (5363, 1376.5)
        second.job.used = 2
        assert second.remaining() == (5363, 1374.5)
        assert second.finish()["last"]["cpu_s"] == 25.5
    with pytest.raises(support.BudgetError), rig.budget():
        pytest.fail("sealed run reused")


def test_overlapping_supervisors_and_reused_command_labels_fail_closed(rig):
    with rig.budget() as first:
        with pytest.raises(support.BudgetError), rig.budget():
            pytest.fail("concurrent lock acquired")
        first.run("reserved", ["unused"], wall_s=5400, cpu_s=1)
        with pytest.raises(support.BudgetError, match="reused"):
            first.run("reserved", ["unused"], wall_s=5400, cpu_s=1)
        assert not rig.spawned


@pytest.mark.parametrize("edit", ["remove", "corrupt", "change", "rewind", "live", "limits"])
def test_accounting_loss_never_allocates_a_fresh_budget(rig, edit):
    with rig.budget() as b:
        if edit == "live":
            b.job.active = b.job.total = 2
    if edit == "remove":
        b.path.unlink()
    if edit == "corrupt":
        b.path.write_text("invalid")
    if edit == "change":
        doc = json.loads(b.path.read_text())
        doc["start"] += 1
        b.path.write_text(json.dumps(doc))
    if edit == "rewind":
        rig.mono -= 5
    limits = {"cpu_s": 1000} if edit == "limits" else {}
    with pytest.raises(support.BudgetError), rig.budget(**limits):
        pytest.fail("resumed without reliable accounting")


def test_cpu_fallback_is_incomplete_not_a_passing_estimate(rig, monkeypatch):
    def unsupported():
        raise OSError("no nested Job support")
    monkeypatch.setattr(support, "_Job", unsupported)
    with rig.budget() as b:
        result = b.run("cannot-account", ["unused"], wall_s=1, cpu_s=1)
        assert result["status"] == "NOT RUN" and not rig.spawned
        final = b.finish()
        assert final["cpu_coverage"] == "incomplete" and not final["budget_pass"]


def test_cpu_counter_regression_blocks_new_work(rig):
    with rig.budget() as b:
        b.job.used = 200
        assert b.remaining()[1] == 1200
        b.job.used -= 1
        result = b.run("not-safe", ["unused"], wall_s=1, cpu_s=1)
        assert result["status"] == "NOT RUN" and not b.finish()["budget_pass"]


@pytest.mark.parametrize("service", [False, True])
def test_hang_signals_the_child_first_and_never_terminates_a_service(rig, service):
    rig.cooperative = service
    with rig.budget(grace_s=1) as b:
        row = b.run("hang", ["fixture"], wall_s=5, cpu_s=5, service=service)
        assert row["status"] == "FAIL" and row["reason"] == "wall deadline"
        assert rig.spawned[0].stop.is_file()
        assert bool(row.get("forced")) == (not service)
        assert row["returncode"] == (0 if service else 124)
        assert row["elapsed_s"] <= 5.21
        assert b.finish()["last"]["active_processes"] == 1
        assert b"private output" not in b.path.read_bytes()


def test_cleanup_still_runs_after_overrun_without_claiming_pass(rig, monkeypatch):
    def done(child, timeout):
        child.returncode = 0
        rig.mono += 1
        return b"clean", None
    monkeypatch.setattr(support.subprocess.Popen, "communicate", done)
    with rig.budget() as b:
        rig.mono += 5401
        assert b.run("work", ["unused"], wall_s=10, cpu_s=1)["status"] == "NOT RUN"
        row = b.run("teardown", ["owned"], wall_s=30, cpu_s=3, cleanup=True, service=True)
        assert row["returncode"] == 0 and len(rig.spawned) == 1
        final = b.finish()
        assert final["emergency_cleanup"] and not final["budget_pass"]


@pytest.mark.skipif(os.name != "nt", reason="requires actual Windows Job Objects")
def test_real_windows_short_lived_descendants_hang_and_cleanup(tmp_path):
    # Isolate the supervisor itself: a process cannot remove itself from a
    # Job Object. The short workers finish before a 5-second sampler could
    # reliably see them. Querying the job repeatedly does not add their CPU.
    program = r'''
import json, sys, time
from tests.stage3_4a_budget import Budget
burn = "import time\nstart=time.process_time()\nwhile time.process_time()-start<0.08: pass\nprint(time.process_time()-start)"
parent = "import subprocess,sys\nfor i in range(3): subprocess.run([sys.executable,'-B','-c',sys.argv[1]],check=True)"
with Budget(sys.argv[1], grace_s=0.6) as b:
    assert b.contains(__import__('os').getpid())
    a = b.run("cpu", [sys.executable, "-B", "-c", parent, burn], wall_s=160, cpu_s=60, service=True)
    assert a["status"]=="PASS", (a["status"],a.get("reason"),a["before"])
    requested = sum(map(float, a.pop("output").splitlines()))
    assert requested>=0.24 and a["measured_cpu_s"]>=requested - 0.04
    # Windows venv redirectors can contribute a short-lived shim per launch.
    assert a["processes_created"]>=4 and a["after"]["active_processes"]==1
    assert b.snapshot()["cpu_s"] - a["after"]["cpu_s"] < 0.2
    h = b.run("hang", [sys.executable,"-B","-c","import time; time.sleep(360)"],wall_s=4,cpu_s=10)
    assert h["status"]=="FAIL" and h.get("forced"), h
    for _ in range(100):
        if b.snapshot()["active_processes"]==1: break
        time.sleep(0.05)
    end=b.finish()
    assert end["budget_pass"] and end["last"]["active_processes"]==1
    print(json.dumps({"requested_s":requested,"tree_s":a["measured_cpu_s"],"processes":a["processes_created"],
                      "deadline":h["status"],"after":end["last"]}))
'''
    result = subprocess.run([sys.executable, "-B", "-c", program, str(tmp_path)],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True,
                            timeout=210, text=True, check=False)
    assert result.returncode == 0, result.stderr
    print(result.stdout.strip())

def test_separate_rescue_bound_is_preserved_once(rig):
    with rig.budget() as b:
        b.debit_external_bound("verified-external-stop", 240)
        assert b.remaining()[1] == 1160
        with pytest.raises(support.BudgetError):
            b.debit_external_bound("verified-external-stop", 240)
    with rig.budget() as b:
        assert b.run("would-use-cleanup", ["unused"], wall_s=10, cpu_s=1110)["status"] == "NOT RUN"
        assert b.remaining()[1] == 1160
        assert b.finish()["budget_pass"]

def test_code_revision_inherits_deadline_and_cpu_and_cannot_fork(rig, tmp_path):
    with rig.budget() as first:
        rig.mono += 80
        first.job.used = 73
        first.debit_external_bound("support", 10)
        first.finish()
    sealed = first.path.read_bytes()
    rig.mono += 19
    def series(name):
        b = support.Budget(tmp_path / name, predecessor=tmp_path)
        b.clock = lambda: rig.mono
        return b
    with series('next') as second:
        assert second.remaining() == (5301, 1317)
        assert second.run('too much', ['no'], wall_s=5121, cpu_s=1)['status'] == 'NOT RUN'
        second.job.used = 5
        assert second.finish()['last']['cpu_s'] == 78
    assert first.path.read_bytes() == sealed
    with pytest.raises(support.BudgetError), series('other'):
        pytest.fail('must not branch a sealed deadline')

def test_incomplete_predecessor_cannot_be_used_as_new_budget(rig, tmp_path):
    with rig.budget() as first:
        first.job.active = first.job.total = 2
        assert not first.finish()['budget_pass']
    b = support.Budget(tmp_path / 'unsafe', predecessor=tmp_path)
    b.clock = lambda: rig.mono
    with pytest.raises(support.BudgetError), b:
        pytest.fail('incomplete coverage should fail closed')
