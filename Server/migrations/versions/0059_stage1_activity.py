"""Lock hero activity and record owner changes without rewriting old results."""
from pathlib import Path

from alembic import op

revision = "0059_stage1_activity"
down_revision = "0058_stage1_wallet"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Stage 1 hero activity requires PostgreSQL row locks and triggers")
    for statement in Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").split("-- statement\n"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Ownership history and active claims require explicit reconciliation; no destructive downgrade.")
