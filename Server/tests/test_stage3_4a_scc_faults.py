"""SCC fail-closed controls, not evidence of a successful live server start.

Run with --noconftest. No real database, installer, listener or application
lifespan. The last tests execute the actual import runner in a temporary backend.
"""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "ARENA_SERVER_ONE_LUNCHER/scripts"
sys.path.insert(0, str(SCRIPTS))
from server_control import dependencies, lifecycle, postgres, runtime


class FixtureChild:
    """Finite preparation protocol or an API double accepting only normal STOP."""

    def __init__(self, result=None):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(json.dumps(result) + "\n" if result else "")
        self.pid = 9011
        self.returncode = (0 if result["ok"] else 2) if result else None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            assert self.stdin.getvalue() == "stop\n"
            self.returncode = 0
        return self.returncode


@pytest.fixture
def panel(tmp_path, monkeypatch):
    """Keep the real START gate, receipts, failure handling and STOP path."""
    ctl = runtime.ControlRuntime(tmp_path / "test installation")
    ctl.python = Path(sys.executable)
    backend = ctl.backend_root
    (backend / "app").mkdir(parents=True)
    (backend / "app/main.py").touch()
    (backend / "requirements.txt").write_text("greenlet\n", encoding="utf-8")
    ctl.config = dict(host="127.0.0.1", port=12345, backend_root=str(backend),
        config_file=str(backend / "fixture.env"), config_sha256=None,
        settings_module=str(backend / "app/core/config.py"), settings_signature="fixture",
        database=dict(kind="postgresql", name="arena_fault_test", host="127.0.0.1", port=12346))
    state = SimpleNamespace(ctl=ctl, fault=None, calls=[], children=[], barrier=None)

    def capture(argv, *, cwd, env, timeout):
        assert Path(cwd) == backend
        if "pip" in argv:
            state.calls.append("installer")
            return 7, "installer refused password=private-canary"
        assert timeout == 35 and "--private-environment" in argv
        state.calls.append("dependencies")
        if state.fault == "dependency_timeout":
            raise subprocess.TimeoutExpired(argv, timeout, output="private-canary")
        if state.fault == "dependency_bad_exit":
            return 9, json.dumps(dict(ok=True, checks=[], _effective_environment={"SCC_TEST_VALUE":"private-canary"}))
        if state.fault == "missing":
            return 2, json.dumps(dict(ok=False, repairable=True, missing=["greenlet"], checks=[]))
        if state.fault == "driver":
            return 2, json.dumps(dict(ok=False, checks=[], repairable=False,
                driver={"ok": False}, error="NoSuchModuleError: fixture_driver"))
        return 0, json.dumps(dict(ok=True, checks=[], python=sys.executable, version="fixture",
            configuration_file=ctl.config["config_file"], settings_module=ctl.config["settings_module"],
            config_sha256=None, settings_signature="fixture",
            _effective_environment={"SCC_TEST_VALUE": "private-canary"}))

    def imports(argv, *, cwd, env, timeout):
        assert "--check-imports" in argv and timeout == 40
        assert Path(cwd) == backend and env["SCC_TEST_VALUE"] == "private-canary"
        state.calls.append("imports")
        if state.barrier is not None:
            entered, release = state.barrier
            entered.set()
            assert release.wait(10)
        if state.fault == "hung":
            raise subprocess.TimeoutExpired(argv, timeout)
        failed = state.fault == "import"
        message = {"ok": False, "error_type": "ImportError", "error": "ImportError: fixture"} if failed else {"ok": True}
        return subprocess.CompletedProcess(argv, 2 if failed else 0, json.dumps(message), "")

    def readiness(path, **kwargs):
        state.calls.append(path)
        if path == "/health/ready":
            return dict(ok=True, status_code=200, data=dict(status="ready", ready=True, code="READY"))
        assert path == "/control-center/status"
        return dict(ok=True, data={"identity": {"pid": 9011, "backend_root": str(backend)}})

    def spawn(argv, **kwargs):
        if "app.services.control_center_prepare" in argv:
            state.calls.append("prepare")
            if state.fault in ("database", "migration"):
                result = dict(event="result", ok=False, complete=True, stage=state.fault,
                    code="DATABASE_UNAVAILABLE" if state.fault == "database" else "MIGRATION_FAILED",
                    message="fixture fault password=private-canary")
                if state.fault == "migration":
                    result.update(failed_revision="pending_fixture", backup_path="retained.sql")
            else:
                result = dict(event="result", ok=True, complete=True, stage="prepared", needs_upgrade=False)
            child = FixtureChild(result)
        else:
            assert Path(argv[-1]).name == "runner.py"
            state.calls.append("api")
            child = FixtureChild()
        state.children.append(child)
        return child

    monkeypatch.setattr(ctl, "discover", lambda: ctl.config)
    monkeypatch.setattr(ctl, "_port_free", lambda: state.fault != "port")
    monkeypatch.setattr(ctl, "_wait_postgres_usable", lambda: None)
    monkeypatch.setattr(ctl, "_request", readiness)
    monkeypatch.setattr(postgres, "start_existing", lambda *_: {"status": "RUNNING"})
    monkeypatch.setattr(dependencies, "_capture", capture)
    monkeypatch.setattr(runtime, "_run", imports)
    monkeypatch.setattr(subprocess, "Popen", spawn)
    monkeypatch.setattr(runtime, "psutil", SimpleNamespace(Process=lambda pid: SimpleNamespace(
        pid=pid, create_time=lambda: 1.0, children=lambda **_: [], exe=lambda: sys.executable)))
    return state


