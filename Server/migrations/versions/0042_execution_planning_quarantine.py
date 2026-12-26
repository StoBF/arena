"""Bounded planning admission without starvation by unsupported snapshots."""
from alembic import op
import sqlalchemy as sa

revision = "0042_execution_planning_quarantine"
down_revision = "0041_execution_commit_fence"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Durable execution planning requires PostgreSQL")
    op.add_column("combat_execution_room_bindings", sa.Column("admission_error_code", sa.String(128), nullable=True))


def downgrade():
    raise RuntimeError("Durable admission quarantine cannot be silently discarded")
