"""0006 — Add nickname to users; document starting-balance policy

Revision ID: 0006
Revises: 0005
Create Date: 2026-03-26

Changes:
  - users.nickname  VARCHAR(64) UNIQUE NULL  (display name chosen at registration)

Starting balance (1000) for new accounts is granted in AuthService.create_user()
at the application layer — NOT as a column default — so existing users with
balance=0 are not silently modified by this migration.

Idempotency note
~~~~~~~~~~~~~~~~
Migration 0001 calls Base.metadata.create_all(checkfirst=True) using the
*current* model.  On a fresh database where 0001 runs after nickname was
already added to the User model, create_all will have already created the
column.  This migration therefore guards every DDL statement so it is safe
to run even when the schema is already partially or fully up-to-date.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


def _column_exists(table: str, column: str) -> bool:
    """Return True if *column* already exists in *table*."""
    bind = op.get_bind()
    insp = sa_inspect(bind)
    cols = [c["name"] for c in insp.get_columns(table)]
    return column in cols


def _constraint_exists(table: str, constraint_name: str) -> bool:
    """Return True if a unique constraint with *constraint_name* exists."""
    bind = op.get_bind()
    insp = sa_inspect(bind)
    ucs = insp.get_unique_constraints(table)
    return any(uc["name"] == constraint_name for uc in ucs)


def _index_exists(table: str, index_name: str) -> bool:
    """Return True if an index named *index_name* exists on *table*."""
    bind = op.get_bind()
    insp = sa_inspect(bind)
    idxs = insp.get_indexes(table)
    return any(idx["name"] == index_name for idx in idxs)


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── Column ────────────────────────────────────────────────────────────────
    # Guard: 0001's create_all may have already created this column on a fresh DB.
    if not _column_exists('users', 'nickname'):
        op.add_column(
            'users',
            sa.Column('nickname', sa.String(64), nullable=True),
        )

    # ── Unique constraint ──────────────────────────────────────────────────────
    if not _constraint_exists('users', 'uq_users_nickname'):
        op.create_unique_constraint('uq_users_nickname', 'users', ['nickname'])

    # ── Non-unique lookup index ────────────────────────────────────────────────
    # unique=False: the constraint above already enforces uniqueness; a second
    # unique index on the same column is redundant (PostgreSQL implements both
    # as B-tree indexes, so one is enough).
    if not _index_exists('users', 'ix_users_nickname'):
        op.create_index('ix_users_nickname', 'users', ['nickname'], unique=False)


def downgrade() -> None:
    if _index_exists('users', 'ix_users_nickname'):
        op.drop_index('ix_users_nickname', table_name='users')
    if _constraint_exists('users', 'uq_users_nickname'):
        op.drop_constraint('uq_users_nickname', 'users', type_='unique')
    if _column_exists('users', 'nickname'):
        op.drop_column('users', 'nickname')
