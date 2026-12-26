"""Short caller-owned transactions for hero exclusivity.

PostgreSQL projects existing queue/room/Raid/lot/healing writes into the same
one-row-per-hero claims as explicit operations. No commits or client-supplied
target ownership lookups are hidden here. A claim is an authority, not a TTL.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.hero import Hero

EXPLICIT_KINDS = frozenset({"practice", "lethal_raid_test"})


def _conflict(code="HERO_ACTIVITY_CONFLICT", kind=None):
    detail = {"code": code}
    if kind:
        detail["activity"] = kind
    return HTTPException(409, detail=detail)


def require_owner_epoch(hero: Hero, expected_owner_epoch: int | None) -> None:
    """Unversioned legacy commands are safe only before the first transfer."""
    current = getattr(hero, "owner_epoch", None)
    if expected_owner_epoch is None and current == 1:
        return
    if type(expected_owner_epoch) is not int or expected_owner_epoch != current:
        raise _conflict("HERO_OWNER_EPOCH_CONFLICT")


def _postgres(session):
    # The application's pre-existing SQLite unit adapters only exercise the
    # legacy projections. They cannot acquire an explicit durable operation.
    return isinstance(session, AsyncSession) and session.get_bind().dialect.name == "postgresql"


async def _locked(session, hero_id):
    hero = await session.scalar(select(Hero).where(Hero.id == hero_id)
                                .with_for_update(of=Hero).execution_options(populate_existing=True))
    if hero is None:
        raise HTTPException(404, "Hero not found")
    return hero


async def _claim(session, hero_id):
    return (await session.execute(text(
        "SELECT owner_id, owner_epoch, kind, operation_id, attempt FROM hero_activity_claims "
        "WHERE hero_id=:h FOR UPDATE"), {"h": hero_id})).mappings().one_or_none()


async def _resolve_due(session, hero_id, current):
    if current and current["kind"] == "healing":
        # There may be multiple compatible body-part treatments. Close only
        # genuinely due orders under the hero lock, never an arbitrary timeout.
        from app.services.hero_healing_service import HeroHealingService, utcnow_naive
        hero = await _locked(session, hero_id)
        await HeroHealingService(session)._resolve_locked(hero, utcnow_naive())
        current = await _claim(session, hero_id)
    return current


async def assert_idle(session, hero_id: int, *, room_id=None, raid_room_id=None, allow_healing=False) -> None:
    """Check under the same hero lock as the caller's mutation.

    Admission/terminal source-table triggers enforce the invariant even for a
    writer that bypasses these preflight checks. No mutation of unrelated claims.
    """
    if not _postgres(session):
        return
    await session.execute(select(Hero.id).where(Hero.id == hero_id).with_for_update())
    current = await _claim(session, hero_id)
    if current and current["kind"] == "healing" and allow_healing:
        return
    current = await _resolve_due(session, hero_id, current)
    if not current:
        return
    if current["kind"] == "room" and room_id is not None and current["operation_id"] == str(room_id):
        return
    if current["kind"] == "raid" and raid_room_id is not None and current["operation_id"] == str(raid_room_id):
        return
    raise _conflict(kind=current["kind"])


def _request(session, hero_id, owner_epoch, kind, operation_id, attempt):
    if not _postgres(session):
        raise _conflict("HERO_CLAIM_REQUIRES_POSTGRESQL")
    if (kind not in EXPLICIT_KINDS or type(operation_id) is not str
            or not operation_id.strip() or len(operation_id) > 160
            or any(type(n) is not int or not 1 <= n < 2**63 for n in (hero_id, owner_epoch, attempt))):
        raise _conflict("HERO_CLAIM_INVALID")
    return dict(h=hero_id, epoch=owner_epoch, kind=kind, op=operation_id, attempt=attempt)


async def acquire_claim(session, *, hero_id: int, owner_id: int, owner_epoch: int, kind: str,
                        operation_id: str, attempt: int = 1) -> bool:
    """Caller verifies the purpose/consents; repeated same-attempt work is idempotent."""
    params = _request(session, hero_id, owner_epoch, kind, operation_id, attempt)
    hero = await _locked(session, hero_id)
    if type(owner_id) is not int or (hero.owner_id, hero.owner_epoch) != (owner_id, owner_epoch):
        raise _conflict("HERO_OWNER_EPOCH_CONFLICT")
    if hero.is_deleted or hero.is_dead or hero.is_permadead or hero.is_on_auction:
        raise _conflict("HERO_UNAVAILABLE")
    current = await _resolve_due(session, hero_id, await _claim(session, hero_id))
    if current:
        if tuple(current.values()) == (owner_id, owner_epoch, kind, operation_id, attempt):
            return True
        raise _conflict(kind=current["kind"])
    await session.execute(text(
        "INSERT INTO hero_activity_claims(hero_id, owner_id, owner_epoch, kind, operation_id, attempt) "
        "VALUES(:h,:owner,:epoch,:kind,:op,:attempt)"), {**params, "owner":owner_id})
    return True


_MATCH = ("hero_id=:h AND owner_epoch=:epoch AND kind=:kind "
          "AND operation_id=:op AND attempt=:attempt")


async def release_claim(session, *, hero_id: int, owner_epoch: int, kind: str,
                        operation_id: str, attempt: int = 1) -> bool:
    params = _request(session, hero_id, owner_epoch, kind, operation_id, attempt)
    await session.execute(select(Hero.id).where(Hero.id == hero_id).with_for_update())
    result = await session.scalar(text("DELETE FROM hero_activity_claims WHERE " + _MATCH +
                                       " RETURNING hero_id"), params)
    return result is not None


async def takeover_claim(session, *, hero_id: int, owner_epoch: int, kind: str,
                         operation_id: str, attempt: int, next_attempt: int) -> bool:
    params = _request(session, hero_id, owner_epoch, kind, operation_id, attempt)
    if type(next_attempt) is not int or not attempt < next_attempt < 2**63:
        raise _conflict("HERO_CLAIM_INVALID_ATTEMPT")
    await session.execute(select(Hero.id).where(Hero.id == hero_id).with_for_update())
    result = await session.scalar(text("UPDATE hero_activity_claims SET attempt=:next WHERE " +
                                       _MATCH + " RETURNING hero_id"), {**params, "next": next_attempt})
    return result is not None
