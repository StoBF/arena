"""Recoverable battle HP kept beside current_hp. No hero loses HP here."""
from pathlib import Path
from alembic import op

revision = "0063_hero_hp_recovery"
down_revision = "0062_dodge_lesson"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        raise RuntimeError("Hero HP recovery requires PostgreSQL.")
    for statement in Path(__file__).with_suffix(".sql").read_text(encoding="utf-8").split("-- statement\n"):
        if statement.strip():
            op.get_bind().exec_driver_sql(statement)


def downgrade():
    raise RuntimeError("Set HERO_HP_PERSISTENCE_ENABLED=false; the two columns are then ignored.")
