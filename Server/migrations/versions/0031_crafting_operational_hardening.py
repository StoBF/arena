"""Add durable crafting retry, claim and outbox operational safeguards.

Revision ID: 0031_crafting_operational_hardening
Revises: 0030_canonical_crafting_completion

Additive only. Existing queue, provenance and outbox history is preserved.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect


revision: str = "0031_crafting_operational_hardening"
down_revision: Union[str, None] = "0030_canonical_crafting_completion"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _inspector():
    return sa_inspect(op.get_bind())


def _columns(table: str) -> set[str]:
    insp = _inspector()
    return {str(c["name"]) for c in insp.get_columns(table)} if insp.has_table(table) else set()


def _tables() -> set[str]:
    return set(_inspector().get_table_names())


def _indexes(table: str) -> set[str]:
    insp = _inspector()
    return {str(i["name"]) for i in insp.get_indexes(table)} if insp.has_table(table) else set()


def _add(table: str, column: sa.Column) -> None:
    if column.name not in _columns(table):
        op.add_column(table, column)


def upgrade() -> None:
    bind = op.get_bind()
    _add("craft_queue", sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"))
    _add("craft_queue", sa.Column("next_attempt_at", sa.DateTime(), nullable=True))
    _add("craft_queue", sa.Column("retry_exhausted_at", sa.DateTime(), nullable=True))
    _add("craft_queue", sa.Column("failure_classification", sa.String(32), nullable=True))
    _add("craft_queue", sa.Column("last_failure_at", sa.DateTime(), nullable=True))
    _add("craft_queue", sa.Column("failure_history", sa.JSON(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    _add("craft_queue", sa.Column("claim_owner", sa.String(128), nullable=True))
    _add("craft_queue", sa.Column("claim_acquired_at", sa.DateTime(), nullable=True))
    _add("craft_queue", sa.Column("claim_expires_at", sa.DateTime(), nullable=True))
    bind.execute(sa.text("UPDATE craft_queue SET next_attempt_at=COALESCE(next_attempt_at, completes_at, ready_at, CURRENT_TIMESTAMP)"))
    if "ck_craft_queue_max_attempts_positive" not in {c["name"] for c in _inspector().get_check_constraints("craft_queue")}:
        op.create_check_constraint("ck_craft_queue_max_attempts_positive", "craft_queue", "max_attempts >= 1")
    if "ix_craft_queue_retry_eligibility" not in _indexes("craft_queue"):
        op.create_index("ix_craft_queue_retry_eligibility", "craft_queue", ["status", "next_attempt_at", "claim_expires_at"])

    _add("craft_outbox", sa.Column("state", sa.String(16), nullable=False, server_default="PENDING"))
    _add("craft_outbox", sa.Column("lease_owner", sa.String(128), nullable=True))
    _add("craft_outbox", sa.Column("lease_acquired_at", sa.DateTime(), nullable=True))
    _add("craft_outbox", sa.Column("lease_expires_at", sa.DateTime(), nullable=True))
    _add("craft_outbox", sa.Column("next_attempt_at", sa.DateTime(), nullable=True))
    _add("craft_outbox", sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="10"))
    _add("craft_outbox", sa.Column("dead_letter_reason", sa.String(512), nullable=True))
    _add("craft_outbox", sa.Column("publish_timeout_ms", sa.Integer(), nullable=False, server_default="5000"))
    bind.execute(sa.text("UPDATE craft_outbox SET state=CASE WHEN delivered_at IS NOT NULL THEN 'DELIVERED' ELSE COALESCE(state,'PENDING') END, next_attempt_at=COALESCE(next_attempt_at, created_at)"))
    if "ck_craft_outbox_state" not in {c["name"] for c in _inspector().get_check_constraints("craft_outbox")}:
        op.create_check_constraint("ck_craft_outbox_state", "craft_outbox", "state IN ('PENDING','IN_FLIGHT','DELIVERED','DEAD_LETTER')")
    if "ck_craft_outbox_max_attempts_positive" not in {c["name"] for c in _inspector().get_check_constraints("craft_outbox")}:
        op.create_check_constraint("ck_craft_outbox_max_attempts_positive", "craft_outbox", "max_attempts >= 1")
    if "ix_craft_outbox_lease_eligibility" not in _indexes("craft_outbox"):
        op.create_index("ix_craft_outbox_lease_eligibility", "craft_outbox", ["state", "next_attempt_at", "lease_expires_at"])

    if "craft_admin_actions" not in _tables():
        op.create_table(
            "craft_admin_actions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("action_key", sa.String(160), nullable=False),
            sa.Column("action_type", sa.String(32), nullable=False),
            sa.Column("target_id", sa.Integer(), nullable=False),
            sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("status", sa.String(16), nullable=False, server_default="COMPLETED"),
            sa.Column("result_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("action_key", name="uq_craft_admin_action_key"),
        )
    if "ix_craft_admin_actions_target" not in _indexes("craft_admin_actions"):
        op.create_index("ix_craft_admin_actions_target", "craft_admin_actions", ["target_id", "action_type"])


def downgrade() -> None:
    raise RuntimeError("0031_crafting_operational_hardening is additive and must not be downgraded")
