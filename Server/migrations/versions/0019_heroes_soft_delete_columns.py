"""Heroes: ensure soft-delete columns exist (is_deleted, deleted_at)

This repo uses ``SoftDeleteMixin`` (see ``app.database.base``) and the Hero model
inherits it (see ``app.database.models.hero.Hero``).  Older databases may have
been created before those columns existed, because the initial migration
(``0001_initial_schema``) uses ``create_all(checkfirst=True)`` which does NOT
alter existing tables.

If the DB is missing these columns, any UPDATE that sets ``hero.is_deleted`` or
``hero.deleted_at`` will fail at flush/commit time with a SQLAlchemyError
("no such column" / "undefined column"), which the API currently reports as
HTTP 500 {"detail":"Database error"}.

This migration is safe and non-destructive:
- Adds missing columns only (idempotent checks)
- Sets ``is_deleted`` default to false for existing rows
- Leaves existing hero data intact

Revision ID: 0019_heroes_soft_delete_columns
Revises: 0018_auction_buyout_price
Create Date: 2026-04-08
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision = "0019_heroes_soft_delete_columns"
down_revision = "0018_auction_buyout_price"
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    return sa_inspect(bind).has_table(table)


def _column_exists(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    try:
        return column in {c["name"] for c in insp.get_columns(table)}
    except Exception:
        return False


def _false_default() -> sa.ClauseElement:
    # Cross-db safe server_default for booleans.
    bind = op.get_bind()
    name = getattr(getattr(bind, "dialect", None), "name", "") or ""
    if name.lower().startswith("postgres"):
        return sa.text("false")
    # SQLite stores booleans as integers.
    return sa.text("0")


def upgrade() -> None:
    if not _has_table("heroes"):
        return

    bind = op.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""

    # SQLite needs batch_alter_table for some ALTER operations depending on version.
    use_batch = dialect.lower().startswith("sqlite")

    def _apply(add_col_fn):
        if not _column_exists("heroes", "is_deleted"):
            add_col_fn(
                sa.Column(
                    "is_deleted",
                    sa.Boolean(),
                    nullable=False,
                    server_default=_false_default(),
                )
            )
        if not _column_exists("heroes", "deleted_at"):
            add_col_fn(sa.Column("deleted_at", sa.DateTime(), nullable=True))

    if use_batch:
        with op.batch_alter_table("heroes") as batch:
            _apply(batch.add_column)
    else:
        _apply(lambda c: op.add_column("heroes", c))

    # Optional indexes (only create if missing).
    # These speed up owner+deleted queries used by hero list and deleted heroes list.
    insp = sa_inspect(op.get_bind())
    existing_indexes = {ix["name"] for ix in insp.get_indexes("heroes")}
    if "ix_heroes_is_deleted" not in existing_indexes and _column_exists("heroes", "is_deleted"):
        op.create_index("ix_heroes_is_deleted", "heroes", ["is_deleted"])
    if "ix_heroes_deleted_at" not in existing_indexes and _column_exists("heroes", "deleted_at"):
        op.create_index("ix_heroes_deleted_at", "heroes", ["deleted_at"])


def downgrade() -> None:
    # Non-destructive preference: only drop what we created if it exists.
    if not _has_table("heroes"):
        return

    bind = op.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""
    use_batch = dialect.lower().startswith("sqlite")

    insp = sa_inspect(bind)
    existing_indexes = {ix["name"] for ix in insp.get_indexes("heroes")}
    if "ix_heroes_deleted_at" in existing_indexes:
        op.drop_index("ix_heroes_deleted_at", table_name="heroes")
    if "ix_heroes_is_deleted" in existing_indexes:
        op.drop_index("ix_heroes_is_deleted", table_name="heroes")

    def _drop(drop_col_fn):
        if _column_exists("heroes", "deleted_at"):
            drop_col_fn("deleted_at")
        if _column_exists("heroes", "is_deleted"):
            drop_col_fn("is_deleted")

    if use_batch:
        with op.batch_alter_table("heroes") as batch:
            _drop(batch.drop_column)
    else:
        _drop(lambda name: op.drop_column("heroes", name))

