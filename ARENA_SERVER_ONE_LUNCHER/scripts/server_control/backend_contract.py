"""Read the selected backend's existing settings without guessing its loader.

This module never imports app.main, starts an application lifespan, connects to
SQL, installs packages or changes backend files. Source compatibility is kept
separate from third-party dependency imports so pip cannot mask a partial update.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit


REQUIRED_SETTINGS = ("DATABASE_URL", "HOST", "PORT", "APP_ENV", "REDIS_URL", "RUN_ALEMBIC_ON_STARTUP")
CAPABILITIES = {
    "app.services.control_center_prepare": ("prepare_database", "describe_capabilities", "main"),
    "app.services.control_center_startup": ("managed_startup", "verify_existing_database"),
    "app.core.log_redaction": ("sanitize_log_text",),
    "app.services.schema_version": ("application_alembic_head",),
}


class BackendContractError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _safe_exception(error):
    """Keep the real type/message, without credentials or a traceback."""
    from .runtime import sanitize
    message = f"{type(error).__name__}: {error}"
    for key, value in os.environ.items():
        if value and re.search(r"(?i)(password|passwd|secret|token|api_key)", key):
            message = message.replace(value, "[REDACTED]")
    try:
        password = urlsplit(os.environ.get("DATABASE_URL", "")).password
        if password:
            message = message.replace(password, "[REDACTED]").replace(unquote(password), "[REDACTED]")
    except ValueError:
        pass
    return sanitize(message)


def _module(backend, name):
    module = importlib.import_module(name)
    expected = backend.joinpath(*name.split(".")).with_suffix(".py").resolve()
    value = getattr(module, "__file__", None)
    if not value or Path(value).resolve() != expected:
        raise BackendContractError("BACKEND_MODULE_MISMATCH", f"Модуль {name} завантажено не з вибраного backend: очікується {expected}.")
    return module


def _selected_path(value, name):
    if not isinstance(value, (str, os.PathLike)) or not str(value).strip():
        raise BackendContractError("BACKEND_CONFIGURATION_PATH_INVALID", f"Backend повернув некоректний шлях {name}.")
    path = Path(value)
    if not path.is_absolute():
        raise BackendContractError("BACKEND_CONFIGURATION_PATH_INVALID", f"Backend має явно надати абсолютний шлях {name}; шлях не вгадується.")
    return path.resolve()


def settings_signature(settings):
    """Fingerprint effective settings without publishing any setting values.

    Unconfigured worker IDs are intentionally generated per process and do not
    describe operator configuration. Explicit worker IDs still participate.
    """
    values = {name: (os.environ[name] if name.endswith("_WORKER_ID") else getattr(settings, name))
              for name in dir(settings) if name.isupper()
              and (not name.endswith("_WORKER_ID") or name in os.environ)}
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def read_backend_configuration(backend):
    """Return private settings/module and public loader-selected metadata.

    CONFIGURATION_FILE is the public source contract. A genuine older backend
    may expose the already-selected Path as _ENV_PATH instead. No new callable
    helper is required; where both fields exist they must identify the same file.
    """
    backend = Path(backend).resolve()
    sys.path.insert(0, str(backend))
    try:
        module = _module(backend, "app.core.config")
    except BackendContractError:
        raise
    except Exception as exc:
        raise BackendContractError("BACKEND_CONFIGURATION_IMPORT_FAILED", "Не вдалося завантажити налаштування backend: " + _safe_exception(exc)) from None
    settings = getattr(module, "settings", None)
    missing = [name for name in REQUIRED_SETTINGS if settings is None or not hasattr(settings, name)]
    if missing:
        raise BackendContractError("BACKEND_SETTINGS_INCOMPLETE", "Неповний інтерфейс налаштувань backend; відсутні: " + ", ".join(missing) + ".")
    for name in ("DATABASE_URL", "HOST", "APP_ENV", "REDIS_URL"):
        if not isinstance(getattr(settings, name), str):
            raise BackendContractError("BACKEND_SETTINGS_INVALID", f"Налаштування backend {name} має бути рядком.")
    if not settings.DATABASE_URL or not settings.HOST:
        raise BackendContractError("BACKEND_SETTINGS_INVALID", "Backend має явно визначати DATABASE_URL і HOST.")
    if isinstance(settings.PORT, bool) or not isinstance(settings.PORT, int) or not 1 <= settings.PORT <= 65535:
        raise BackendContractError("BACKEND_SETTINGS_INVALID", "Налаштування backend PORT має бути цілим числом від 1 до 65535.")
    if not isinstance(settings.RUN_ALEMBIC_ON_STARTUP, bool):
        raise BackendContractError("BACKEND_SETTINGS_INVALID", "Налаштування backend RUN_ALEMBIC_ON_STARTUP має бути логічним значенням.")
    paths = [(name, _selected_path(getattr(module, name), name)) for name in ("CONFIGURATION_FILE", "_ENV_PATH") if hasattr(module, name)]
    if not paths:
        raise BackendContractError("BACKEND_CONFIGURATION_PATH_MISSING", "Backend не надав вибраний CONFIGURATION_FILE або сумісний _ENV_PATH. Файл конфігурації не вгадується.")
    selected = paths[0][1]
    if any(path != selected for _, path in paths[1:]):
        raise BackendContractError("BACKEND_CONFIGURATION_PATH_CONFLICT", "CONFIGURATION_FILE і _ENV_PATH backend указують на різні файли; запуск зупинено.")
    source = getattr(module, "configuration_source", None)
    provenance = {name: "backend_settings" for name in ("host", "port", "database")}
    if callable(source):
        try:
            provenance = {"host": str(source("HOST")), "port": str(source("PORT", "APP_PORT")),
                          "database": str(source("DATABASE_URL"))}
        except Exception as exc:
            raise BackendContractError("BACKEND_CONFIGURATION_SOURCE_INVALID", "Backend не підтвердив джерело налаштувань: " + _safe_exception(exc)) from None
    try:
        digest = hashlib.sha256(selected.read_bytes()).hexdigest() if selected.is_file() else None
    except OSError as exc:
        raise BackendContractError("BACKEND_CONFIGURATION_FILE_INACCESSIBLE", "Немає доступу до вибраного файлу конфігурації: " + _safe_exception(exc) + f"; {selected}.") from None
    return {"settings": settings, "module": module,
            "metadata": {"settings_module": str(Path(module.__file__).resolve()), "configuration_file": str(selected),
                         "config_sha256": digest, "settings_signature": settings_signature(settings),
                         "settings_source": provenance}}


def audit_backend_capabilities(backend):
    """Collect installed source/migration capabilities before any PG action."""
    backend = Path(backend).resolve()
    sys.path.insert(0, str(backend))
    from .deployment import required_copy_list, missing_server_files
    checks, missing = [], []
    required_files = required_copy_list()
    missing_files = missing_server_files(backend)
    preparer = None
    capability = None
    prepared_revision = None
    for name, functions in CAPABILITIES.items():
        # startup imports schema_version too. Load the guarded preparer before
        # either module can execute migration graph/provider code.
        if name != "app.services.control_center_prepare":
            continue
        try:
            module = _module(backend, name)
            absent = [function for function in functions if not callable(getattr(module, function, None))]
            if absent:
                raise BackendContractError("BACKEND_HELPER_MISSING", "Відсутні функції: " + ", ".join(absent))
            checks.append({"module": name, "ok": True, "path": str(module.__file__)})
            if name == "app.services.control_center_prepare":
                preparer = module
        except Exception as exc:
            # Report all source capabilities; pip must never try to install an
            # app.* helper or substitute another checkout when this fails.
            absent_file = not backend.joinpath(*name.split(".")).with_suffix(".py").is_file()
            detail = {"module": name, "ok": False, "status": "missing" if absent_file else "incompatible",
                      "file": str(backend.joinpath(*name.split(".")).with_suffix(".py")),
                      "error": getattr(exc, "code", type(exc).__name__),
                      "message": _safe_exception(exc)}
            checks.append(detail)
            missing.append(name)
    env_file = backend / "migrations/env.py"
    try:
        if not env_file.is_file():
            raise BackendContractError("ALEMBIC_ENV_MISSING", f"Відсутній встановлений файл {env_file}.")
        if preparer is None:
            raise BackendContractError("ALEMBIC_CONNECTION_PROBE_BLOCKED", "Поведінку Alembic env ще не перевірено: спочатку потрібен сумісний control_center_prepare із describe_capabilities().")
        capability = preparer.describe_capabilities()
        prepared_revision = capability.get("required_revision")
        features = capability.get("features") or {}
        ownership = capability.get("supplied_connection") or {}
        required_features = ("automatic_database_preparation", "advisory_migration_lock", "backup_before_upgrade",
                             "safe_cancellation_boundaries", "supplied_connection", "external_transaction_owner")
        verified = (capability.get("ok") is True and type(capability.get("protocol")) is int and capability["protocol"] == 1
                    and type(capability.get("service_protocol")) is int and capability["service_protocol"] == 1
                    and all(features.get(name) is True for name in required_features)
                    and ownership.get("ok") is True and ownership.get("provided_connection_used") is True
                    and ownership.get("external_transaction_preserved") is True
                    and type(ownership.get("migration_steps_executed")) is int and ownership["migration_steps_executed"] == 0
                    and type(ownership.get("configured_database_connections")) is int and ownership["configured_database_connections"] == 0
                    and Path(capability.get("module_file", "")).resolve() == Path(preparer.__file__).resolve()
                    and Path(capability.get("environment_file", "")).resolve() == env_file.resolve())
        if not verified:
            raise BackendContractError("ALEMBIC_MANAGED_CONNECTION_UNSAFE", "Встановлений Alembic env не підтвердив контракт власника з'єднання: " + str(capability.get("code")) + "; " + str(capability.get("message", "несумісний протокол або функціональність")))
        checks.append({"module": "migrations/env.py", "ok": True, "managed_connection": True, "capabilities": capability})
    except Exception as exc:
        checks.append({"module": "migrations/env.py", "ok": None if getattr(exc, "code", "") == "ALEMBIC_CONNECTION_PROBE_BLOCKED" else False,
                       "status": "blocked" if getattr(exc, "code", "") == "ALEMBIC_CONNECTION_PROBE_BLOCKED" else "incompatible",
                       "error": getattr(exc, "code", type(exc).__name__), "message": _safe_exception(exc)})
        missing.append("migrations/env.py (managed connection)")
    required = None
    graph_verified = False
    try:
        if not (backend / "alembic.ini").is_file():
            raise BackendContractError("ALEMBIC_CONFIGURATION_MISSING", "Відсутній alembic.ini.")
        if capability is None:
            raise BackendContractError("ALEMBIC_GRAPH_PROBE_BLOCKED", "Граф ще не перевірено: потрібен сумісний control_center_prepare із захищеною поведінковою перевіркою.")
        graph = capability.get("graph") or {}
        if graph.get("ok") is not True:
            raise BackendContractError("ALEMBIC_GRAPH_UNSAFE", "Встановлений backend не підтвердив захищену перевірку графа: " + str(capability.get("code")) + "; " + str(capability.get("message", "відсутній результат graph")))
        required = graph.get("required_revision")
        if not isinstance(required, str) or not required or graph.get("heads") != [required]:
            raise BackendContractError("ALEMBIC_GRAPH_INVALID", "Потрібна одна кінцева ревізія встановленого Alembic.")
        if prepared_revision != required:
            raise BackendContractError("ALEMBIC_GRAPH_MISMATCH", "Preparer і встановлений Alembic визначили різні ревізії.")
        if graph.get("schema_provider_revision") != required:
            raise BackendContractError("ALEMBIC_GRAPH_MISMATCH", "Backend і встановлений Alembic визначили різні ревізії.")
        expected_paths = {"schema_provider_file": backend / "app/services/schema_version.py",
                          "script_directory": backend / "migrations", "ini_file": backend / "alembic.ini"}
        if any(Path(graph.get(key, "")).resolve() != path.resolve() for key, path in expected_paths.items()):
            raise BackendContractError("ALEMBIC_GRAPH_MISMATCH", "Перевірений граф або модуль ревізії належить іншому backend.")
        graph_verified = True
        checks.append({"module": "alembic_graph", "ok": True, "required_revision": required})
    except Exception as exc:
        blocked = getattr(exc, "code", "") == "ALEMBIC_GRAPH_PROBE_BLOCKED"
        checks.append({"module": "alembic_graph", "ok": None if blocked else False,
                       "status": "blocked" if blocked else "incompatible",
                       "error": getattr(exc, "code", type(exc).__name__), "message": _safe_exception(exc)})
        missing.append("alembic.ini + migrations (single installed graph)")
    for name, functions in CAPABILITIES.items():
        if name == "app.services.control_center_prepare":
            continue
        expected = backend.joinpath(*name.split(".")).with_suffix(".py")
        try:
            if not expected.is_file():
                raise BackendContractError("BACKEND_HELPER_MISSING", f"Відсутній встановлений модуль {expected}.")
            if not capability or capability.get("ok") is not True or not graph_verified:
                checks.append({"module": name, "ok": None, "status": "blocked", "file": str(expected),
                               "error": "BACKEND_HELPER_PROBE_BLOCKED",
                               "message": "Імпорт залежного модуля відкладено до успішної захищеної перевірки графа та Alembic env."})
                missing.append(name)
                continue
            if name == "app.services.schema_version":
                # Its origin, callable and result were verified inside the
                # guarded backend probe. Do not execute it again here.
                checks.append({"module": name, "ok": True, "path": str(expected)})
                continue
            module = _module(backend, name)
            absent = [function for function in functions if not callable(getattr(module, function, None))]
            if absent:
                raise BackendContractError("BACKEND_HELPER_MISSING", "Відсутні функції: " + ", ".join(absent))
            checks.append({"module": name, "ok": True, "path": str(module.__file__)})
        except Exception as exc:
            checks.append({"module": name, "ok": False, "status": "missing" if not expected.is_file() else "incompatible",
                           "file": str(expected), "error": getattr(exc, "code", type(exc).__name__),
                           "message": _safe_exception(exc)})
            missing.append(name)
    return {"ok": not missing, "checks": checks, "missing": missing, "required_revision": required,
            "required_files": required_files, "copy_inventory_missing_files": missing_files}
