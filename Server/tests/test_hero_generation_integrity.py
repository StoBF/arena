"""Real HTTP/PostgreSQL generation integrity on an explicitly owned unit DB.

The repository conftest truncates this database. Never select the preserved
demo database. Fixture rows below are test setup, not ordinary player evidence.
"""
import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text

from app.database.models.currency_transaction import CurrencyTransaction
from app.database.models.hero import Hero
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.utils.jwt import create_access_token


async def account(session, *, balance="1000.00", reserved="0.00"):
    suffix = uuid4().hex
    user = User(username="generation_" + suffix, email=suffix + "@example.com",
                balance=Decimal(balance), role="user")
    session.add(user)
    if Decimal(reserved):
        from app.services.wallet import Wallet, cents
        await session.flush()
        await Wallet(session).hold(user.id, "fixture", suffix, suffix, cents(Decimal(reserved)))
    await session.commit()
    return user.id, {"Authorization": "Bearer " + create_access_token({"sub": str(user.id), "role": "user"})}


async def state(uid):
    async with AsyncSessionLocal() as db:
        user = await db.get(User, uid)
        counts = {}
        for table in ("heroes", "hero_stats", "hero_generation_layers", "hero_tags",
                      "hero_skills", "hero_hidden_traits", "hero_body_parts", "hero_combat_stats", "hero_history"):
            clause = "owner_id=:uid" if table == "heroes" else "hero_id IN (SELECT id FROM heroes WHERE owner_id=:uid)"
            counts[table] = await db.scalar(text(f"SELECT count(*) FROM {table} WHERE {clause}"), {"uid": uid})
        ledger = (await db.execute(select(CurrencyTransaction.amount, CurrencyTransaction.type,
            CurrencyTransaction.reference_id).where(CurrencyTransaction.user_id == uid).order_by(CurrencyTransaction.id))).all()
        return user.balance, user.reserved, counts, [tuple(row) for row in ledger]


@pytest.mark.asyncio
@pytest.mark.parametrize("forged", [{"seed": "chosen-seed"}, {"owner_id": 123},
    {"hero_generation_level": 10}, {"stats": {"health": 9999}}, {"price": 0}, {"skills": []}])
async def test_public_generation_rejects_client_controlled_fields(async_session, test_client, forged):
    uid, headers = await account(async_session)
    before = await state(uid)
    response = await test_client.post("/heroes/generate", headers=headers, json={"locale": "en", "boost_amount": 0, **forged})
    assert response.status_code == 422, response.text
    assert await state(uid) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("boost", [-1, 2001, True, 1.5, "100", None])
async def test_generation_boost_is_strict_and_bounded(async_session, test_client, boost):
    uid, headers = await account(async_session)
    before = await state(uid)
    response = await test_client.post("/heroes/generate", headers=headers, json={"locale": "en", "boost_amount": boost})
    assert response.status_code == 422, response.text
    assert await state(uid) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity", "1e309", "-1e309"])
async def test_nonfinite_generation_input_is_rejected_without_server_exception(async_session, test_client, constant):
    uid, headers = await account(async_session)
    before = await state(uid)
    response = await test_client.post("/heroes/generate", headers=dict(headers, **{"Content-Type": "application/json"}),
        content='{"locale":"en","boost_amount":' + constant + '}')
    assert response.status_code == 422, response.text
    assert await state(uid) == before


@pytest.mark.asyncio
async def test_authentication_and_invalid_operation_identity_cannot_mutate(async_session, test_client):
    uid, headers = await account(async_session)
    before = await state(uid)
    assert (await test_client.post("/heroes/generate", json={"boost_amount": 0})).status_code == 401
    invalid = await test_client.post("/heroes/generate", headers=dict(headers, **{"Idempotency-Key": "invalid-key"}), json={"boost_amount": 0})
    assert invalid.status_code == 422
    assert (await test_client.get("/heroes/generation/operations/invalid-key", headers=headers)).status_code == 422
    assert await state(uid) == before


@pytest.mark.asyncio
async def test_positive_boost_has_one_committed_ledger_effect(async_session, test_client):
    uid, headers = await account(async_session)
    response = await test_client.post("/heroes/generate", headers=headers, json={"locale": "uk", "boost_amount": 100})
    assert response.status_code == 200, response.text
    balance, reserved, counts, ledger = await state(uid)
    assert balance == Decimal("900.00") and reserved == Decimal("0.00")
    assert counts["heroes"] == counts["hero_stats"] == counts["hero_combat_stats"] == counts["hero_history"] == 1
    assert counts["hero_generation_layers"] == 10 and counts["hero_body_parts"] > 0
    assert ledger == [(Decimal("-100.00"), "hero_generation_boost", response.json()["id"])]


@pytest.mark.asyncio
async def test_boost_cannot_spend_reserved_funds(async_session, test_client):
    uid, headers = await account(async_session, balance="100.00", reserved="80.00")
    before = await state(uid)
    response = await test_client.post("/heroes/generate", headers=headers, json={"boost_amount": 50})
    assert response.status_code == 400, response.text
    assert await state(uid) == before


