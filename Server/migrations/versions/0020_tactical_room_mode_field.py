"""Linear anchor between hero soft-delete (0019) and tactical mode enum work (0021).

This revision is intentionally a no-op DDL migration: it exists only to splice the
tactical enum branch onto the main Alembic line after ``0019_heroes_soft_delete_columns``
so ``alembic heads`` resolves to a single head (0022).

Revision ID: 0020_tactical_room_mode_field
Revises: 0019_heroes_soft_delete_columns
Create Date: 2026-04-12
"""

from __future__ import annotations

revision = "0020_tactical_room_mode_field"
down_revision = "0019_heroes_soft_delete_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """No-op: schema is assumed to exist from external migrations or dumps."""
    pass


def downgrade() -> None:
    pass
