# Reproducible server baseline

Supported local interpreter: **CPython 3.13.x** (tested with 3.13.14).

From `D:/git/arena` in a fresh PowerShell:

```powershell
py -3.13 -m venv Server/.venv-baseline
Server/.venv-baseline/Scripts/python.exe -m pip install -r Server/requirements-dev.lock
```

The old `.venv` directories are not canonical and may contain machine-specific launchers.

## Dedicated PostgreSQL tests

Tests set `APP_ENV=testing` before importing `app` and use only
`ARENA_TEST_DATABASE_URL`. The database name must contain `_test`; application
import aborts otherwise. The developer `app/.env` is never loaded in test mode.

With Docker available:

```powershell
docker compose -f Server/docker-compose.test.yml up -d --wait
$env:APP_ENV='testing'
$env:DATABASE_URL='postgresql+asyncpg://arena_test:arena_test@127.0.0.1:55432/arena_test'
$env:JWT_SECRET_KEY='arena-test-only-jwt-secret-not-for-deployment'
Set-Location Server
..\.venv-baseline\Scripts\python.exe -m alembic -c alembic.ini upgrade head
..\.venv-baseline\Scripts\python.exe -m alembic -c alembic.ini current
..\.venv-baseline\Scripts\python.exe -m pytest --collect-only
..\.venv-baseline\Scripts\python.exe -m pytest -ra
```

For an existing local PostgreSQL, create a new database/user manually without
dropping anything, use a name containing `_test`, and set
`ARENA_TEST_DATABASE_URL`. Migrations are explicit. Normal FastAPI startup has
`RUN_ALEMBIC_ON_STARTUP=false` and never recreates a PostgreSQL schema.

## Server startup against the test database

```powershell
$env:APP_ENV='testing'
$env:DATABASE_URL=$env:ARENA_TEST_DATABASE_URL
$env:JWT_SECRET_KEY='arena-test-only-jwt-secret-not-for-deployment'
$env:REDIS_URL=''
$env:RUN_ALEMBIC_ON_STARTUP='false'
Set-Location Server
..\.venv-baseline\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8081
```

Redis is optional when `REDIS_URL` is empty. `/health/live` is the liveness
smoke endpoint; `/health/ready` is the readiness/traffic gate and returns 503
until PostgreSQL, the Alembic head, authority configuration, and lifespan
startup are ready. `/health` remains a backward-compatible diagnostic summary;
`/server/status` and `/openapi.json` are additional startup inspection
endpoints.
