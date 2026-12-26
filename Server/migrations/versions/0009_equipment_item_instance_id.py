"""Add equipment.item_instance_id

Revision ID: 0009
Revises: 0008
Create Date: 2026-03-30
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("equipment", sa.Column("item_instance_id", sa.Integer(), nullable=True))
    op.create_index("ix_equipment_item_instance_id", "equipment", ["item_instance_id"])
    op.create_foreign_key(
        "fk_equipment_item_instance_id",
        "equipment",
        "item_instances",
        ["item_instance_id"],
        ["id"],
        ondelete=None,
    )


def downgrade() -> None:
    op.drop_constraint("fk_equipment_item_instance_id", "equipment", type_="foreignkey")
    op.drop_index("ix_equipment_item_instance_id", table_name="equipment")
    op.drop_column("equipment", "item_instance_id")

