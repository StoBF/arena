"""Bounded real-Uvicorn production-like readiness probes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest
from sqlalchemy.engine import make_url
from tests.database_isolation import disposable_database_url


SERVER_ROOT = Path(__file__).resolve().parents[1]
RESULTS = SERVER_ROOT / "test-results" / "operational-health-gate"
PYTHON = sys.executable
JWT_SECRET = "arena-test-only-jwt-secret-not-for-deployment"


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _get(url: str) -> tuple[int | None, dict | None, str]:
    try:
        with urllib.request.urlopen(url, timeout=8) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, json.loads(raw), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = None
        return exc.code, body, raw
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, None, ""


def _wait_live(base_url: str, process: subprocess.Popen, timeout: float = 35.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"uvicorn exited before liveness: {process.returncode}")
        status, body, _ = _get(f"{base_url}/health/live")
        if status == 200 and body and body.get("code") == "PROCESS_ALIVE":
            return
        time.sleep(0.2)
    raise AssertionError("uvicorn liveness did not become available")


def _run_case(name: str, overrides: dict[str, str]) -> dict:
    db_url = disposable_database_url(os.environ.get("ARENA_TEST_DATABASE_URL"), postgres_only=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    port = _unused_port()
    env = os.environ.copy()
    env.update(
        {
            "APP_ENV": "production",
            "DATABASE_URL": db_url,
            "ARENA_TEST_DATABASE_URL": db_url,
            "JWT_SECRET_KEY": JWT_SECRET,
            "REDIS_URL": "",
            "RUN_ALEMBIC_ON_STARTUP": "false",
            "DB_CONNECT_RETRIES": "2",
            "DB_CONNECT_RETRY_DELAY_SECONDS": "0.1",
            "COMBAT_V2_AUTHORITY_MODE": "disabled",
            "COMBAT_V2_ROOM_ALLOWLIST": "",
            "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY": "true",
            "PYTHONUNBUFFERED": "1",
        }
    )
    env.update(overrides)
    for key in ("DATABASE_URL", "ARENA_TEST_DATABASE_URL"):
        env[key] = disposable_database_url(env[key], postgres_only=True)
    log_path = RESULTS / f"live-server-{name}.txt"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(SERVER_ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_live(base_url, process)
        live_status, live_body, live_raw = _get(f"{base_url}/health/live")
        ready_status, ready_body, ready_raw = _get(f"{base_url}/health/ready")
        status_status, status_body, status_raw = _get(f"{base_url}/server/status")
        combined = " ".join((live_raw, ready_raw, status_raw, json.dumps(status_body or {})))
        assert JWT_SECRET not in combined
        assert db_url not in combined
        return {
            "name": name,
            "port": port,
            "live_status": live_status,
            "live": live_body,
            "ready_status": ready_status,
            "ready": ready_body,
            "server_status": status_status,
            "server": status_body,
            "log": str(log_path),
        }
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


@pytest.mark.parametrize(
    "name,overrides,expected_status,expected_authority",
    [
        ("production-disabled", {}, 200, "AUTHORITY_CONFIGURATION_VALID"),
        (
            "production-full-authority",
            {
                "COMBAT_V2_AUTHORITY_MODE": "full_authority",
                "COMBAT_V2_ROOM_ALLOWLIST": "1",
            },
            200,
            "AUTHORITY_CONFIGURATION_VALID",
        ),
        (
            "invalid-mode",
            {"COMBAT_V2_AUTHORITY_MODE": "invalid-mode"},
            503,
            "AUTHORITY_INVALID_CONFIGURATION",
        ),
        (
            "malformed-allowlist",
            {
                "COMBAT_V2_AUTHORITY_MODE": "full_authority",
                "COMBAT_V2_ROOM_ALLOWLIST": "1,not-a-room",
            },
            503,
            "AUTHORITY_INVALID_CONFIGURATION",
        ),
    ],
)
def test_live_server_authority_readiness_matrix(
    name, overrides, expected_status, expected_authority
):
    result = _run_case(name, overrides)
    assert result["live_status"] == 200
    assert result["live"]["code"] == "PROCESS_ALIVE"
    assert result["ready_status"] == expected_status
    assert result["ready"]["checks"]["combat_v2_authority"]["code"] == expected_authority
    assert result["server_status"] == 200
    assert result["server"]["combat_v2"]["requested_mode"]


def test_live_server_database_unavailable_is_not_ready():
    result = _run_case(
        "database-unavailable",
        {
            "DATABASE_URL": make_url(os.environ["ARENA_TEST_DATABASE_URL"]).set(port=_unused_port()).render_as_string(hide_password=False),
            "DB_CONNECT_RETRIES": "1",
            "DB_CONNECT_RETRY_DELAY_SECONDS": "0.05",
        },
    )
    assert result["live_status"] == 200
    assert result["ready_status"] == 503
    assert result["ready"]["checks"]["database"]["code"] == "DATABASE_UNAVAILABLE"
