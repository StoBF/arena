"""Add atomic hero generation retry receipts without changing existing heroes.

Downgrade is refused once receipts exist: dropping them would make a retried
accepted creation capable of charging and generating again.
"""
from alembic import op
import sqlalchemy as sa

revision = "0047_hero_generation_operations"
down_revision = "0046_sponsorship_domain"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("hero_generation_operations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("operation_id", sa.String(36), nullable=False),
        sa.Column("payload_checksum", sa.String(64), nullable=False),
        sa.Column("request_json", sa.JSON(), nullable=False),
        sa.Column("hero_id", sa.Integer(), sa.ForeignKey("heroes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("currency_transaction_id", sa.Integer(), sa.ForeignKey("currency_transactions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("balance_after", sa.Numeric(12, 2), nullable=False),
        sa.Column("slots_after", sa.Integer(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "operation_id", name="uq_hero_generation_operation"),
        sa.CheckConstraint("amount >= 0 AND balance_after >= 0", name="ck_hero_generation_amounts"),
        sa.CheckConstraint("slots_after > 0", name="ck_hero_generation_slots"))


def downgrade():
    if op.get_bind().execute(sa.text("SELECT id FROM hero_generation_operations LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade: hero generation receipts must be preserved")
    op.drop_table("hero_generation_operations")
