"""M0 database/service regression tests; PostgreSQL lock tests live separately."""
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, func, text
from app.database.models.hero import Hero, HeroRole, HeroStats, HeroBodyPart, BodyPartStatus, HeroCondition
from app.database.models.game_systems import HeroHealOrder, HeroHealingOperation, HealStatus
from sqlalchemy.exc import IntegrityError
from app.database.models.currency_transaction import CurrencyTransaction
from app.database.models.user import User
from app.services.hero_healing_service import HeroHealingService
from app.services.resurrection_service import ResurrectionService
from app.services.hero import HeroService

NOW = datetime(2030, 1, 1)

async def seed(db, owner_id, statuses=None):
    hero = Hero(owner_id=owner_id, name="M0", primary_role=HeroRole.VANGUARD, current_hp=1)
    db.add(hero)
    await db.flush()
    db.add(HeroStats(hero_id=hero.id))
    statuses = statuses or [BodyPartStatus.INJURED] * 6
    for name, status in zip(("head", "torso", "left_arm", "right_arm", "left_leg", "right_leg"), statuses):
        db.add(HeroBodyPart(hero_id=hero.id, part_name=name, status=status, max_hp=100,
                            current_hp=30, updated_at=NOW-timedelta(days=1)))
    await db.commit()
    return hero

@pytest_asyncio.fixture
async def health(async_session, test_user, monkeypatch):
    monkeypatch.setattr("app.services.hero_healing_service.utcnow_naive", lambda: NOW)
    hero = await seed(async_session, test_user.id)
    return async_session, test_user, hero, HeroHealingService(async_session)

@pytest.mark.asyncio
@pytest.mark.parametrize("status", list(BodyPartStatus))
async def test_deserialize_and_execute_every_status(async_session, test_user, monkeypatch, status):
    monkeypatch.setattr("app.services.hero_healing_service.utcnow_naive", lambda: NOW)
    hero = await seed(async_session, test_user.id, [status]*6)
    hid, uid = hero.id, test_user.id
    async_session.expunge_all()
    svc = HeroHealingService(async_session)
    view = await svc.get_hero_heal_status(hid, uid)
    assert {p["status"] for p in view["body_parts"]} == {status.value}
    if status == BodyPartStatus.INJURED:
        await svc.start_heal(hid, uid, "head")
    else:
        with pytest.raises(HTTPException) as error:
            await svc.start_heal(hid, uid, "head")
        assert error.value.status_code == 409
    hero = await async_session.get(Hero, hid)
    before = (hero.condition, hero.is_dead, hero.current_hp)
    with pytest.raises(HTTPException) as retired:
        await ResurrectionService(async_session).mark_dead(hid)
    assert retired.value.status_code == 410
    assert retired.value.detail["code"] == "LEGACY_LIFE_WRITE_RETIRED"
    assert (hero.condition, hero.is_dead, hero.current_hp) == before
    parts = (await async_session.scalars(select(HeroBodyPart).where(HeroBodyPart.hero_id == hid))).all()
    assert all(p.status == status for p in parts)
    with pytest.raises(HTTPException) as retired:
        await ResurrectionService(async_session).attempt_craft(hid, uid)
    assert retired.value.status_code == 410
    assert all(p.status == status for p in parts)

@pytest.mark.asyncio
async def test_mixed_and_instant_hp_preserve_orders(health):
    db, user, hero, svc = health
    order = await svc.start_heal(hero.id, user.id, "head", operation_id="start")
    await db.commit()
    part = await db.scalar(select(HeroBodyPart).where(HeroBodyPart.hero_id == hero.id, HeroBodyPart.part_name == "torso"))
    part.status = BodyPartStatus.DESTROYED
    await db.commit()
    await HeroService(db).heal_hero(hero.id, user.id)
    assert hero.current_hp > 1
    assert hero.condition == HeroCondition.CRIPPLED
    assert part.status == BodyPartStatus.DESTROYED
    assert order.status == HealStatus.in_progress
    view = await HeroService(db).get_hero_full(hero.id)
    assert view.is_healing and view.condition == HeroCondition.CRIPPLED

