"""Fenced service entitlements, outcomes and immutable life evidence."""
from pathlib import Path
from alembic import op

revision = "0061_stage1_finality"
down_revision = "0060_stage1_items"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Stage 1 finality requires PostgreSQL.")
    from migrations.legacy_finality import reconcile
    reconcile(op.get_bind(), op.get_context().config.attributes.get("legacy_progress", lambda counts: None))
    for statement in Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").split("-- statement\n"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Cannot discard entitlement, payment or fatal-result evidence.")
