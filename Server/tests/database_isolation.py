"""Explicit disposable database selection for fixtures and live subprocesses."""
from sqlalchemy.engine import make_url


def disposable_database_url(raw: str | None, *, postgres_only: bool = False) -> str:
    if not raw:
        raise RuntimeError("Set ARENA_TEST_DATABASE_URL to an explicitly provisioned disposable database")
    url = make_url(raw)
    # SQLAlchemy passes these query options through after the URL path, so they
    # can otherwise redirect a harmless-looking /disposable_test to arena_test.
    if {'database', 'dbname', 'service'} & {key.lower() for key in url.query}:
        raise RuntimeError("Refusing test database query override; select the disposable database in the URL path")
    backend, name = url.get_backend_name(), (url.database or "").lower()
    if backend == "postgresql":
        valid = name.endswith("_test") and name != "arena_test"
    else:
        valid = not postgres_only and backend == "sqlite" and "_test" in name
    if not valid:
        raise RuntimeError("Refusing test database: use a disposable PostgreSQL name ending _test (never arena_test), or an explicit SQLite _test file")
    return raw