@pytest.mark.asyncio
async def test_operation_replay_and_payload_conflict(health):
    db, user, hero, svc = health
    order = await svc.start_heal(hero.id, user.id, "head", operation_id="start")
    result = dict(order._command_result)
    await db.commit()
    assert (await svc.start_heal(hero.id, user.id, "head", operation_id="start"))._command_result == result
    assert user.balance == Decimal("950")
    with pytest.raises(HTTPException) as error:
        await svc.start_heal(hero.id, user.id, "torso", operation_id="start")
    assert error.value.status_code == 409
    assert await db.scalar(select(func.count()).select_from(HeroHealingOperation).where(HeroHealingOperation.user_id == user.id)) == 1

@pytest.mark.asyncio
async def test_caller_rollback(health):
    db, user, hero, svc = health
    uid, hid = user.id, hero.id
    await svc.start_heal(hid, uid, "head", operation_id="rollback")
    assert db.in_transaction()
    await db.rollback()
    assert await db.scalar(select(func.count()).select_from(HeroHealOrder).where(HeroHealOrder.hero_id == hid)) == 0
    assert (await db.get(User, uid)).balance == Decimal("1000")

@pytest.mark.asyncio
async def test_failure_after_debit_rolls_back(health, monkeypatch):
    db, user, hero, svc = health
    uid, hid = user.id, hero.id
    async def fail(*args, **kwargs):
        raise RuntimeError("receipt storage failed")
    monkeypatch.setattr(svc, "_record", fail)
    with pytest.raises(RuntimeError):
        await svc.start_heal(hid, uid, "head")
    await db.commit()
    assert (await db.get(User, uid)).balance == Decimal("1000")
    assert await db.scalar(select(func.count()).select_from(HeroHealOrder).where(HeroHealOrder.hero_id == hid)) == 0
    assert await db.scalar(select(func.count()).select_from(CurrencyTransaction).where(CurrencyTransaction.user_id == uid)) == 0

@pytest.mark.asyncio
@pytest.mark.parametrize("reserved", [Decimal("960"), Decimal("1000")])
async def test_reserved_funds_cannot_be_spent(health, reserved):
    db, user, hero, svc = health
    from app.services.wallet import Wallet, cents
    await Wallet(db).hold(user.id, "fixture", "prior", "prior", cents(reserved))
    await db.commit()
    with pytest.raises(HTTPException):
        await svc.start_heal(hero.id, user.id, "head")
    assert await db.scalar(select(func.count()).select_from(HeroHealOrder).where(HeroHealOrder.hero_id == hero.id)) == 0

@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [3599, 3600, 7200])
async def test_offline_projection_then_idempotent_materialization(health, monkeypatch, seconds):
    db, user, hero, svc = health
    order = await svc.start_heal(hero.id, user.id, "head")
    await db.commit()
    monkeypatch.setattr("app.services.hero_healing_service.utcnow_naive", lambda: NOW+timedelta(seconds=seconds))
    view = await svc.get_hero_heal_status(hero.id, user.id)
    assert view["is_healing"] == (seconds < 3600)
    assert order.status == HealStatus.in_progress
    assert not db.dirty
    resolved = await svc.resolve_for_hero(hero.id, user.id)
    assert len(resolved) == (0 if seconds < 3600 else 1)
    await db.commit()
    assert await svc.resolve_for_hero(hero.id, user.id) == []
    if seconds >= 3600:
        assert order.completed_at == NOW+timedelta(hours=1)

@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", [HealStatus.completed, HealStatus.cancelled])
async def test_history_allows_new_cycle(health, terminal):
    db, user, hero, svc = health
    first = await svc.start_heal(hero.id, user.id, "head")
    first.status = terminal
    await db.commit()
    second = await svc.start_heal(hero.id, user.id, "head")
    await db.commit()
    assert second.id != first.id and first.status == terminal
    assert user.balance == Decimal("900")

@pytest.mark.asyncio
async def test_speedup_replay_no_double_debit(health):
    db, user, hero, svc = health
    order = await svc.start_heal(hero.id, user.id, "head", operation_id="speed")
    assert order._command_result["operation_id"] == "speed"
    await db.commit()
    order = await svc.speedup_with_gold(user.id, order.id, 10, operation_id="speed")
    result = dict(order._command_result)
    await db.commit()
    assert result["hours_skipped"] == 1 and result["completed"]
    assert result["operation_id"] == "speed"
    assert user.balance == Decimal("850")
    assert (await svc.speedup_with_gold(user.id, order.id, 10, operation_id="speed"))._command_result == result
    assert user.balance == Decimal("850")

