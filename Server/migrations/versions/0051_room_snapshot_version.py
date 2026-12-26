"""Version room snapshots without changing existing lifecycle values or rosters."""
from alembic import op
import sqlalchemy as sa
revision = "0051_room_snapshot_version"
down_revision = "0050_raid_sponsorship_context"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("battle_rooms", sa.Column("state_version", sa.Integer(), nullable=False, server_default="1"))

def downgrade():
    op.drop_column("battle_rooms", "state_version")
