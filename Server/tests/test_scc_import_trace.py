"""Offline Windows import-probe trace controls; no lifespan, sockets or database."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tests.test_stage3_4a_scc_faults import runner_backend
from server_control import runtime


def observation(env, folder):
    folder.mkdir()
    (folder / ".scc-qa-trace").touch()
    hook = Path(__file__).with_name("scc_import_trace")
    return dict(env, PYTHONPATH=os.pathsep.join([str(hook), env["PYTHONPATH"]]),
                SCC_QA_TRACE_DIR=str(folder))


def records(folder):
    trace, = folder.glob("child-*.jsonl")
    raw = trace.read_text(encoding="ascii")
    assert "private-marker" not in raw and "DATABASE_URL" not in raw
    rows = [json.loads(line) for line in raw.splitlines()]
    assert rows[0]["event"] == "python"
    assert all(r["kind"] == "imports" for r in rows)
    assert [r["seq"] for r in rows] == list(range(1, len(rows) + 1))
    return rows


def test_flushed_progress_survives_killed_import(runner_backend, tmp_path):
    argv, backend, env = runner_backend
    folder = tmp_path / "timeout"
    (backend / "app/main.py").write_text(
        "import os,time\nassert 'SCC_QA_TRACE_DIR' not in os.environ\n"
        "secret = 'private-marker'\ntime.sleep(25)\n", encoding="utf-8")
    # Only the artificial stall uses a short test limit. The real controller
    # retains its own 40 s timeout, including in acceptance.
    with pytest.raises(subprocess.TimeoutExpired):
        runtime._run(argv, cwd=backend, env=observation(env, folder), timeout=10)
    rows = records(folder)
    assert any(r.get("module") == "app.main" and r["event"] == "import_begin" for r in rows)
    assert any(r["event"] == "progress" and any(x[0] == "app.main" for x in r["stack"]) for r in rows)
    assert not any(r["event"] == "atexit" for r in rows)
    assert not runtime.psutil.pid_exists(rows[0]["pid"])


def test_trace_preserves_failure_protocol(runner_backend, tmp_path):
    argv, backend, env = runner_backend
    (backend / "app/main.py").write_text(
        "raise ImportError('bad import password=private-marker')\n", encoding="utf-8")
    folder = tmp_path / "error"
    ordinary, traced = (runtime._run(argv, cwd=backend, env=child, timeout=40)
                        for child in (env, observation(env, folder)))
    assert ordinary.returncode == traced.returncode == 2
    assert runtime._json_output(ordinary.stdout) == runtime._json_output(traced.stdout)
    assert "private-marker" not in traced.stdout + traced.stderr
    rows = records(folder)
    assert rows[-1]["event"] == "atexit"
    assert any(not r["ok"] and r.get("module") == "app.main" for r in rows if r["event"] == "import_end")
