"""Auctions: instance-bound lots for unique equipment/artifacts (nullable item_instance_id).

Revision ID: 0017
Revises: 0016
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision = "0017_auction_item_instance"
down_revision = "0016_battle_room_governance"
branch_labels = None
depends_on = None

PARTIAL_INDEX = "uq_auctions_one_active_item_instance"


def _column_exists(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    try:
        return column in {c["name"] for c in insp.get_columns(table)}
    except Exception:
        return False


def _index_exists(table: str, index_name: str) -> bool:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    try:
        return any(i["name"] == index_name for i in insp.get_indexes(table))
    except Exception:
        return False


def upgrade() -> None:
    bind = op.get_bind()
    if not sa_inspect(bind).has_table("auctions"):
        return

    if not _column_exists("auctions", "item_instance_id"):
        op.add_column(
            "auctions",
            sa.Column("item_instance_id", sa.Integer(), sa.ForeignKey("item_instances.id"), nullable=True),
        )
        op.create_index("ix_auctions_item_instance_id", "auctions", ["item_instance_id"])

    # Partial unique: at most one active auction per concrete instance.
    if not _index_exists("auctions", PARTIAL_INDEX):
        dialect = bind.dialect.name
        if dialect == "postgresql":
            op.create_index(
                PARTIAL_INDEX,
                "auctions",
                ["item_instance_id"],
                unique=True,
                postgresql_where=sa.text("status = 'active' AND item_instance_id IS NOT NULL"),
            )
        elif dialect == "sqlite":
            op.create_index(
                PARTIAL_INDEX,
                "auctions",
                ["item_instance_id"],
                unique=True,
                sqlite_where=sa.text("status = 'active' AND item_instance_id IS NOT NULL"),
            )


def downgrade() -> None:
    bind = op.get_bind()
    if _index_exists("auctions", PARTIAL_INDEX):
        op.drop_index(PARTIAL_INDEX, table_name="auctions")
    if _column_exists("auctions", "item_instance_id"):
        try:
            op.drop_index("ix_auctions_item_instance_id", table_name="auctions")
        except Exception:
            pass
        op.drop_column("auctions", "item_instance_id")
