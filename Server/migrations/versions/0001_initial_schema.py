"""Initial schema — frozen PostgreSQL bootstrap, legacy SQLite compatibility.

R1: PostgreSQL must not import the evolving ORM schema into revision 0001.
The immutable legacy bootstrap floor and its provenance/compatibility limits
are documented in migrations/bootstrap/README.md. Later revisions still run
their original DDL. Already-versioned databases do not execute 0001 again.

Historical description (SQLite compatibility path only):

Creates every table registered in Base.metadata using ``create_all()``.
This replaces the previous 11-migration chain with a single idempotent
migration that always reflects the current model definitions.

**Not a substitute for later migrations:** ``create_all(checkfirst=True)``
only creates *missing* tables. It does **not** alter existing tables when
models gain new columns. Any change after first deploy must use explicit
``op.add_column`` / ``op.alter_column`` revisions (see ``0001_users_nickname``).

Tables created (≈55):
  users, heroes, hero_stats, hero_generation_layers, hero_tags,
  skills_catalog, hero_skills, hero_skill_effects, hero_hidden_traits,
  hero_body_parts, hero_combat_stats, hero_titles,
  hero_resurrection_events, hero_history,
  equipment, auction_lots, battle_queue, battle_bets,
  items, stash, auctions, bids, auto_bids, perks,
  announcements, chat_messages, offline_messages,
  pvp_matches, pvp_battle_logs, leaderboard,
  mob_templates, boss_perks, mob_perks, raid_arena_instances,
  pve_battle_logs, raid_bosses, raid_drops, recipe_drops,
  craft_recipes, craft_recipe_resources, crafted_items, craft_queue,
  resources, tournament_templates, tournament_instances,
  event_definitions, event_instances, currency_transactions,
  quantum_heroes, quantum_equipment, quantum_resources,
  quantum_recipes, quantum_crafted_items

Revision ID: 0001
Revises: —
Create Date: 2026-03-22
"""
from typing import Sequence, Union
from pathlib import Path

from alembic import op
import sqlalchemy as sa

# Base.metadata already has every table registered (env.py imports
# app.database.models which triggers all model modules).
from app.database.base import Base


# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Bootstrap an empty PostgreSQL schema without future ORM definitions."""
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Never silently adopt a partially initialized/unversioned schema.
        # In particular, an existing bids.reserved_amount must not bypass
        # 0029's type/default/constraint contract through checkfirst=True.
        existing = set(sa.inspect(bind).get_table_names(schema="public")) - {"alembic_version"}
        if existing:
            raise RuntimeError(
                "0001_BOOTSTRAP_NONEMPTY_SCHEMA: expected an empty public schema; "
                "refusing to adopt existing tables (including any incompatible "
                "bids.reserved_amount). Restore the recorded migration revision "
                "through a separately reviewed recovery procedure. Tables: "
                + ", ".join(sorted(existing))
            )
        snapshot = Path(__file__).resolve().parents[1] / "bootstrap" / "0001_postgresql.sql"
        bind.exec_driver_sql(snapshot.read_text(encoding="utf-8"), execution_options={"no_parameters": True})
        return
    # Preserve the existing non-PostgreSQL development path. R1's supported
    # authoritative migration and regression contract is PostgreSQL.
    Base.metadata.create_all(bind=bind, checkfirst=True)


def downgrade() -> None:
    """Drop every model-defined table (reverse of upgrade)."""
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind, checkfirst=True)
