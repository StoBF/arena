"""Compile-check hero lifecycle SQL predicates (PostgreSQL dialect)."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql

from app.database.models.hero import Hero
from app.domain.hero_lifecycle import (
    expr_active_roster_hero,
    expr_deleted_roster_hero,
    expr_hero_counts_toward_account_slot,
    retention_cutoff_utc,
)


def _sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))


def test_active_roster_predicate_excludes_deleted() -> None:
    stmt = select(Hero.id).where(expr_active_roster_hero())
    sql = _sql(stmt)
    assert "is_deleted" in sql.lower()


def test_deleted_roster_includes_retention_and_deleted_at() -> None:
    cut = datetime(2020, 1, 8, tzinfo=None)
    stmt = select(Hero.id).where(expr_deleted_roster_hero(cut))
    sql = _sql(stmt)
    assert "deleted_at" in sql.lower()


def test_slot_count_compiles() -> None:
    cut = retention_cutoff_utc(datetime(2030, 1, 15))
    stmt = select(func.count()).select_from(Hero).where(
        Hero.owner_id == 1,
        expr_hero_counts_toward_account_slot(cut),
    )
    sql = _sql(stmt)
    assert "heroes" in sql.lower()
