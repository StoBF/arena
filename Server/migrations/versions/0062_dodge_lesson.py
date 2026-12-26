"""Private, fenced introductory lesson and ordered hero progress. No backfill."""
from pathlib import Path
from alembic import op

revision = "0062_dodge_lesson"
down_revision = "0061_stage1_finality"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("The lesson ledger requires PostgreSQL.")
    for statement in Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").split("-- statement\n"):
        if statement.strip():
            op.get_bind().exec_driver_sql(statement)


def downgrade():
    raise RuntimeError("Disable admission and learned choices; never drop earned hero history.")
