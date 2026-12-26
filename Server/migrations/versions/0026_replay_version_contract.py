"""Add explicit Combat V2 replay compatibility boundaries.

Revision ID: 0026_replay_version_contract
Revises: 0025_tactical_room_chat_messages

Existing rows are intentionally backfilled with version ``0``.  Revision
0024's generic fields were not an independent persisted compatibility
contract, so treating those rows as current would be unsafe.  The rows remain
untouched and the read path reports them as unsupported legacy replays.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect


revision = "0026_replay_version_contract"
down_revision = "0025_tactical_room_chat_messages"
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return sa_inspect(op.get_bind()).has_table(table)


def _has_column(table: str, column: str) -> bool:
    if not _has_table(table):
        return False
    return column in {item["name"] for item in sa_inspect(op.get_bind()).get_columns(table)}


def _add(table: str, column: sa.Column) -> None:
    if _has_table(table) and not _has_column(table, column.name):
        op.add_column(table, column)


def upgrade() -> None:
    # Battles carry the complete immutable contract selected at preparation.
    _add("combat_v2_battles", sa.Column("engine_version", sa.String(length=64), nullable=False, server_default="legacy-unversioned"))
    _add("combat_v2_battles", sa.Column("checkpoint_schema_version", sa.Integer(), nullable=False, server_default="0"))
    _add("combat_v2_battles", sa.Column("arena_schema_version", sa.Integer(), nullable=False, server_default="0"))
    _add("combat_v2_battles", sa.Column("arena_checksum", sa.String(length=80), nullable=False, server_default=""))

    # A row-level event version protects streams from mixed-format writes.
    _add("combat_v2_battle_events", sa.Column("event_schema_version", sa.Integer(), nullable=False, server_default="0"))

    # Checkpoints have an independent state/seek contract.
    _add("combat_v2_battle_checkpoints", sa.Column("checkpoint_schema_version", sa.Integer(), nullable=False, server_default="0"))

    # Manifest fields are deliberately not inferred from the old generic
    # schema_version/embedded payload.  Existing rows remain legacy v0.
    _add("combat_v2_replay_manifests", sa.Column("replay_schema_version", sa.Integer(), nullable=False, server_default="0"))
    _add("combat_v2_replay_manifests", sa.Column("event_schema_version", sa.Integer(), nullable=False, server_default="0"))
    _add("combat_v2_replay_manifests", sa.Column("checkpoint_schema_version", sa.Integer(), nullable=False, server_default="0"))
    _add("combat_v2_replay_manifests", sa.Column("engine_version", sa.String(length=64), nullable=False, server_default="legacy-unversioned"))
    _add("combat_v2_replay_manifests", sa.Column("arena_schema_version", sa.Integer(), nullable=False, server_default="0"))
    _add("combat_v2_replay_manifests", sa.Column("arena_checksum", sa.String(length=80), nullable=False, server_default=""))


def downgrade() -> None:
    # Dropping additive columns does not delete replay rows or payloads.
    for table, columns in {
        "combat_v2_replay_manifests": [
            "arena_checksum", "arena_schema_version", "engine_version",
            "checkpoint_schema_version", "event_schema_version", "replay_schema_version",
        ],
        "combat_v2_battle_checkpoints": ["checkpoint_schema_version"],
        "combat_v2_battle_events": ["event_schema_version"],
        "combat_v2_battles": ["arena_checksum", "arena_schema_version", "checkpoint_schema_version", "engine_version"],
    }.items():
        if not _has_table(table):
            continue
        for column in columns:
            if _has_column(table, column):
                op.drop_column(table, column)
