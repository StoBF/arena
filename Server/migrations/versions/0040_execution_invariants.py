"""Immutable execution identities and one global infrastructure policy."""
from pathlib import Path
from alembic import op

revision = "0040_execution_invariants"
down_revision = "0039_battle_execution"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Execution invariants require PostgreSQL")
    for statement in Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").split("-- statement\n"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Execution identity guards cannot be silently removed")
