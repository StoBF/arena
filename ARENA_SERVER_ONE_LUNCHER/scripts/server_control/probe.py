"""Read-only preflight in the selected backend interpreter; never import app.main."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control.runtime import sanitize

CHECK_NAMES = ("python", "dependencies", "configuration", "source_compatibility", "backend_imports", "postgres_service", "database_tcp",
               "database_authentication", "database_existence", "port", "readiness")


def row(name, status, detail, *, required=True, action=None):
    value = {"name": name, "status": status,
             "ok": True if status == "ok" else False if status == "error" else None,
             "detail": detail, "required": required}
    if action:
        value["action"] = action
    return value


def complete(result):
    checks = {check["name"]: check for check in result["checks"]}
    for name in CHECK_NAMES:
        checks.setdefault(name, row(name, "unknown", "Перевірку ще не виконано.",
                                    required=name not in ("postgres_service", "port", "readiness", "backend_imports")))
    result["checks"] = [checks.pop(name) for name in CHECK_NAMES] + list(checks.values())
    result["ok"] = all(check["ok"] is True for check in result["checks"] if check["required"])
    return result


def tcp_connectivity(host, port):
    """Describe every resolved address; a listener alone never proves a DB login."""
    addresses, seen = [], set()
    try:
        resolved = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        return {"ok": False, "host": host, "port": port, "addresses": [], "error": sanitize(exc)}
    for family, socktype, proto, _, address in resolved:
        if address in seen:
            continue
        seen.add(address)
        attempt = {"address": address[0], "port": address[1], "ok": False}
        try:
            with socket.socket(family, socktype, proto) as connection:
                connection.settimeout(1)
                connection.connect(address)
            attempt["ok"] = True
        except OSError as exc:
            attempt.update(error=sanitize(exc), error_code=getattr(exc, "winerror", None) or exc.errno)
        addresses.append(attempt)
    return {"ok": any(item["ok"] for item in addresses), "host": host, "port": port, "addresses": addresses}


def postgres_acceptance(host, port, *, timeout=1.5):
    """Probe PostgreSQL startup protocol without credentials, SQL or a DB gate.

    An Authentication response proves the server accepts startup requests; it
    does not prove that the configured game user/database can log in. Explicit
    startup rejection (recovery/shutdown/full connections) remains distinct.
    No password or application DATABASE_URL is sent to an unverified listener.
    """
    result = {"ok": False, "host": host, "port": port, "stage": "unavailable"}
    # A deliberately unprivileged probe name also works with pg_hba rules that
    # reject it: those errors still prove a live PostgreSQL startup protocol.
    parameters = b"user\0arena_control_readiness\0database\0postgres\0application_name\0arena_control_readiness\0\0"
    packet = struct.pack("!II", 8 + len(parameters), 196608) + parameters
    try:
        with socket.create_connection((host, port), timeout=timeout) as connection:
            connection.settimeout(timeout)
            connection.sendall(packet)
            deadline = time.monotonic() + timeout

            def receive(size):
                chunks = bytearray()
                while len(chunks) < size:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Час очікування протоколу PostgreSQL вичерпано")
                    connection.settimeout(remaining)
                    chunk = connection.recv(size - len(chunks))
                    if not chunk:
                        raise ValueError("PostgreSQL закрив з'єднання до відповіді протоколу")
                    chunks.extend(chunk)
                return bytes(chunks)

            kind = receive(1)
            length = struct.unpack("!I", receive(4))[0]
            if not 4 <= length <= 65536:
                raise ValueError("Порт повернув некоректну довжину повідомлення PostgreSQL")
            body = receive(length - 4)
            if kind == b"R" and len(body) >= 4:
                result.update(ok=True, stage="accepting", response="authentication")
            elif kind == b"E":
                fields = {}
                for field in body.rstrip(b"\0").split(b"\0"):
                    if field:
                        fields[field[:1]] = field[1:]
                code = fields.get(b"C", b"").decode("ascii", errors="replace")
                if not re.fullmatch(r"[0-9A-Z]{5}", code):
                    raise ValueError("Порт повернув некоректну помилку протоколу PostgreSQL")
                # libpq/pg_isready distinguish 'cannot connect now' from a
                # listener which is accepting but rejects this probe account.
                rejecting = code in ("57P03", "53300", "53400")
                result.update(ok=not rejecting, stage="rejecting" if rejecting else "accepting",
                              response="error", code=code)
            else:
                raise ValueError("Порт не підтвердив протокол запуску PostgreSQL")
            # Terminate a possible trust-authenticated session without a query.
            if result["ok"]:
                try:
                    connection.sendall(b"X\0\0\0\4")
                except OSError:
                    pass
    except (OSError, ValueError, struct.error) as exc:
        result.update(error=sanitize(exc), stage="unavailable" if isinstance(exc, OSError) else "not_postgresql")
    return result


def database_checks(url, backend):
    """Optional manual read-only diagnostics, never a START admission gate.

    The stored revision is informational only. No server source, manifest or
    migration graph is inspected or compared with the connected database.
    """
    checks, database, revisions, revision_error = [], None, None, None
    kind = url.get_backend_name()
    if kind == "postgresql":
        tcp = tcp_connectivity(url.host or "localhost", url.port or 5432)
        checks.append(row("database_tcp", "ok" if tcp["ok"] else "error", tcp))
        if not tcp["ok"]:
            for name in ("database_authentication", "database_existence"):
                checks.append(row(name, "blocked", "TCP-з'єднання не встановлено; перевірка БД неможлива."))
        else:
            import psycopg2
            arguments = dict(url.query)
            arguments.update(host=url.host or "localhost", port=url.port or 5432,
                             user=url.username, password=url.password, dbname=url.database,
                             connect_timeout=4, application_name="arena_control_readonly",
                             options="-c default_transaction_read_only=on -c statement_timeout=3000")
            connected = False
            try:
                with closing(psycopg2.connect(**arguments)) as connection:
                    connected = True
                    checks.append(row("database_authentication", "ok", "Реальний вхід до PostgreSQL успішний; секрети приховано."))
                    checks.append(row("database_existence", "ok", {"selected_database": url.database, "connected": True}))
                    connection.set_session(readonly=True)
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT current_database(), inet_server_addr()::text, inet_server_port()")
                        actual_name, actual_host, actual_port = cursor.fetchone()
                        database = {"name": actual_name, "host": actual_host, "port": actual_port, "readonly": True}
                        if actual_name != url.database:
                            raise RuntimeError("Підключено іншу БД, ніж вибрано у DATABASE_URL")
                        try:
                            cursor.execute("SELECT to_regclass('public.alembic_version')")
                            exists = cursor.fetchone()[0]
                            revisions = []
                            if exists:
                                cursor.execute("SELECT version_num FROM public.alembic_version ORDER BY version_num")
                                revisions = [item[0] for item in cursor.fetchall()]
                        except Exception as exc:
                            revision_error = sanitize(exc)
                        database["revisions"] = revisions
                    connection.rollback()
            except Exception as exc:
                text, code = sanitize(exc), getattr(exc, "pgcode", None)
                # libpq startup errors often lack pgcode. Only explicit errors
                # justify a conclusion; other downstream evidence is unknown.
                lowered = str(exc).lower()
                auth_failed = code in ("28P01", "28000") or any(fragment in lowered for fragment in (
                    "password authentication failed", "no pg_hba.conf entry", "authentication failed"))
                missing_db = code == "3D000" or ("database" in lowered and "does not exist" in lowered)
                if connected:
                    # A read/permission failure does not undo an established
                    # authenticated session or prove a migration mismatch.
                    revision_error, revisions = text, None
                else:
                    checks = [check for check in checks if check["name"] not in ("database_authentication", "database_existence")]
                    checks.append(row("database_authentication", "error" if auth_failed else "unknown", text))
                    checks.append(row("database_existence", "error" if missing_db else "unknown",
                                      text if missing_db else "Існування вибраної БД не підтверджено реальним з'єднанням."))
                    database, revisions = None, None
    elif kind == "sqlite":
        checks.extend(row(name, "not_applicable", "Для SQLite ця перевірка не потрібна.", required=False)
                      for name in ("database_tcp", "database_authentication"))
        try:
            if not url.database or url.database == ":memory:":
                raise RuntimeError("Потрібна наявна постійна БД; in-memory SQLite не допускається")
            path = Path(url.database)
            path = (backend / path if not path.is_absolute() else path).resolve()
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)) as connection:
                connection.execute("PRAGMA query_only=ON")
                database = {"name": str(path), "readonly": True}
                checks.append(row("database_existence", "ok", database.copy()))
                try:
                    exists = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='alembic_version'").fetchone()
                    revisions = sorted(item[0] for item in connection.execute("SELECT version_num FROM alembic_version")) if exists else []
                except sqlite3.Error as exc:
                    revision_error = sanitize(exc)
                database["revisions"] = revisions
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            checks.append(row("database_existence", "error", sanitize(exc)))
    else:
        checks.append(row("database_existence", "error", "Непідтримуваний драйвер БД"))
    if database is not None:
        database["revision_read_error"] = revision_error
    return checks, database


def configuration_error(exc):
    """Describe selected-backend configuration failure without input secrets."""
    if isinstance(exc, SyntaxError):
        return f"SyntaxError: {exc.filename}:{exc.lineno}: {exc.msg}"
    if hasattr(exc, "errors"):
        try:
            errors = exc.errors(include_input=False, include_context=False, include_url=False)
            return type(exc).__name__ + ": " + "; ".join(
                ".".join(str(item) for item in error.get("loc", ())) + ": " + sanitize(error.get("msg", ""))
                for error in errors)
        except (TypeError, ValueError):
            pass
    return f"{type(exc).__name__}: {sanitize(exc)}"


def inspect(root: Path, *, full: bool = True, include_database: bool = True) -> dict:
    root, result = root.resolve(), {"ok": False, "checks": []}
    from server_control.installation import resolve_backend
    backend = resolve_backend(root)
    from server_control.verify_environment import verify
    # Qt belongs to the panel interpreter, not the backend environment.
    environment, exit_code = verify(python_only=True)
    result["checks"].append(row("python", "ok" if sys.version_info >= (3, 10) else "error",
                                {"executable": sys.executable, "version": sys.version.split()[0], "backend": str(backend)}))
    if full:
        from server_control.dependencies import inspect_runtime
        dependencies = inspect_runtime(backend)
        result["checks"].append(row("dependencies", "ok" if dependencies.get("dependencies_ok") else "error", dependencies))
        compatibility = dependencies.get("source_compatibility")
        if isinstance(compatibility, dict):
            result["checks"].append(row("source_compatibility", "ok" if compatibility.get("ok") else "error", compatibility))
    if exit_code:
        return complete(result)
    sys.path.insert(0, str(backend))
    try:
        from server_control.backend_contract import read_backend_configuration
        contract = read_backend_configuration(backend)
        settings, metadata = contract["settings"], contract["metadata"]
        from sqlalchemy.engine import make_url
        url = make_url(settings.DATABASE_URL)
        if url.get_backend_name() == "postgresql" and not url.database:
            raise ValueError("DATABASE_URL має явно визначати наявну базу даних")
        host, port = str(settings.HOST), int(settings.PORT)
        if not 1 <= port <= 65535:
            raise ValueError("PORT має бути в межах 1–65535")
        local_host = "127.0.0.1" if host in ("0.0.0.0", "::", "localhost") else host
        config = {
            "root": str(root), "backend_root": str(backend), "python": sys.executable,
            "config_file": metadata["configuration_file"],
            "config_sha256": metadata["config_sha256"],
            "settings_module": metadata["settings_module"],
            "app_env": settings.APP_ENV,
            "settings_signature": metadata["settings_signature"],
            "entrypoint": "app.main:app", "host": host, "port": port,
            "base_url": f"http://{'[' + local_host + ']' if ':' in local_host else local_host}:{port}",
            "database": {"kind": url.get_backend_name(), "host": url.host,
                         "port": url.port or (5432 if url.get_backend_name() == "postgresql" else None), "name": url.database},
            "settings_source": metadata["settings_source"],
            "redis_configured": bool(settings.REDIS_URL), "migration_on_startup_configured": settings.RUN_ALEMBIC_ON_STARTUP,
            "postgres_home": os.getenv("ARENA_POSTGRES_HOME", ""), "postgres_data": os.getenv("ARENA_POSTGRES_DATA", ""),
            "postgres_service": os.getenv("ARENA_POSTGRES_SERVICE", ""),
            "postgres_autostart": os.getenv("ARENA_POSTGRES_AUTOSTART", "true").lower() in ("1", "true", "yes"),
            "execution_runtime": "app.main:app (runtime availability is reported by the selected backend and live metrics)",
        }
        result["config"] = config
        result["checks"].append(row("configuration", "ok", metadata))
    except Exception as exc:
        result["checks"].append(row("configuration", "error", configuration_error(exc)))
        return complete(result)
    if not full:
        result["ok"] = True
        return result

    try:
        from server_control.postgres import diagnose
        diagnosis = diagnose(root, config)
        result["postgres_diagnostics"] = diagnosis
        state = {"running": "ok", "stopped": "error", "missing": "error", "external": "not_applicable"}.get(diagnosis.get("status"), "unknown")
        result["checks"].append(row("postgres_service", state, diagnosis, required=False, action=diagnosis.get("action")))
    except Exception as exc:
        result["checks"].append(row("postgres_service", "unknown", sanitize(exc), required=False))
    if include_database:
        checks, database = database_checks(url, backend)
        result["checks"].extend(checks)
        result["database"] = database
    else:
        result["database_checks_deferred"] = True
        result["database"] = None
        for name in ("database_tcp", "database_authentication", "database_existence"):
            result["checks"].append(row(name, "unknown", "Цей запит SQL-діагностики пропущено; START перевірить SQL у підготовці БД перед API."))

    return complete(result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--config-only", action="store_true")
    parser.add_argument("--skip-database", action="store_true", help="Не виконувати необов’язкову SQL-діагностику")
    args = parser.parse_args()
    try:
        result = inspect(args.root, full=not args.config_only, include_database=not args.skip_database)
    except Exception as exc:
        result = complete({"ok": False, "checks": [row("configuration", "error", configuration_error(exc))]})
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
