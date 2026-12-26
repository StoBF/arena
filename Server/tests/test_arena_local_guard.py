"""Offline test of the play launcher's refusal boundary. No server, DB or client."""
from pathlib import Path
import copy
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import arena_local_fixture as local


@pytest.fixture
def owned(tmp_path, monkeypatch):
    folder = tmp_path / "arena test"
    folder.mkdir()
    for attr, suffix in (("work", ""), ("data", "data"), ("private", ".private"),
                         ("state", "test-scc"), ("envfile", "qa.env"), ("marker", "owner.json")):
        monkeypatch.setattr(local, attr, folder / suffix)
    local.private.mkdir()
    monkeypatch.setattr(local, "pg", folder/"bin")
    local.pg.mkdir()
    for binary in local.TOOLS:
        (local.pg/binary).write_bytes(b"fixture")
    local.envfile.write_text("# local only")
    local.write(local.private / "env.json", {"password": "in-memory-test-only", "secret": "local-placeholder"})
    ident = dict(run=local.scope, host="127.0.0.1", port=53889, api=53890,
                 role=local.role, path=str(local.data), pg=str(local.pg),
                 config=local.sha(local.envfile), binaries={k:local.sha(local.pg/k) for k in local.TOOLS},
                 purpose="arena-local-only",
                 dbs=copy.deepcopy(local.dbs))
    monkeypatch.setattr(local, "connect", lambda *a, **k: pytest.fail("unexpected SQL"))
    monkeypatch.setattr(local, "command", lambda *a, **k: pytest.fail("unexpected process"))
    return ident


@pytest.mark.parametrize("key,bad", [
    ("role", "postgres"), ("port", 5432), ("api", 8081), ("path", "foreign"),
    ("host", "192.0.2.1"), ("purpose", "ordinary-install"), ("pg", "other"),
    ("config", "modified"), ("dbs", {"play": "hero_manager"}), ("run", "other"), ("binaries", {}),
])
def test_bad_identity_never_opens_connection_or_starts(owned, key, bad):
    local.write(local.marker, dict(owned, **{key: bad}))
    with pytest.raises((AssertionError, RuntimeError)):
        local.start_pg()


def test_explicit_local_target_not_inherited(owned, monkeypatch):
    local.write(local.marker, owned)
    monkeypatch.setenv("DATABASE_URL", "postgresql://not-used/hero_manager")
    monkeypatch.setenv("ARENA_TRAINING_ENABLED", "true")
    env = local.configuration("play")
    assert env["DATABASE_URL"].endswith(":53889/" + owned["dbs"]["play"])
    assert env["PGDATABASE"].endswith("_test")
    assert env["PGHOST"] == env["HOST"] == "127.0.0.1"
    assert env["ARENA_TRAINING_ENABLED"] == env["ARENA_LEARNED_DODGE_ENABLED"] == "false"
    assert local.configuration("suite")["APP_ENV"] == "testing"
    with pytest.raises(AssertionError):
        local.configuration("hero_manager")


def test_missing_marker_and_second_owner_fail_closed(owned):
    with pytest.raises(RuntimeError, match="marker"):
        local.start_pg()
    with local.lock(local.work/"run.lock"):
        with pytest.raises(RuntimeError, match="already owns"):
            with local.lock(local.work/"run.lock"):
                pytest.fail("duplicate launch admitted")
