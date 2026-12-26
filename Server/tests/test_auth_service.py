import pytest
from app.services.auth import AuthService
from sqlalchemy import text
from uuid import uuid4

@pytest.mark.asyncio
async def test_create_and_authenticate_user(async_session):
    db = async_session
    service = AuthService(db)
    username = "test" + uuid4().hex[:10]
    email = username + "@example.com"
    password = "testpass123"
    user = await service.create_user(email, username, password, nickname=username)
    assert user.email == email
    assert user.username == username
    if db.bind.dialect.name == "postgresql":
        assert await db.scalar(text(
            "SELECT count(*) FROM wallet_postings WHERE credit_account=:account AND kind='opening'"
        ), {"account": f"user:{user.id}"}) == 1
    # Аутентифікація
    auth_user = await service.authenticate_user(email, password)
    assert auth_user is not None
    assert auth_user.email == email
    # Генерація токенів
    tokens = service.generate_tokens(user)
    assert "access_token" in tokens
    assert "refresh_token" in tokens
    # Оновлення access токена
    rotated = service.refresh_access_token(tokens["refresh_token"])
    assert isinstance(rotated, dict)
    assert isinstance(rotated["access_token"], str)
    assert isinstance(rotated["refresh_token"], str)
    assert rotated["family"] == tokens["family"]
