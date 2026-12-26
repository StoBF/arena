"""Tactical planning: per-team captain, plan version, optional directive proposals."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


revision = "0016_battle_room_governance"
down_revision = "0015_battle_result_tactical_recap"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table("battle_rooms"):
        return
    int_one = sa.text("1")

    if not _column_exists("battle_rooms", "team_a_captain_user_id"):
        op.add_column("battle_rooms", sa.Column("team_a_captain_user_id", sa.Integer(), nullable=True))
    if not _column_exists("battle_rooms", "team_b_captain_user_id"):
        op.add_column("battle_rooms", sa.Column("team_b_captain_user_id", sa.Integer(), nullable=True))
    if not _column_exists("battle_rooms", "team_a_plan_version"):
        op.add_column(
            "battle_rooms",
            sa.Column("team_a_plan_version", sa.Integer(), nullable=False, server_default=int_one),
        )
    if not _column_exists("battle_rooms", "team_b_plan_version"):
        op.add_column(
            "battle_rooms",
            sa.Column("team_b_plan_version", sa.Integer(), nullable=False, server_default=int_one),
        )
    if not _column_exists("battle_rooms", "team_a_directive_proposal"):
        op.add_column(
            "battle_rooms",
            sa.Column("team_a_directive_proposal", sa.JSON(), nullable=True),
        )
    if not _column_exists("battle_rooms", "team_b_directive_proposal"):
        op.add_column(
            "battle_rooms",
            sa.Column("team_b_directive_proposal", sa.JSON(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table("battle_rooms"):
        return
    for col in (
        "team_b_directive_proposal",
        "team_a_directive_proposal",
        "team_b_plan_version",
        "team_a_plan_version",
        "team_b_captain_user_id",
        "team_a_captain_user_id",
    ):
        if _column_exists("battle_rooms", col):
            op.drop_column("battle_rooms", col)
