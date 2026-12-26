"""Store structured tactical recap JSON on battle_results (MVP debrief)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


revision = "0015_battle_result_tactical_recap"
down_revision = "0014_hero_pair_trust"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    cols = [c["name"] for c in insp.get_columns("battle_results")]
    if "tactical_recap" in cols:
        return
    op.add_column(
        "battle_results",
        sa.Column("tactical_recap", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("battle_results", "tactical_recap")
