"""Add users.nickname — explicit ALTER (not create_all)

Revision ID: 0001_users_nickname
Revises: 0001
Create Date: 2026-03-28

Migration 0001 uses Base.metadata.create_all(checkfirst=True), which only
creates tables that are missing. It never ALTERs existing tables when new
columns are added to SQLAlchemy models.  This revision applies the schema
change that create_all cannot perform for an already-existing ``users`` table.

Down revision must remain ``0001`` so databases stamped only at 0001 pick up
this migration before 0002+.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001_users_nickname"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("nickname", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "nickname")
