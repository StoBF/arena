"""Add optional item hit-location coverage metadata."""
from alembic import op
import sqlalchemy as sa
revision = "0036_item_combat_metadata"
down_revision = "0035_private_chat_receipts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("items", sa.Column("combat_metadata", sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table("items") as batch:
        batch.drop_column("combat_metadata")
