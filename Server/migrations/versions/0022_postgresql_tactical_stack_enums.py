"""Idempotent PostgreSQL enums for tactical battle stack + JSON legacy cleanup.

Creates missing native types expected by SQLAlchemy ``SAEnum`` mappings:

- ``tactical_battle_room_mode`` (``one_v_one``, ``five_v_five``)
- ``battle_room_status`` (``waiting``, ``planning``, ``simulating``, ``completed``, ``cancelled``)
- ``hero_stance`` (stance values on ``hero_orders``)

Also promotes ``battle_rooms.mode`` / ``battle_rooms.status`` and ``hero_orders.stance``
from plain VARCHAR/TEXT when they are not already bound to these enums.

Revision ID: 0022_postgresql_tactical_stack_enums
Revises: 0021_tactical_room_mode_canonical_values

Split-head resolution: ``0020_tactical_room_mode_field`` now revises
``0019_heroes_soft_delete_columns`` so the graph is linear through 0022 (0022 still
depends on 0021 so enum-normalization steps are not skipped).

Create Date: 2026-04-12
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import text


revision = "0022_postgresql_tactical_stack_enums"
down_revision = "0021_tactical_room_mode_canonical_values"
branch_labels = None
depends_on = None


def _has_table(bind, table: str) -> bool:
    return sa_inspect(bind).has_table(table)


def _column_udt(bind, table: str, column: str) -> tuple[str | None, str | None]:
    row = bind.execute(
        text(
            """
            SELECT c.data_type, c.udt_name
            FROM information_schema.columns c
            WHERE c.table_schema = 'public'
              AND c.table_name = :tname
              AND c.column_name = :cname
            """
        ),
        {"tname": table, "cname": column},
    ).fetchone()
    if not row:
        return None, None
    return row[0], row[1]


def _has_column(bind, table: str, column: str) -> bool:
    insp = sa_inspect(bind)
    if not insp.has_table(table):
        return False
    return column in {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    bind.execute(
        text(
            """
            DO $t$
            BEGIN
                CREATE TYPE tactical_battle_room_mode AS ENUM ('one_v_one', 'five_v_five');
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $t$;
            """
        )
    )
    bind.execute(
        text(
            """
            DO $s$
            BEGIN
                CREATE TYPE battle_room_status AS ENUM (
                    'waiting', 'planning', 'simulating', 'completed', 'cancelled'
                );
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $s$;
            """
        )
    )
    bind.execute(
        text(
            """
            DO $h$
            BEGIN
                CREATE TYPE hero_stance AS ENUM (
                    'attack', 'defense', 'control', 'support', 'intercept', 'reserve'
                );
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $h$;
            """
        )
    )

    if _has_table(bind, "battle_rooms") and _has_column(bind, "battle_rooms", "mode"):
        dt, udt = _column_udt(bind, "battle_rooms", "mode")
        if dt and udt and not (dt == "USER-DEFINED" and udt == "tactical_battle_room_mode"):
            if dt in ("character varying", "text"):
                bind.execute(text("ALTER TABLE battle_rooms ALTER COLUMN mode TYPE VARCHAR(32)"))
            bind.execute(
                text(
                    "UPDATE battle_rooms SET mode = 'one_v_one' "
                    "WHERE lower(trim(mode::text)) IN ('1v1', 'one_v_one')"
                )
            )
            bind.execute(
                text(
                    "UPDATE battle_rooms SET mode = 'five_v_five' "
                    "WHERE lower(trim(mode::text)) IN ('5v5', 'five_v_five')"
                )
            )
            bind.execute(
                text(
                    """
                    ALTER TABLE battle_rooms
                    ALTER COLUMN mode TYPE tactical_battle_room_mode
                    USING (
                        CASE lower(trim(mode::text))
                            WHEN '1v1' THEN 'one_v_one'::tactical_battle_room_mode
                            WHEN '5v5' THEN 'five_v_five'::tactical_battle_room_mode
                            WHEN 'one_v_one' THEN 'one_v_one'::tactical_battle_room_mode
                            WHEN 'five_v_five' THEN 'five_v_five'::tactical_battle_room_mode
                            ELSE 'one_v_one'::tactical_battle_room_mode
                        END
                    );
                    """
                )
            )
            bind.execute(
                text(
                    "ALTER TABLE battle_rooms ALTER COLUMN mode "
                    "SET DEFAULT 'one_v_one'::tactical_battle_room_mode"
                )
            )

    if _has_table(bind, "battle_rooms") and _has_column(bind, "battle_rooms", "status"):
        dt, udt = _column_udt(bind, "battle_rooms", "status")
        if dt and udt and not (dt == "USER-DEFINED" and udt == "battle_room_status"):
            if dt in ("character varying", "text"):
                bind.execute(text("ALTER TABLE battle_rooms ALTER COLUMN status TYPE VARCHAR(32)"))
            bind.execute(
                text(
                    """
                    UPDATE battle_rooms SET status = 'completed'
                    WHERE lower(trim(status::text)) IN ('finished', 'complete');
                    """
                )
            )
            bind.execute(
                text(
                    """
                    ALTER TABLE battle_rooms
                    ALTER COLUMN status TYPE battle_room_status
                    USING (
                        CASE lower(trim(status::text))
                            WHEN 'waiting' THEN 'waiting'::battle_room_status
                            WHEN 'planning' THEN 'planning'::battle_room_status
                            WHEN 'simulating' THEN 'simulating'::battle_room_status
                            WHEN 'simulation' THEN 'simulating'::battle_room_status
                            WHEN 'completed' THEN 'completed'::battle_room_status
                            WHEN 'finished' THEN 'completed'::battle_room_status
                            WHEN 'cancelled' THEN 'cancelled'::battle_room_status
                            WHEN 'canceled' THEN 'cancelled'::battle_room_status
                            ELSE 'waiting'::battle_room_status
                        END
                    );
                    """
                )
            )
            bind.execute(
                text(
                    "ALTER TABLE battle_rooms ALTER COLUMN status "
                    "SET DEFAULT 'waiting'::battle_room_status"
                )
            )

    if _has_table(bind, "hero_orders") and _has_column(bind, "hero_orders", "stance"):
        dt, udt = _column_udt(bind, "hero_orders", "stance")
        if dt and udt and not (dt == "USER-DEFINED" and udt == "hero_stance"):
            bind.execute(
                text(
                    """
                    ALTER TABLE hero_orders
                    ALTER COLUMN stance TYPE hero_stance
                    USING (
                        CASE lower(trim(stance::text))
                            WHEN 'attack' THEN 'attack'::hero_stance
                            WHEN 'defense' THEN 'defense'::hero_stance
                            WHEN 'control' THEN 'control'::hero_stance
                            WHEN 'support' THEN 'support'::hero_stance
                            WHEN 'intercept' THEN 'intercept'::hero_stance
                            WHEN 'reserve' THEN 'reserve'::hero_stance
                            ELSE 'attack'::hero_stance
                        END
                    );
                    """
                )
            )
            bind.execute(
                text(
                    "ALTER TABLE hero_orders ALTER COLUMN stance "
                    "SET DEFAULT 'attack'::hero_stance"
                )
            )

    row = bind.execute(
        text(
            """
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'heroes'
              AND column_name = 'tactical_market_profile'
            """
        )
    ).fetchone()
    if row:
        bind.execute(
            text(
                """
                UPDATE heroes
                SET tactical_market_profile = regexp_replace(
                    tactical_market_profile::text,
                    '"preferred_mode"\\s*:\\s*"1v1"',
                    '"preferred_mode":"one_v_one"',
                    'g'
                )::jsonb
                WHERE tactical_market_profile IS NOT NULL
                  AND tactical_market_profile::text LIKE '%"1v1"%';
                """
            )
        )
        bind.execute(
            text(
                """
                UPDATE heroes
                SET tactical_market_profile = regexp_replace(
                    tactical_market_profile::text,
                    '"preferred_mode"\\s*:\\s*"5v5"',
                    '"preferred_mode":"five_v_five"',
                    'g'
                )::jsonb
                WHERE tactical_market_profile IS NOT NULL
                  AND tactical_market_profile::text LIKE '%"5v5"%';
                """
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # Intentionally non-destructive: dropping enum types risks data loss if other
    # columns still reference them. No-op downgrade.
    pass
