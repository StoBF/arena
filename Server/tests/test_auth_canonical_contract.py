"""Focused PostgreSQL gate for the canonical account identity contract."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.database.models.user import User
from app.services.auth import AuthService, pwd_context
from app.utils.jwt import create_access_token


@pytest.fixture(autouse=True)
def disable_auth_rate_limit_for_contract_gate(monkeypatch):
    # The production limiter is covered by the existing security regression
    # suite.  This gate intentionally exercises many registrations in one
    # process to prove database-level race behavior.
    from app.routers.auth import limiter

    monkeypatch.setattr(limiter, "enabled", False)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _identity(label: str) -> tuple[str, str, str]:
    suffix = uuid4().hex[:12]
    nickname = f"{label}{suffix}"
    return f"{nickname}@example.com", nickname, "Canonical-password-42"


@pytest.mark.asyncio
async def test_openapi_exposes_only_canonical_registration_and_login_fields():
    from app.main import app

    schemas = app.openapi()["components"]["schemas"]
    assert set(schemas["UserCreate"]["required"]) == {"email", "nickname", "password"}
    assert set(schemas["UserCreate"]["properties"]) == {"email", "nickname", "password"}
    assert schemas["UserCreate"]["additionalProperties"] is False
    assert set(schemas["UserLogin"]["required"]) == {"login", "password"}
    assert set(schemas["UserLogin"]["properties"]) == {"login", "password"}


@pytest.mark.asyncio
async def test_register_login_refresh_me_and_nickname_validation(test_client, async_session):
    email, nickname, password = _identity("Hero")
    registered = await test_client.post(
        "/auth/register",
        json={"email": f"  {email.upper()}  ", "nickname": f"  {nickname}  ", "password": password},
    )
    assert registered.status_code == 200, registered.text
    body = registered.json()
    assert body["email"] == email.lower()
    assert body["nickname"] == nickname
    assert "username" not in body

    # PostgreSQL persistence is checked through a separate session, not the
    # response object or an in-memory fake.
    row = await async_session.scalar(select(User).where(User.id == body["id"]))
    assert row is not None
    assert row.nickname == nickname
    assert row.username == nickname  # bounded legacy storage alias
    assert row.hashed_password is not None

    login_email = await test_client.post(
        "/auth/login", json={"login": email, "password": password}
    )
    assert login_email.status_code == 200, login_email.text
    token_body = login_email.json()
    assert token_body["token_type"] == "bearer"
    assert token_body["access_token"] != token_body["refresh_token"]

    login_nickname = await test_client.post(
        "/auth/login", json={"login": nickname.swapcase(), "password": password}
    )
    assert login_nickname.status_code == 200, login_nickname.text

    me = await test_client.get("/auth/me", headers=_auth(token_body["access_token"]))
    assert me.status_code == 200, me.text
    assert me.json()["id"] == body["id"]
    assert me.json()["email"] == email.lower()
    assert me.json()["nickname"] == nickname
    assert "hashed_password" not in me.json()

    refreshed = await test_client.post(
        "/auth/refresh", json={"refresh_token": token_body["refresh_token"]}
    )
    assert refreshed.status_code == 200, refreshed.text
    assert set(refreshed.json()) == {"access_token", "token_type"}
    refreshed_me = await test_client.get(
        "/auth/me", headers=_auth(refreshed.json()["access_token"])
    )
    assert refreshed_me.status_code == 200
    assert refreshed_me.json()["nickname"] == nickname

    duplicate_email = await test_client.post(
        "/auth/register",
        json={"email": email, "nickname": f"Other{uuid4().hex[:8]}", "password": password},
    )
    assert duplicate_email.status_code == 409
    assert duplicate_email.json()["detail"]["code"] == "EMAIL_ALREADY_EXISTS"

    duplicate_nickname = await test_client.post(
        "/auth/register",
        json={"email": f"other-{uuid4().hex[:8]}@example.com", "nickname": nickname.swapcase(), "password": password},
    )
    assert duplicate_nickname.status_code == 409
    assert duplicate_nickname.json()["detail"]["code"] == "NICKNAME_ALREADY_EXISTS"

    no_nickname = await test_client.post(
        "/auth/register",
        json={"email": f"missing-{uuid4().hex[:8]}@example.com", "password": password},
    )
    assert no_nickname.status_code == 422
    old_username_only = await test_client.post(
        "/auth/register",
        json={"email": f"old-{uuid4().hex[:8]}@example.com", "username": "OldName", "password": password},
    )
    assert old_username_only.status_code == 422

    for bad_nickname in ("ab", "a" * 33, "bad name", "bad\x00name", "🙂🙂🙂"):
        invalid = await test_client.post(
            "/auth/register",
            json={"email": f"invalid-{uuid4().hex[:8]}@example.com", "nickname": bad_nickname, "password": password},
        )
        assert invalid.status_code == 422, (bad_nickname, invalid.text)


@pytest.mark.asyncio
async def test_registration_concurrency_has_one_winner_per_unique_key(test_client, async_session):
    email, nickname, password = _identity("Race")

    async def register(payload: dict) -> int:
        response = await test_client.post("/auth/register", json=payload)
        return response.status_code

    same_email = await asyncio.gather(
        register({"email": email, "nickname": f"EmailRace{uuid4().hex[:8]}", "password": password}),
        register({"email": email, "nickname": f"EmailRace{uuid4().hex[:8]}", "password": password}),
    )
    assert sorted(same_email) == [200, 409]
    assert await async_session.scalar(
        select(func.count()).select_from(User).where(func.lower(User.email) == email.lower())
    ) == 1

    same_nickname = await asyncio.gather(
        register({"email": f"race-a-{uuid4().hex[:8]}@example.com", "nickname": nickname, "password": password}),
        register({"email": f"race-b-{uuid4().hex[:8]}@example.com", "nickname": nickname.swapcase(), "password": password}),
    )
    assert sorted(same_nickname) == [200, 409]
    assert await async_session.scalar(
        select(func.count()).select_from(User).where(func.lower(User.nickname) == nickname.lower())
    ) == 1


@pytest.mark.asyncio
async def test_authentication_errors_and_token_boundaries_are_generic(test_client, async_session):
    email, nickname, password = _identity("Secure")
    response = await test_client.post(
        "/auth/register", json={"email": email, "nickname": nickname, "password": password}
    )
    assert response.status_code == 200
    login = await test_client.post("/auth/login", json={"login": email, "password": password})
    assert login.status_code == 200
    access = login.json()["access_token"]
    refresh = login.json()["refresh_token"]

    wrong_password = await test_client.post("/auth/login", json={"login": email, "password": "wrong-password"})
    unknown = await test_client.post("/auth/login", json={"login": f"unknown-{uuid4().hex[:8]}@example.com", "password": "wrong-password"})
    assert wrong_password.status_code == unknown.status_code == 401
    assert wrong_password.json()["detail"] == unknown.json()["detail"] == "Invalid credentials"

    assert (await test_client.get("/auth/me")).status_code == 401
    assert (await test_client.get("/auth/me", headers=_auth(refresh))).status_code == 401
    # Remove the login cookie so the body token is the only candidate; the
    # endpoint intentionally prefers the secure cookie when one is present.
    test_client.cookies.clear()
    assert (await test_client.post("/auth/refresh", json={"refresh_token": access})).status_code == 401
    assert (await test_client.get("/auth/me", headers={"Authorization": "Bearer not-a-jwt"})).status_code == 401

    user = await async_session.scalar(select(User).where(func.lower(User.email) == email.lower()))
    assert user is not None
    user.is_active = False
    await async_session.commit()
    assert (await test_client.get("/auth/me", headers=_auth(access))).status_code == 401
    assert (await test_client.post("/auth/refresh", json={"refresh_token": refresh})).status_code == 401


@pytest.mark.asyncio
async def test_legacy_username_is_bounded_to_incomplete_rows(test_client, async_session):
    suffix = uuid4().hex[:8]
    legacy = User(
        username=f"legacy_{suffix}",
        email=f"legacy_{suffix}@example.com",
        hashed_password=f"hashed-legacy-password",
        nickname=None,
    )
    async_session.add(legacy)
    await async_session.commit()
    login = await test_client.post(
        "/auth/login", json={"login": legacy.username, "password": "legacy-password"}
    )
    assert login.status_code == 200
    me = await test_client.get("/auth/me", headers=_auth(login.json()["access_token"]))
    assert me.status_code == 200
    assert me.json()["nickname"] is None
