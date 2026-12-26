"""Explicit database capability for isolated execution; no settings fallback."""
from dataclasses import asdict, dataclass
from sqlalchemy.engine import make_url
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .contract import ExecutionError


@dataclass(frozen=True, slots=True)
class DatabaseTarget:
    host: str
    port: int
    database: str
    username: str

    def as_dict(self):
        return asdict(self)


def validate_database_url(url: str, target: DatabaseTarget):
    """Fail before engine/driver creation, even for an explicitly supplied URL."""
    parsed = make_url(url)
    actual = DatabaseTarget(parsed.host or "", parsed.port or 5432, parsed.database or "", parsed.username or "")
    if (parsed.drivername != "postgresql+asyncpg" or parsed.query or actual != target
            or actual.database.lower() == "arena_test" or actual.port == 55432
            or any(not str(value) for value in asdict(actual).values())):
        raise ExecutionError("EXECUTION_DATABASE_NOT_AUTHORIZED", "explicit isolated target required")
    return parsed


def session_factory(url: str, target: DatabaseTarget):
    validate_database_url(url, target)
    engine = create_async_engine(url, pool_size=4, max_overflow=0, pool_pre_ping=True)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def verify_database(session, target: DatabaseTarget):
    row = (await session.execute(text("SELECT current_database(), current_user, inet_server_port()"))).one()
    if tuple(row) != (target.database, target.username, target.port):
        raise ExecutionError("EXECUTION_DATABASE_NOT_AUTHORIZED", "server identity differs")