def assert_stopped(state, result):
    assert not result["ok"] and result["status"] == "ERROR"
    assert not result["owned"] and result["fastapi_state"]["status"] != "READY"
    assert "private-canary" not in json.dumps([result, state.ctl.logs()])
    assert state.ctl._prepare_process is None
    assert all(child.poll() is not None for child in state.children)
    assert "api" not in state.calls and "/health/ready" not in state.calls


def assert_repaired(state):
    state.fault = state.barrier = None
    before = len(state.calls)
    ctl = state.ctl
    result = ctl.start_action()()
    assert result["ok"] and result["fastapi_state"]["status"] == "READY", result.get("error")
    assert state.calls[before:] == ["dependencies", "imports", "prepare", "api",
                                    "/health/ready", "/control-center/status"]
    assert ctl.stop()["ok"] and not ctl.owned
    assert all(child.poll() is not None and child.stdin.closed for child in state.children)


@pytest.mark.parametrize(("fault", "cause"), [
    ("dependency_timeout", "35"), ("dependency_bad_exit", "9"),
    ("missing", "7"), ("driver", "fixture_driver"), ("import", "ImportError"),
    ("hung", "40"), ("port", "зайнят"), ("database", "DATABASE_UNAVAILABLE"),
    ("migration", "MIGRATION_FAILED"),
])
def test_failed_gate_cannot_launch_then_next_start_rechecks(panel, fault, cause):
    panel.fault = fault
    result = panel.ctl.start_action()()
    assert_stopped(panel, result)
    assert cause in result["error"]
    if fault in ("dependency_timeout", "dependency_bad_exit", "hung"):
        code = {"dependency_timeout": "DEPENDENCY_INSPECTION_TIMEOUT",
                "dependency_bad_exit": "DEPENDENCY_PROBE_EXIT_FAILED",
                "hung": "BACKEND_IMPORTS_TIMEOUT"}[fault]
        check = panel.ctl._checks["backend_imports" if fault == "hung" else "dependencies"]
        assert check["status"] == "error" and check["detail"]["code"] == code
        assert check["detail"]["elapsed_s"] >= 0
        assert panel.ctl.preparation_state["code"] == code
    assert panel.calls.count("installer") == int(fault == "missing")
    assert panel.calls.count("prepare") == int(fault in ("database", "migration"))
    if fault == "migration":
        assert "retained.sql" in result["error"] and "pending_fixture" in result["error"]
    assert_repaired(panel)


def test_second_start_in_failing_import_serialized_and_rechecked(panel):
    panel.fault = "import"
    entered, release, queued = threading.Event(), threading.Event(), threading.Event()
    panel.barrier = entered, release

    def second():
        action = panel.ctl.start_action()
        queued.set()
        return action()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(panel.ctl.start_action())
        try:
            assert entered.wait(10)
            other = pool.submit(second)
            assert queued.wait(10)
            assert panel.calls == ["dependencies", "imports"]
        finally:
            release.set()
        for future in (first, other):
            result = future.result(timeout=10)
            assert_stopped(panel, result)
            assert "ImportError" in result["error"]
    assert panel.calls == ["dependencies", "imports"] * 2
    with lifecycle.startup_lock(panel.ctl.directory, timeout=1):
        pass
    assert_repaired(panel)


