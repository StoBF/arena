# app/database/session.py
import logging

from app.database.base import Base
import app.database.models  # noqa: F401 - imports all model modules and registers metadata
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.orm import sessionmaker
from app.core.config import settings, validate_test_database_url
from typing import AsyncGenerator

DATABASE_URL = settings.DATABASE_URL
validate_test_database_url(DATABASE_URL)
IS_SQLITE = DATABASE_URL.startswith("sqlite")
IS_SQLITE_MEMORY = IS_SQLITE and ":memory:" in DATABASE_URL

# Build engine kwargs — SQLite needs special connect_args;
# PostgreSQL / other databases use connection-pool defaults.
_engine_kwargs: dict = {
    "echo": False,
    "future": True,
}
if IS_SQLITE:
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
if IS_SQLITE_MEMORY:
    _engine_kwargs["poolclass"] = StaticPool
elif str(settings.APP_ENV).strip().lower() in ("test", "testing"):
    # pytest-asyncio uses function-scoped event loops. asyncpg connections are
    # loop-bound and must not be reused by a later test loop.
    _engine_kwargs["poolclass"] = NullPool

engine = create_async_engine(DATABASE_URL, **_engine_kwargs)

AsyncSessionLocal = sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False
)

async def create_db_and_tables():
    if not IS_SQLITE:
        logging.info("[DB] Skipping metadata create_all for non-SQLite database; apply Alembic migrations instead")
        return
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session

get_async_session = get_session

# Monkey-patch AsyncSession to support add_all for compatibility with tests
def _async_add_all(self, entities):
    """Add multiple instances to the session."""
    for entity in entities:
        self.add(entity)
AsyncSession.add_all = _async_add_all
