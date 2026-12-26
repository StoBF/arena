"""
Canonical predicates for hero roster visibility and account slot usage.

Keep list/generate/delete/restore logic aligned so heroes cannot "vanish" from
both active and deleted UIs while still consuming generation slots.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from typing import Any

from sqlalchemy import and_, or_

from app.database.models.hero import Hero

RESTORE_RETENTION_DAYS = 7


def retention_cutoff_utc(now: datetime | None = None) -> datetime:
    """Heroes soft-deleted before this instant are outside the restore window."""
    base = now if now is not None else datetime.utcnow()
    return base - timedelta(days=RESTORE_RETENTION_DAYS)


def expr_active_roster_hero() -> Any:
    """Heroes shown on GET /heroes (main roster): not soft-deleted.

    Auction-listed heroes remain on the roster; they must not be excluded here
    or they can disappear from both active and deleted views while still
    counting toward generation limits.
    """
    return Hero.is_deleted == False  # noqa: E712


def expr_deleted_roster_hero(cutoff: datetime) -> Any:
    """Soft-deleted heroes still within restore window (GET /heroes/deleted)."""
    return and_(
        Hero.is_deleted == True,  # noqa: E712
        Hero.deleted_at.isnot(None),
        Hero.deleted_at >= cutoff,
    )


def expr_hero_counts_toward_account_slot(cutoff: datetime) -> Any:
    """Rows that occupy one of the MAX_HEROES slots for this account.

    - All non-deleted heroes.
    - Soft-deleted heroes with ``deleted_at`` NULL (legacy) OR ``deleted_at``
      still on or after the retention cutoff (within restore window).

    Soft-deleted rows older than the retention window do not consume a slot.
    """
    return or_(
        Hero.is_deleted == False,  # noqa: E712
        and_(
            Hero.is_deleted == True,  # noqa: E712
            or_(
                Hero.deleted_at.is_(None),
                Hero.deleted_at >= cutoff,
            ),
        ),
    )
