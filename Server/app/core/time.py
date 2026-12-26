"""Application time helpers."""

from datetime import datetime, timezone


def utcnow_naive() -> datetime:
    """PostgreSQL schema uses TIMESTAMP WITHOUT TIME ZONE; write naive UTC."""

    return datetime.now(timezone.utc).replace(tzinfo=None)
