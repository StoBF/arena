"""Auctions: optional buyout_price for item auctions (instance + stash stacks).

Revision ID: 0018
Revises: 0017
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision = "0018_auction_buyout_price"
down_revision = "0017_auction_item_instance"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    try:
        return column in {c["name"] for c in insp.get_columns(table)}
    except Exception:
        return False


def upgrade() -> None:
    bind = op.get_bind()
    if not sa_inspect(bind).has_table("auctions"):
        return
    if not _column_exists("auctions", "buyout_price"):
        op.add_column(
            "auctions",
            sa.Column("buyout_price", sa.Numeric(12, 2), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if _column_exists("auctions", "buyout_price"):
        op.drop_column("auctions", "buyout_price")
