"""Add equipment.item_instance_id

Revision ID: 0009
Revises: 0008
Create Date: 2026-03-30
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa_inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("equipment")}
    indexes = {index["name"] for index in inspector.get_indexes("equipment")}
    foreign_key_columns = {
        tuple(foreign_key.get("constrained_columns") or ())
        for foreign_key in inspector.get_foreign_keys("equipment")
    }

    if "item_instance_id" not in columns:
        op.add_column("equipment", sa.Column("item_instance_id", sa.Integer(), nullable=True))
    if "ix_equipment_item_instance_id" not in indexes:
        op.create_index("ix_equipment_item_instance_id", "equipment", ["item_instance_id"])
    if ("item_instance_id",) not in foreign_key_columns:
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
