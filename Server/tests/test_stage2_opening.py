"""WA007: exercise the application's commit owner and the real deferred PostgreSQL checks."""
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from app.database.session import AsyncSessionLocal
from app.services.auth import AuthService, STARTING_BALANCE


@pytest.mark.asyncio
async def test_real_registration_once_and_insert_rollback(test_client, monkeypatch):
    nickname = "QA" + uuid4().hex[:12]
    body = dict(nickname=nickname, email=nickname+"@example.com", password=uuid4().hex)
    created = await test_client.post("/auth/register", json=body)
    assert created.status_code in {200, 201}, created.status_code
    duplicate = await test_client.post("/auth/register", json=body)
    assert duplicate.status_code == 409
    async with AsyncSessionLocal() as db:
        with pytest.raises(IntegrityError):
            await AuthService(db).create_user(body["email"], nickname, None)
        await db.rollback()
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(text("""
            SELECT u.id, u.balance, u.reserved, p.amount_cents, p.debit_account, p.kind
              FROM users u LEFT JOIN wallet_postings p ON p.credit_account='user:'||u.id
             WHERE u.nickname=:name
        """), {"name": nickname})).all()
        assert len(rows) == 1
        assert tuple(rows[0][1:]) == (STARTING_BALANCE, Decimal(0), 100000, "system:opening", "opening")
    other = "B" + nickname
    async with AsyncSessionLocal() as db:
        inserted = []
        async def fail_before_commit():
            await db.flush()
            uid = await db.scalar(text("select id from users where nickname=:name"), {"name":other})
            assert await db.scalar(text("select count(*) from wallet_postings where effect=:key"),
                                   {"key":f"opening:{uid}"}) == 1
            inserted.append(uid)
            raise RuntimeError("controlled precommit rollback")
        monkeypatch.setattr(db, "commit", fail_before_commit)
        with pytest.raises(RuntimeError, match="controlled precommit"):
            await AuthService(db).create_user(other+"@example.com", other, None)
        await db.rollback()
    async with AsyncSessionLocal() as db:
        assert not await db.scalar(text("select count(*) from users where id=:uid"), {"uid":inserted[0]})
        assert not await db.scalar(text("select count(*) from wallet_postings where effect=:k"),
                                   {"k":f"opening:{inserted[0]}"})
        assert not await db.scalar(text("select count(*) from wallet_reconciliation"))
