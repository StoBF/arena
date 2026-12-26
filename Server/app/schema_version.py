"""Read-only application schema-version provider.

Operational endpoints use the Alembic migration graph rather than embedding a
specific revision string.  The graph is loaded from the server's own
``alembic.ini`` and script directory; no migration command is executed.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory


SERVER_ROOT = Path(__file__).resolve().parents[2]


@lru_cache(maxsize=1)
def application_alembic_heads() -> tuple[str, ...]:
    ini_path = SERVER_ROOT / "alembic.ini"
    migrations_path = SERVER_ROOT / "migrations"
    config = AlembicConfig(str(ini_path))
    config.set_main_option("script_location", str(migrations_path))
    script = ScriptDirectory.from_config(config)
    return tuple(sorted(script.get_heads()))


def application_alembic_head() -> str | None:
    """Return the single application head, or ``None`` for an invalid graph."""

    heads = application_alembic_heads()
    return heads[0] if len(heads) == 1 else None


__all__ = ["application_alembic_head", "application_alembic_heads"]
