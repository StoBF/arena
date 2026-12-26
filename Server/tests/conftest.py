import os
from tests.database_isolation import disposable_database_url

# Set the isolated test configuration before importing any app module.  Never
# inherit DATABASE_URL/JWT settings from Server/app/.env.
os.environ["APP_ENV"] = "testing"
os.environ["DATABASE_URL"] = disposable_database_url(os.environ.get("ARENA_TEST_DATABASE_URL"))
os.environ["JWT_SECRET_KEY"] = "arena-test-only-jwt-secret-not-for-deployment"
os.environ["REDIS_URL"] = ""
os.environ["RUN_ALEMBIC_ON_STARTUP"] = "false"
os.environ["DB_CONNECT_RETRIES"] = "2"
os.environ["DB_CONNECT_RETRY_DELAY_SECONDS"] = "0.1"

import pytest
import pytest_asyncio
import httpx
from decimal import Decimal
from httpx import AsyncClient as _AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import AsyncGenerator

from app.database.session import get_async_session, create_db_and_tables, engine
from app.core.config import validate_test_database_url
from app.database.models.user import User
from app.database.models.craft import CraftedItem
from app.main import app
from app.utils.jwt import create_access_token

# Monkey-patch httpx.AsyncClient to accept 'app' for ASGITransport
class AsyncClient(_AsyncClient):
    def __init__(self, *args, app=None, transport=None, **kwargs):
        if app is not None:
            transport = ASGITransport(app=app)
        super().__init__(*args, transport=transport, **kwargs)

httpx.AsyncClient = AsyncClient

@pytest_asyncio.fixture(scope="session", autouse=True)
async def init_db():
    # PostgreSQL schemas are migrated explicitly before pytest. This call only
    # creates metadata for explicitly isolated SQLite unit-test configurations.
    await create_db_and_tables()
    validate_test_database_url()
    # Reset data, never schema, at the start of a pytest session. This is safe
    # only after the `_test` guard above and preserves Alembic revision state.
    if engine.dialect.name == "postgresql":
        async with engine.begin() as connection:
            rows = await connection.execute(text("""
                SELECT tablename
                FROM pg_tables
                WHERE schemaname = 'public'
                  AND tablename <> 'alembic_version'
            """))
            tables = [row[0] for row in rows]
            if tables:
                quoted = ", ".join(f'"{table.replace(chr(34), chr(34) * 2)}"' for table in tables)
                await connection.execute(text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE"))
                # Migration 0039 installs this singleton admission mutex. Data
                # reset must restore it so real execution admission can be tested.
                if "combat_execution_budget" in tables:
                    await connection.execute(text("INSERT INTO combat_execution_budget(id) VALUES (1)"))


# monkeypatch bcrypt to avoid environment-specific issues during tests
# some environments have an incompatible bcrypt backend which causes
# passlib to raise ValueError when initializing.  We replace the hash/verify
# functions with trivial implementations for speed and reliability.
@pytest.fixture(autouse=True)
def disable_real_hashing(monkeypatch):
    from app.services import auth

    monkeypatch.setattr(auth.pwd_context, "hash", lambda pw: f"hashed-{pw}")
    monkeypatch.setattr(auth.pwd_context, "verify", lambda pw, h: h == f"hashed-{pw}")
    yield


@pytest.fixture(autouse=True)
def silence_battle_room_background_timers(monkeypatch):
    """Avoid asyncio.sleep-based planning deadline tasks leaking across async tests."""
    import app.routers.battle_room as battle_room_router

    monkeypatch.setattr(battle_room_router, "schedule_planning_deadline", lambda room_id: None)


@pytest_asyncio.fixture
async def async_session() -> AsyncGenerator[AsyncSession, None]:
    # Provide a fresh AsyncSession for each test
    async for session in get_async_session():
        yield session

@pytest_asyncio.fixture
async def test_user(async_session: AsyncSession):
    # create a fresh user each time to avoid uniqueness conflicts
    from uuid import uuid4
    suffix = uuid4().hex[:8]
    user = User(
        username=f"testuser_{suffix}",
        email=f"test{suffix}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add(user)
    await async_session.commit()
    return user

@pytest_asyncio.fixture
async def test_user_token(test_user: User):
    # Issue JWT for test user
    return create_access_token({"sub": str(test_user.id), "role": test_user.role})

@pytest_asyncio.fixture
async def other_user_crafted_item_id(async_session: AsyncSession):
    # Create a second user and a crafted item for them
    other = User(username="otheruser", email="other@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
    async_session.add(other)
    await async_session.flush()
    crafted = CraftedItem(
        user_id=other.id,
        result_item_id=None,
        item_type="material",
        grade=1,
        recipe_id=1,
    )
    async_session.add(crafted)
    await async_session.commit()
    return crafted.id

@pytest_asyncio.fixture
async def test_client():
    # HTTP client bound to our FastAPI app
    async with AsyncClient(app=app, base_url="http://testserver") as client:
        yield client