@pytest.mark.asyncio
async def test_keyed_retry_conflict_and_owner_scoped_reconciliation(async_session, test_client):
    uid, auth = await account(async_session)
    _, other = await account(async_session)
    key = str(uuid4())
    headers = dict(auth, **{"Idempotency-Key": key})
    body = {"locale": "pl", "boost_amount": 100}
    first = await test_client.post("/heroes/generate", headers=headers, json=body)
    assert first.status_code == 200, first.text
    second = await test_client.post("/heroes/generate", headers=headers, json=body)
    assert second.status_code == 200 and second.json() == first.json()
    assert first.headers["Idempotency-Key"] == key
    after = await state(uid)
    conflict = await test_client.post("/heroes/generate", headers=headers, json={**body, "boost_amount": 0})
    assert conflict.status_code == 409
    assert await state(uid) == after
    receipt = await test_client.get("/heroes/generation/operations/" + key, headers=auth)
    assert receipt.status_code == 200, receipt.text
    value = receipt.json()
    assert value["operation_id"] == key and value["status"] == "COMPLETED"
    assert value["hero"] == first.json() and value["request"] == body
    assert Decimal(str(value["balance_after"])) == Decimal("900.00") and value["slots_after"] == 1
    assert (await test_client.get("/heroes/generation/operations/" + key, headers=other)).status_code == 404
    assert (await test_client.get("/heroes/generation/operations/" + str(uuid4()), headers=auth)).status_code == 404
    assert after[2]["heroes"] == 1 and len(after[3]) == 1


@pytest.mark.asyncio
async def test_concurrent_same_operation_creates_once(async_session, test_client):
    uid, auth = await account(async_session)
    headers = dict(auth, **{"Idempotency-Key": str(uuid4())})
    async def create():
        return await test_client.post("/heroes/generate", headers=headers, json={"boost_amount": 100})
    a, b = await asyncio.gather(create(), create())
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    after = await state(uid)
    assert after[0] == Decimal("900.00") and after[2]["heroes"] == 1 and len(after[3]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("last_slot", [True, False])
async def test_two_intentions_compete_for_last_slot_or_funds(async_session, test_client, last_slot):
    uid, auth = await account(async_session, balance="1000.00" if last_slot else "100.00")
    if last_slot:
        for index in range(4):
            async_session.add(Hero(owner_id=uid, name="capacity fixture", primary_role="VANGUARD",
                is_deleted=index in (1, 3), deleted_at=datetime.utcnow() - timedelta(days=1) if index == 1 else None,
                is_on_auction=index == 2))
        async_session.add(Hero(owner_id=uid, name="expired retained fixture", primary_role="VANGUARD",
            is_deleted=True, deleted_at=datetime.utcnow() - timedelta(days=8)))
        await async_session.commit()
    async def create():
        return await test_client.post("/heroes/generate", headers=dict(auth, **{"Idempotency-Key": str(uuid4())}), json={"boost_amount": 100})
    responses = await asyncio.gather(create(), create())
    assert sorted(response.status_code for response in responses) == [200, 400], [r.text for r in responses]
    after = await state(uid)
    assert after[0] == Decimal("900.00" if last_slot else "0.00")
    assert after[2]["heroes"] == (6 if last_slot else 1) and len(after[3]) == 1


@pytest.mark.asyncio
async def test_failure_after_generator_flush_rolls_back_children_and_debit(async_session, test_client, monkeypatch):
    import app.services.hero as module
    uid, auth = await account(async_session)
    before = await state(uid)
    actual = module.generate_hero
    async def fail_after_flush(*args, **kwargs):
        await actual(*args, **kwargs)
        raise RuntimeError("controlled failure after real generation flush")
    monkeypatch.setattr(module, "generate_hero", fail_after_flush)
    with pytest.raises(RuntimeError, match="controlled failure"):
        await test_client.post("/heroes/generate", headers=dict(auth, **{"Idempotency-Key": str(uuid4())}), json={"boost_amount": 100})
    assert await state(uid) == before


@pytest.mark.asyncio
async def test_caller_transaction_can_roll_back_complete_generation(async_session):
    from app.schemas.hero import HeroGenerateRequest
    from app.services.hero import HeroService
    uid, _ = await account(async_session)
    before = await state(uid)
    async with AsyncSessionLocal() as db:
        await db.execute(text("SELECT 1"))
        await HeroService(db).generate_and_store(uid, HeroGenerateRequest(boost_amount=100), operation_id=str(uuid4()))
        await db.rollback()
    assert await state(uid) == before
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text("SELECT count(*) FROM hero_generation_operations WHERE user_id=:uid"), {"uid": uid}) == 0


