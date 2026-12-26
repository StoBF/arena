"""Normalize tactical ``battle_rooms.mode`` to canonical snake_case strings.

Legacy rows and migration ``0020`` used short tags ``1v1`` / ``5v5``. The ORM
enum values are aligned to ``one_v_one`` / ``five_v_five`` (still exposed under
Python members ``BattleRoomMode.one_v_one`` / ``.five_v_five``).

- PostgreSQL native ``tactical_battle_room_mode``: rename enum labels in place.
- Plain VARCHAR (from ``0020``): widen column, UPDATE rows, fix server default.

Revision ID: 0021_tactical_room_mode_canonical_values
Revises: 0020_tactical_room_mode_field
Create Date: 2026-04-11
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import text


revision = "0021_tactical_room_mode_canonical_values"
down_revision = "0020_tactical_room_mode_field"
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    return sa_inspect(bind).has_table(table)


def _mode_column_udt(bind) -> tuple[str | None, str | None]:
    row = bind.execute(
        text(
            """
            SELECT c.data_type, c.udt_name
            FROM information_schema.columns c
            WHERE c.table_schema = 'public'
              AND c.table_name = 'battle_rooms'
              AND c.column_name = 'mode'
            """
        )
    ).fetchone()
    if not row:
        return None, None
    return row[0], row[1]


def _pg_enum_has_label(bind, label: str) -> bool:
    q = text(
        """
        SELECT 1
        FROM pg_enum e
        JOIN pg_type t ON t.oid = e.enumtypid
        WHERE t.typname = 'tactical_battle_room_mode'
          AND e.enumlabel = :label
        LIMIT 1
        """
    )
    return bind.execute(q, {"label": label}).scalar() is not None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if not _has_table("battle_rooms"):
        return
    insp = sa_inspect(bind)
    if "mode" not in {c["name"] for c in insp.get_columns("battle_rooms")}:
        return

    if dialect == "postgresql":
        data_type, udt_name = _mode_column_udt(bind)
        if data_type == "USER-DEFINED" and udt_name == "tactical_battle_room_mode":
            if _pg_enum_has_label(bind, "1v1"):
                bind.execute(text("ALTER TYPE tactical_battle_room_mode RENAME VALUE '1v1' TO 'one_v_one'"))
            if _pg_enum_has_label(bind, "5v5"):
                bind.execute(text("ALTER TYPE tactical_battle_room_mode RENAME VALUE '5v5' TO 'five_v_five'"))
            return

        bind.execute(text("ALTER TABLE battle_rooms ALTER COLUMN mode TYPE VARCHAR(32)"))
        # Existing column defaults (e.g. legacy ``'1v1'::character varying``) block
        # ``ALTER COLUMN ... TYPE <enum>`` unless dropped first: the default expression
        # must be valid for the new type.
        bind.execute(text("ALTER TABLE battle_rooms ALTER COLUMN mode DROP DEFAULT"))
        bind.execute(text("UPDATE battle_rooms SET mode = 'one_v_one' WHERE mode IN ('1v1')"))
        bind.execute(text("UPDATE battle_rooms SET mode = 'five_v_five' WHERE mode IN ('5v5')"))
        # ORM binds parameters as PostgreSQL ``tactical_battle_room_mode``; a bare
        # VARCHAR column would still compile server casts against the native enum,
        # so promote the column once legacy shorthands are normalized.
        bind.execute(
            text(
                """
                DO $ensure_mode_enum$
                BEGIN
                    CREATE TYPE tactical_battle_room_mode AS ENUM ('one_v_one', 'five_v_five');
                EXCEPTION
                    WHEN duplicate_object THEN NULL;
                END
                $ensure_mode_enum$;
                """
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
        return

    if dialect == "sqlite":
        bind.execute(text("UPDATE battle_rooms SET mode = 'one_v_one' WHERE lower(mode) = '1v1'"))
        bind.execute(text("UPDATE battle_rooms SET mode = 'five_v_five' WHERE lower(mode) = '5v5'"))
        return

    bind.execute(text("UPDATE battle_rooms SET mode = 'one_v_one' WHERE mode IN ('1v1')"))
    bind.execute(text("UPDATE battle_rooms SET mode = 'five_v_five' WHERE mode IN ('5v5')"))


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if not _has_table("battle_rooms"):
        return
    insp = sa_inspect(bind)
    if "mode" not in {c["name"] for c in insp.get_columns("battle_rooms")}:
        return

    if dialect == "postgresql":
        data_type, udt_name = _mode_column_udt(bind)
        if data_type == "USER-DEFINED" and udt_name == "tactical_battle_room_mode":
            if _pg_enum_has_label(bind, "one_v_one"):
                bind.execute(text("ALTER TYPE tactical_battle_room_mode RENAME VALUE 'one_v_one' TO '1v1'"))
            if _pg_enum_has_label(bind, "five_v_five"):
                bind.execute(text("ALTER TYPE tactical_battle_room_mode RENAME VALUE 'five_v_five' TO '5v5'"))
            return

        bind.execute(text("UPDATE battle_rooms SET mode = '1v1' WHERE mode = 'one_v_one'"))
        bind.execute(text("UPDATE battle_rooms SET mode = '5v5' WHERE mode = 'five_v_five'"))
        bind.execute(text("ALTER TABLE battle_rooms ALTER COLUMN mode DROP DEFAULT"))
        bind.execute(text("ALTER TABLE battle_rooms ALTER COLUMN mode TYPE VARCHAR(8)"))
        bind.execute(text("ALTER TABLE battle_rooms ALTER COLUMN mode SET DEFAULT '1v1'"))
        return

    if dialect == "sqlite":
        bind.execute(text("UPDATE battle_rooms SET mode = '1v1' WHERE lower(mode) = 'one_v_one'"))
        bind.execute(text("UPDATE battle_rooms SET mode = '5v5' WHERE lower(mode) = 'five_v_five'"))
        return

    bind.execute(text("UPDATE battle_rooms SET mode = '1v1' WHERE mode = 'one_v_one'"))
    bind.execute(text("UPDATE battle_rooms SET mode = '5v5' WHERE mode = 'five_v_five'"))
