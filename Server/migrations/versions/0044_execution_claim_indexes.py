"""Ordered eligible-queue indexes; no execution or gameplay contract change."""
from alembic import op
import sqlalchemy as sa

revision = "0044_execution_claim_indexes"
down_revision = "0043_execution_prefix_guard"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Execution claim indexes require PostgreSQL")
    op.create_index("ix_execution_pending_fifo", "combat_execution_jobs", ["queued_at", "job_id"],
                    postgresql_where=sa.text("state IN ('QUEUED','RETRY_PENDING')"))
    op.create_index("ix_execution_light_pending_fifo", "combat_execution_jobs", ["queued_at", "job_id"],
                    postgresql_where=sa.text("state IN ('QUEUED','RETRY_PENDING') AND cost_class = 'light'"))


def downgrade():
    # Only the two access paths are removed. All fencing/prefix invariants,
    # immutable inputs and durable execution records remain unchanged.
    op.drop_index("ix_execution_light_pending_fifo", table_name="combat_execution_jobs")
    op.drop_index("ix_execution_pending_fifo", table_name="combat_execution_jobs")
