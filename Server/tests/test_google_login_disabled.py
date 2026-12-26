"""An unconfigured identity provider must never issue account credentials."""
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.database.models.user import User


@pytest.mark.asyncio
@pytest.mark.parametrize("existing,active,role", [
    (True, True, "admin"),
    (True, False, "user"),
    (False, True, "user"),
])
async def test_unverified_google_identity_cannot_login_or_create_account(
    async_session, test_client, monkeypatch, existing, active, role
):
    from app.routers.auth import limiter

    monkeypatch.setattr(limiter, "enabled", False)
    suffix = uuid4().hex[:12]
    email = f"provider_{suffix}@example.com"
    if existing:
        async_session.add(User(username=f"provider_{suffix}", email=email,
                               role=role, is_active=active))
        await async_session.commit()
    before = await async_session.scalar(select(func.count()).select_from(User))

    # The legacy implementation accepted the raw victim email as its entire
    # Google credential. Also reject an opaque token: there is no configured
    # provider verifier, audience, issuer or signing-key validation.
    for candidate in (email, "unverified-provider-token"):
        response = await test_client.post("/auth/google-login", json=candidate)
        assert response.status_code == 503, response.text
        assert response.json()["detail"]["code"] == "GOOGLE_LOGIN_NOT_CONFIGURED"
        assert "access_token" not in response.json()
        assert "refresh_token" not in response.cookies

    assert await async_session.scalar(select(func.count()).select_from(User)) == before
