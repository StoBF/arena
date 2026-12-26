"""Reproduce multi-web startup seeding against the guarded test database."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv-baseline" / "Scripts" / "python.exe"
OUT = ROOT / "test-results" / "phase2g-raid-production-readiness"


def port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def probe(url: str, path: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url + path, timeout=3) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, json.loads(raw) if raw else {}
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            try:
                return exc.code, json.loads(exc.read().decode("utf-8", errors="replace"))
            except Exception:
                return exc.code, {}
        return 0, {}


def run_group(size: int) -> dict[str, object]:
    base_env = os.environ.copy()
    base_env.update({
        "APP_ENV": "testing", "DATABASE_URL": "postgresql+asyncpg://arena_test:arena_test@127.0.0.1:55432/arena_test",
        "ARENA_TEST_DATABASE_URL": "postgresql+asyncpg://arena_test:arena_test@127.0.0.1:55432/arena_test",
        "JWT_SECRET_KEY": "arena-test-only-jwt-secret-not-for-deployment", "REDIS_URL": "",
        "RUN_ALEMBIC_ON_STARTUP": "false", "PYTHONUNBUFFERED": "1",
    })
    procs: list[tuple[subprocess.Popen, str, Path]] = []
    for index in range(size):
        p = port()
        log = OUT / f"resource-seed-web-{size}-{index + 1}.log"
        handle = log.open("w", encoding="utf-8")
        proc = subprocess.Popen([str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(p), "--no-access-log"], cwd=str(ROOT), env=base_env, stdout=handle, stderr=subprocess.STDOUT)
        procs.append((proc, f"http://127.0.0.1:{p}", log))
    rows: list[dict[str, object]] = []
    deadline = time.monotonic() + 40
    try:
        for proc, url, log in procs:
            ready = False
            body: dict = {}
            while time.monotonic() < deadline:
                status, body = probe(url, "/health/ready")
                if status == 200 and body.get("ready") is True:
                    ready = True
                    break
                if proc.poll() is not None:
                    break
                time.sleep(0.25)
            text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
            rows.append({
                "url": url, "returncode_before_stop": proc.poll(), "ready": ready,
                "readiness_status": body.get("status"), "unhandled_traceback": "Traceback (most recent call last)" in text,
                "resource_seed_traceback": any(token in text for token in ("resources_pkey", "[SEED] startup seed failed", "seed_resources", "UniqueViolation")),
                "unique_violation": "UniqueViolation" in text or "duplicate key value" in text,
                "seed_failure": "[SEED] startup seed failed" in text,
                "unrelated_startup_traceback": "Traceback (most recent call last)" in text and not any(token in text for token in ("resources_pkey", "[SEED] startup seed failed", "seed_resources", "UniqueViolation")),
                "startup_complete": "Application startup complete." in text,
                "log": str(log),
            })
    finally:
        for proc, _, _ in procs:
            if proc.poll() is None:
                proc.terminate()
        for proc, _, _ in procs:
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
    return {"process_count": size, "processes": rows, "all_ready": all(bool(row["ready"]) for row in rows), "no_unhandled_traceback": all(not bool(row["unhandled_traceback"]) for row in rows), "no_unique_violation": all(not bool(row["unique_violation"]) for row in rows)}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    evidence = {"database": "arena_test", "seed_target": "already-seeded public catalog; empty/partial targets require disposable clone", "runs": [run_group(n) for n in (1, 2, 4)]}
    evidence["no_resource_seed_traceback"] = all(not bool(row["resource_seed_traceback"]) for run in evidence["runs"] for row in run["processes"])
    evidence["passed"] = all(run["all_ready"] and run["no_unique_violation"] for run in evidence["runs"]) and bool(evidence["no_resource_seed_traceback"])
    evidence["classification"] = "idempotent PostgreSQL ON CONFLICT seed path; no resource-seed race reproduced" if evidence["passed"] else "unsafe startup seed race reproduced"
    (OUT / "resource-seed-race.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence, indent=2))
    return 0 if evidence["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
