"""Add canonical item-auction settlement journal and durable outbox.

Revision ID: 0029_canonical_auction_settlement
Revises: 0028_item_ownership_consolidation

The existing ``auction_lots`` table remains preserved as hero-market history;
item-instance auctions use ``auctions`` and the additive settlement tables.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "0029_canonical_auction_settlement"
down_revision: Union[str, None] = "0028_item_ownership_consolidation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("bids", sa.Column("reserved_amount", sa.Numeric(12, 2), nullable=False, server_default="0"))
    op.add_column("bids", sa.Column("is_winning", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_check_constraint("ck_bid_reserved_amount_non_negative", "bids", "reserved_amount >= 0")
    op.add_column("auctions", sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("auctions", sa.Column("listing_request_id", sa.String(length=128), nullable=True))
    op.add_column("auctions", sa.Column("settlement_reason", sa.String(length=64), nullable=True))
    op.add_column("auctions", sa.Column("fee_amount", sa.Numeric(12, 2), nullable=False, server_default="0"))
    op.add_column("auctions", sa.Column("fee_policy", sa.String(length=64), nullable=True))
    op.add_column("auctions", sa.Column("terminal_at", sa.DateTime(), nullable=True))
    op.create_index("ix_auctions_listing_request_id", "auctions", ["listing_request_id"], unique=True)
    op.create_check_constraint("ck_auction_version_positive", "auctions", "version >= 1")
    op.create_check_constraint("ck_auction_fee_non_negative", "auctions", "fee_amount >= 0")
    op.create_check_constraint(
        "ck_auction_status_canonical",
        "auctions",
        "status IN ('active','finished','cancelled','expired','expired_no_bids','settlement_pending','sold','settlement_failed','quarantined')",
    )

    op.create_table(
        "auction_bid_reservations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("auction_id", sa.Integer(), sa.ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("bidder_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("idempotency_key", sa.String(128), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("auction_id", "bidder_id", name="uq_auction_bid_reservation_bidder"),
        sa.UniqueConstraint("idempotency_key", name="uq_auction_bid_reservation_idempotency"),
        sa.CheckConstraint("amount >= 0", name="ck_auction_bid_reservation_non_negative"),
        sa.CheckConstraint("status IN ('active','released','consumed')", name="ck_auction_bid_reservation_status"),
        sa.CheckConstraint("version >= 1", name="ck_auction_bid_reservation_version_positive"),
    )
    op.create_index("ix_auction_bid_reservations_auction_id", "auction_bid_reservations", ["auction_id"])
    op.create_index("ix_auction_bid_reservations_bidder_id", "auction_bid_reservations", ["bidder_id"])

    op.create_table(
        "auction_settlements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("auction_id", sa.Integer(), sa.ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.Column("seller_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("buyer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("item_instance_id", sa.Integer(), sa.ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("winning_bid_id", sa.Integer(), sa.ForeignKey("bids.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("gross_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("fee_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("seller_net_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("policy_code", sa.String(64), nullable=False, server_default="fixed_zero_v1"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("settled_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("auction_id", name="uq_auction_settlement_auction"),
        sa.UniqueConstraint("idempotency_key", name="uq_auction_settlement_idempotency"),
        sa.CheckConstraint("gross_amount >= 0", name="ck_auction_settlement_gross_non_negative"),
        sa.CheckConstraint("fee_amount >= 0", name="ck_auction_settlement_fee_non_negative"),
        sa.CheckConstraint("seller_net_amount >= 0", name="ck_auction_settlement_net_non_negative"),
        sa.CheckConstraint("status IN ('pending','succeeded','failed','quarantined')", name="ck_auction_settlement_status"),
    )
    op.create_index("ix_auction_settlements_auction_id", "auction_settlements", ["auction_id"])
    op.create_index("ix_auction_settlements_status", "auction_settlements", ["status"])

    op.create_table(
        "auction_ledger_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("settlement_id", sa.Integer(), sa.ForeignKey("auction_settlements.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("auction_id", sa.Integer(), sa.ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("effect_key", sa.String(192), nullable=False),
        sa.Column("effect_type", sa.String(48), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("balance_field", sa.String(16), nullable=False, server_default="balance"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.UniqueConstraint("effect_key", name="uq_auction_ledger_effect_key"),
        sa.CheckConstraint("amount >= 0", name="ck_auction_ledger_amount_non_negative"),
        sa.CheckConstraint("balance_field IN ('balance','reserved','none')", name="ck_auction_ledger_balance_field"),
    )
    op.create_index("ix_auction_ledger_entries_settlement_id", "auction_ledger_entries", ["settlement_id"])
    op.create_index("ix_auction_ledger_entries_auction_id", "auction_ledger_entries", ["auction_id"])

    op.create_table(
        "auction_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("auction_id", sa.Integer(), sa.ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("settlement_id", sa.Integer(), sa.ForeignKey("auction_settlements.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("business_key", sa.String(192), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(512), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("business_key", name="uq_auction_outbox_business_key"),
    )
    op.create_index("ix_auction_outbox_auction_id", "auction_outbox", ["auction_id"])
    op.create_index("ix_auction_outbox_available_at", "auction_outbox", ["available_at"])


def downgrade() -> None:
    op.drop_table("auction_outbox")
    op.drop_table("auction_ledger_entries")
    op.drop_table("auction_settlements")
    op.drop_table("auction_bid_reservations")
    op.drop_constraint("ck_auction_status_canonical", "auctions", type_="check")
    op.drop_constraint("ck_auction_fee_non_negative", "auctions", type_="check")
    op.drop_constraint("ck_auction_version_positive", "auctions", type_="check")
    op.drop_index("ix_auctions_listing_request_id", table_name="auctions")
    op.drop_column("auctions", "terminal_at")
    op.drop_column("auctions", "fee_policy")
    op.drop_column("auctions", "fee_amount")
    op.drop_column("auctions", "settlement_reason")
    op.drop_column("auctions", "listing_request_id")
    op.drop_column("auctions", "version")
    op.drop_constraint("ck_bid_reserved_amount_non_negative", "bids", type_="check")
    op.drop_column("bids", "is_winning")
    op.drop_column("bids", "reserved_amount")
