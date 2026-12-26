"""Add hero_perks link table for assignable combat perks.

Revision ID: 0023_hero_perks_link_table
Revises: 0022_postgresql_tactical_stack_enums
Create Date: 2026-04-18
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


revision = "0023_hero_perks_link_table"
down_revision = "0022_postgresql_tactical_stack_enums"
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    return sa_inspect(bind).has_table(table)


def _has_index(table: str, name: str) -> bool:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table(table):
        return False
    return name in {ix["name"] for ix in insp.get_indexes(table)}


def upgrade() -> None:
    if not _has_table("heroes") or not _has_table("perks"):
        return

    if not _has_table("hero_perks"):
        op.create_table(
            "hero_perks",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("hero_id", sa.Integer(), sa.ForeignKey("heroes.id", ondelete="CASCADE"), nullable=False),
            sa.Column("perk_id", sa.Integer(), sa.ForeignKey("perks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("level", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("payload_json", sa.Text(), nullable=True),
            sa.UniqueConstraint("hero_id", "perk_id", name="uq_hero_perk_hero_perk"),
        )

    if not _has_index("hero_perks", "ix_hero_perks_hero_active"):
        op.create_index("ix_hero_perks_hero_active", "hero_perks", ["hero_id", "is_active"])


def downgrade() -> None:
    if not _has_table("hero_perks"):
        return
    op.drop_table("hero_perks")