@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["status", "timestamp", "ambiguous"])
async def test_stale_paid_order_preserves_anatomy(health, monkeypatch, change):
    db, user, hero, svc = health
    order = await svc.start_heal(hero.id, user.id, "head")
    part = await db.scalar(select(HeroBodyPart).where(HeroBodyPart.hero_id == hero.id, HeroBodyPart.part_name == "head"))
    if change == "status": part.status = BodyPartStatus.BROKEN
    if change == "timestamp": part.updated_at = NOW+timedelta(minutes=2)
    if change == "ambiguous": order.body_status_at_start = None; order.severity = "severely_injured"
    await db.commit()
    monkeypatch.setattr("app.services.hero_healing_service.utcnow_naive", lambda: NOW+timedelta(days=1))
    await svc.resolve_for_hero(hero.id, user.id)
    assert order.status == HealStatus.completed and order.completion_review_reason
    assert part.status != BodyPartStatus.HEALTHY

@pytest.mark.asyncio
async def test_transfer_changes_authority_preserves_payer(health, monkeypatch):
    db, user, hero, svc = health
    uid = user.id
    other = User(username=uuid4().hex, email=uuid4().hex+"@example.com", balance=1000, reserved=0)
    db.add(other); await db.commit()
    order = await svc.start_heal(hero.id, uid, "head")
    await db.commit()
    with pytest.raises(HTTPException): await svc.get_effective_stat_penalties(hero.id, other.id)
    if db.bind.dialect.name == "postgresql":
        with pytest.raises(IntegrityError, match="HERO_ACTIVITY_CONFLICT"):
            async with db.begin_nested():
                hero.owner_id = other.id
                await db.flush()
        await db.refresh(hero)
    monkeypatch.setattr("app.services.hero_healing_service.utcnow_naive", lambda: NOW+timedelta(days=1))
    await svc.resolve_for_hero(hero.id, uid)
    await db.commit()
    hero.owner_id = other.id
    await db.commit()
    for command in (svc.get_hero_heal_status(hero.id, uid), svc.speedup_with_gold(uid, order.id, 1)):
        with pytest.raises(HTTPException) as error: await command
        assert error.value.status_code == 403
    await svc.speedup_with_gold(other.id, order.id, 1, expected_owner_epoch=hero.owner_epoch)
    assert order.user_id == uid and other.balance == Decimal("1000")

@pytest.mark.asyncio
@pytest.mark.parametrize("flag", ["is_deleted", "is_dead", "is_permadead", "is_on_auction"])
async def test_unavailable_no_payment(health, flag):
    db, user, hero, svc = health
    if flag in ("is_dead", "is_permadead") and db.bind.dialect.name == "postgresql":
        with pytest.raises(IntegrityError, match="LIFE_AUTHORITY_REQUIRED"):
            async with db.begin_nested():
                setattr(hero, flag, True)
                await db.flush()
                await db.execute(text("SET CONSTRAINTS check_life_authority IMMEDIATE"))
        await db.refresh(hero)
        assert user.balance == Decimal("1000") and not getattr(hero, flag)
        return
    setattr(hero, flag, True); await db.commit()
    with pytest.raises(HTTPException): await svc.start_heal(hero.id, user.id, "head")
    assert user.balance == Decimal("1000")

@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["status", "penalties"])
async def test_http_read_authorization(health, test_client, test_user_token, endpoint):
    db, user, hero, svc = health
    url = f"/healing/{hero.id}/{endpoint}"
    assert (await test_client.get(url)).status_code in (401, 403)
    headers = {"Authorization": "Bearer "+test_user_token}
    assert (await test_client.get(url, headers=headers)).status_code == 200
    other = User(username=uuid4().hex, email=uuid4().hex+"@example.com", balance=1000, reserved=0)
    db.add(other)
    await db.flush()
    hero.owner_id = other.id
    await db.commit()
    assert (await test_client.get(url, headers=headers)).status_code == 403

