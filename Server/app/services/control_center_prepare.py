"""One managed pre-API preparation owner, using the installed application's DB.

The desktop starts this module with its backend Python and backend cwd. A private
stdin JSON request contains only identity/paths/budgets (never a connection URL).
Progress and the final result are JSON lines; a later ``cancel`` command is
honoured at transaction boundaries. The application lifespan remains read-only.
"""
from __future__ import annotations

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import hashlib
import io
import importlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
import sqlalchemy
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool


SERVER_ROOT = Path(__file__).resolve().parents[2]
# Two signed int32 values, scoped to this database by PostgreSQL's advisory API.
MIGRATION_LOCK = (1095913025, 1296648018)
SERVICE_PROTOCOL = 1


class PreparationError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _safe_error(error: object, secret_values=()) -> str:
    value = str(error).split("\n", 1)[0][:1800]
    for secret in secret_values:
        if secret:
            value = value.replace(str(secret), "<redacted>")
    value = re.sub(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s]+", "<connection redacted>", value)
    return re.sub(r"(?i)(password|token|secret)\s*[=:]\s*[^\s,;]+", r"\1=<redacted>", value)


_CONNECTION_MESSAGES = {
    "CONTROL_DATABASE_MISSING": "Вибрана база даних не існує. Перевірте назву БД і вибраний сервер PostgreSQL.",
    "DATABASE_AUTHENTICATION_FAILED": "PostgreSQL відхилив облікові дані. Перевірте ім’я користувача та пароль.",
    "DATABASE_ACCESS_DENIED": "PostgreSQL не дозволив доступ. Перевірте права ролі та правила підключення до БД.",
    "DATABASE_UNAVAILABLE": "PostgreSQL недоступний. Перевірте адресу, порт і стан сервера.",
    "DATABASE_CONNECTION_FAILED": "Не вдалося підтвердити з’єднання з БД. Перевірте налаштування підключення та журнал PostgreSQL.",
}


def _libpq_failure(error, url):
    """libpq can fail before psycopg2 has a PGresult. Match a single target, not arbitrary log text."""
    try:
        from psycopg2 import OperationalError
    except ImportError:
        return None
    if not isinstance(error, OperationalError):
        return None
    lines = str(error).strip().splitlines()
    if not lines or not url.host:
        return None
    # A DNS name can be followed by the resolved IP. A second connection
    # attempt or a different server's diagnostic is not evidence for this one.
    prefix = rf'connection to server at "{re.escape(url.host)}"(?: \([0-9a-fA-F:.]+\))?, port {url.port or 5432} failed: '
    match = re.fullmatch(prefix + r'(.+)', lines[0])
    if not match:
        return None
    reason = match.group(1).strip()
    if (re.fullmatch(r'Connection refused(?: \(0x0000274D/10061\))?', reason)
            and (len(lines) == 1 or len(lines) == 2 and lines[1].strip().startswith("Is the server running"))):
        return "DATABASE_UNAVAILABLE"
    if not reason.startswith("FATAL:"):
        return None
    fatal = reason[6:].strip()
    if (url.database and fatal == f'permission denied for database "{url.database}"'
            and (len(lines) == 1 or len(lines) == 2 and
                 re.fullmatch(r"DETAIL:\s+User does not have CONNECT privilege\.", lines[1]))):
        return "DATABASE_ACCESS_DENIED"
    if len(lines) != 1:
        return None
    if url.database and fatal == f'database "{url.database}" does not exist':
        return "CONTROL_DATABASE_MISSING"
    if url.username and fatal == f'password authentication failed for user "{url.username}"':
        return "DATABASE_AUTHENTICATION_FAILED"
    if url.username and url.database and re.fullmatch(
            r'(?:pg_hba\.conf rejects connection|no pg_hba\.conf entry) for host "[^"]+", '
            rf'user "{re.escape(url.username)}", database "{re.escape(url.database)}", '
            r'(?:no encryption|SSL encryption|GSS encryption|SSL off)', fatal):
        return "DATABASE_ACCESS_DENIED"
    return None


def _connection_failure(error, url):
    """Read DBAPI causes, never SQLAlchemy's own .code or a URL/SQL-bearing wrapper string."""
    pending, seen, states, causes = [error], set(), set(), []
    while pending:
        item = pending.pop()
        if not isinstance(item, BaseException) or id(item) in seen:
            continue
        seen.add(id(item))
        causes.append(item)
        pending.extend((getattr(item, "orig", None), item.__cause__))
        if not item.__suppress_context__ and item.__cause__ is None:
            pending.append(item.__context__)
        for state in (getattr(item, "sqlstate", None), getattr(item, "pgcode", None),
                      getattr(getattr(item, "diag", None), "sqlstate", None)):
            if isinstance(state, str) and re.fullmatch("[0-9A-Z]{5}", state):
                states.add(state)
    unknown = "DATABASE_CONNECTION_FAILED"
    if states:
        if len(states) != 1:
            return unknown, None
        state = states.pop()
        # 28000 includes host-based access rejection, not necessarily a bad password.
        return {"3D000": "CONTROL_DATABASE_MISSING", "28P01": "DATABASE_AUTHENTICATION_FAILED",
                "42501": "DATABASE_ACCESS_DENIED", "28000": "DATABASE_ACCESS_DENIED",
                "08001": "DATABASE_UNAVAILABLE", "57P03": "DATABASE_UNAVAILABLE"}.get(state, unknown), state
    hints = {"DATABASE_UNAVAILABLE" if isinstance(cause, (ConnectionRefusedError, TimeoutError))
             else _libpq_failure(cause, url) for cause in causes}
    hints.discard(None)
    return (hints.pop() if len(hints) == 1 else unknown), None


