"""Preserve physical source identity and fence changes to claimed loadouts."""
from alembic import op
from pathlib import Path

revision = "0060_stage1_items"
down_revision = "0059_stage1_activity"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Stage 1 physical custody requires PostgreSQL.")
    sql = Path(__file__).with_suffix(".sql").read_text(encoding="utf-8")
    for statement in sql.split("-- statement\n"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Cannot discard committed physical source and custody revisions.")
