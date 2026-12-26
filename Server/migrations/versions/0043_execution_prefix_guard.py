"""Linear prefix comparison; unchanged heartbeats never expand event arrays."""
from pathlib import Path
from alembic import op

revision = "0043_execution_prefix_guard"
down_revision = "0042_execution_planning_quarantine"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Execution identity guards require PostgreSQL")
    op.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))


def downgrade():
    raise RuntimeError("Do not restore the known quadratic heartbeat guard")
