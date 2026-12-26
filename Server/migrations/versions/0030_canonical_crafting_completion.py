"""Add the restart-safe canonical crafting completion boundary.

Revision ID: 0030_canonical_crafting_completion
Revises: 0029_canonical_auction_settlement

The migration is additive.  Existing craft queue/history rows are preserved;
rows that cannot be linked to a physical instance remain legacy history and
are reported by the read-only crafting audit instead of being guessed.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect


revision: str = "0030_canonical_crafting_completion"
down_revision: Union[str, None] = "0029_canonical_auction_settlement"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns(table: str) -> set[str]:
    return {str(c["name"]) for c in sa_inspect(op.get_bind()).get_columns(table)} if sa_inspect(op.get_bind()).has_table(table) else set()


def _tables() -> set[str]:
    return set(sa_inspect(op.get_bind()).get_table_names())


def _indexes(table: str) -> set[str]:
    return {str(i["name"]) for i in sa_inspect(op.get_bind()).get_indexes(table)} if table in _tables() else set()


def _add_column(table: str, column: sa.Column) -> None:
    if column.name not in _columns(table):
        op.add_column(table, column)


def _create_table_once(name: str, *columns, **kwargs) -> None:
    if name not in _tables():
        op.create_table(name, *columns, **kwargs)


def upgrade() -> None:
    bind = op.get_bind()

    # Queue rows are retained.  Defaults make historical rows inspectable but
    # do not pretend that their inputs/outputs were physically linked.
    _add_column("craft_queue", sa.Column("operation_key", sa.String(128), nullable=True))
    _add_column("craft_queue", sa.Column("request_fingerprint", sa.String(128), nullable=True))
    _add_column("craft_queue", sa.Column("queue_version", sa.Integer(), nullable=False, server_default="1"))
    _add_column("craft_queue", sa.Column("status", sa.String(32), nullable=False, server_default="PENDING"))
    _add_column("craft_queue", sa.Column("recipe_version", sa.String(64), nullable=False, server_default="catalog_v1"))
    _add_column("craft_queue", sa.Column("recipe_policy_code", sa.String(64), nullable=False, server_default="canonical_craft_v1"))
    _add_column("craft_queue", sa.Column("recipe_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    _add_column("craft_queue", sa.Column("input_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    _add_column("craft_queue", sa.Column("output_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    _add_column("craft_queue", sa.Column("resource_cost_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    _add_column("craft_queue", sa.Column("started_at", sa.DateTime(), nullable=True))
    _add_column("craft_queue", sa.Column("completes_at", sa.DateTime(), nullable=True))
    _add_column("craft_queue", sa.Column("completed_at", sa.DateTime(), nullable=True))
    _add_column("craft_queue", sa.Column("cancelled_at", sa.DateTime(), nullable=True))
    _add_column("craft_queue", sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"))
    _add_column("craft_queue", sa.Column("failure_code", sa.String(64), nullable=True))
    _add_column("craft_queue", sa.Column("failure_detail", sa.String(512), nullable=True))
    bind.execute(sa.text("UPDATE craft_queue SET status='PENDING' WHERE status IS NULL OR status NOT IN ('PENDING','IN_PROGRESS','COMPLETION_PENDING','COMPLETED','CANCELLED','FAILED_RETRYABLE','FAILED_TERMINAL','QUARANTINED')"))
    if "ix_craft_queue_operation_key" not in _indexes("craft_queue"):
        op.create_index("ix_craft_queue_operation_key", "craft_queue", ["operation_key"], unique=True)
    if "ck_craft_queue_status" not in {c["name"] for c in sa_inspect(bind).get_check_constraints("craft_queue")}:
        op.create_check_constraint("ck_craft_queue_status", "craft_queue", "status IN ('PENDING','IN_PROGRESS','COMPLETION_PENDING','COMPLETED','CANCELLED','FAILED_RETRYABLE','FAILED_TERMINAL','QUARANTINED')")

    _add_column("crafted_items", sa.Column("output_item_instance_id", sa.Integer(), nullable=True))
    _add_column("crafted_items", sa.Column("source_craft_job_id", sa.Integer(), nullable=True))
    _add_column("crafted_items", sa.Column("disenchant_at", sa.DateTime(), nullable=True))
    if "uq_crafted_items_output_instance" not in {c["name"] for c in sa_inspect(bind).get_unique_constraints("crafted_items")} and "uq_crafted_items_output_instance" not in _indexes("crafted_items"):
        op.create_index("uq_crafted_items_output_instance", "crafted_items", ["output_item_instance_id"], unique=True, postgresql_where=sa.text("output_item_instance_id IS NOT NULL"), sqlite_where=sa.text("output_item_instance_id IS NOT NULL"))
    if "uq_crafted_items_source_job" not in _indexes("crafted_items"):
        op.create_index("uq_crafted_items_source_job", "crafted_items", ["source_craft_job_id"], unique=True, postgresql_where=sa.text("source_craft_job_id IS NOT NULL"), sqlite_where=sa.text("source_craft_job_id IS NOT NULL"))

    # 0028 used a unique craft_job_id index, which accidentally allowed only
    # one reserved input per job.  Replace it with a non-unique job index.
    if "uq_item_ownership_active_craft" in _indexes("item_ownership"):
        op.drop_index("uq_item_ownership_active_craft", table_name="item_ownership")
    if "ix_item_ownership_active_craft_job" not in _indexes("item_ownership"):
        op.create_index("ix_item_ownership_active_craft_job", "item_ownership", ["craft_job_id"], unique=False, postgresql_where=sa.text("location_type = 'CRAFT_RESERVED'"), sqlite_where=sa.text("location_type = 'CRAFT_RESERVED'"))

    _create_table_once(
        "craft_input_reservations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("craft_job_id", sa.Integer(), sa.ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("requested_item_instance_id", sa.Integer(), sa.ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("reserved_item_instance_id", sa.Integer(), sa.ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("expected_version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="RESERVED"),
        sa.Column("source_stack_split", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("consumed_at", sa.DateTime(), nullable=True),
        sa.Column("released_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("craft_job_id", "reserved_item_instance_id", name="uq_craft_input_job_instance"),
        sa.CheckConstraint("quantity > 0", name="ck_craft_input_quantity_positive"),
        sa.CheckConstraint("state IN ('RESERVED','CONSUMED','RELEASED')", name="ck_craft_input_state"),
    )
    if "uq_craft_input_active_item" not in _indexes("craft_input_reservations"):
        op.create_index("uq_craft_input_active_item", "craft_input_reservations", ["reserved_item_instance_id"], unique=True, postgresql_where=sa.text("state = 'RESERVED'"), sqlite_where=sa.text("state = 'RESERVED'"))
    if "ix_craft_input_reservations_job" not in _indexes("craft_input_reservations"):
        op.create_index("ix_craft_input_reservations_job", "craft_input_reservations", ["craft_job_id"])

    _create_table_once(
        "craft_outputs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("craft_job_id", sa.Integer(), sa.ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("output_index", sa.Integer(), nullable=False),
        sa.Column("item_instance_id", sa.Integer(), sa.ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("template_item_id", sa.Integer(), sa.ForeignKey("items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("location_type", sa.String(16), nullable=False, server_default="WAREHOUSE"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("craft_job_id", "output_index", name="uq_craft_output_job_index"),
        sa.UniqueConstraint("item_instance_id", name="uq_craft_output_instance"),
        sa.CheckConstraint("quantity > 0", name="ck_craft_output_quantity_positive"),
        sa.CheckConstraint("location_type IN ('WAREHOUSE','OVERFLOW')", name="ck_craft_output_location"),
    )
    if "ix_craft_outputs_job" not in _indexes("craft_outputs"):
        op.create_index("ix_craft_outputs_job", "craft_outputs", ["craft_job_id"])

    _create_table_once(
        "craft_completion_journal",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("craft_job_id", sa.Integer(), sa.ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("operation_key", sa.String(128), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="COMPLETED"),
        sa.Column("output_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("completed_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column("failure_detail", sa.String(512), nullable=True),
        sa.UniqueConstraint("craft_job_id", name="uq_craft_completion_job"),
        sa.UniqueConstraint("operation_key", name="uq_craft_completion_operation"),
    )

    _create_table_once(
        "craft_resource_effects",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("craft_job_id", sa.Integer(), sa.ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("resource_id", sa.Integer(), sa.ForeignKey("resources.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("effect_type", sa.String(16), nullable=False),
        sa.Column("effect_key", sa.String(160), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("effect_key", name="uq_craft_resource_effect_key"),
    )

    _create_table_once(
        "craft_disenchant_journal",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_item_instance_id", sa.Integer(), sa.ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("operation_key", sa.String(128), nullable=False),
        sa.Column("policy_code", sa.String(64), nullable=False, server_default="recipe_inputs_half_v1"),
        sa.Column("output_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(16), nullable=False, server_default="COMPLETED"),
        sa.Column("completed_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("source_item_instance_id", name="uq_craft_disenchant_source"),
        sa.UniqueConstraint("operation_key", name="uq_craft_disenchant_operation"),
    )

    _create_table_once(
        "craft_outbox",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("craft_job_id", sa.Integer(), sa.ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("business_key", sa.String(160), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(512), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("business_key", name="uq_craft_outbox_business_key"),
    )
    if "ix_craft_outbox_pending" not in _indexes("craft_outbox"):
        op.create_index("ix_craft_outbox_pending", "craft_outbox", ["delivered_at", "created_at"])


def downgrade() -> None:
    # This milestone is additive; a downgrade would destroy completion
    # history.  Keep the migration intentionally irreversible in production.
    raise RuntimeError("0030_canonical_crafting_completion is additive and must not be downgraded")