def test_dependency_success_text_cannot_override_failed_exit(tmp_path, monkeypatch):
    reply = dict(ok=True, checks=[], _effective_environment={"SCC_TEST_VALUE": "private-canary"})
    monkeypatch.setattr(dependencies, "_capture", lambda *a, **k: (9, json.dumps(reply)))
    env = {"unchanged": "true"}
    result = dependencies._inspect(sys.executable, tmp_path, env, 35, private_environment=True)
    assert not result["ok"] and not result.get("repairable")
    assert env == {"unchanged": "true"} and "private-canary" not in json.dumps(result)


def test_driver_change_uses_new_dialect_even_after_success(tmp_path, monkeypatch):
    """Real SQLAlchemy driver resolution, no engine or network access."""
    monkeypatch.setattr(sys, "path", sys.path.copy())
    settings = SimpleNamespace(DATABASE_URL="postgresql+asyncpg://127.0.0.1/arena_fault_test")
    monkeypatch.setattr(dependencies, "read_backend_configuration",
                        lambda _: {"settings": settings, "metadata": {}})
    monkeypatch.setattr(dependencies, "audit_backend_capabilities", lambda _: {"ok": True})
    first = dependencies.inspect_runtime(tmp_path)
    assert first["ok"] and first["driver"]["driver"] == "asyncpg"
    settings.DATABASE_URL = "postgresql+absent_scc_fixture://127.0.0.1/arena_fault_test"
    second = dependencies.inspect_runtime(tmp_path)
    assert not second["ok"] and not second["repairable"]
    assert second["driver"]["error"] == "NoSuchModuleError"
    assert "absent_scc_fixture" in second["error"]


@pytest.fixture
def runner_backend(tmp_path):
    root = tmp_path / "private panel"
    script = root / "scripts/server_control/runner.py"
    script.parent.mkdir(parents=True)
    shutil.copyfile(SCRIPTS / "server_control/runner.py", script)
    backend = root / "Server"
    app = backend / "app"
    (app / "core").mkdir(parents=True)
    (app / "__init__.py").touch()
    (app / "core/__init__.py").touch()
    shutil.copyfile(ROOT / "Server/app/core/log_redaction.py", app / "core/log_redaction.py")
    env = {k: v for k, v in os.environ.items()
           if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE")}
    env.update(PYTHONPATH=str(SCRIPTS), PYTHONUTF8="1", ARENA_CONTROL_MANAGED="true",
               RUN_ALEMBIC_ON_STARTUP="false", ARENA_CONTROL_BACKEND_ROOT=str(backend),
               ARENA_TRAINING_ENABLED="false", ARENA_LEARNED_DODGE_ENABLED="false")
    return [sys.executable, "-B", script, "--check-imports"], backend, env


def test_actual_importer_redacts_exception(runner_backend):
    argv, backend, env = runner_backend
    (backend / "app/main.py").write_text(
        'raise ImportError("fixture import failure password=private-canary")\n', encoding="utf-8")
    result = runtime._run(argv, cwd=backend, env=env, timeout=40)
    data = runtime._json_output(result.stdout)
    assert result.returncode == 2 and not data["ok"]
    assert data["error_type"] == "ImportError" and "fixture import failure" in data["error"]
    assert "private-canary" not in result.stdout + result.stderr


def test_hung_import_reaped_with_both_output_pipes(runner_backend):
    """Short fixture timeout only. Production's 40 s is asserted on the START path.

    A Windows venv launcher may be a redirector. Check the actual importing
    Python, not just the Popen wrapper. A finite stall also bounds a broken
    runner retaining inherited pipes; such a delayed return must not pass.
    """
    argv, backend, env = runner_backend
    (backend / "app/main.py").write_text(
        "import os, sys, time\nfrom pathlib import Path\n"
        "Path('importing.pid').write_text(str(os.getpid()))\n"
        "for stream in (sys.stdout,sys.stderr):\n"
        "    print('x'*131072,file=stream,flush=True)\n"
        "Path('pipes-drained').touch()\ntime.sleep(15)\n"
        "Path('continued-after-timeout').touch()\n", encoding="utf-8")
    with pytest.raises(subprocess.TimeoutExpired):
        runtime._run(argv, cwd=backend, env=env, timeout=10)
    assert (backend / "pipes-drained").exists(), "did not reach the controlled import stall"
    pid = int((backend / "importing.pid").read_text())
    assert not (backend / "continued-after-timeout").exists(), "orphan ran to completion"
    assert not runtime.psutil.pid_exists(pid), "actual importing child survived timeout"
