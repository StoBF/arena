"""Disconnected exact eight-attribute grants and immutable receipts (Gate 2A)."""
from pathlib import Path
from alembic import op

revision = "0038_exact_attribute_ledger"
down_revision = "0037_legacy_healing_foundation"
branch_labels = None
depends_on = None

def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Exact ledger requires PostgreSQL; no approximate fallback")
    source=Path(__file__).with_name('0038_exact_attribute_ledger.sql').read_text(encoding='utf-8')
    for statement in source.split('-- statement\n'):
        if statement.strip():op.execute(statement)

def downgrade():
    raise RuntimeError("Exact receipts and pending evidence require an audited archival procedure; no destructive downgrade")
