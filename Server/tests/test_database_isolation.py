"""Guard the destructive fixture and subprocess configuration before connection."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import make_url

from tests.database_isolation import disposable_database_url

PERSISTENT = "postgresql+asyncpg://127.0.0.1:55432/arena_test"
OVERRIDE = "postgresql+asyncpg://127.0.0.1:55432/disposable_test?database=arena_test"


@pytest.mark.parametrize("raw", [None, "", "postgresql://localhost/arena_test",
    "postgresql://localhost/arena", "postgresql://localhost/postgres",
    "postgresql://localhost/not_test_production", "sqlite:///arena.db", PERSISTENT,
    OVERRIDE, "postgresql+psycopg2://localhost/disposable_test?dbname=arena_test",
    "postgresql+psycopg2:///disposable_test?service=persistent"])
def test_persistent_or_implicit_database_is_rejected(raw):
    with pytest.raises(RuntimeError):
        disposable_database_url(raw)


def test_explicit_disposable_targets_and_postgres_requirement():
    pg = "postgresql+asyncpg://localhost/r1_runtime_test"
    sqlite = "sqlite+aiosqlite:///unit_test.db"
    assert disposable_database_url(pg, postgres_only=True) == pg
    assert disposable_database_url(sqlite) == sqlite
    with pytest.raises(RuntimeError):
        disposable_database_url(sqlite, postgres_only=True)


@pytest.mark.parametrize("raw", [None, PERSISTENT, OVERRIDE])
def test_conftest_rejects_before_app_import_or_connection(raw):
    """Real child import, with driver/socket tripwires; never dials the local DB."""
    env = dict(os.environ, DATABASE_URL=PERSISTENT)
    if raw is None:
        env.pop("ARENA_TEST_DATABASE_URL", None)
    else:
        env["ARENA_TEST_DATABASE_URL"] = raw
    probe = r'''
import json, runpy, socket, sys
import asyncpg, psycopg2
attempts=[]
def forbid(*args, **kwargs):
    attempts.append("connection_attempt")
    raise AssertionError("A test tried to connect before isolation validation")
asyncpg.connect=forbid
psycopg2.connect=forbid
socket.socket.connect=forbid
socket.socket.connect_ex=forbid
try:
    runpy.run_path("tests/conftest.py")
except RuntimeError as error:
    assert "disposable" in str(error) or "Refusing test database" in str(error)
else:
    raise AssertionError("Persistent/implicit configuration was accepted")
assert not attempts
assert "app.database.session" not in sys.modules
assert "app.main" not in sys.modules
print(json.dumps({"connection_attempts":len(attempts),"app_imported":False,"rejected":True}))
'''
    result = subprocess.run([sys.executable, "-c", probe], env=env,
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == {"connection_attempts": 0, "app_imported": False, "rejected": True}


@pytest.mark.parametrize("raw", [PERSISTENT, OVERRIDE])
def test_bootstrap_fixture_rejects_before_admin_engine(monkeypatch, raw):
    from tests import test_postgres_bootstrap as module
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append("engine")
        raise AssertionError("Admin engine constructed for persistent target")
    monkeypatch.setenv("ARENA_BOOTSTRAP_ADMIN_URL", raw)
    monkeypatch.setattr(module, "create_engine", forbidden)
    fixture = module.databases.__wrapped__()
    with pytest.raises(ValueError):
        next(fixture)
    assert attempts == []


@pytest.mark.parametrize("via_override", [False, True])
def test_readiness_rejects_persistent_target_before_server_spawn(monkeypatch, via_override):
    from tests import test_operational_health_live as module
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append("server")
        raise AssertionError("Server spawned for persistent target")
    monkeypatch.setattr(module.subprocess, "Popen", forbidden)
    overrides = {"DATABASE_URL": PERSISTENT} if via_override else {}
    if not via_override:
        monkeypatch.setenv("ARENA_TEST_DATABASE_URL", PERSISTENT)
    with pytest.raises(RuntimeError):
        module._run_case("persistent-must-be-rejected", overrides)
    assert attempts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [PERSISTENT, OVERRIDE])
async def test_m0_fixture_rejects_before_engine(monkeypatch, raw):
    from tests import test_m0_healing_postgresql as module
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append("engine")
        raise AssertionError("M0 engine constructed for persistent target")
    monkeypatch.setenv("M0_POSTGRES_URL", raw)
    monkeypatch.setattr(module, "create_async_engine", forbidden)
    fixture = module.pg.__wrapped__(monkeypatch)
    with pytest.raises(RuntimeError):
        await anext(fixture)
    assert attempts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [PERSISTENT, OVERRIDE])
async def test_websocket_rejects_before_server_spawn(monkeypatch, raw):
    from tests import test_tactical_room_websocket_live_e2e as module
    attempts = []
    def forbidden(*args, **kwargs):
        attempts.append("server")
        raise AssertionError("WebSocket server spawned for persistent target")
    monkeypatch.setattr(module.subprocess, "Popen", forbidden)
    fixture = SimpleNamespace(bind=SimpleNamespace(url=make_url(raw)))
    with pytest.raises(RuntimeError):
        await module.test_live_tactical_room_websocket_lifecycle(fixture)
    assert attempts == []
