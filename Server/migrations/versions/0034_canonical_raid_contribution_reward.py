"""Add immutable contribution component/provenance storage for Phase 2E.

Revision ID: 0034_canonical_raid_contribution_reward
Revises: 0033_canonical_raid_lifecycle

The 0033 foundation stores contribution totals and source checksums, but it
cannot retain the required per-component hero breakdown, replay provenance or
physical reward ownership provenance. These additive JSON columns are the
smallest reversible PostgreSQL blocker fix; they introduce no reward balances,
legacy migration or seeded rows.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects import postgresql


revision: str = "0034_canonical_raid_contribution_reward"
down_revision: Union[str, None] = "0033_canonical_raid_lifecycle"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa_inspect(op.get_bind())
    columns = {str(item["name"]) for item in inspector.get_columns("raid_contribution_snapshots")}
    if "component_snapshot" not in columns:
        op.add_column(
            "raid_contribution_snapshots",
            sa.Column(
                "component_snapshot",
                sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
        )
    ownership_columns = {str(item["name"]) for item in inspector.get_columns("item_ownership")}
    if "provenance_snapshot" not in ownership_columns:
        op.add_column(
            "item_ownership",
            sa.Column(
                "provenance_snapshot",
                sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
        )


def downgrade() -> None:
    inspector = sa_inspect(op.get_bind())
    columns = {str(item["name"]) for item in inspector.get_columns("raid_contribution_snapshots")}
    if "component_snapshot" in columns:
        op.drop_column("raid_contribution_snapshots", "component_snapshot")
    ownership_columns = {str(item["name"]) for item in inspector.get_columns("item_ownership")}
    if "provenance_snapshot" in ownership_columns:
        op.drop_column("item_ownership", "provenance_snapshot")
