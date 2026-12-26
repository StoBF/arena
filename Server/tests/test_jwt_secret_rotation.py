"""The published signing key is refused at startup; a fresh one is accepted.

Runs a temporary copy of config.py in new processes, with no database and no
access to the installed .env. The revoked key itself is never written here: the
rejection is exercised with a random stand-in whose digest is put on the list.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

import pytest


CONFIG = Path(__file__).resolve().parents[1] / "app/core/config.py"
REVOKED = "29c1c075ba2ac0a3f16f4ca9486343758ad6e5af52c72fca11943317e3c51c71"
GUIDE = Path(__file__).resolve().parents[1] / "docs/SECRET_ROTATION_UK.md"


@pytest.fixture
def start(tmp_path):
    """Load config.py as the server does, with `old` standing in for the published key."""
    old = secrets.token_hex(24)
    source = CONFIG.read_text(encoding="utf-8")
    assert source.count(REVOKED) == 1
    module = tmp_path / "Server/app/core/config.py"
    module.parent.mkdir(parents=True)
    module.write_text(source.replace(REVOKED, hashlib.sha256(old.encode()).hexdigest()), encoding="utf-8")
    dotenv = tmp_path / "Server/app/.env"

    def run(key, *, app_env="development", process=False, **extra):
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("ARENA_", "MVP_", "PG"))
               and k not in {"DATABASE_URL", "JWT_SECRET_KEY", "APP_ENV", "ALLOW_DEV_JWT_SECRET_FALLBACK"}}
        env.update(APP_ENV=app_env, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", **extra)
        dotenv.write_text("DATABASE_URL=postgresql+asyncpg://fixture@127.0.0.1:5432/rotation_test\n"
                          + ("" if process else f"JWT_SECRET_KEY={key}\n"), encoding="utf-8")
        if process:
            env["JWT_SECRET_KEY"] = key
        return subprocess.run([sys.executable, "-B", "-c", "import runpy,sys; runpy.run_path(sys.argv[1])", str(module)],
                              cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return old, dotenv, run


def test_old_key_from_env_file_is_refused_with_plain_instructions(start):
    old, dotenv, run = start
    result = run(old)
    assert result.returncode != 0
    assert "старий ключ входу" in result.stderr and "Що робити" in result.stderr
    assert str(dotenv) in result.stderr
    assert old not in result.stdout + result.stderr


def test_old_key_from_windows_variable_names_that_variable(start):
    old, _, run = start
    result = run(old, process=True)
    assert result.returncode != 0
    assert "змінній середовища" in result.stderr
    assert old not in result.stdout + result.stderr


def test_spaces_or_development_fallback_do_not_bypass_the_refusal(start):
    old, _, run = start
    assert run(f"  {old}  ", process=True).returncode != 0
    assert run(old, ALLOW_DEV_JWT_SECRET_FALLBACK="true").returncode != 0
    assert run(old, app_env="production").returncode != 0


@pytest.mark.parametrize("app_env", ["development", "production"])
def test_new_random_key_is_accepted(start, app_env):
    _, _, run = start
    result = run(secrets.token_hex(48), app_env=app_env)
    assert result.returncode == 0, result.stderr


def test_guide_named_in_the_error_exists():
    assert GUIDE.name in re.findall(r"docs/(\w+\.md)", CONFIG.read_text(encoding="utf-8"))
    assert GUIDE.is_file()
