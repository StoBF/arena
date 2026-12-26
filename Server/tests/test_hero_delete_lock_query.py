"""
Regression: PostgreSQL rejects FOR UPDATE when the nullable side of a LEFT OUTER JOIN
is locked (FeatureNotSupported / SQLSTATE 0A000).

Hero.stats is lazy="joined", so plain select(Hero).with_for_update() compiles with
LEFT OUTER JOIN hero_stats. Any row-locking select(Hero)...with_for_update() must use
noload(Hero.stats) (HeroService, EquipmentService, battle queue submit, auction lots, etc.).
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import noload

from app.database.models.hero import Hero


def _compile(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))


def test_plain_select_hero_with_for_update_includes_stats_outer_join() -> None:
    sql = _compile(
        select(Hero).where(Hero.id == 1, Hero.is_deleted.is_(False)).with_for_update()
    )
    assert re.search(r"LEFT OUTER JOIN\s+hero_stats", sql, re.IGNORECASE), sql


def test_lock_select_with_noload_stats_has_no_outer_join_to_hero_stats() -> None:
    sql = _compile(
        select(Hero)
        .where(Hero.id == 1, Hero.is_deleted.is_(False))
        .options(noload(Hero.stats))
        .with_for_update()
    )
    assert not re.search(r"LEFT OUTER JOIN\s+hero_stats", sql, re.IGNORECASE), sql
    assert re.search(r"FROM\s+heroes", sql, re.IGNORECASE), sql


def test_restore_lock_select_with_noload_stats_has_no_outer_join_to_hero_stats() -> None:
    sql = _compile(
        select(Hero)
        .where(Hero.id == 1)
        .options(noload(Hero.stats))
        .with_for_update()
    )
    assert not re.search(r"LEFT OUTER JOIN\s+hero_stats", sql, re.IGNORECASE), sql


def test_equipment_strip_loadout_lock_shape_has_no_stats_outer_join() -> None:
    """Mirrors EquipmentService.strip_entire_loadout_to_owner hero lock."""
    sql = _compile(
        select(Hero)
        .where(Hero.id == 1)
        .options(noload(Hero.stats))
        .with_for_update()
    )
    assert not re.search(r"LEFT OUTER JOIN\s+hero_stats", sql, re.IGNORECASE), sql


def test_battle_queue_submit_lock_shape_has_no_stats_outer_join() -> None:
    """Mirrors battle.submit_queue hero lock (owner-scoped)."""
    sql = _compile(
        select(Hero)
        .where(Hero.id == 1, Hero.owner_id == 99)
        .options(noload(Hero.stats))
        .with_for_update()
    )
    assert not re.search(r"LEFT OUTER JOIN\s+hero_stats", sql, re.IGNORECASE), sql
