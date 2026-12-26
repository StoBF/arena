"""Shared exact wallet, immutable effects, scoped command receipts and active-hold proofs."""
from pathlib import Path
from alembic import op

revision = "0058_stage1_wallet"
down_revision = "0057_chat_contacts"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Stage 1 wallet requires PostgreSQL deferred consistency checks")
    for statement in Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").split("-- statement\n"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Retain wallet obligations, receipts and ledger. Forward recovery only.")
