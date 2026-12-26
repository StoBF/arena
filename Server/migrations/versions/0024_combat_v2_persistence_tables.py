"""Add Combat V2 persistence tables.

Revision ID: 0024_combat_v2_persistence_tables
Revises: 0023_hero_perks_link_table
Create Date: 2026-04-24
"""

from __future__ import annotations

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects import postgresql


revision = "0024_combat_v2_persistence_tables"
down_revision = "0023_hero_perks_link_table"
branch_labels = None
depends_on = None


def _json_payload_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _bigint_type() -> sa.BigInteger:
    return sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _has_table(table: str) -> bool:
    if context.is_offline_mode():
        return False
    bind = op.get_bind()
    return sa_inspect(bind).has_table(table)


def _has_index(table: str, name: str) -> bool:
    if context.is_offline_mode():
        return False
    bind = op.get_bind()
    insp = sa_inspect(bind)
    if not insp.has_table(table):
        return False
    return name in {ix["name"] for ix in insp.get_indexes(table)}


def upgrade() -> None:
    if not _has_table("combat_v2_battles"):
        op.create_table(
            "combat_v2_battles",
            sa.Column("id", _bigint_type(), primary_key=True),
            sa.Column("battle_uuid", sa.String(length=36), nullable=False),
            sa.Column("room_id", sa.Integer(), nullable=True),
            sa.Column("mode", sa.String(length=32), nullable=False),
            sa.Column("arena_id", sa.String(length=64), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("sim_version", sa.String(length=32), nullable=False),
            sa.Column("event_schema_version", sa.Integer(), nullable=False),
            sa.Column("replay_schema_version", sa.Integer(), nullable=False),
            sa.Column("tick_rate", sa.Integer(), nullable=False),
            sa.Column("seed_fingerprint", sa.String(length=64), nullable=False),
            sa.Column("snapshot_checksum", sa.String(length=64), nullable=False),
            sa.Column("winner_team", sa.String(length=8), nullable=True),
            sa.Column("total_ticks", sa.Integer(), nullable=False),
            sa.Column("total_events", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("started_at", sa.DateTime(), nullable=True),
            sa.Column("finished_at", sa.DateTime(), nullable=True),
            sa.Column("summary_json", _json_payload_type(), nullable=False),
        )

    if not _has_index("combat_v2_battles", "ix_combat_v2_battles_battle_uuid"):
        op.create_index(
            "ix_combat_v2_battles_battle_uuid",
            "combat_v2_battles",
            ["battle_uuid"],
            unique=True,
        )
    if not _has_index("combat_v2_battles", "ix_combat_v2_battles_room_id"):
        op.create_index("ix_combat_v2_battles_room_id", "combat_v2_battles", ["room_id"])
    if not _has_index("combat_v2_battles", "ix_combat_v2_battles_mode"):
        op.create_index("ix_combat_v2_battles_mode", "combat_v2_battles", ["mode"])
    if not _has_index("combat_v2_battles", "ix_combat_v2_battles_status"):
        op.create_index("ix_combat_v2_battles_status", "combat_v2_battles", ["status"])
    if not _has_index("combat_v2_battles", "ix_combat_v2_battles_snapshot_checksum"):
        op.create_index(
            "ix_combat_v2_battles_snapshot_checksum",
            "combat_v2_battles",
            ["snapshot_checksum"],
        )

    if not _has_table("combat_v2_battle_participants"):
        op.create_table(
            "combat_v2_battle_participants",
            sa.Column("id", _bigint_type(), primary_key=True),
            sa.Column(
                "battle_id",
                _bigint_type(),
                sa.ForeignKey("combat_v2_battles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("combatant_id", sa.String(length=64), nullable=False),
            sa.Column("hero_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("team_id", sa.String(length=1), nullable=False),
            sa.Column("slot_index", sa.Integer(), nullable=False),
            sa.Column("display_name", sa.String(length=120), nullable=False),
            sa.Column("primary_role", sa.String(length=32), nullable=False),
            sa.Column("secondary_role", sa.String(length=32), nullable=True),
            sa.Column("spawn_x_cm", sa.Integer(), nullable=False),
            sa.Column("spawn_z_cm", sa.Integer(), nullable=False),
            sa.Column("spawn_facing_deg", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("snapshot_json", _json_payload_type(), nullable=False),
            sa.UniqueConstraint("battle_id", "combatant_id", name="uq_combat_v2_battle_combatant"),
        )

    if not _has_index("combat_v2_battle_participants", "ix_combat_v2_battle_participants_battle_id"):
        op.create_index(
            "ix_combat_v2_battle_participants_battle_id",
            "combat_v2_battle_participants",
            ["battle_id"],
        )
    if not _has_index("combat_v2_battle_participants", "ix_combat_v2_battle_participants_hero_id"):
        op.create_index(
            "ix_combat_v2_battle_participants_hero_id",
            "combat_v2_battle_participants",
            ["hero_id"],
        )
    if not _has_index("combat_v2_battle_participants", "ix_combat_v2_battle_participants_user_id"):
        op.create_index(
            "ix_combat_v2_battle_participants_user_id",
            "combat_v2_battle_participants",
            ["user_id"],
        )
    if not _has_index("combat_v2_battle_participants", "ix_combat_v2_battle_participants_team_id"):
        op.create_index(
            "ix_combat_v2_battle_participants_team_id",
            "combat_v2_battle_participants",
            ["team_id"],
        )
    if not _has_index("combat_v2_battle_participants", "ix_combat_v2_participants_battle_team_slot"):
        op.create_index(
            "ix_combat_v2_participants_battle_team_slot",
            "combat_v2_battle_participants",
            ["battle_id", "team_id", "slot_index"],
        )
    if not _has_index("combat_v2_battle_participants", "ix_combat_v2_participants_battle_hero"):
        op.create_index(
            "ix_combat_v2_participants_battle_hero",
            "combat_v2_battle_participants",
            ["battle_id", "hero_id"],
        )

    if not _has_table("combat_v2_battle_events"):
        op.create_table(
            "combat_v2_battle_events",
            sa.Column("id", _bigint_type(), primary_key=True),
            sa.Column(
                "battle_id",
                _bigint_type(),
                sa.ForeignKey("combat_v2_battles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("seq", _bigint_type(), nullable=False),
            sa.Column("tick", sa.Integer(), nullable=False),
            sa.Column("time_ms", sa.Integer(), nullable=False),
            sa.Column("phase", sa.String(length=24), nullable=False),
            sa.Column("event_type", sa.String(length=40), nullable=False),
            sa.Column("actor_combatant_id", sa.String(length=64), nullable=True),
            sa.Column("primary_target_combatant_id", sa.String(length=64), nullable=True),
            sa.Column("position_x_cm", sa.Integer(), nullable=True),
            sa.Column("position_z_cm", sa.Integer(), nullable=True),
            sa.Column("facing_deg", sa.Integer(), nullable=True),
            sa.Column("importance", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("target_ids_json", _json_payload_type(), nullable=False),
            sa.Column("cinematic_tags_json", _json_payload_type(), nullable=False),
            sa.Column("presentation_hints_json", _json_payload_type(), nullable=False),
            sa.Column("payload_json", _json_payload_type(), nullable=False),
            sa.UniqueConstraint("battle_id", "seq", name="uq_combat_v2_battle_seq"),
        )

    if not _has_index("combat_v2_battle_events", "ix_combat_v2_battle_events_battle_id"):
        op.create_index("ix_combat_v2_battle_events_battle_id", "combat_v2_battle_events", ["battle_id"])
    if not _has_index("combat_v2_battle_events", "ix_combat_v2_battle_events_tick"):
        op.create_index("ix_combat_v2_battle_events_tick", "combat_v2_battle_events", ["tick"])
    if not _has_index("combat_v2_battle_events", "ix_combat_v2_battle_events_event_type"):
        op.create_index(
            "ix_combat_v2_battle_events_event_type",
            "combat_v2_battle_events",
            ["event_type"],
        )
    if not _has_index("combat_v2_battle_events", "ix_combat_v2_battle_events_actor_combatant_id"):
        op.create_index(
            "ix_combat_v2_battle_events_actor_combatant_id",
            "combat_v2_battle_events",
            ["actor_combatant_id"],
        )
    if not _has_index("combat_v2_battle_events", "ix_combat_v2_battle_events_primary_target_combatant_id"):
        op.create_index(
            "ix_combat_v2_battle_events_primary_target_combatant_id",
            "combat_v2_battle_events",
            ["primary_target_combatant_id"],
        )
    if not _has_index("combat_v2_battle_events", "ix_combat_v2_events_battle_tick_seq"):
        op.create_index(
            "ix_combat_v2_events_battle_tick_seq",
            "combat_v2_battle_events",
            ["battle_id", "tick", "seq"],
        )
    if not _has_index("combat_v2_battle_events", "ix_combat_v2_events_battle_type_tick"):
        op.create_index(
            "ix_combat_v2_events_battle_type_tick",
            "combat_v2_battle_events",
            ["battle_id", "event_type", "tick"],
        )

    if not _has_table("combat_v2_battle_checkpoints"):
        op.create_table(
            "combat_v2_battle_checkpoints",
            sa.Column("id", _bigint_type(), primary_key=True),
            sa.Column(
                "battle_id",
                _bigint_type(),
                sa.ForeignKey("combat_v2_battles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("tick", sa.Integer(), nullable=False),
            sa.Column("seq_after", _bigint_type(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("combatant_states_json", _json_payload_type(), nullable=False),
            sa.Column("arena_state_json", _json_payload_type(), nullable=False),
            sa.Column("metadata_json", _json_payload_type(), nullable=False),
            sa.UniqueConstraint("battle_id", "tick", name="uq_combat_v2_battle_checkpoint_tick"),
        )

    if not _has_index("combat_v2_battle_checkpoints", "ix_combat_v2_battle_checkpoints_battle_id"):
        op.create_index(
            "ix_combat_v2_battle_checkpoints_battle_id",
            "combat_v2_battle_checkpoints",
            ["battle_id"],
        )
    if not _has_index("combat_v2_battle_checkpoints", "ix_combat_v2_checkpoints_battle_seq_after"):
        op.create_index(
            "ix_combat_v2_checkpoints_battle_seq_after",
            "combat_v2_battle_checkpoints",
            ["battle_id", "seq_after"],
        )

    if not _has_table("combat_v2_replay_manifests"):
        op.create_table(
            "combat_v2_replay_manifests",
            sa.Column("id", _bigint_type(), primary_key=True),
            sa.Column(
                "battle_id",
                _bigint_type(),
                sa.ForeignKey("combat_v2_battles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("battle_uuid", sa.String(length=36), nullable=False),
            sa.Column("room_id", sa.Integer(), nullable=True),
            sa.Column("schema_version", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("initial_state_json", _json_payload_type(), nullable=False),
            sa.Column("manifest_json", _json_payload_type(), nullable=False),
            sa.Column("presentation_defaults_json", _json_payload_type(), nullable=False),
            sa.UniqueConstraint("battle_id", name="uq_combat_v2_replay_manifests_battle_id"),
        )

    if not _has_index("combat_v2_replay_manifests", "ix_combat_v2_replay_manifests_battle_uuid"):
        op.create_index(
            "ix_combat_v2_replay_manifests_battle_uuid",
            "combat_v2_replay_manifests",
            ["battle_uuid"],
        )
    if not _has_index("combat_v2_replay_manifests", "ix_combat_v2_replay_manifests_room_id"):
        op.create_index(
            "ix_combat_v2_replay_manifests_room_id",
            "combat_v2_replay_manifests",
            ["room_id"],
        )


def downgrade() -> None:
    if _has_table("combat_v2_replay_manifests"):
        op.drop_table("combat_v2_replay_manifests")
    if _has_table("combat_v2_battle_checkpoints"):
        op.drop_table("combat_v2_battle_checkpoints")
    if _has_table("combat_v2_battle_events"):
        op.drop_table("combat_v2_battle_events")
    if _has_table("combat_v2_battle_participants"):
        op.drop_table("combat_v2_battle_participants")
    if _has_table("combat_v2_battles"):
        op.drop_table("combat_v2_battles")
