"""Opt-in durable battle execution, fenced attempts and terminal outbox."""
from pathlib import Path
from alembic import op

revision = "0039_battle_execution"
down_revision = "0038_exact_attribute_ledger"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Durable execution requires PostgreSQL clock/row locks")
    for statement in Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").split("-- statement\n"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Execution journals require explicit archival; no destructive downgrade")
