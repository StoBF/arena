"""Link durable unread receipts to private chat history; preserve legacy rows."""

from alembic import op
import sqlalchemy as sa

revision = "0035_private_chat_receipts"
down_revision = "0034_canonical_raid_contribution_reward"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("offline_messages")}
    indexes = {index["name"] for index in inspector.get_indexes("offline_messages")}
    foreign_keys = {fk["name"] for fk in inspector.get_foreign_keys("offline_messages")}
    with op.batch_alter_table("offline_messages") as batch:
        if "chat_message_id" not in columns:
            batch.add_column(sa.Column("chat_message_id", sa.Integer(), nullable=True))
        if "fk_offline_chat_message" not in foreign_keys:
            batch.create_foreign_key("fk_offline_chat_message", "chat_messages", ["chat_message_id"], ["id"], ondelete="CASCADE")
        if "uq_offline_chat_message" not in indexes:
            batch.create_index("uq_offline_chat_message", ["chat_message_id"], unique=True)
        if "ix_offline_recipient_unread" not in indexes:
            batch.create_index("ix_offline_recipient_unread", ["recipient_id", "delivered", "id"])


def downgrade():
    with op.batch_alter_table("offline_messages") as batch:
        batch.drop_index("ix_offline_recipient_unread")
        batch.drop_index("uq_offline_chat_message")
        batch.drop_constraint("fk_offline_chat_message", type_="foreignkey")
        batch.drop_column("chat_message_id")