def alembic_configuration(database_url: str) -> Config:
    config = Config(str(SERVER_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    # ConfigParser interpolates percent signs; URL-encoded credentials must not.
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    config.attributes["control_center_managed"] = True
    return config


def describe_capabilities() -> dict:
    """Execute this installation's Alembic environment without application I/O.

    This diagnostic must run in the controller's isolated backend probe process,
    never inside the live API: its scoped connection guards deliberately reject
    all other engines/drivers/network connections. A real SQLite connection in
    RAM is only a capability sentinel, never a fallback application database.
    No migration steps or database DDL are permitted, even on that sentinel.
    """
    receipt = {"event": "capabilities", "protocol": SERVICE_PROTOCOL,
        "service_protocol": SERVICE_PROTOCOL, "ok": False,
        "code": "CONTROL_ENV_CONNECTION_UNSAFE", "module_file": str(Path(__file__).resolve()),
        "environment_file": str(SERVER_ROOT / "migrations/env.py"), "required_revision": None,
        "graph": {"ok": False, "required_revision": None, "heads": [], "schema_provider_revision": None,
            "schema_provider_file": str(SERVER_ROOT / "app/services/schema_version.py"),
            "script_directory": str(SERVER_ROOT / "migrations"), "ini_file": str(SERVER_ROOT / "alembic.ini")},
        "supplied_connection": {"ok": False, "provided_connection_used": False,
            "external_transaction_preserved": False, "migration_steps_executed": 0,
            "configured_database_connections": 0, "probe_database": "sqlite-in-memory-capability-only"},
        "features": {"automatic_database_preparation": True, "advisory_migration_lock": True,
            "backup_before_upgrade": True, "safe_cancellation_boundaries": True,
            "supplied_connection": False, "external_transaction_owner": False}}
    sentinel_engine = None
    try:
        # Configure a deliberately explicit in-memory URL before executing env.
        # Never pass the application's DATABASE_URL into this capability probe.
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            # Create exactly one known connection before installing the guards.
            sentinel_engine = sqlalchemy.create_engine("sqlite+pysqlite:///:memory:", poolclass=NullPool)
            with sentinel_engine.connect() as supplied:
                transaction = supplied.begin()
                marker = supplied.execute(text("SELECT :marker"), {"marker": "arena-capability-sentinel"}).scalar_one()
                observed = {"called": False}
                forbidden_attempts = []

                def forbidden(*args, **kwargs):
                    forbidden_attempts.append(True)
                    raise PreparationError("CONTROL_ENV_CONNECTION_UNSAFE",
                        "Alembic env намагається відкрити інше з'єднання замість переданого власником транзакції.")

                def only_readonly_sentinel_sql(connection, cursor, statement, parameters, context, executemany):
                    readonly = (re.match(r"^\s*SELECT\b", statement, re.I)
                        or re.match(r"^\s*PRAGMA\s+(?:(?:main|temp)\.)?(?:table_info|table_xinfo|index_list|index_info|foreign_key_list|database_list|read_uncommitted)\b", statement, re.I))
                    if connection is not supplied or not readonly or (statement.lstrip().upper().startswith("PRAGMA") and "=" in statement):
                        raise PreparationError("CONTROL_ENV_CONNECTION_UNSAFE",
                            "Alembic capability probe відхилив SQL-зміну; кроки міграцій не виконуються.")

                def no_migration_steps(heads, migration_context):
                    observed["called"] = True
                    observed["bind"] = migration_context.bind is supplied
                    if not observed["bind"]:
                        raise PreparationError("CONTROL_ENV_CONNECTION_UNSAFE",
                            "Alembic env не використав точне передане з'єднання.")
                    return ()

                event.listen(supplied, "before_cursor_execute", only_readonly_sentinel_sql)
                try:
                    with ExitStack() as guards:
                        # Guard aliases as well as cached Engine instances.
                        for owner, name in ((sqlalchemy, "create_engine"), (sqlalchemy, "engine_from_config"),
                                            (sqlalchemy.engine, "create_engine"), (sqlalchemy.engine, "engine_from_config"),
                                            (sqlalchemy.engine.Engine, "__init__"), (sqlalchemy.engine.Engine, "connect"),
                                            (sqlalchemy.engine.Engine, "raw_connection"),
                                            (socket, "create_connection"), (socket.socket, "connect"), (socket.socket, "connect_ex")):
                            guards.enter_context(patch.object(owner, name, forbidden))
                        for module_name in ("psycopg2", "psycopg", "asyncpg", "aiosqlite", "sqlite3", "sqlite3.dbapi2"):
                            try:
                                driver = importlib.import_module(module_name)
                            except ModuleNotFoundError:
                                continue
                            if hasattr(driver, "connect"):
                                guards.enter_context(patch.object(driver, "connect", forbidden))
                        # Revision and schema-provider imports execute Python
                        # too. Guard them before loading any dynamic graph,
                        # not just the later env.py execution.
                        config = alembic_configuration("sqlite+pysqlite:///:memory:")
                        config.attributes["control_center_capability_probe"] = True
                        config.attributes["connection"] = supplied
                        script = ScriptDirectory.from_config(config)
                        required, _ = upgrade_path(script, [])
                        list(script.walk_revisions())
                        provider = importlib.import_module("app.services.schema_version")
                        expected_provider = (SERVER_ROOT / "app/services/schema_version.py").resolve()
                        actual_provider = getattr(provider, "__file__", None)
                        if not actual_provider or Path(actual_provider).resolve() != expected_provider:
                            raise PreparationError("SOURCE_GRAPH_PROVIDER_MISMATCH", "Schema provider завантажено не з вибраного backend.")
                        provider_head = provider.application_alembic_head()
                        if provider_head != required:
                            raise PreparationError("SOURCE_GRAPH_MISMATCH", "Schema provider і встановлений Alembic визначили різні ревізії.")
                        receipt["required_revision"] = required
                        receipt["graph"].update(ok=True, required_revision=required, heads=[required],
                            schema_provider_revision=provider_head, schema_provider_file=str(expected_provider))
                        with EnvironmentContext(config, script, fn=no_migration_steps, dont_mutate=True):
                            script.run_env()
                    preserved = transaction.is_active and supplied.in_transaction()
                    if not observed["called"] or not observed.get("bind") or not preserved or forbidden_attempts:
                        raise PreparationError("CONTROL_ENV_CONNECTION_UNSAFE",
                            "Alembic env не підтвердив передане з'єднання та незавершену зовнішню транзакцію.")
                    if supplied.execute(text("SELECT :marker"), {"marker": marker}).scalar_one() != marker:
                        raise PreparationError("CONTROL_ENV_CONNECTION_UNSAFE", "Передане capability-з'єднання змінилося.")
                    receipt["supplied_connection"].update(ok=True, provided_connection_used=True,
                        external_transaction_preserved=True)
                    receipt["features"].update(supplied_connection=True, external_transaction_owner=True)
                finally:
                    event.remove(supplied, "before_cursor_execute", only_readonly_sentinel_sql)
                    if transaction.is_active:
                        transaction.rollback()
        receipt.update(ok=True, code="CONTROL_ENV_CONNECTION_VERIFIED",
            message="Встановлений Alembic env виконав read-only перевірку на точному переданому з'єднанні та зберіг транзакцію власника.")
    except Exception as error:
        receipt.update(ok=False, code=error.code if isinstance(error, PreparationError) else "CONTROL_CAPABILITY_PROBE_FAILED",
                       message=_safe_error(error))
    finally:
        if sentinel_engine is not None:
            try:
                sentinel_engine.dispose()
            except Exception as error:
                if receipt["ok"]:
                    receipt.update(ok=False, code="CONTROL_CAPABILITY_CLEANUP_FAILED", message=_safe_error(error))
                else:
                    receipt["cleanup_warning"] = _safe_error(error)
    return receipt


def upgrade_path(script: ScriptDirectory, revisions: list[str]) -> tuple[str, list[str]]:
    try:
        heads = script.get_heads()
    except Exception as exc:
        raise PreparationError("SOURCE_GRAPH_INVALID", "Пошкоджено граф встановлених міграцій: " + _safe_error(exc)) from exc
    if len(heads) != 1:
        raise PreparationError("SOURCE_GRAPH_INVALID", "Потрібна одна кінцева ревізія встановленого Alembic.")
    required = heads[0]
    if len(revisions) > 1:
        raise PreparationError("SCHEMA_DIVERGENT", "У БД кілька ревізій; автоматичне злиття заборонене.")
    current = revisions[0] if revisions else None
    if current == required:
        return required, []
    try:
        if current is not None:
            script.get_revision(current)  # Unknown/newer installations fail closed.
        path = list(script.iterate_revisions(required, current or "base"))
    except Exception as exc:
        raise PreparationError("SCHEMA_INCOMPATIBLE", "Ревізія БД не має відомого прямого шляху до встановленої версії.") from exc
    # iterate_revisions raises for a sibling branch. Also reject an unexpected
    # empty path, so no successful result can silently adopt an unknown marker.
    if not path:
        raise PreparationError("SCHEMA_INCOMPATIBLE", "Не знайдено прямий шлях оновлення БД.")
    return required, [revision.revision for revision in reversed(path)]


def schema_state(connection) -> tuple[list[str], list[tuple[str, str]]]:
    relations = [(schema, name) for schema, name in connection.execute(text("""
        SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
          AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp_%'
          AND c.relkind IN ('r','p','v','m','S','f') ORDER BY 1,2
    """))]
    exists = connection.execute(text("SELECT to_regclass('public.alembic_version')")).scalar()
    revisions = list(connection.execute(text("SELECT version_num FROM public.alembic_version ORDER BY version_num")).scalars()) if exists else []
    # An unversioned schema containing a sequence, view or non-public table is
    # not an empty first-run database, even if public has no ordinary tables.
    if not revisions and any(pair != ("public", "alembic_version") for pair in relations):
        raise PreparationError("SCHEMA_UNVERSIONED_POPULATED", "БД має дані без відомої ревізії; автоматичне прийняття заборонене.")
    if not revisions:
        # Also refuse leftover application routines/types. Extension-owned
        # objects (for example pgcrypto) are infrastructure, not an adopted
        # unversioned application schema.
        other_objects = connection.execute(text("""
            SELECT EXISTS (
              SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
              WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_%'
                AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_proc'::regclass
                                AND d.objid=p.oid AND d.deptype='e')
              UNION ALL
              SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
              WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_%'
                AND t.typtype IN ('e','d')
                AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_type'::regclass
                                AND d.objid=t.oid AND d.deptype='e')
            )
        """)).scalar_one()
        if other_objects:
            raise PreparationError("SCHEMA_UNVERSIONED_POPULATED", "БД має функції або типи без відомої ревізії; це не порожня БД.")
    return revisions, relations


def database_identity(connection, url, expected: dict) -> dict:
    actual = dict(connection.execute(text("""
        SELECT current_database() AS database, inet_server_addr()::text AS address,
               current_schema() AS current_schema,
               to_regclass('alembic_version') IS DISTINCT FROM to_regclass('public.alembic_version') AS shadow_version,
               inet_server_port() AS port, current_setting('data_directory') AS data_directory,
               current_setting('server_version') AS server_version,
               current_setting('server_version_num') AS server_version_num
    """)).mappings().one())
    configured_database = url.database
    configured_port = url.port or 5432
    if actual["database"] != configured_database or int(actual["port"]) != configured_port:
        raise PreparationError("DATABASE_TARGET_MISMATCH", "SQL підключився до іншої БД або порту, ніж налаштований backend.")
    # schema_state reads public.alembic_version, while Alembic resolves its
    # marker and unqualified DDL on search_path. They must be the same target.
    if actual["current_schema"] != "public" or actual["shadow_version"]:
        raise PreparationError("DATABASE_SCHEMA_MISMATCH",
            "Поточна схема або таблиця версій не відповідає public. Перевірте search_path ролі PostgreSQL.")
    if expected.get("database") and expected["database"] != configured_database:
        raise PreparationError("DATABASE_TARGET_MISMATCH", "Налаштування БД змінилося після перевірки панелі.")
    if expected.get("port") and int(expected["port"]) != int(actual["port"]):
        raise PreparationError("DATABASE_TARGET_MISMATCH", "SQL-порт не відповідає вибраному кластеру.")
    if expected.get("host") and str(expected["host"]).lower() != str(url.host or "localhost").lower():
        raise PreparationError("DATABASE_TARGET_MISMATCH", "Host backend змінився після перевірки панелі.")
    if expected.get("data_directory"):
        normalize = lambda value: os.path.normcase(os.path.realpath(str(value)))
        if normalize(expected["data_directory"]) != normalize(actual["data_directory"]):
            raise PreparationError("DATABASE_CLUSTER_MISMATCH", "SQL належить іншому каталогу PostgreSQL.")
    if expected.get("system_identifier"):
        system_id = str(connection.execute(text("SELECT system_identifier::text FROM pg_control_system()")).scalar_one())
        if system_id != str(expected["system_identifier"]):
            raise PreparationError("DATABASE_CLUSTER_MISMATCH", "SQL належить іншому system_identifier PostgreSQL.")
        actual["system_identifier"] = system_id
    return actual


def ensure_quiescent(connection) -> None:
    # The controller drains its API before preparation. Refuse an independent
    # writer instead of terminating it or silently migrating under its workers.
    # Idle/readonly maintenance connections are legitimate. The actual table
    # locks below, rather than a heuristic based on client names or query text,
    # prove that no conflicting writer can cross the preparation transaction.
    tables = connection.execute(text("""
        SELECT quote_ident(n.nspname)||'.'||quote_ident(c.relname)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE c.relkind IN ('r','p') AND n.nspname NOT IN ('pg_catalog','information_schema')
          AND n.nspname NOT LIKE 'pg_%' ORDER BY 1
    """)).scalars().all()
    if tables:
        # Allows pg_dump ACCESS SHARE reads, excludes INSERT/UPDATE/DELETE and
        # competing DDL. Keep these locks until the upgrade transaction ends.
        try:
            connection.exec_driver_sql("LOCK TABLE " + ", ".join(tables) + " IN SHARE ROW EXCLUSIVE MODE NOWAIT")
        except Exception as exc:
            if getattr(getattr(exc, "orig", exc), "pgcode", None) == "55P03":
                raise PreparationError("MIGRATION_WRITERS_ACTIVE", "Інший writer утримує таблиці БД; міграції ще не почато. " + _safe_error(exc)) from exc
            raise


def verify_required_schema(connection, required: str) -> None:
    revisions, _ = schema_state(connection)
    if revisions != [required]:
        raise PreparationError("SCHEMA_VERIFY_FAILED", "Свіже SQL-з'єднання не підтвердило потрібну ревізію.")
    import app.database.models  # noqa: F401
    from app.database.base import Base
    inspector = inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    missing = sorted(set(Base.metadata.tables) - tables)
    if missing:
        raise PreparationError("SCHEMA_VERIFY_FAILED", "Відсутні потрібні таблиці: " + ", ".join(missing))
    # These are PostgreSQL authorities, not application metadata. A stamped
    # graph without the guards must not start a writer.
    required_objects = {
        "hero_owner_history", "hero_activity_claims", "wallet_postings",
        "wallet_holds", "wallet_receipts", "wallet_outbox", "item_operation_receipts",
        "item_operation_outbox", "service_deliveries", "introductory_claims",
        "service_outbox", "service_event_receipts", "service_intents", "fatal_rosters",
        "confirmed_fatal_results", "fatal_cases", "revival_receipts",
        "fatal_absorptions", "boss_permanent_totals",
        "training_offers", "training_sessions", "training_blocks",
        "hero_progress", "hero_progress_events", "hero_policy_versions",
    }
    missing = sorted(required_objects - tables)
    if missing:
        raise PreparationError("SCHEMA_VERIFY_FAILED", "Немає транзакційних таблиць: " + ", ".join(missing))
    guards = {
        ("users", "wallet_validate_users"), ("heroes", "hero_revisions"),
        ("heroes", "check_life_authority"), ("heroes", "hero_hp_marker"), ("hero_activity_claims", "hero_activity_projection_guard"),
        ("battle_room_participants", "activity_lobby_roster"),
        ("battle_rooms_lobby", "activity_lobby_status"),
        ("equipment", "guard_equipment_activity"), ("item_ownership", "check_physical_location"),
        ("service_deliveries", "check_delivery_state"), ("fatal_cases", "check_terminal_case"),
        ("combat_execution_jobs", "combat_execution_job_commit_fence"),
        ("combat_execution_artifacts", "combat_execution_artifact_commit_fence"),
        ("training_sessions", "training_commit_fence"), ("training_sessions", "training_transition"),
        ("training_blocks", "training_block_proof"), ("training_blocks", "immutable_training_block"),
        ("hero_progress_events", "progress_event_check"), ("hero_progress", "progress_projection_check"),
        ("hero_policy_versions", "immutable_hero_policy"),
    }
    installed = {(table, trigger) for table, trigger in connection.execute(text("""
        SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON t.tgrelid=c.oid
        WHERE c.relnamespace='public'::regnamespace AND t.tgenabled IN ('O','A')
    """))}
    if guards - installed:
        names = ", ".join(name for _, name in sorted(guards - installed))
        raise PreparationError("SCHEMA_VERIFY_FAILED", "Відсутні або вимкнені захисні тригери: " + names)
    # Readiness relies on the marker; additionally prove application columns
    # exist, without requiring ORM defaults/index naming to match historic DDL.
    # Column verification does not create tables or depend on FK ordering.
    # Cyclic Raid foreign keys are legitimate; requesting a topological sort
    # here emitted a spurious SQLAlchemy warning during healthy preparation.
    for table in sorted(Base.metadata.tables.values(), key=lambda item: item.name):
        columns = {column["name"] for column in inspector.get_columns(table.name, schema="public")}
        missing_columns = set(table.columns.keys()) - columns
        if missing_columns:
            raise PreparationError("SCHEMA_VERIFY_FAILED", "Відсутні колонки " + table.name + ": " + ", ".join(sorted(missing_columns)))


def dump_environment(url) -> dict:
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}
    options = {"host": url.host or "localhost", "port": str(url.port or 5432),
               "database": url.database, "user": url.username, "password": url.password}
    mapping = {"database": "PGDATABASE", "host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "password": "PGPASSWORD",
               "sslmode": "PGSSLMODE", "sslrootcert": "PGSSLROOTCERT", "sslcert": "PGSSLCERT", "sslkey": "PGSSLKEY",
               "sslcrl": "PGSSLCRL", "hostaddr": "PGHOSTADDR", "channel_binding": "PGCHANNELBINDING",
               "target_session_attrs": "PGTARGETSESSIONATTRS", "gssencmode": "PGGSSENCMODE"}
    options.update(dict(url.query))
    for key, value in options.items():
        if key in mapping and value is not None:
            environment[mapping[key]] = str(value)
    environment.update(PGAPPNAME="arena_control_backup", PGCONNECT_TIMEOUT="10", PGCLIENTENCODING="UTF8")
    return environment


def create_backup(url, identity: dict, request: dict, cancelled: threading.Event) -> dict:
    if not request.get("pg_dump_exe") or not request.get("backup_directory"):
        raise PreparationError("BACKUP_LOCATION_INVALID", "Панель не передала інструмент або каталог резервної копії.")
    executable = Path(str(request.get("pg_dump_exe", ""))).resolve()
    if not executable.is_file() or executable.name.lower() not in {"pg_dump", "pg_dump.exe"}:
        raise PreparationError("BACKUP_TOOL_MISSING", "Не знайдено pg_dump вибраного PostgreSQL.")
    directory = Path(str(request.get("backup_directory", ""))).resolve()
    data_directory = Path(identity["data_directory"]).resolve()
    if directory == data_directory or data_directory in directory.parents:
        raise PreparationError("BACKUP_LOCATION_INVALID", "Каталог резервних копій має бути поза PGDATA.")
    environment = dump_environment(url)
    with tempfile.TemporaryFile() as output:
        checked = subprocess.run([str(executable), "--version"], stdout=output, stderr=output, timeout=10, env=environment)
        output.seek(0)
        version = output.read().decode("utf-8", errors="replace")
    major = int(identity["server_version_num"]) // 10000
    if checked.returncode or not re.search(r"\b" + str(major) + r"\.\d+", version):
        raise PreparationError("BACKUP_VERSION_MISMATCH", "Версія pg_dump не відповідає вибраному серверу PostgreSQL.")
    directory.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", url.database or "database")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    path = directory / f"{safe_name}-{stamp}.sql"
    partial = path.with_suffix(".sql.partial")
    command_line = [str(executable), "--no-password", "--format=plain", "--encoding=UTF8", "--file", str(partial)]
    timeout = max(1.0, float(request.get("backup_timeout_seconds", 300)))
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command_line, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, env=environment,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    process.wait(timeout=min(.2, max(.01, deadline - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    if cancelled.is_set():
                        process.terminate()
                        process.wait(timeout=10)
                        raise PreparationError("START_CANCELLED", "STOP перервав лише читання pg_dump; неповна копія: " + str(partial))
                    if time.monotonic() >= deadline:
                        raise
        except subprocess.TimeoutExpired as exc:
            process.terminate()  # only this owned read-only pg_dump, never PG/API
            process.wait(timeout=10)
            raise PreparationError("BACKUP_TIMEOUT", "Час pg_dump вичерпано; неповна копія: " + str(partial)) from exc
        errors.seek(0)
        error = errors.read().decode("utf-8", errors="replace")
    if process.returncode:
        raise PreparationError("BACKUP_FAILED", f"pg_dump exit={process.returncode}; " + _safe_error(error, (url.password,)) + "; файл: " + str(partial))
    if not partial.is_file() or partial.stat().st_size < 100:
        raise PreparationError("BACKUP_INVALID", "pg_dump не створив придатний SQL-файл: " + str(partial))
    with partial.open("rb") as handle:
        start = handle.read(4096)
        handle.seek(max(0, partial.stat().st_size - 4096))
        end = handle.read()
    if b"PostgreSQL database dump" not in start or b"PostgreSQL database dump complete" not in end:
        raise PreparationError("BACKUP_INVALID", "SQL-файл не має заголовка або маркера завершення: " + str(partial))
    partial.replace(path)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"path": str(path), "size": path.stat().st_size, "sha256": digest.hexdigest()}


def prepare_database(request: dict, *, database_url: str, emit: Callable[[dict], None] = lambda event: None,
                     cancelled: threading.Event | None = None) -> dict:
    cancelled = cancelled or threading.Event()
    result = {"event": "result", "ok": False, "stage": "database", "code": "PREPARATION_FAILED",
              "revision_before": None, "revision_after": None, "required_revision": None,
              "migrated_revisions": [], "pending_revisions": [], "needs_upgrade": False,
              "backup_path": None, "cancelled": False, "complete": False,
              "plan_only": request.get("plan_only") is True}
    url = make_url(database_url)
    secrets = (url.password,)
    engine = None
    stage = "database"
    def progress(next_stage, code, message, **extra):
        nonlocal stage
        stage = next_stage
        result.update(stage=stage)
        emit({"event": "progress", "stage": stage, "code": code, "message": message,
              "current_revision": result.get("revision_after"), "required_revision": result.get("required_revision"),
              "backup_path": result.get("backup_path"), **extra})
    def check_cancel():
        if cancelled.is_set():
            raise PreparationError("START_CANCELLED", "STOP прийнято на безпечній межі; API не буде запущено.")
    try:
        if url.get_backend_name() != "postgresql":
            raise PreparationError("DATABASE_BACKEND_UNSUPPORTED", "Кероване автоматичне оновлення потребує налаштованого PostgreSQL.")
        sync_url = url.set(drivername="postgresql+psycopg2")
        config = alembic_configuration(sync_url.render_as_string(hide_password=False))
        script = ScriptDirectory.from_config(config)
        required, _ = upgrade_path(script, [])
        result["required_revision"] = required
        progress("database", "DATABASE_AUTHENTICATING", "Перевірка входу та ідентичності налаштованої БД.")
        engine = create_engine(sync_url, poolclass=NullPool, connect_args={"connect_timeout": 10,
            "application_name": "arena_control_prepare"}, hide_parameters=True)
        with engine.connect() as connection:
            connection.execute(text("SET statement_timeout='15000ms'"))
            identity = database_identity(connection, url, request.get("expected") or {})
            result["database"] = identity
            connection.commit()
            progress("migration_lock", "MIGRATION_LOCK_WAIT", "Очікування єдиного власника оновлення БД.")
            deadline = time.monotonic() + max(1.0, float(request.get("lock_timeout_seconds", 30)))
            while True:
                check_cancel()
                acquired = connection.execute(text("SELECT pg_try_advisory_lock(:a,:b)"), {"a": MIGRATION_LOCK[0], "b": MIGRATION_LOCK[1]}).scalar_one()
                connection.commit()
                if acquired:
                    break
                if time.monotonic() >= deadline:
                    raise PreparationError("MIGRATION_LOCK_TIMEOUT", "Інший процес готує цю БД; повторіть START після його завершення.")
                time.sleep(.2)
            # A session lock stays held across the backup, migration transaction
            # and independent post-commit verification, and releases on close.
            try:
                check_cancel()
                database_identity(connection, url, request.get("expected") or {})
                revisions, relations = schema_state(connection)
                required, path = upgrade_path(script, revisions)
                result.update(revision_before=revisions[0] if revisions else None,
                              revision_after=revisions[0] if revisions else None, required_revision=required,
                              pending_revisions=path, needs_upgrade=bool(path))
                connection.commit()
                progress("schema", "SCHEMA_CURRENT" if not path else "SCHEMA_UPGRADE_REQUIRED",
                         "Схема актуальна." if not path else "Знайдено пряме оновлення схеми; підготовка резервної копії.",
                         revision_before=result["revision_before"], required_revision=required, pending_revisions=path)
                if path and not result["plan_only"]:
                    progress("quiescence", "MIGRATION_WRITERS_QUIESCING", "Перевірка безпечної зупинки запису до БД.")
                    with connection.begin():
                        timeout_ms = int(max(1.0, float(request.get("migration_timeout_seconds", 600))) * 1000)
                        connection.execute(text("SELECT set_config('statement_timeout', :timeout, true)"), {"timeout": str(timeout_ms)})
                        connection.execute(text("SET LOCAL lock_timeout='5000ms'"))
                        ensure_quiescent(connection)
                        check_cancel()
                        if ("0061_stage1_finality" in path and
                                ("public", "combat_execution_jobs") in relations):
                            from migrations.legacy_finality import inspect_history
                            progress("reconciliation", "LEGACY_INSPECTING", "Перевірка оренд і стану боїв до копіювання.")
                            history = inspect_history(connection)
                            result["legacy_inspection"] = history
                            progress("reconciliation", "LEGACY_INSPECTED",
                                     f"Бої без зафіксованого спорядження: у черзі {history['queued']}, "
                                     f"перерваних {history['interrupted']}. Завершених боїв: {history['completed']}.",
                                     legacy_inspection=history)
                            check_cancel()
                        progress("backup", "BACKUP_RUNNING", "Повна SQL-копія БД перед оновленням.")
                        backup = create_backup(url, identity, request, cancelled)
                        result.update(backup_path=backup["path"], backup=backup)
                        progress("backup", "BACKUP_COMPLETE", "Резервну копію створено та перевірено.", backup=backup)
                        check_cancel()
                        config.attributes["connection"] = connection
                        def legacy_progress(counts):
                            result["reconciliation"] = counts
                            progress("reconciliation", "LEGACY_RECONCILED",
                                     "Без даних спорядження: технічних скасувань "
                                     f"{counts.get('cancelled',0)}, рейдів {counts.get('raids',0)}. "
                                     f"Повернено ставок: {counts.get('refunds',0)}, "
                                     f"розраховано: {counts.get('settled',0)}. Ще не зафіксовано.",
                                     reconciliation=counts)
                        config.attributes["legacy_progress"] = legacy_progress
                        progress("migration", "MIGRATION_RUNNING", "Послідовне оновлення Alembic до потрібної ревізії.", pending_revisions=path)
                        # Alembic's log handlers may print SQL exception details.
                        # Capture them privately; only sanitized structured
                        # errors are emitted to the controller.
                        timed_out = threading.Event()
                        def abort_overdue_transaction():
                            timed_out.set()
                            # libpq cancellation aborts only this owner's SQL
                            # and rolls the outer transaction back normally.
                            connection.connection.driver_connection.cancel()
                        deadline_timer = threading.Timer(timeout_ms / 1000, abort_overdue_transaction)
                        deadline_timer.daemon = True
                        deadline_timer.start()
                        try:
                            with redirect_stderr(io.StringIO()):
                                for revision in path:
                                    result["failed_revision"] = revision
                                    progress("migration", "MIGRATION_REVISION_RUNNING", "Оновлення ревізії у спільній транзакції.", revision=revision)
                                    command.upgrade(config, revision)
                                    progress("migration", "MIGRATION_REVISION_APPLIED", "Ревізію застосовано; транзакція ще не завершена.", revision=revision)
                                # Detect an incomplete historical schema while all
                                # DDL and data changes can still roll back together.
                                # The independent post-commit check remains mandatory.
                                progress("schema_verify", "SCHEMA_VERIFY_BEFORE_COMMIT",
                                         "Перевірка структури БД до фіксації оновлення.")
                                verify_required_schema(connection, required)
                        except Exception as exc:
                            if timed_out.is_set():
                                raise PreparationError("MIGRATION_TIMEOUT", "Вичерпано окремий час оновлення; транзакцію скасовано.") from exc
                            raise
                        finally:
                            deadline_timer.cancel()
                            deadline_timer.join()
                    result["migrated_revisions"] = path
                    result.pop("failed_revision", None)
                    result["revision_after"] = required
                check_cancel()
                if not path or not result["plan_only"]:
                    progress("schema_verify", "SCHEMA_VERIFY_RUNNING", "Незалежна перевірка SQL після підготовки.")
                    with engine.connect() as verified:
                        verified.execute(text("SET statement_timeout='15000ms'"))
                        database_identity(verified, url, request.get("expected") or {})
                        verify_required_schema(verified, required)
                        result["revision_verified"] = True
                check_cancel()
                if result["plan_only"]:
                    result.update(ok=True, stage="database_plan", code="DATABASE_PLAN_READY", complete=True,
                                  message="Перевірено ціль БД та план підготовки; змін не виконано.")
                else:
                    result.update(ok=True, stage="prepared", code="DATABASE_PREPARED", revision_after=required, complete=True,
                                  needs_upgrade=False, message="БД підготовлена; можна запускати API та його фонові задачі.")
            finally:
                # Roll back a failed DDL transaction before releasing its owner.
                original_failure = sys.exc_info()[0] is not None
                try:
                    if connection.in_transaction():
                        connection.rollback()
                    if original_failure and result.get("failed_revision") and not result["migrated_revisions"]:
                        # Do not infer the durable marker from attempted steps.
                        # Read it independently while still owning the migration lock.
                        try:
                            with engine.connect() as reader:
                                database_identity(reader, url, request.get("expected") or {})
                                actual, _ = schema_state(reader)
                                result["revision_after"] = actual[0] if len(actual) == 1 else None
                                result["revision_verified"] = True
                        except Exception as read_error:
                            result.update(revision_verified=False, revision_after=None,
                                          revision_check_error=_safe_error(read_error, secrets))
                    connection.execute(text("SELECT pg_advisory_unlock(:a,:b)"), {"a": MIGRATION_LOCK[0], "b": MIGRATION_LOCK[1]})
                    connection.commit()
                except Exception:
                    # A dropped connection releases session locks itself. Never
                    # replace the original migration/backup failure with the
                    # secondary error raised while cleaning up that connection.
                    if not original_failure:
                        raise
    except Exception as exc:
        if stage == "database" and not isinstance(exc, PreparationError):
            code, native_code = _connection_failure(exc, url)
            message = _CONNECTION_MESSAGES[code]
        else:
            code = exc.code if isinstance(exc, PreparationError) else {
                "migration_lock": "MIGRATION_LOCK_FAILED",
                "schema": "DATABASE_SCHEMA_READ_FAILED", "quiescence": "MIGRATION_QUIESCENCE_FAILED", "backup": "BACKUP_FAILED",
                "migration": "MIGRATION_FAILED", "schema_verify": "SCHEMA_VERIFY_FAILED",
                "reconciliation": "LEGACY_RECONCILIATION_FAILED",
            }.get(stage, "DATABASE_PREPARATION_FAILED")
            message = _safe_error(exc, secrets)
            native_exception = getattr(exc, "__cause__", None) or exc
            native_code = getattr(getattr(native_exception, "orig", native_exception), "pgcode", None)
        result.update(ok=False, stage=stage, code=code, message=message,
                      cancelled=code == "START_CANCELLED", complete=True)
        if native_code:
            result["sqlstate"] = str(native_code)
        # Never claim the planned revision after a failed transaction. A retry
        # always re-authenticates and reads the actual marker under the lock.
        if not result.get("migrated_revisions") and "revision_verified" not in result:
            result["revision_after"] = result["revision_before"]
        if not result.get("migrated_revisions") and "reconciliation" in result:
            result["reconciliation"] = {}
    finally:
        if engine is not None:
            try:
                engine.dispose()
            except Exception as cleanup_error:
                cleanup_message = _safe_error(cleanup_error, secrets)
                if result["ok"]:
                    # Preserve the committed/verified revision, but do not
                    # admit API startup when preparation cleanup failed.
                    result.update(ok=False, stage="cleanup", code="DATABASE_CLEANUP_FAILED",
                                  message="Не завершено очищення з'єднань підготовки: " + cleanup_message,
                                  complete=True)
                else:
                    # The failed revision and backup belong to the original
                    # failure; cleanup must never replace that evidence.
                    result["cleanup_warning"] = cleanup_message
    result["current_revision"] = result["revision_after"]
    return result


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    if sys.argv[1:] == ["--describe-capabilities"]:
        capabilities = describe_capabilities()
        print(json.dumps(capabilities, ensure_ascii=False), flush=True)
        return 0 if capabilities["ok"] else 2
    request = json.loads(sys.stdin.readline())
    if request.get("protocol") != 1:
        raise PreparationError("PREPARATION_PROTOCOL_INVALID", "Невідома версія протоколу підготовки.")
    from app.core.config import settings
    cancelled = threading.Event()
    def control():
        for line in sys.stdin:
            try:
                if json.loads(line).get("command") == "cancel":
                    cancelled.set()
            except (ValueError, AttributeError):
                continue
        # A vanished parent must not cause an unattended API launch. Finish an
        # already-running transaction normally; cancellation is boundary-safe.
        cancelled.set()
    threading.Thread(target=control, name="arena-preparation-control", daemon=True).start()
    def emit(event):
        print(json.dumps(event, ensure_ascii=False), flush=True)
    result = prepare_database(request, database_url=settings.DATABASE_URL, emit=emit, cancelled=cancelled)
    emit(result)
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
