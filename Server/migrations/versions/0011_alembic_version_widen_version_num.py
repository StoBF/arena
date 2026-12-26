"""Widen alembic_version.version_num to TEXT for long revision ids.

Alembic's default alembic_version table uses VARCHAR(32). This project uses
long, descriptive revision identifiers (e.g. "0010_craft_recipe_resource_item_template_id")
which exceed 32 characters, causing upgrade head to fail when Alembic attempts
to UPDATE alembic_version.version_num.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


revision: str = "0011"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # Guard: only run if the alembic_version table exists.
    exists = bind.execute(text("select to_regclass('public.alembic_version') is not null")).scalar() is True
    if not exists:
        return

    # If already TEXT, do nothing.
    current = bind.execute(
        text(
            """
            select data_type
            from information_schema.columns
            where table_schema='public'
              and table_name='alembic_version'
              and column_name='version_num'
            """
        )
    ).scalar()
    if str(current or "").lower() == "text":
        return

    op.execute("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE TEXT")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    exists = bind.execute(text("select to_regclass('public.alembic_version') is not null")).scalar() is True
    if not exists:
        return
    # Best-effort downgrade: restore default Alembic size.
    op.execute("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(32)")

