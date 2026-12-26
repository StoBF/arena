"""Durable explicit private contact requests and consent."""
from alembic import op
revision = "0057_chat_contacts"
down_revision = "0056_sponsor_board_bindings"
branch_labels = None
depends_on = None


def upgrade():
    from app.database.models.chat_contact import ContactPreference, ContactPermission, ContactBlock, ContactRequest
    for model in (ContactPreference, ContactPermission, ContactBlock, ContactRequest):
        model.__table__.create(op.get_bind())


def downgrade():
    for table in ("chat_contact_requests", "chat_contact_blocks", "chat_contact_permissions", "chat_contact_preferences"):
        op.drop_table(table)
