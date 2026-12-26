"""Explicit recipe registration/outcomes; existing recipes and accepted jobs retain their rules."""
from alembic import op
import sqlalchemy as sa
revision = "0053_recipe_widget_policy"
down_revision = "0052_durable_battle_messages"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("craft_recipes", sa.Column("craft_policy", sa.JSON(), nullable=True))
    op.add_column("craft_queue", sa.Column("outcome", sa.String(16), nullable=True))
    op.add_column("crafted_items", sa.Column("outcome", sa.String(16), nullable=False, server_default="success"))
    op.create_table("learned_craft_recipes",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("craft_recipes.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("source_item_instance_id", sa.Integer(), sa.ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("registered_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")))

def downgrade():
    op.drop_table("learned_craft_recipes")
    op.drop_column("crafted_items", "outcome")
    op.drop_column("craft_queue", "outcome")
    op.drop_column("craft_recipes", "craft_policy")
