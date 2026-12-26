"""Persist team-scoped tactical planning chat per battle room."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


revision = "0013_team_planning_chat_messages"
down_revision = "0012_battle_room_roster_and_planning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table("battle_rooms"):
        return
    if insp.has_table("team_planning_chat_messages"):
        return
    dialect = bind.dialect.name
    ts_default = sa.text("CURRENT_TIMESTAMP") if dialect == "postgresql" else sa.text("CURRENT_TIMESTAMP")
    op.create_table(
        "team_planning_chat_messages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("room_id", sa.Integer(), nullable=False),
        sa.Column("team", sa.String(length=1), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=ts_default),
        sa.ForeignKeyConstraint(["room_id"], ["battle_rooms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_team_planning_chat_room_team_created",
        "team_planning_chat_messages",
        ["room_id", "team", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table("team_planning_chat_messages"):
        return
    op.drop_index("ix_team_planning_chat_room_team_created", table_name="team_planning_chat_messages")
    op.drop_table("team_planning_chat_messages")