@pytest.mark.asyncio
async def test_receipt_survives_physical_cleanup_and_does_not_recreate(async_session, test_client):
    uid, auth = await account(async_session)
    key = str(uuid4()); headers = dict(auth, **{"Idempotency-Key": key})
    first = await test_client.post("/heroes/generate", headers=headers, json={"boost_amount": 0})
    assert first.status_code == 200, first.text
    hid = first.json()["id"]
    # Controlled test only: exercise the same FK cascade as physical retention cleanup.
    async with AsyncSessionLocal() as db:
        await db.execute(text("DELETE FROM heroes WHERE id=:hid AND owner_id=:uid"), {"hid": hid, "uid": uid})
        await db.commit()
    second = await test_client.post("/heroes/generate", headers=headers, json={"boost_amount": 0})
    assert second.status_code == 200 and second.json() == first.json()
    receipt = await test_client.get("/heroes/generation/operations/" + key, headers=auth)
    assert receipt.status_code == 200 and receipt.json()["hero"]["id"] == hid
    assert (await state(uid))[2]["heroes"] == 0


@pytest.mark.asyncio
async def test_older_unkeyed_calls_remain_two_intentional_creations(async_session, test_client):
    uid, auth = await account(async_session)
    a = await test_client.post("/heroes/generate", headers=auth, json={"boost_amount": 0})
    b = await test_client.post("/heroes/generate", headers=auth, json={"boost_amount": 0})
    assert a.status_code == b.status_code == 200 and a.json()["id"] != b.json()["id"]
    after = await state(uid)
    assert after[0] == Decimal("1000.00") and after[2]["heroes"] == 2 and not after[3]


@pytest.mark.asyncio
@pytest.mark.parametrize("failures", [1, 3])
async def test_generation_bounded_abort_before_commit(async_session, test_client, monkeypatch, failures):
    from app.services.hero import HeroService
    uid, auth = await account(async_session)
    original = HeroService.generate_and_store
    calls = []

    async def abort(self, *args, **kwargs):
        result = await original(self, *args, **kwargs)
        calls.append(str(kwargs["operation_id"]))
        if len(calls) <= failures:
            await self.session.execute(text(
                "DO $$ BEGIN RAISE EXCEPTION 'injected serialization abort' USING ERRCODE='40001'; END $$"))
        return result

    monkeypatch.setattr(HeroService, "generate_and_store", abort)
    key = str(uuid4())
    response = await test_client.post("/heroes/generate", json={"boost_amount": 100},
                                      headers={**auth, "Idempotency-Key": key})
    assert calls == [key] * min(3, failures + 1)
    balance, _, counts, ledger = await state(uid)
    if failures == 1:
        assert response.status_code == 200 and (balance, counts["heroes"], len(ledger)) == (900, 1, 1)
    else:
        assert response.status_code == 503 and "COMMAND_RETRY_EXHAUSTED" in response.text
        assert (balance, counts["heroes"], len(ledger)) == (1000, 0, 0)


@pytest.mark.asyncio
async def test_generation_disconnect_after_commit_reads_receipt(async_session, test_client, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSessionTransaction
    uid, auth = await account(async_session)
    original = AsyncSessionTransaction.__aexit__
    commits = []

    async def lose_ack(self, typ, value, tb):
        result = await original(self, typ, value, tb)
        if not self.nested and typ is None:
            commits.append(True)
            raise ConnectionResetError("lost reply after real PostgreSQL COMMIT")
        return result

    key = str(uuid4())
    with monkeypatch.context() as inject:
        inject.setattr(AsyncSessionTransaction, "__aexit__", lose_ack)
        response = await test_client.post("/heroes/generate", json={"boost_amount": 100},
                                          headers={**auth, "Idempotency-Key": key})
    assert response.status_code == 200 and len(commits) == 1
    receipt = await test_client.get("/heroes/generation/operations/" + key, headers=auth)
    assert receipt.json()["hero"] == response.json()
    balance, _, counts, ledger = await state(uid)
    assert (balance, counts["heroes"], len(ledger)) == (900, 1, 1)


@pytest.mark.asyncio
async def test_old_delete_replay_after_restore_only_returns_history(async_session, test_client):
    uid, auth = await account(async_session)
    _, outsider = await account(async_session)
    hero = (await test_client.post("/heroes/generate", headers=auth, json={})).json()
    path = "/heroes/" + str(hero["id"])
    headers = {**auth, "Idempotency-Key": str(uuid4())}
    deleted = await test_client.delete(path, headers=headers)
    assert deleted.status_code == 200, deleted.text
    restored = await test_client.post(path + "/restore", headers=headers)
    assert restored.status_code == 200, restored.text
    assert (await test_client.delete(path, headers=headers)).json() == deleted.json()
    assert (await test_client.post(path + "/restore", headers=headers)).json() == restored.json()
    assert (await test_client.delete(path + "?expected_owner_epoch=1", headers=headers)).status_code == 409
    assert (await test_client.get(path, headers=outsider)).status_code == 404
    current = (await test_client.get(path, headers=auth)).json()
    assert current["state_version"] == restored.json()["state_version"] > deleted.json()["state_version"]
    async with AsyncSessionLocal() as fresh:
        assert await fresh.scalar(text(
            "SELECT count(*) FROM item_operation_outbox WHERE actor_id=:uid AND action IN ('hero_delete','hero_restore')"
        ), {"uid": uid}) == 2
