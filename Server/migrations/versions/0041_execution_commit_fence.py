"""Check worker lease authority at actual PostgreSQL COMMIT."""
from pathlib import Path
from alembic import op

revision = "0041_execution_commit_fence"
down_revision = "0040_execution_invariants"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Deferred execution fencing requires PostgreSQL")
    for statement in Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").split("-- statement\n"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Committed attempt authority cannot be silently weakened")
