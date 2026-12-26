"""Verify/repair the selected backend through its existing pip installer.

No application lifespan, SQL, service or GUI action runs here.  The controller
calls this under its lifecycle lock, using exactly the interpreter, directory
and environment that it will use for migrations and the API. Healthy starts
only import modules and do not invoke pip or require an internet connection.
"""
from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

if __package__:
    from .backend_contract import BackendContractError, _safe_exception, audit_backend_capabilities, read_backend_configuration
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from server_control.backend_contract import BackendContractError, _safe_exception, audit_backend_capabilities, read_backend_configuration


BASE_IMPORTS = (
    "dotenv", "greenlet", "sqlalchemy.ext.asyncio", "alembic", "psycopg2",
    "fastapi", "uvicorn", "psutil", "yaml", "jose", "passlib", "faker", "redis", "multipart",
    # Pydantic's EmailStr wraps a missing email-validator in ImportError. Check
    # its actual module before source imports so the existing installer can
    # repair the declared pydantic[email] prerequisite once.
    "email_validator",
)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class DependencyError(RuntimeError):
    def __init__(self, message, receipt):
        super().__init__(message)
        self.receipt = receipt


def inspect_runtime(backend, *, private_environment=False, required_imports=()):
    """Import actual packages and the configured dialect, never app.main."""
    backend = Path(backend).resolve()
    result = {"ok": False, "dependencies_ok": False, "python": sys.executable,
              "version": sys.version.split()[0], "backend": str(backend),
              "checks": [], "missing": [], "repairable": False}
    sys.path.insert(0, str(backend))
    additional = tuple(dict.fromkeys(required_imports))
    source_missing = []
    for name in additional:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", name):
            result.update(code="REQUIRED_IMPORT_INVALID", error="Некоректне ім'я додаткового модуля; інсталятор не запускається.")
            return result
        if name == "app" or name.startswith("app."):
            source_missing.append(name)

    def check(name):
        started = time.monotonic()
        index = len(result["checks"])
        try:
            module = importlib.import_module(name)
            result["checks"].append({"module": name, "ok": True,
                                     "path": getattr(module, "__file__", None)})
            return True
        except ModuleNotFoundError as exc:
            # Do not echo arbitrary exception text from imported configuration.
            result["missing"].append(exc.name or name)
            result["checks"].append({"module": name, "ok": False,
                                     "error": "ModuleNotFoundError", "missing": exc.name})
            if exc.name == "app" or str(exc.name or "").startswith("app."):
                source_missing.append(exc.name)
            else:
                result["repairable"] = True
        except Exception as exc:
            cause = _safe_exception(exc)
            result["checks"].append({"module": name, "ok": False,
                                     "error": type(exc).__name__, "message": cause})
            result.setdefault("error", cause)
        finally:
            if len(result["checks"]) > index:
                result["checks"][index]["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        return False

    names = tuple(dict.fromkeys((*BASE_IMPORTS, *(name for name in additional if name not in source_missing))))
    healthy = all([check(name) for name in names])
    if source_missing:
        result.update(code="BACKEND_SOURCE_IMPORT_MISSING", repairable=False, dependencies_ok=healthy,
                      source_compatibility={"ok": False, "missing": sorted(set(source_missing)), "checks": []})
        return result
    if not healthy:
        return result
    result["dependencies_ok"] = True
    try:
        # This is the application's own effective configuration loader.  URLs,
        # credentials and values are intentionally absent from the receipt.
        configuration = read_backend_configuration(backend)
        settings = configuration["settings"]
        result.update(configuration["metadata"])
        result["source_compatibility"] = audit_backend_capabilities(backend)
        if not result["source_compatibility"]["ok"]:
            result.update(code="BACKEND_SOURCE_INCOMPLETE", repairable=False)
            return result
        from sqlalchemy.engine import make_url
        url = make_url(settings.DATABASE_URL)
        dialect = url.get_dialect(_is_async=True)
        dialect.import_dbapi()
        result["driver"] = {"dialect": url.get_backend_name(),
                            "driver": url.get_driver_name(), "ok": True}
        if private_environment:
            # Private child->controller transport only. The wrapper removes
            # this field before retaining/displaying the public receipt. Values
            # loaded by the application's loader become explicit child process
            # settings, so a later dotenv read cannot change their target.
            resolved = dict(os.environ)
            resolved.update(DATABASE_URL=str(settings.DATABASE_URL), HOST=str(settings.HOST),
                            PORT=str(settings.PORT), APP_ENV=str(settings.APP_ENV),
                            RUN_ALEMBIC_ON_STARTUP="true" if settings.RUN_ALEMBIC_ON_STARTUP else "false")
            result["_effective_environment"] = resolved
        result["ok"] = True
    except BackendContractError as exc:
        audit = audit_backend_capabilities(backend)
        audit["ok"] = False
        audit["checks"].insert(0, {"module": "app.core.config", "ok": False, "error": exc.code,
                                   "message": str(exc)})
        audit["missing"].insert(0, "app.core.config (" + exc.code + ")")
        result.update(ok=False, repairable=False, code=exc.code, error=str(exc), source_compatibility=audit)
    except ModuleNotFoundError as exc:
        result["ok"] = False
        result["dependencies_ok"] = False
        result["missing"].append(exc.name or "configured_database_driver")
        result["repairable"] = True
        result["driver"] = {"ok": False, "error": "ModuleNotFoundError", "missing": exc.name}
    except Exception as exc:
        result["ok"] = False
        result["error"] = _safe_exception(exc)
        result["driver"] = {"ok": False, "error": type(exc).__name__, "message": result["error"]}
    return result


def _capture(arguments, *, cwd, env, timeout):
    """A child/installer descendant must not extend a bounded PIPE wait."""
    with tempfile.TemporaryFile() as output:
        process = subprocess.run([str(value) for value in arguments], cwd=str(cwd),
                                 env=env, stdin=subprocess.DEVNULL, stdout=output,
                                 stderr=subprocess.STDOUT, timeout=timeout,
                                 creationflags=NO_WINDOW)
        output.seek(0)
        return process.returncode, output.read().decode("utf-8", errors="replace")


def _inspect(python, backend, environment, timeout, *, private_environment=False, required_imports=()):
    arguments = [python, "-B", Path(__file__).resolve(), "--inspect", "--backend", backend]
    if private_environment:
        arguments.append("--private-environment")
    for name in required_imports:
        arguments.extend(("--require-import", name))
    started = time.monotonic()
    try:
        code, output = _capture(arguments, cwd=backend, env=environment, timeout=timeout)
    except subprocess.TimeoutExpired:
        # Never pass TimeoutExpired.output to diagnostics: it may contain the
        # private snapshot, including the complete effective environment.
        return {"ok": False, "dependencies_ok": False, "repairable": False, "checks": [], "missing": [],
                "code": "DEPENDENCY_INSPECTION_TIMEOUT", "timeout_s": timeout,
                "elapsed_s": round(time.monotonic() - started, 3),
                "error": f"Перевірка залежностей та драйвера БД не завершилася за {timeout} с. "
                         "Перевірте доступ до файлів вибраного Python і навантаження системи."}
    elapsed = round(time.monotonic() - started, 3)
    for line in reversed(output.splitlines()):
        try:
            result = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(result, dict) and "checks" in result:
            # Never return the private payload to a caller as part of a public
            # diagnostic receipt, even if an unexpected child includes it.
            resolved = result.pop("_effective_environment", None)
            # A late exception (including interpreter shutdown) can follow a
            # success line. Do not adopt any settings from a failed process.
            if code and result.get("ok"):
                return {"ok": False, "dependencies_ok": False, "repairable": False, "checks": [], "missing": [],
                        "code": "DEPENDENCY_PROBE_EXIT_FAILED", "probe_exit_code": code, "elapsed_s": elapsed,
                        "error": f"Процес перевірки залежностей завершився з кодом {code}. Налаштування не застосовано."}
            result.update(probe_exit_code=code, elapsed_s=elapsed, timeout_s=timeout)
            if private_environment and result.get("ok"):
                if not isinstance(resolved, dict) or not all(isinstance(key, str) and isinstance(value, str)
                                                             for key, value in resolved.items()):
                    return {"ok": False, "repairable": False, "checks": [], "missing": [],
                            "error": "Не отримано приватний знімок налаштувань backend."}
                environment.update(resolved)
            return result
    return {"ok": False, "repairable": False, "checks": [], "missing": [],
            "probe_exit_code": code, "error": "Не отримано результат перевірки Python backend."}


def ensure_runtime(python, backend, environment, *, state=None, log=None,
                   verify_timeout=35, install_timeout=300, progress=None, required_imports=()):
    """Verify, repair at most once, then verify in a fresh selected process.

    ``state`` belongs to the lifecycle controller; keeping it across START and
    RESTART prevents an unavailable installer repeatedly running after failure.
    The existing project installer is ``<selected python> -m pip install -r
    <backend>/requirements.txt``; no alternate venv/interpreter is selected.
    """
    # Import locally to avoid a module-level cycle with ControlRuntime.
    from .runtime import sanitize

    def safe(value):
        # pip supports a token-only index URL userinfo, without a colon. Never
        # depend on pip's own masking or the global log sanitizer for it.
        value = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^\s/@]+@", r"\1[REDACTED]@", str(value))
        return sanitize(value)

    state = state if state is not None else {}
    log = log or (lambda _message, *_args: None)
    def notify(code, message, status="RUNNING"):
        if progress:
            progress({"stage": "dependencies", "code": code, "message": message, "status": status})
    python, backend = Path(python).resolve(), Path(backend).resolve()
    if not python.is_file() or not (backend / "app/main.py").is_file():
        raise DependencyError("Не знайдено вибраний Python або встановлений backend.",
                              {"ok": False, "stage": "dependencies"})
    destination_environment = environment
    environment = dict(environment)
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    notify("DEPENDENCIES_VERIFY_RUNNING", "Перевіряємо імпорти backend і налаштований драйвер БД.")
    try:
        receipt = _inspect(python, backend, environment, verify_timeout, private_environment=True, required_imports=required_imports)
    except (OSError, subprocess.SubprocessError) as exc:
        receipt = {"ok": False, "repairable": False, "error": sanitize(exc)}
    receipt["repair_attempted"] = bool(state.get("repair_attempted"))
    if receipt.get("ok"):
        destination_environment.update(environment)
        state["configuration_file"] = receipt.get("configuration_file")
        state["settings_source"] = receipt.get("settings_source")
        log("Залежності backend і налаштований драйвер БД перевірено; інсталятор не потрібний.")
        notify("DEPENDENCIES_READY", "Залежності перевірено; інсталятор не потрібний.", "COMPLETE")
        return receipt
    if not receipt.get("repairable"):
        if receipt.get("code") in ("DEPENDENCY_INSPECTION_TIMEOUT", "DEPENDENCY_PROBE_EXIT_FAILED"):
            notify(receipt["code"], receipt["error"], "FAILED")
        compatibility = receipt.get("source_compatibility") or {}
        if compatibility and not compatibility.get("ok"):
            missing = ", ".join(compatibility.get("missing", []))
            cause = " Першопричина: " + sanitize(receipt["error"]) if receipt.get("error") else ""
            raise DependencyError("Залежності Python доступні, але встановлений backend має неповний або несумісний інтерфейс: "
                                  + missing + ". Відновлення pip не застосовується до файлів backend." + cause, receipt)
        cause = " Першопричина: " + safe(receipt["error"]) if receipt.get("error") else ""
        raise DependencyError("Не вдалося завантажити backend або налаштований драйвер БД. "
                              "Перевірте конфігурацію та журнал перевірки залежностей." + cause, receipt)
    if state.get("repair_attempted"):
        raise DependencyError("Попереднє автоматичне відновлення залежностей не завершилося успішно. "
                              "Причину збережено в журналі; повторний інсталятор не запущено.", receipt)
    requirements = backend / "requirements.txt"
    if not requirements.is_file():
        raise DependencyError("В установленому backend відсутній requirements.txt; "
                              "залежності автоматично не змінено.", receipt)
    state["repair_attempted"] = True
    receipt["repair_attempted"] = True
    missing = ", ".join(sorted(set(receipt.get("missing", []))))
    log("Відновлення відсутніх залежностей backend тим самим Python: " + sanitize(missing))
    notify("DEPENDENCIES_INSTALL_RUNNING", "Відновлюємо відсутні залежності встановленого backend.")
    try:
        code, output = _capture(
            [python, "-m", "pip", "--disable-pip-version-check", "--no-input",
             "install", "--progress-bar", "off", "-r", requirements],
            cwd=backend, env=environment, timeout=install_timeout)
        for line in output.splitlines():
            if line.strip():
                log("Інсталятор залежностей: " + safe(line))
        receipt["installer_exit_code"] = code
        if code:
            raise DependencyError("Інсталятор залежностей backend завершився з кодом "
                                  f"{code}. Див. журнал інсталятора.", receipt)
        notify("DEPENDENCIES_REVERIFY_RUNNING", "Повторно перевіряємо імпорти після інсталятора.")
        verified = _inspect(python, backend, environment, verify_timeout, private_environment=True, required_imports=required_imports)
        verified.update(repair_attempted=True, installer_exit_code=code)
        if not verified.get("ok"):
            raise DependencyError("Після інсталятора залежності backend або драйвер БД "
                                  "не пройшли повторну перевірку.", verified)
        destination_environment.update(environment)
        state["configuration_file"] = verified.get("configuration_file")
        state["settings_source"] = verified.get("settings_source")
        log("Залежності backend відновлено та перевірено свіжим процесом Python.")
        notify("DEPENDENCIES_READY", "Залежності відновлено та перевірено.", "COMPLETE")
        return verified
    except DependencyError:
        raise
    except (OSError, subprocess.SubprocessError) as exc:
        receipt["error"] = sanitize(exc)
        raise DependencyError("Відновлення залежностей backend не завершено: " + sanitize(exc), receipt) from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inspect", action="store_true", required=True)
    parser.add_argument("--backend", required=True, type=Path)
    parser.add_argument("--private-environment", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--require-import", action="append", default=[])
    arguments = parser.parse_args(argv)
    start_cpu = time.process_time()
    result = inspect_runtime(arguments.backend, private_environment=arguments.private_environment, required_imports=arguments.require_import)
    result.update(probe_pid=os.getpid(), inspection_cpu_s=round(time.process_time() - start_cpu, 3))
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
