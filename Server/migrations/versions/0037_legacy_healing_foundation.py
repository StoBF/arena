"""Preserve healing history and add atomic command receipts.

Downgrade is deliberately refused after M0 provenance/history is recorded.
Inventory and resolve discrepancies before deployment; never delete paid orders.
"""
from alembic import op
import sqlalchemy as sa
revision = "0037_legacy_healing_foundation"
down_revision = "0036_item_combat_metadata"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT hero_id FROM hero_heal_orders WHERE status IN ('queued', 'in_progress') GROUP BY hero_id, part_name HAVING count(*) > 1")).first():
        raise RuntimeError("Duplicate active healing orders require manual review")
    with op.batch_alter_table("hero_heal_orders") as batch:
        batch.drop_constraint("uq_heal_order_part", type_="unique")
        batch.add_column(sa.Column("body_status_at_start", sa.String(32), nullable=True))
        batch.add_column(sa.Column("body_updated_at_start", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("completion_review_reason", sa.String(128), nullable=True))
    op.create_index("uq_heal_order_active_part", "hero_heal_orders", ["hero_id", "part_name"], unique=True,
                    postgresql_where=sa.text("status IN ('queued', 'in_progress')"),
                    sqlite_where=sa.text("status IN ('queued', 'in_progress')"))
    op.create_table("hero_healing_operations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("operation_id", sa.String(128), nullable=False),
        sa.Column("payload_checksum", sa.String(64), nullable=False),
        sa.Column("operation_kind", sa.String(16), nullable=False),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("hero_heal_orders.id"), nullable=False),
        sa.Column("currency_transaction_id", sa.Integer(), sa.ForeignKey("currency_transactions.id")),
        sa.Column("amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "operation_id", name="uq_healing_operation"))

def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT id FROM hero_healing_operations LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade: healing payment receipts must be preserved")
    if bind.execute(sa.text("SELECT hero_id FROM hero_heal_orders GROUP BY hero_id, part_name HAVING count(*) > 1")).first():
        raise RuntimeError("Cannot downgrade: legacy uniqueness cannot preserve healing history")
    if bind.execute(sa.text("SELECT id FROM hero_heal_orders WHERE body_status_at_start IS NOT NULL OR body_updated_at_start IS NOT NULL OR completion_review_reason IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade: M0 completion provenance must be preserved")
    op.drop_table("hero_healing_operations")
    op.drop_index("uq_heal_order_active_part", table_name="hero_heal_orders")
    with op.batch_alter_table("hero_heal_orders") as batch:
        batch.drop_column("completion_review_reason")
        batch.drop_column("body_updated_at_start")
        batch.drop_column("body_status_at_start")
        batch.create_unique_constraint("uq_heal_order_part", ["hero_id", "part_name"])
