"""Add nullable hero listing intent and terminal reason, preserving old lots."""
from alembic import op
import sqlalchemy as sa

revision = "0048_hero_market_commands"
down_revision = "0047_hero_generation_operations"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("auction_lots", sa.Column("listing_request_id", sa.String(128), nullable=True))
    op.add_column("auction_lots", sa.Column("listing_payload_checksum", sa.String(64), nullable=True))
    op.add_column("auction_lots", sa.Column("settlement_reason", sa.String(64), nullable=True))
    op.create_index("ix_auction_lots_listing_request_id", "auction_lots", ["listing_request_id"], unique=True)


def downgrade():
    if op.get_bind().execute(sa.text("SELECT id FROM auction_lots WHERE listing_request_id IS NOT NULL OR settlement_reason IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Cannot discard durable hero market intents/outcomes")
    op.drop_index("ix_auction_lots_listing_request_id", table_name="auction_lots")
    for name in ("settlement_reason", "listing_payload_checksum", "listing_request_id"):
        op.drop_column("auction_lots", name)
