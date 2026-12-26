"""Guarded topology smoke: two web processes plus one crafting worker."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _probe(url: str) -> tuple[int, str]:
    with urllib.request.urlopen(url, timeout=5) as response:
        return int(response.status), response.read().decode("utf-8", "replace")


def main() -> None:
    database = os.environ.get("ARENA_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    if not database.rsplit("/", 1)[-1].split("?", 1)[0].endswith("_test"):
        raise SystemExit("Refusing topology smoke: database URL must target a _test database")
    base_env = os.environ.copy()
    base_env.update({"APP_ENV": "testing", "CRAFT_WORKER_ENABLED": "false", "REDIS_URL": "", "RUN_ALEMBIC_ON_STARTUP": "false"})
    worker_env = dict(base_env)
    worker_env.update({"CRAFT_WORKER_ENABLED": "true", "CRAFT_WORKER_ID": "topology-worker-1", "CRAFT_METRICS_HOST": "127.0.0.1", "CRAFT_METRICS_PORT": "9208"})
    commands = [
        ("worker", [sys.executable, "scripts/run_crafting_worker.py"], worker_env, "http://127.0.0.1:9208/health"),
        ("web-1", [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8091", "--no-access-log"], base_env, "http://127.0.0.1:8091/health/ready"),
        ("web-2", [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8092", "--no-access-log"], base_env, "http://127.0.0.1:8092/health/ready"),
    ]
    processes: list[tuple[str, subprocess.Popen[str], str]] = []
    try:
        for name, command, env, probe in commands:
            process = subprocess.Popen(command, cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
            processes.append((name, process, probe))
        checks = {}
        for name, process, probe in processes:
            deadline = time.monotonic() + 20
            last_error = ""
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    status, body = _probe(probe)
                    checks[name] = {"pid": process.pid, "status": status, "ok": status == 200, "body_tail": body[-500:]}
                    break
                except Exception as exc:  # noqa: BLE001
                    last_error = str(exc)
                    time.sleep(0.5)
            else:
                checks[name] = {"pid": process.pid, "status": None, "ok": False, "error": last_error or "process exited before probe"}
            if name not in checks:
                checks[name] = {"pid": process.pid, "status": None, "ok": False, "error": last_error or "probe failed"}
            if not checks[name].get("ok"):
                stderr = process.stderr.read() if process.stderr is not None and process.poll() is not None else ""
                checks[name]["stderr_tail"] = stderr[-1000:]
        result = {
            "database_guard": "*_test",
            "web_processes": 2,
            "dedicated_workers": 1,
            "worker_not_embedded_in_web": base_env["CRAFT_WORKER_ENABLED"] == "false",
            "checks": checks,
            "passed": all(item.get("ok") for item in checks.values()),
        }
    finally:
        for _name, process, _probe_url in processes:
            if process.poll() is None:
                process.terminate()
        for _name, process, _probe_url in processes:
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    destination = ROOT / "test-results" / "crafting-production" / "web-topology-smoke.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    print(destination)
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
