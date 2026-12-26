"""Hero pair trust for same-team synergy (coordination bonuses in sim)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


revision = "0014_hero_pair_trust"
down_revision = "0013_team_planning_chat_messages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if insp.has_table("hero_pair_trust"):
        return
    op.create_table(
        "hero_pair_trust",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("hero_a_id", sa.Integer(), nullable=False),
        sa.Column("hero_b_id", sa.Integer(), nullable=False),
        sa.Column("trust_points", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("hero_a_id < hero_b_id", name="ck_hero_pair_trust_order"),
        sa.ForeignKeyConstraint(["hero_a_id"], ["heroes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hero_b_id"], ["heroes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("hero_a_id", "hero_b_id", name="uq_hero_pair_trust_ab"),
    )
    op.create_index(op.f("ix_hero_pair_trust_hero_a_id"), "hero_pair_trust", ["hero_a_id"], unique=False)
    op.create_index(op.f("ix_hero_pair_trust_hero_b_id"), "hero_pair_trust", ["hero_b_id"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table("hero_pair_trust"):
        return
    op.drop_index(op.f("ix_hero_pair_trust_hero_b_id"), table_name="hero_pair_trust")
    op.drop_index(op.f("ix_hero_pair_trust_hero_a_id"), table_name="hero_pair_trust")
    op.drop_table("hero_pair_trust")
