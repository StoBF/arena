"""Durable recipient-specific battle messages on the existing chat/inbox."""
from alembic import op
import sqlalchemy as sa
revision = "0052_durable_battle_messages"
down_revision = "0051_room_snapshot_version"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("chat_messages", sa.Column("event_key", sa.String(160), nullable=True))
    op.create_unique_constraint("uq_chat_event_key", "chat_messages", ["event_key"])
    op.add_column("chat_messages", sa.Column("system_metadata", sa.JSON(), nullable=True))
    op.add_column("offline_messages", sa.Column("system_metadata", sa.JSON(), nullable=True))

def downgrade():
    op.drop_column("offline_messages", "system_metadata")
    op.drop_column("chat_messages", "system_metadata")
    op.drop_constraint("uq_chat_event_key", "chat_messages", type_="unique")
    op.drop_column("chat_messages", "event_key")
