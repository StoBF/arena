"""0007 — Auction lots: allow multiple historical rows per hero; unique active only

Revision ID: 0007
Revises: 0006
Create Date: 2026-03-28

Removes the global UNIQUE(hero_id) on auction_lots (which blocked relisting after
a sold/closed lot row remained). Replaces it with a partial unique index so only
one row with status = 'active' may exist per hero_id.

PostgreSQL: drops auction_lots_hero_id_key, creates uq_auction_lots_one_active_hero.
SQLite (Alembic): drops the implicit unique index if present, creates partial unique index.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect
from typing import Optional

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

PARTIAL_INDEX = "uq_auction_lots_one_active_hero"
LEGACY_PG_UNIQUE = "auction_lots_hero_id_key"


def _index_exists(table: str, index_name: str) -> bool:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    return any(i["name"] == index_name for i in insp.get_indexes(table))


def _pg_unique_on_hero_id(table: str) -> Optional[str]:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return None
    insp = sa_inspect(bind)
    for uc in insp.get_unique_constraints(table):
        cols = uc.get("column_names") or []
        if cols == ["hero_id"]:
            return uc["name"]
    return None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "postgresql":
        name = _pg_unique_on_hero_id("auction_lots")
        if name:
            op.drop_constraint(name, "auction_lots", type_="unique")
        else:
            op.execute(
                sa.text(
                    "ALTER TABLE auction_lots DROP CONSTRAINT IF EXISTS auction_lots_hero_id_key"
                )
            )
    elif dialect == "sqlite":
        insp = sa_inspect(bind)
        for idx in insp.get_indexes("auction_lots"):
            if not idx.get("unique"):
                continue
            cols = idx.get("column_names") or []
            if cols == ["hero_id"] and idx["name"] != PARTIAL_INDEX:
                op.drop_index(idx["name"], table_name="auction_lots")
                break

    if _index_exists("auction_lots", PARTIAL_INDEX):
        return

    if dialect == "postgresql":
        op.create_index(
            PARTIAL_INDEX,
            "auction_lots",
            ["hero_id"],
            unique=True,
            postgresql_where=sa.text("status = 'active'"),
        )
    elif dialect == "sqlite":
        op.create_index(
            PARTIAL_INDEX,
            "auction_lots",
            ["hero_id"],
            unique=True,
            sqlite_where=sa.text("status = 'active'"),
        )
    # Other dialects: rely on SQLAlchemy model + app checks; run a dialect-specific migration if needed.


def downgrade() -> None:
    bind = op.get_bind()
    if _index_exists("auction_lots", PARTIAL_INDEX):
        op.drop_index(PARTIAL_INDEX, table_name="auction_lots")

    dialect = bind.dialect.name
    if dialect == "postgresql":
        op.create_unique_constraint(LEGACY_PG_UNIQUE, "auction_lots", ["hero_id"])
    elif dialect == "sqlite":
        op.create_index(
            "ix_auction_lots_hero_id_legacy_unique",
            "auction_lots",
            ["hero_id"],
            unique=True,
        )
