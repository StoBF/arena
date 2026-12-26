"""Add the durable canonical Raid lifecycle control plane.

Revision ID: 0033_canonical_raid_lifecycle
Revises: 0032_canonical_raid_foundation

0032 intentionally stopped at immutable identity/snapshot foundations.  The
lifecycle needs durable participant/readiness rows, publication idempotency,
state-transition audit and worker leases; keeping these in a separate additive
revision makes the blocker explicit and keeps the foundation reversible.
No rewards, balances, combat execution or outbox publication are introduced.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects import postgresql


revision: str = "0033_canonical_raid_lifecycle"
down_revision: Union[str, None] = "0032_canonical_raid_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _inspector():
    return sa_inspect(op.get_bind())


def _tables() -> set[str]:
    return set(_inspector().get_table_names())


def _has_table(name: str) -> bool:
    return name in _tables()


def _columns(table: str) -> set[str]:
    return {str(c["name"]) for c in _inspector().get_columns(table)} if _has_table(table) else set()


def _indexes(table: str) -> set[str]:
    return {str(i["name"]) for i in _inspector().get_indexes(table)} if _has_table(table) else set()


def _checks(table: str) -> set[str]:
    return {str(c.get("name")) for c in _inspector().get_check_constraints(table) if c.get("name")}


def _foreign_keys(table: str) -> set[str]:
    return {str(f.get("name")) for f in _inspector().get_foreign_keys(table) if f.get("name")}


def _id_type():
    return sa.String(36)


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _utc():
    return sa.DateTime(timezone=True)


def _add_column(table: str, column: sa.Column) -> None:
    if column.name not in _columns(table):
        op.add_column(table, column)


def _index(name: str, table: str, columns: list[str], *, unique: bool = False, where: str | None = None) -> None:
    if name in _indexes(table):
        return
    kwargs = {"unique": unique}
    if where is not None:
        kwargs["postgresql_where"] = sa.text(where)
    op.create_index(name, table, columns, **kwargs)


def _check(name: str, table: str, expression: str) -> None:
    if name not in _checks(table):
        op.create_check_constraint(name, table, expression)


def upgrade() -> None:
    # Durable state/queue metadata belongs to the canonical room and
    # incarnation rows.  Defaults are safe for the empty 0032 foundation and
    # preserve any future rows during an additive rollout.
    _add_column("raid_boss_incarnations", sa.Column("open_operation_key", sa.String(160), nullable=True))
    _add_column("raid_boss_incarnations", sa.Column("scheduler_lease_owner", sa.String(128), nullable=True))
    _add_column("raid_boss_incarnations", sa.Column("scheduler_lease_expires_at", _utc(), nullable=True))
    _add_column("raid_boss_incarnations", sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"))
    _add_column("raid_boss_incarnations", sa.Column("next_retry_at", _utc(), nullable=True))
    _index("uq_raid_incarnation_open_operation", "raid_boss_incarnations", ["open_operation_key"], unique=True)

    _add_column("raid_canonical_rooms", sa.Column("queue_status", sa.String(24), nullable=False, server_default="NONE"))
    _add_column("raid_canonical_rooms", sa.Column("challenge_operation_key", sa.String(160), nullable=True))
    _add_column("raid_canonical_rooms", sa.Column("lock_operation_key", sa.String(160), nullable=True))
    _add_column("raid_canonical_rooms", sa.Column("preparing_last_activity_at", _utc(), nullable=True))
    _add_column("raid_canonical_rooms", sa.Column("empty_expires_at", _utc(), nullable=True))
    _add_column("raid_canonical_rooms", sa.Column("leader_disconnected_at", _utc(), nullable=True))
    _add_column("raid_canonical_rooms", sa.Column("cancellation_votes_required", sa.Integer(), nullable=False, server_default="1"))
    _check("ck_raid_room_queue_status", "raid_canonical_rooms", "queue_status IN ('NONE','QUEUED','ACTIVE_CHALLENGER','BLOCKED_BY_POLICY','CANCELLED','EXPIRED')")
    _check("ck_raid_room_cancel_votes", "raid_canonical_rooms", "cancellation_votes_required >= 1 AND cancellation_votes_required <= 5")
    _index("uq_raid_room_challenge_operation", "raid_canonical_rooms", ["challenge_operation_key"], unique=True)
    _index("uq_raid_room_lock_operation", "raid_canonical_rooms", ["lock_operation_key"], unique=True)
    _index("ix_raid_room_lifecycle_expiry", "raid_canonical_rooms", ["state", "preparing_last_activity_at", "ready_deadline", "countdown_deadline"])
    # 0032's reservation table omitted the terminal timestamp that the
    # canonical model and release/reconciliation paths require.  This is a
    # concrete additive schema defect, not a gameplay-policy change.
    _add_column("raid_hero_reservations", sa.Column("terminal_at", _utc(), nullable=True))

    if not _has_table("raid_catalog_publications"):
        op.create_table(
            "raid_catalog_publications",
            sa.Column("id", _id_type(), primary_key=True),
            sa.Column("catalog_version_id", _id_type(), sa.ForeignKey("raid_catalog_versions.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("operation_key", sa.String(160), nullable=False),
            sa.Column("publisher_type", sa.String(24), nullable=False),
            sa.Column("publisher_id", sa.String(128), nullable=True),
            sa.Column("boss_count", sa.Integer(), nullable=False),
            sa.Column("policy_snapshot", _json_type(), nullable=False),
            sa.Column("created_at", _utc(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("catalog_version_id", name="uq_raid_catalog_publication_version"),
            sa.UniqueConstraint("operation_key", name="uq_raid_catalog_publication_operation"),
        )
    _check("ck_raid_catalog_publication_boss_count", "raid_catalog_publications", "boss_count = 9")

    if not _has_table("raid_room_participants"):
        op.create_table(
            "raid_room_participants",
            sa.Column("id", _id_type(), primary_key=True),
            sa.Column("room_id", _id_type(), sa.ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("hero_id", sa.Integer(), sa.ForeignKey("heroes.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("clan_id", sa.Integer(), sa.ForeignKey("clans.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("reservation_id", _id_type(), sa.ForeignKey("raid_hero_reservations.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("role", sa.String(24), nullable=False, server_default="PARTICIPANT"),
            sa.Column("participant_state", sa.String(24), nullable=False, server_default="ACTIVE"),
            sa.Column("is_ready", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("readiness_state_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("expected_hero_ownership_version", sa.Integer(), nullable=True),
            sa.Column("joined_at", _utc(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("disconnected_at", _utc(), nullable=True),
            sa.Column("removed_at", _utc(), nullable=True),
            sa.Column("readiness_at", _utc(), nullable=True),
            sa.Column("operation_key", sa.String(160), nullable=False),
            sa.UniqueConstraint("room_id", "hero_id", name="uq_raid_participant_room_hero"),
            sa.UniqueConstraint("reservation_id", name="uq_raid_participant_reservation"),
            sa.UniqueConstraint("operation_key", name="uq_raid_participant_operation"),
        )
    _check("ck_raid_participant_state", "raid_room_participants", "participant_state IN ('ACTIVE','DISCONNECTED','LEFT','REMOVED','QUARANTINED')")
    _check("ck_raid_participant_role", "raid_room_participants", "role IN ('PARTICIPANT','LEADER','CAPTAIN')")
    _index("ix_raid_room_participant_room_state", "raid_room_participants", ["room_id", "participant_state", "is_ready"])
    _index("ix_raid_room_participant_user", "raid_room_participants", ["user_id", "participant_state"])

    if not _has_table("raid_room_cancellation_votes"):
        op.create_table(
            "raid_room_cancellation_votes",
            sa.Column("id", _id_type(), primary_key=True),
            sa.Column("room_id", _id_type(), sa.ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("state_version", sa.Integer(), nullable=False),
            sa.Column("vote", sa.Boolean(), nullable=False),
            sa.Column("operation_key", sa.String(160), nullable=False),
            sa.Column("created_at", _utc(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("room_id", "user_id", "state_version", name="uq_raid_cancel_vote_state"),
            sa.UniqueConstraint("operation_key", name="uq_raid_cancel_vote_operation"),
        )

    if not _has_table("raid_lifecycle_transitions"):
        op.create_table(
            "raid_lifecycle_transitions",
            sa.Column("id", _id_type(), primary_key=True),
            sa.Column("room_id", _id_type(), sa.ForeignKey("raid_canonical_rooms.id", ondelete="CASCADE"), nullable=True),
            sa.Column("incarnation_id", _id_type(), sa.ForeignKey("raid_boss_incarnations.id", ondelete="CASCADE"), nullable=True),
            sa.Column("actor_type", sa.String(24), nullable=False),
            sa.Column("actor_id", sa.String(128), nullable=True),
            sa.Column("operation", sa.String(64), nullable=False),
            sa.Column("from_state", sa.String(32), nullable=True),
            sa.Column("to_state", sa.String(32), nullable=False),
            sa.Column("expected_state_version", sa.Integer(), nullable=True),
            sa.Column("new_state_version", sa.Integer(), nullable=True),
            sa.Column("operation_key", sa.String(160), nullable=False),
            sa.Column("metadata", _json_type(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", _utc(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("operation_key", name="uq_raid_lifecycle_transition_operation"),
        )
    _index("ix_raid_lifecycle_transition_room", "raid_lifecycle_transitions", ["room_id", "created_at"])
    _index("ix_raid_lifecycle_transition_incarnation", "raid_lifecycle_transitions", ["incarnation_id", "created_at"])

    if not _has_table("raid_lifecycle_leases"):
        op.create_table(
            "raid_lifecycle_leases",
            sa.Column("id", _id_type(), primary_key=True),
            sa.Column("lease_key", sa.String(192), nullable=False),
            sa.Column("subject_type", sa.String(32), nullable=False),
            sa.Column("subject_id", sa.String(128), nullable=False),
            sa.Column("owner_id", sa.String(128), nullable=False),
            sa.Column("status", sa.String(24), nullable=False, server_default="CLAIMED"),
            sa.Column("lease_expires_at", _utc(), nullable=False),
            sa.Column("heartbeat_at", _utc(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("next_retry_at", _utc(), nullable=True),
            sa.Column("last_error_code", sa.String(96), nullable=True),
            sa.Column("created_at", _utc(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("released_at", _utc(), nullable=True),
            sa.UniqueConstraint("lease_key", name="uq_raid_lifecycle_lease_key"),
        )
    _check("ck_raid_lifecycle_lease_status", "raid_lifecycle_leases", "status IN ('CLAIMED','RELEASED','FAILED','QUARANTINED')")
    _index("ix_raid_lifecycle_lease_due", "raid_lifecycle_leases", ["status", "lease_expires_at", "next_retry_at"])


def downgrade() -> None:
    for table in (
        "raid_lifecycle_leases", "raid_lifecycle_transitions",
        "raid_room_cancellation_votes", "raid_room_participants",
        "raid_catalog_publications",
    ):
        if _has_table(table):
            op.drop_table(table)
    if _has_table("raid_canonical_rooms"):
        for name in ("ix_raid_room_lifecycle_expiry", "uq_raid_room_lock_operation", "uq_raid_room_challenge_operation"):
            if name in _indexes("raid_canonical_rooms"):
                op.drop_index(name, table_name="raid_canonical_rooms")
        for name in ("cancellation_votes_required", "leader_disconnected_at", "empty_expires_at", "preparing_last_activity_at", "lock_operation_key", "challenge_operation_key", "queue_status"):
            if name in _columns("raid_canonical_rooms"):
                op.drop_column("raid_canonical_rooms", name)
    if _has_table("raid_boss_incarnations"):
        if "uq_raid_incarnation_open_operation" in _indexes("raid_boss_incarnations"):
            op.drop_index("uq_raid_incarnation_open_operation", table_name="raid_boss_incarnations")
        for name in ("next_retry_at", "retry_count", "scheduler_lease_expires_at", "scheduler_lease_owner", "open_operation_key"):
            if name in _columns("raid_boss_incarnations"):
                op.drop_column("raid_boss_incarnations", name)
    if _has_table("raid_hero_reservations") and "terminal_at" in _columns("raid_hero_reservations"):
        op.drop_column("raid_hero_reservations", "terminal_at")