@pytest.mark.asyncio
async def test_http_commands_receipts_and_expired_list(health, test_client, test_user_token, monkeypatch):
    db, user, hero, svc = health
    headers = {"Authorization": "Bearer "+test_user_token}
    started = await test_client.post(f"/healing/{hero.id}/start", headers=headers,
                                     json={"part_name":"head", "operation_id":"http-start"})
    assert started.status_code == 200, started.text
    result = started.json()
    assert {"order_id", "part_name", "severity", "completes_at", "gold_spent", "message"} <= result.keys()
    retry = await test_client.post(f"/healing/{hero.id}/start", headers=headers,
                                   json={"part_name":"head", "operation_id":"http-start"})
    assert retry.json() == result
    listing = await test_client.get("/heroes/", headers=headers)
    assert listing.status_code == 200, listing.text
    assert next(row for row in listing.json()["items"] if row["id"] == hero.id)["is_healing"]
    monkeypatch.setattr("app.services.hero_healing_service.utcnow_naive", lambda: NOW+timedelta(hours=2))
    listing = await test_client.get("/heroes/", headers=headers)
    assert not next(row for row in listing.json()["items"] if row["id"] == hero.id)["is_healing"]
    body = await test_client.get(f"/heroes/{hero.id}/body", headers=headers)
    assert body.status_code == 200, body.text
    assert next(row for row in body.json()["parts"] if row["part_name"] == "head")["status"] == "healthy"
    speed = await test_client.post(f"/healing/orders/{result['order_id']}/speedup", headers=headers,
                                   json={"hours":1, "operation_id":"http-speed"})
    assert speed.status_code == 200 and speed.json()["charged_gold"] == 0
    assert speed.json()["completed"]
    await db.refresh(user)
    assert user.balance == Decimal("950")

@pytest.mark.asyncio
async def test_admin_has_no_health_ownership_bypass(health, test_client):
    from app.utils.jwt import create_access_token
    db, user, hero, svc = health
    admin = User(username=uuid4().hex, email=uuid4().hex+"@example.com", role="admin", balance=1000, reserved=0)
    db.add(admin); await db.commit()
    headers = {"Authorization":"Bearer "+create_access_token({"sub":str(admin.id), "role":"admin"})}
    for path in ("status", "penalties"):
        assert (await test_client.get(f"/healing/{hero.id}/{path}", headers=headers)).status_code == 403
    with pytest.raises(HTTPException): await svc.get_hero_heal_status(hero.id, admin.id)

@pytest.mark.asyncio
async def test_worker_completion_restart_and_new_paid_cycle(health, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession
    db, user, hero, svc = health
    uid, hid = user.id, hero.id
    first = await svc.start_heal(hid, uid, "head")
    first_id = first.id
    await db.commit()
    monkeypatch.setattr("app.services.hero_healing_service.utcnow_naive", lambda: NOW+timedelta(days=1))
    async with AsyncSession(db.bind, expire_on_commit=False) as restarted:
        restarted_svc = HeroHealingService(restarted)
        assert not (await restarted_svc.get_hero_heal_status(hid, uid))["is_healing"]
        assert hid in await restarted_svc.due_hero_ids()
        await restarted_svc.close_due(hid)
        await restarted.commit()
        assert await restarted_svc.close_due(hid) == []
        part = await restarted.scalar(select(HeroBodyPart).where(HeroBodyPart.hero_id==hid, HeroBodyPart.part_name=="head"))
        part.status = BodyPartStatus.INJURED
        await restarted.commit()
        second = await restarted_svc.start_heal(hid, uid, "head")
        await restarted.commit()
        assert second.id != first_id
        assert (await restarted.get(HeroHealOrder, first_id)).status == HealStatus.completed
        assert (await restarted.get(User, uid)).balance == Decimal("900")

@pytest.mark.asyncio
async def test_hp_condition_survives_healthy_anatomy(async_session, test_user):
    hero = await seed(async_session, test_user.id, [BodyPartStatus.HEALTHY]*6)
    view = await HeroHealingService(async_session).get_hero_heal_status(hero.id, test_user.id)
    assert view["condition"] != "healthy"

@pytest.mark.asyncio
async def test_speedup_failure_rolls_back_deadline_and_debit(health, monkeypatch):
    db, user, hero, svc = health
    uid = user.id
    order = await svc.start_heal(hero.id, uid, "head")
    oid, deadline = order.id, order.completes_at
    await db.commit()
    async def fail(*args, **kwargs): raise RuntimeError("receipt unavailable")
    monkeypatch.setattr(svc, "_record", fail)
    with pytest.raises(RuntimeError): await svc.speedup_with_gold(uid, oid, 1)
    await db.commit()
    await db.refresh(order)
    await db.refresh(user)
    assert order.completes_at == deadline and order.status == HealStatus.in_progress
    assert user.balance == Decimal("950")
