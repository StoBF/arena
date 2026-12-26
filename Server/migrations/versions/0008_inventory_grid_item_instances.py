"""Add inventory grid and item instances

Revision ID: 0008
Revises: 0007
Create Date: 2026-03-30
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()

    def _regclass_exists(qualified_name: str) -> bool:
        # Robust for PostgreSQL: checks global relation namespace (tables, indexes, etc.)
        return bind.execute(text("select to_regclass(:qname) is not null"), {"qname": qualified_name}).scalar() is True

    def _constraint_exists(constraint_name: str) -> bool:
        return (
            bind.execute(
                text("select 1 from pg_constraint where conname = :name limit 1"),
                {"name": constraint_name},
            ).scalar()
            is not None
        )

    def _column_exists(table: str, column: str) -> bool:
        return (
            bind.execute(
                text(
                    """
                    select 1
                    from information_schema.columns
                    where table_schema = 'public'
                      and table_name = :table
                      and column_name = :column
                    limit 1
                    """
                ),
                {"table": table, "column": column},
            ).scalar()
            is not None
        )

    # ── item_instances ──────────────────────────────────────────────────────
    if not _regclass_exists("public.item_instances"):
        op.create_table(
            "item_instances",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("template_item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
            sa.Column("stack_qty", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
    else:
        # Partially-applied safety: ensure expected columns exist.
        if not _column_exists("item_instances", "owner_user_id"):
            op.add_column("item_instances", sa.Column("owner_user_id", sa.Integer(), nullable=False))
            op.create_foreign_key(
                "fk_item_instances_owner_user_id_users",
                "item_instances",
                "users",
                ["owner_user_id"],
                ["id"],
            )
        if not _column_exists("item_instances", "template_item_id"):
            op.add_column("item_instances", sa.Column("template_item_id", sa.Integer(), nullable=False))
            op.create_foreign_key(
                "fk_item_instances_template_item_id_items",
                "item_instances",
                "items",
                ["template_item_id"],
                ["id"],
            )
        if not _column_exists("item_instances", "stack_qty"):
            op.add_column("item_instances", sa.Column("stack_qty", sa.Integer(), nullable=False, server_default="1"))
        if not _column_exists("item_instances", "created_at"):
            op.add_column(
                "item_instances",
                sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            )

    if not _regclass_exists("public.ix_item_instances_owner_user_id"):
        op.create_index("ix_item_instances_owner_user_id", "item_instances", ["owner_user_id"])
    if not _regclass_exists("public.ix_item_instances_template_item_id"):
        op.create_index("ix_item_instances_template_item_id", "item_instances", ["template_item_id"])

    # ── inventory_slots ─────────────────────────────────────────────────────
    if not _regclass_exists("public.inventory_slots"):
        op.create_table(
            "inventory_slots",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("slot_index", sa.Integer(), nullable=False),
            sa.Column("item_instance_id", sa.Integer(), sa.ForeignKey("item_instances.id"), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("user_id", "slot_index", name="uq_inventory_slot_user_index"),
        )
    else:
        if not _column_exists("inventory_slots", "user_id"):
            op.add_column("inventory_slots", sa.Column("user_id", sa.Integer(), nullable=False))
            op.create_foreign_key(
                "fk_inventory_slots_user_id_users",
                "inventory_slots",
                "users",
                ["user_id"],
                ["id"],
            )
        if not _column_exists("inventory_slots", "slot_index"):
            op.add_column("inventory_slots", sa.Column("slot_index", sa.Integer(), nullable=False))
        if not _column_exists("inventory_slots", "item_instance_id"):
            op.add_column("inventory_slots", sa.Column("item_instance_id", sa.Integer(), nullable=True))
            op.create_foreign_key(
                "fk_inventory_slots_item_instance_id_item_instances",
                "inventory_slots",
                "item_instances",
                ["item_instance_id"],
                ["id"],
            )
        if not _column_exists("inventory_slots", "updated_at"):
            op.add_column(
                "inventory_slots",
                sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            )
        if not _constraint_exists("uq_inventory_slot_user_index"):
            op.create_unique_constraint("uq_inventory_slot_user_index", "inventory_slots", ["user_id", "slot_index"])

    if not _regclass_exists("public.ix_inventory_slots_user_id"):
        op.create_index("ix_inventory_slots_user_id", "inventory_slots", ["user_id"])
    if not _regclass_exists("public.ix_inventory_slots_slot_index"):
        op.create_index("ix_inventory_slots_slot_index", "inventory_slots", ["slot_index"])
    if not _regclass_exists("public.ix_inventory_slots_item_instance_id"):
        op.create_index("ix_inventory_slots_item_instance_id", "inventory_slots", ["item_instance_id"])


def downgrade() -> None:
    # Safety: downgrades are allowed in this repo, but avoid data loss in production.
    bind = op.get_bind()

    def _regclass_exists(qualified_name: str) -> bool:
        return bind.execute(text("select to_regclass(:qname) is not null"), {"qname": qualified_name}).scalar() is True

    if _regclass_exists("public.ix_inventory_slots_item_instance_id"):
        op.drop_index("ix_inventory_slots_item_instance_id", table_name="inventory_slots")
    if _regclass_exists("public.ix_inventory_slots_slot_index"):
        op.drop_index("ix_inventory_slots_slot_index", table_name="inventory_slots")
    if _regclass_exists("public.ix_inventory_slots_user_id"):
        op.drop_index("ix_inventory_slots_user_id", table_name="inventory_slots")
    if _regclass_exists("public.inventory_slots"):
        op.drop_table("inventory_slots")

    if _regclass_exists("public.ix_item_instances_template_item_id"):
        op.drop_index("ix_item_instances_template_item_id", table_name="item_instances")
    if _regclass_exists("public.ix_item_instances_owner_user_id"):
        op.drop_index("ix_item_instances_owner_user_id", table_name="item_instances")
    if _regclass_exists("public.item_instances"):
        op.drop_table("item_instances")

