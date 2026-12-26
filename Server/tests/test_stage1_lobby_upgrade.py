"""PostgreSQL regressions: run with the same isolated admin as test_postgres_bootstrap.

Only a new, empty fixture database is used. Each variant, including intentional
historical omissions, runs in a rollback-only transaction on that database.
"""
from contextlib import contextmanager
import re

from alembic import command
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.services.control_center_prepare import alembic_configuration, verify_required_schema
from tests.migration_assertions import current_source_head
from tests.test_postgres_bootstrap import databases, _schema


OLD = "0053_recipe_widget_policy"
WALLET = "0058_stage1_wallet"
LOBBY = ("battle_rooms_lobby", "battle_room_participants", "battle_room_chat_messages")


def upgrade(conn, revision):
    config = alembic_configuration(conn.engine.url.render_as_string(hide_password=False))
    config.attributes["connection"] = conn
    command.upgrade(config, revision)
    assert conn.scalar(text("SELECT version_num FROM public.alembic_version")) == revision


@pytest.fixture(scope="module")
def legacy(databases):
    url = databases()
    assert re.fullmatch(r"r1_[0-9a-f]{32}_test", url.database)
    engine = create_engine(url, poolclass=NullPool, hide_parameters=True)
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT current_database()")) == url.database
        upgrade(conn, OLD)
        for table in LOBBY:
            assert conn.scalar(text("SELECT count(*) FROM public." + table)) == 0
    yield engine
    engine.dispose()


@contextmanager
def variant(engine):
    with engine.connect() as conn:
        # Alembic owns and commits its transaction if none exists on entry.
        # Match the controller's explicitly supplied outer transaction instead.
        transaction = conn.begin()
        try:
            assert conn.scalar(text("SELECT version_num FROM public.alembic_version")) == OLD
            yield conn
        finally:
            assert transaction.is_active
            transaction.rollback()


@pytest.fixture(scope="module")
def reference(legacy):
    with variant(legacy) as conn:
        upgrade(conn, current_source_head())
        return _schema(conn)


@pytest.mark.parametrize("source,absent", [
    (OLD, "family"), (OLD, "participants"), (WALLET, "family"), (WALLET, "participants"),
])
def test_restore_missing_lobby_before_activity_view(legacy, reference, source, absent):
    with variant(legacy) as conn:
        if source != OLD:
            upgrade(conn, source)
        # Reproduce historical drift ONLY on the empty fixture above, never
        # on an application database. Do not repair through ORM create_all.
        conn.exec_driver_sql("DROP TABLE public.battle_room_participants")
        if absent == "family":
            conn.exec_driver_sql("DROP TABLE public.battle_room_chat_messages, public.battle_rooms_lobby")
            conn.exec_driver_sql("DROP TYPE public.battle_room_mode, public.battle_room_lifecycle, public.battle_team")
        upgrade(conn, current_source_head())
        verify_required_schema(conn, current_source_head())
        assert _schema(conn) == reference
        assert conn.scalar(text("SELECT count(*) FROM hero_activity_reconciliation")) == 0
    with legacy.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM public.alembic_version")) == OLD


@pytest.mark.parametrize("fault,reason", [
    ("ALTER TABLE public.battle_room_participants SET SCHEMA historical", "LOBBY_SCHEMA_MISMATCH"),
    ("ALTER TYPE public.battle_team RENAME VALUE 'A' TO 'ambiguous'", "LOBBY_ENUM_MISMATCH"),
])
def test_incompatible_history_is_not_shadowed_or_stamped(legacy, fault, reason):
    with variant(legacy) as conn:
        conn.exec_driver_sql("CREATE SCHEMA historical")
        conn.exec_driver_sql(fault)
        with pytest.raises(DBAPIError, match=reason):
            upgrade(conn, current_source_head())
    with legacy.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM public.alembic_version")) == OLD
        assert conn.scalar(text("SELECT to_regclass('public.hero_activity_sources')")) is None
