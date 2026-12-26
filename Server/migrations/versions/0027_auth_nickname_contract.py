"""Enforce canonical case-insensitive nickname uniqueness.

Revision ID: 0027_auth_nickname_contract
Revises: 0026_replay_version_contract

The nullable ``users.nickname`` column is retained for existing incomplete
legacy accounts.  New registration rejects null values at the API boundary.
This migration adds the database-level race-safe uniqueness guarantee for all
non-null values without rewriting, deleting, or inventing legacy identities.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect


revision: str = "0027_auth_nickname_contract"
down_revision: Union[str, None] = "0026_replay_version_contract"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _index_exists(name: str) -> bool:
    return any(index["name"] == name for index in sa_inspect(op.get_bind()).get_indexes("users"))


def upgrade() -> None:
    bind = op.get_bind()
    if _index_exists("uq_users_nickname_normalized"):
        return

    # Fail before DDL when pre-existing rows collide under the canonical
    # policy.  The operator can resolve the data explicitly; this migration
    # never silently picks a winner or changes a public identity.
    collisions = bind.execute(
        sa.text(
            """
            SELECT lower(btrim(nickname)) AS nickname_key, count(*) AS row_count
            FROM users
            WHERE nickname IS NOT NULL
            GROUP BY lower(btrim(nickname))
            HAVING count(*) > 1
            """
        )
    ).all()
    if collisions:
        keys = ", ".join(str(row[0]) for row in collisions[:10])
        raise RuntimeError(
            "Cannot apply auth nickname uniqueness: case-normalized collisions "
            f"require explicit legacy remediation ({keys})"
        )

    if bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                "CREATE UNIQUE INDEX uq_users_nickname_normalized "
                "ON users (lower(btrim(nickname))) WHERE nickname IS NOT NULL"
            )
        )
    else:
        # SQLite is only used for isolated unit tests; retain equivalent
        # semantics there for migration smoke tests.
        op.create_index(
            "uq_users_nickname_normalized",
            "users",
            [sa.text("lower(trim(nickname))")],
            unique=True,
        )


def downgrade() -> None:
    if _index_exists("uq_users_nickname_normalized"):
        op.drop_index("uq_users_nickname_normalized", table_name="users")
