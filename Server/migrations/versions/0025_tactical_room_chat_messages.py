"""Persist whole-room tactical room chat messages."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


revision = "0025_tactical_room_chat_messages"
down_revision = "0024_combat_v2_persistence_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table("battle_rooms"):
        return
    if insp.has_table("tactical_room_chat_messages"):
        return

    op.create_table(
        "tactical_room_chat_messages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("room_id", sa.Integer(), nullable=False),
        sa.Column("sender_user_id", sa.Integer(), nullable=False),
        sa.Column("sender_name", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("channel_scope", sa.String(length=16), nullable=False, server_default="room"),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.ForeignKeyConstraint(["room_id"], ["battle_rooms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sender_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_tactical_room_chat_messages_room_id",
        "tactical_room_chat_messages",
        ["room_id"],
        unique=False,
    )
    op.create_index(
        "ix_tactical_room_chat_messages_sender_user_id",
        "tactical_room_chat_messages",
        ["sender_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_tactical_room_chat_room_created",
        "tactical_room_chat_messages",
        ["room_id", "created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table("tactical_room_chat_messages"):
        return
    existing = {ix["name"] for ix in insp.get_indexes("tactical_room_chat_messages")}
    for index_name in [
        "ix_tactical_room_chat_room_created",
        "ix_tactical_room_chat_messages_sender_user_id",
        "ix_tactical_room_chat_messages_room_id",
    ]:
        if index_name in existing:
            op.drop_index(index_name, table_name="tactical_room_chat_messages")
    op.drop_table("tactical_room_chat_messages")
