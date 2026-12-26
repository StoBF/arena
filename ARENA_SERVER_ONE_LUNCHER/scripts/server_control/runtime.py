"""Thread-friendly operator services for the Arena desktop control center.

All public dictionaries are safe to display/export. Secrets never enter receipts,
URLs, command lines, or persisted logs. Lifecycle methods deliberately block and
must be called by a GUI worker, never the UI event thread.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .startup import StartupMixin

try:
    import psutil
except ImportError:
    psutil = None

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REQUIRED = ("uvicorn", "fastapi", "sqlalchemy", "asyncpg", "psycopg2", "alembic", "dotenv", "psutil")
UNKNOWN_METRICS = {name: None for name in (
    "online_players", "websocket_connections", "authenticated_sessions", "registered_accounts",
    "matchmaking_players", "planning_rooms", "running_battles", "active_workers",
    "queued_jobs", "running_jobs", "completed_jobs", "technical_cancellations")}


def sanitize(value: object, *, limit: int | None = 12000) -> str:
    """Extend existing app/demo JWT/query redaction to all displayed log lines."""
    message = str(value)
    # Keep no SQL parameters or private battle execution payloads. A whole-line
    # suppression is intentional because Python repr/JSON can span many fields.
    if re.search(r"(?i)(\[parameters:|private[_ -]?inputs?|execution[_ -]?input|worker[_ -]?input|authorization|set-cookie|cookie\s*[:=]|HTTP_TRACE.*body)", message):
        return "[REDACTED sensitive log content]"
    message = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^\s/@]+@", r"\1[REDACTED]@", message)
    message = re.sub(r"(?i)([?&](?:token|access_token|refresh_token|password|secret|api_key)=)[^&\s\"'<>\\#]+", r"\1[REDACTED]", message)
    message = re.sub(r"(?i)(\b(?:password|passwd|pwd|secret|jwt_secret_key|token|access_token|refresh_token|api_key|arena_control_token)\b[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;}]+)", r"\1[REDACTED]", message)
    message = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [REDACTED]", message)
    message = re.sub(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+(?![A-Za-z0-9_-])", "[REDACTED_JWT]", message)
    message = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", message)
    return message if limit is None else message[:limit]


def _run(arguments, *, cwd=None, timeout=20, env=None):
    return subprocess.run([str(item) for item in arguments], cwd=cwd, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        creationflags=NO_WINDOW)


def _json_output(output: str):
    for line in reversed(output.splitlines()):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    raise RuntimeError("Процес перевірки не повернув коректну відповідь JSON")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        # Never forward the private local monitor credential to a redirect URL.
        return None


def find_python(root: Path) -> Path:
    """Select the first existing environment; a broken selection never falls back."""
    from .installation import resolve_backend_python
    return resolve_backend_python(root)


class ControlRuntime(StartupMixin):
    def __init__(self, root: Path | str, profile="current"):
        self.root = Path(root).resolve()
        from .installation import resolve_backend
        self.backend_root = resolve_backend(self.root)
        self.directory = self.root / "artifacts/server-control-center/runtime"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.log_path = self.directory / "control-center.log"
        self.python: Path | None = None
        self.config: dict = {}
        self.status = "OFFLINE"
        self.error: str | None = None
        self._process: subprocess.Popen | None = None
        self._process_identity: tuple | None = None
        self._token: str | None = None
        self._started_at: float | None = None
        self._operation = threading.RLock()
        self._log_lock = threading.Lock()
        self._history = deque(maxlen=2500)
        self._log_id = 0
        self._last_preflight = None
        self._checks = {}
        self.startup_attempt = 0
        self._listener_cache = (0.0, [])
        self._process_samples = {}
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        self.profile = "current"
        self._demo_cluster_identity = None
        self.postgres_startup = None
        self.postgres_state = {"status": "UNKNOWN", "reason": "PostgreSQL ще не перевірено."}
        self.fastapi_state = {"status": "STOPPED", "reason": "Arena API не запущено цим вікном."}
        self._postgres_identity = None
        self._postgres_transport_identity = None
        self._postgres_transport_verified = False
        self._expected_stop = True
        self._init_startup()
        self.set_profile(profile)

    def set_profile(self, profile):
        if profile not in ("current", "existing-demo"):
            raise ValueError("Невідомий профіль сервера")
        if self.owned or self._demo_cluster_identity:
            raise RuntimeError("Спочатку зупиніть керований сервер і його demo PostgreSQL")
        self.profile = profile
        self.config = {}
        self.status, self.error = "OFFLINE", None
        self._last_preflight = None
        self._listener_cache = (0.0, [])
        self.postgres_state = {"status": "UNKNOWN", "reason": "PostgreSQL ще не перевірено."}
        self.fastapi_state = {"status": "STOPPED", "reason": "Arena API не запущено цим вікном."}
        self._postgres_identity = self._postgres_transport_identity = None
        self._postgres_transport_verified = False
        return {"profile": profile}

    def progress(self):
        """No I/O: safe for the GUI timer while a lifecycle worker is busy."""
        return {"status": self.status, "postgres_state": dict(self.postgres_state),
                "fastapi_state": dict(self.fastapi_state), "config": dict(self.config),
                "preparation_state": dict(self.preparation_state),
                "checks": self._current_checks(), "startup_attempt": self.startup_attempt,
                "owned": bool(self._peer or self._process is not None and self._process.returncode is None and self._process_identity)}

    def cancel_start(self):
        """Cancel only the pending first-start approval; no process is changed."""
        with self._operation:
            if self.status == "AWAITING_POSTGRES_APPROVAL":
                self.status, self.error = "OFFLINE", None
                self.postgres_state = {"status": "STOPPED", "reason": "Погодження запуску PostgreSQL скасовано оператором."}
                self.fastapi_state = {"status": "STOPPED", "reason": "Запуск скасовано до створення процесу API."}
            return dict(self.progress(), ok=True)

    def _environment(self):
        if self._startup_environment is not None:
            return self._startup_environment.copy()
        environment = os.environ.copy()
        if self.profile == "existing-demo":
            environment = existing_demo_environment(self.root, environment)
        return environment

    def _current_checks(self):
        from .probe import CHECK_NAMES, row
        names = (*CHECK_NAMES, *(name for name in self._checks if name not in CHECK_NAMES))
        return [json.loads(json.dumps(self._checks.get(name) or row(name, "unknown", "Перевірку ще не виконано.", required=name not in ("postgres_service", "port", "readiness", "backend_imports")), ensure_ascii=False)) for name in names]

    def _record_check(self, name, status, detail, *, required=True):
        from .probe import row
        self._checks = dict(self._checks, **{name: row(name, status, detail, required=required)})
        self._last_preflight = dict(self._last_preflight or {}, checks=self._current_checks(), startup_attempt=self.startup_attempt)

    def _record_dependency_receipt(self, receipt):
        if not isinstance(receipt, dict):
            return
        python_verified = bool(receipt.get("python") and receipt.get("version"))
        self._record_check("python", "ok" if python_verified else "error", {
            "executable": receipt.get("python", str(self.python)), "version": receipt.get("version"),
            **({} if python_verified else {"error": receipt.get("error") or "Вибраний Python не повернув перевірений результат."})})
        dependency_ok = receipt.get("dependencies_ok", receipt.get("ok"))
        self._record_check("dependencies", "ok" if dependency_ok else "error", receipt)
        compatibility = receipt.get("source_compatibility")
        if isinstance(compatibility, dict):
            self._record_check("source_compatibility", "ok" if compatibility.get("ok") else "error", compatibility)
        if receipt.get("configuration_file"):
            self._record_check("configuration", "ok", {key: receipt[key] for key in ("configuration_file", "settings_module", "config_sha256", "settings_signature", "settings_source") if key in receipt})
        elif receipt.get("code", "").startswith("BACKEND_CONFIGURATION") or receipt.get("code", "").startswith("BACKEND_SETTINGS"):
            self.preparation_state = dict(self.preparation_state, stage="configuration")
            self._record_check("configuration", "error", {"code": receipt["code"], "error": receipt.get("error") or "Несумісний інтерфейс конфігурації backend; дивіться перевірку коду."})

    def _start_existing_demo(self):
        if self.python is None:
            self.python = find_python(self.root)
        result = _run([self.python, self.root / "scripts/server_control/demo_profile.py", "start-existing", "--root", self.root],
                      cwd=self.root, timeout=100)
        data = _json_output(result.stdout)
        if not data.get("ok"):
            raise RuntimeError(data.get("error", "Не вдалося запустити існуючий demo PostgreSQL"))
        if data.get("started"):
            self._demo_cluster_identity = data["identity"]
        self._log("Явно вибрано існуючий ізольований DEMO профіль. Основну БД hero_manager не замінено.")

    def _stop_existing_demo(self):
        if not self._demo_cluster_identity:
            return True
        result = _run([self.python, self.root / "scripts/server_control/demo_profile.py", "stop-owned", "--root", self.root,
                       "--identity", json.dumps(self._demo_cluster_identity)], cwd=self.root, timeout=45)
        data = _json_output(result.stdout)
        if data.get("ok"):
            self._demo_cluster_identity = None
            self._log("Зупинено лише demo PostgreSQL, запущений цим вікном.")
            return True
        self._log(data.get("error", "Demo PostgreSQL ще працює"), "ERROR")
        return False

    def _log(self, message, level="INFO"):
        message = sanitize(message).rstrip()
        if not message:
            return
        if re.search(r"\b(?:ERROR|CRITICAL|Traceback)\b", message, re.I):
            level = "ERROR"
        elif re.search(r"\bWARN(?:ING)?\b", message, re.I):
            level = "WARNING"
        with self._log_lock:
            self._log_id += 1
            row = {"id": self._log_id, "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                   "level": level, "message": message}
            self._history.append(row)
            try:
                if self.log_path.exists() and self.log_path.stat().st_size > 4 * 1024 * 1024:
                    backup = self.log_path.with_suffix(".previous.log")
                    self.log_path.replace(backup)
                with self.log_path.open("a", encoding="utf-8") as stream:
                    stream.write(f"{row['time']} {level} {message}\n")
            except OSError:
                pass  # A locked export must never crash lifecycle management.

    def logs(self, after_id=0):
        with self._log_lock:
            return [dict(row) for row in self._history if row["id"] > after_id]

    def export_logs(self, destination):
        rows = self.logs()
        Path(destination).write_text("\n".join(f"{row['time']} {row['level']} {sanitize(row['message'])}" for row in rows) + "\n", encoding="utf-8")
        return str(destination)

    def _probe(self, full, *, include_database=True):
        if self.python is None:
            self.python = find_python(self.root)
        arguments = [self.python, "-B", self.root / "scripts/server_control/probe.py", "--root", self.root]
        if not full:
            arguments.append("--config-only")
        if not include_database:
            arguments.append("--skip-database")
        try:
            result = _run(arguments, cwd=self.backend_root, timeout=40, env=self._environment())
        except subprocess.TimeoutExpired as exc:
            stage = "діагностика backend" if full else "читання налаштувань backend"
            reason = sanitize(
                f"Етап «{stage}»: перевищено час очікування 40 с. "
                f"Вибраний Python: {self.python}; робочий каталог backend: {self.backend_root}. "
                "Перевірте запуск цього Python і читання конфігурації встановленого backend. "
                f"Журнал: {self.log_path}.")
            self._log(reason, "ERROR")
            for name, output in (("stdout", exc.stdout), ("stderr", exc.stderr)):
                if output:
                    if isinstance(output, bytes):
                        output = output.decode("utf-8", errors="replace")
                    self._log(f"Етап «{stage}», частковий {name}: {sanitize(output)}", "ERROR")
            if not full:
                # The last attempt may have paused for approval. A failed new
                # config read must not present that old gate as today's cause,
                # or claim to have freshly observed the PostgreSQL process.
                self._last_preflight = {"ok": False, "stage": "configuration",
                    "code": "BACKEND_CONFIGURATION_TIMEOUT", "checks": [{"name": "python", "status": "error",
                        "ok": False, "required": True, "detail": reason}]}
                if self.postgres_state.get("status") == "AWAITING_APPROVAL":
                    self.postgres_state = {"status": "UNKNOWN", "reason":
                        "Поточний стан PostgreSQL не перевірено: читання налаштувань backend не завершилося. "
                        "Попереднє очікування погодження не є результатом цієї спроби."}
            # Do not expose TimeoutExpired.cmd/output through an exception chain.
            raise RuntimeError(reason) from None
        try:
            data = _json_output(result.stdout)
        except RuntimeError as exc:
            raise RuntimeError(f"Скрипт перевірки не повернув JSON (код {result.returncode}). "
                               "Це не означає відсутності залежностей. " + sanitize(result.stderr)) from exc
        if data.get("config"):
            self.config = data["config"]
            self.config["profile"] = self.profile
            if self.profile == "existing-demo":
                self.config["config_file"] = "scripts/demo_owned.py (існуючий ізольований DEMO; секрети приватні)"
                self.config["execution_runtime"] = "scripts/demo_api.py durable execution + scheduling"
        for check in data.get("checks", []):
            if check.get("status") != "unknown":
                self._record_check(check["name"], check["status"], check.get("detail"), required=check.get("required", True))
        data["checks"] = self._current_checks()
        return data

    def discover(self):
        with self._operation:
            return self._discover_locked()

    def _discover_locked(self):
        data = self._probe(False)
        if not data.get("ok"):
            self._last_preflight = data
            self.error = self._blocking_diagnostic(data)["error"]
            self.status = "ERROR"
            self.fastapi_state = {"status": "STOPPED", "reason": self.error}
            self._log(self.error, "ERROR")
            self._log("Діагностика налаштувань: " + json.dumps(data, ensure_ascii=False))
            raise RuntimeError(self.error)
        self._log(f"Поточний backend: {self.backend_root}; Python: {self.python}; порт: {self.config['port']}.")
        obsolete = Path("D:/Games/Server")
        self.config["obsolete_copy_exists"] = obsolete.is_dir() and obsolete.resolve() != self.backend_root
        return dict(self.config)

    def listeners(self, force=False):
        now = time.monotonic()
        if not force and now - self._listener_cache[0] < 4:
            return list(self._listener_cache[1])
        rows = []
        if psutil and self.config:
            try:
                for connection in psutil.net_connections(kind="inet"):
                    if connection.status != psutil.CONN_LISTEN or connection.laddr.port != self.config["port"]:
                        continue
                    row = {"address": connection.laddr.ip, "port": connection.laddr.port,
                           "pid": connection.pid, "owned": connection.pid in self._owned_pids()}
                    try:
                        process = psutil.Process(connection.pid) if connection.pid else None
                        row["executable"] = process.exe() if process else None
                        row["cwd"] = process.cwd() if process else None
                        row["current_repository"] = Path(row["cwd"]).is_relative_to(self.root) if row["cwd"] else None
                    except (psutil.Error, OSError, ValueError):
                        row.update(executable=None, cwd=None, current_repository=None)
                    rows.append(row)
            except psutil.Error:
                pass
        self._listener_cache = now, rows
        return list(rows)

    def _owned_pids(self):
        if self._peer:
            return self._peer_pids()
        process = self._process
        if not process or process.poll() is not None:
            return set()
        if not psutil:
            return {process.pid}
        try:
            parent = psutil.Process(process.pid)
            if self._process_identity and (parent.pid, parent.create_time()) != self._process_identity:
                return set()
            return {parent.pid, *(child.pid for child in parent.children(recursive=True))}
        except psutil.Error:
            return set()

    @property
    def owned(self):
        return bool(self._owned_pids())

    def _port_free(self):
        host, port = self.config["host"], self.config["port"]
        try:
            for family, socktype, proto, _, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
                with socket.socket(family, socktype, proto) as probe:
                    if os.name == "nt":
                        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    probe.bind(address)
            return True
        except OSError:
            return False

    def preflight(self, *, include_database=True):
        from .probe import complete, row
        try:
            data = self._probe(True, include_database=include_database)
        except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
            data = complete({"ok": False, "checks": [row("python", "error", sanitize(exc))]})
        checks = {check["name"]: check for check in data.get("checks", [])}
        if self.config:
            available = self._port_free()
            owned = self.owned
            checks["port"] = row("port", "ok" if available or owned else "error",
                f"{self.config['host']}:{self.config['port']}: " + ("порт вільний" if available else
                "порт керованого Arena API" if owned else "порт зайнято; чужим процесом не керуємо"))
            health = self._request("/health/ready", timeout=1.2)
            checks["readiness_route"] = self.readiness_route_check(health)
            checks["readiness"] = self.readiness_check(health)
        for check in checks.values():
            if check.get("status") != "unknown" or check["name"] in ("port", "readiness_route", "readiness"):
                self._record_check(check["name"], check["status"], check.get("detail"), required=check.get("required", True))
        data["checks"] = self._current_checks()
        data = complete(data)
        self._last_preflight = data
        for check in data.get("checks", []):
            self._log(f"{check['name']} [{check['status']}]: {json.dumps(check['detail'], ensure_ascii=False)}",
                      "ERROR" if check["status"] == "error" else "INFO")
        return data

    @staticmethod
    def readiness_route_check(health):
        """Judge real GET dispatch, never a flattened route table or an OpenAPI listing."""
        from .probe import row
        http = health.get("status_code")
        status = "unknown"
        message = "GET /health/ready: ще немає відповіді API."
        body = health.get("data")
        if http == 200 or (http == 503 and isinstance(body, dict)
                           and body.get("code") == "NOT_READY" and body.get("ready") is False):
            status = "ok"
            message = f"GET /health/ready → HTTP {http}. Готовність перевіряється окремо."
        elif http == 503:
            message = "HTTP 503 без відповіді NOT_READY від Arena; маршрут ще не підтверджено."
        elif http is not None:
            if http == 404:
                reason = "маршрут не знайдено; перевірте підключення роутера health і префікс"
            elif http == 405:
                reason = "метод GET не дозволено"
            elif 300 <= http < 400:
                reason = "перенаправлення не підтверджує точний маршрут"
            else:
                reason = "перевірте доступ і журнал API"
            status = "error"
            message = f"GET /health/ready → HTTP {http}: {reason}."
        return row("readiness_route", status, message, required=False)

    def _observe_readiness(self, timeout):
        # A single, non-redirected GET serves both checks, on START and reuse.
        health = self._request("/health/ready", timeout=timeout)
        route = self.readiness_route_check(health)
        ready = self.readiness_check(health)
        for check in (route, ready):
            self._record_check(check["name"], check["status"], check["detail"], required=False)
        return health, ready["ok"]

    @staticmethod
    def readiness_check(health):
        from .probe import row
        body = health.get("data") if isinstance(health.get("data"), dict) else {}
        checks = body.get("checks")
        required = {"database", "schema", "redis", "combat_v2_authority", "startup"}
        ready = (health.get("ok") is True and health.get("status_code") == 200
                 and body.get("status") == "ready" and body.get("ready") is True
                 and body.get("code") == "READY"
                 and isinstance(checks, dict) and required.issubset(checks)
                 and all(isinstance(item, dict) and item.get("ok") is True
                         and isinstance(item.get("code"), str) and item["code"].strip()
                         for item in checks.values()))
        status = "ok" if ready else "error" if health.get("status_code") is not None else "unknown"
        return row("readiness", status, health, required=False,
                   action="FastAPI готовий." if ready else "Готовність буде підтверджено реальним /health/ready після запуску.")

    @staticmethod
    def readiness_failure(health):
        """Explain the backend's failed readiness stage without guessing SQL."""
        route = ControlRuntime.readiness_route_check(health)
        if route["status"] == "error":
            return route["detail"]
        body = health.get("data") if isinstance(health.get("data"), dict) else {}
        checks = body.get("checks") if isinstance(body.get("checks"), dict) else {}
        labels = {
            "database": "API не може використати налаштовану БД. Перевірте ім'я БД, облікові дані та pg_hba.conf; відкрийте діагностику БД.",
            "schema": "API повідомляє про несумісну схему БД після підготовки. Запуск зупинено; перевірте першу помилку підготовки та її backup у журналі.",
            "redis": "API не підключився до налаштованого Redis. Перевірте REDIS_URL і службу Redis.",
            "startup": "Ініціалізація API не завершилася. Перегляньте першу помилку STARTUP у журналі.",
        }
        for name in (*labels, *(key for key in checks if key not in labels)):
            check = checks.get(name)
            if isinstance(check, dict) and check.get("ok") is False:
                return labels.get(name, "Перевірка API не пройшла: " + name) + " Код: " + sanitize(check.get("code", name))
        if health.get("status_code") is not None and 200 <= health["status_code"] < 300:
            if ControlRuntime.readiness_check(health)["ok"]:
                return "FastAPI підтвердив готовність."
            return ("Відповідь /health/ready не підтвердила контракт готовності: потрібні HTTP 200, "
                    "status=ready, ready=true, code=READY та всі обов’язкові checks з ok=true. "
                    "Перевірте вибраний backend і журнал запуску.")
        if health.get("status_code") == 503:
            return "GET /health/ready відповідає (HTTP 503), але API ще не готовий."
        return "API ще не підтвердив /health/ready. Перевірте журнал запуску."

    def _ready_listener_owned(self, *, force=False):
        """All listeners which can serve the checked address must be ours."""
        host = urllib.parse.urlsplit(self.config["base_url"]).hostname
        addresses = {host}
        if host == "localhost":
            addresses.update(("127.0.0.1", "::1"))
        else:
            try:
                ipaddress.ip_address(host)
            except ValueError:
                try:
                    addresses.update(row[4][0] for row in socket.getaddrinfo(host, self.config["port"], type=socket.SOCK_STREAM))
                except OSError:
                    return False
        relevant = [row for row in self.listeners(force=force)
                    if row.get("address") in addresses | {"0.0.0.0", "::"}]
        return bool(relevant) and all(row.get("owned") for row in relevant)

    def _request(self, path, *, token=False, timeout=2):
        if not self.config:
            return {"ok": False, "error": "Конфігурацію ще не прочитано", "status_code": None, "latency_ms": None}
        headers = {}
        if token and self._token:
            headers["Authorization"] = "Bearer " + self._token
        # The private monitor route only accepts actual loopback peers. A server
        # explicitly bound to a LAN IP remains health-monitored without secrets.
        base_url = self.config["base_url"]
        if token:
            if self.config["host"] not in ("0.0.0.0", "127.0.0.1", "localhost", "::", "::1"):
                return {"ok": False, "error": "Приватний моніторинг вимагає loopback listener"}
            base_url = f"http://127.0.0.1:{self.config['port']}" if self.config["host"] != "::1" else f"http://[::1]:{self.config['port']}"
        started = time.monotonic()
        try:
            request = urllib.request.Request(base_url + path, headers=headers)
            try:
                response = self._http.open(request, timeout=timeout)
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                body = response.read(1024 * 256)
                try:
                    data = json.loads(body)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    data = None
                return {"ok": 200 <= response.status < 300, "status_code": response.status,
                        "latency_ms": round((time.monotonic() - started) * 1000, 1), "data": data}
        except (OSError, ValueError, urllib.error.URLError) as exc:
            return {"ok": False, "status_code": None, "latency_ms": None, "error": sanitize(exc)}

    def _read_output(self, process):
        try:
            for line in iter(process.stdout.readline, ""):
                self._log(line)
        finally:
            process.stdout.close()

    @staticmethod
    def _blocking_diagnostic(result):
        """Report the actual failed gate, not deferred downstream SQL checks."""
        labels = {"python": "Середовище Python", "dependencies": "Залежності Python",
                  "configuration": "Адреси сервера", "port": "Порт Arena API", "database_tcp": "TCP до PostgreSQL",
                  "database_authentication": "Вхід до PostgreSQL", "database_existence": "Вибрана база даних"}
        candidates = [check for check in result.get("checks", []) if check.get("required") and check.get("ok") is not True]
        failed = [check for check in candidates if check.get("ok") is False]
        selected = failed or candidates
        if not selected:
            return {"error": "Запуск заблоковано: обов'язкові перевірки не завершено.", "action": None, "check": None}
        priority = list(labels)
        check = min(selected, key=lambda item: priority.index(item["name"]) if item["name"] in priority else len(priority))
        detail = check.get("detail", "Перевірку не завершено.")
        if isinstance(detail, dict):
            detail = detail.get("error") or detail.get("reason") or json.dumps(detail, ensure_ascii=False)
        action = check.get("action")
        error = labels.get(check["name"], check["name"]) + ": " + sanitize(detail)
        if action:
            error += "\n" + sanitize(action)
        return {"error": error, "action": action, "check": check["name"]}

    def _start_blocked(self, result, reason=None):
        result = dict(result, checks=self._current_checks())
        failure = self._blocking_diagnostic(result)
        self.error = sanitize(reason) if reason else failure["error"]
        self.status = "ERROR"
        self.fastapi_state = {"status": "STOPPED", "reason": self.error}
        self._last_preflight = result
        self._log(self.error, "ERROR")
        self._stop_existing_demo()
        return dict(self.progress(), ok=False, error=self.error, preflight=result,
                    config=dict(self.config), postgres_diagnostics=result.get("postgres_diagnostics"),
                    blocking_check=failure["check"] if not reason else None,
                    action=failure["action"] if not reason else None)

    @staticmethod
    def _known_postgres_identity(current):
        keys = ("pid", "created", "executable", "data_directory", "port")
        return bool(isinstance(current, dict) and all(current.get(key) is not None for key in keys)
            and isinstance(current["pid"], int) and current["pid"] > 0
            and isinstance(current["created"], (int, float)) and current["created"] > 0
            and isinstance(current["port"], int) and 1 <= current["port"] <= 65535
            and isinstance(current["executable"], str) and current["executable"]
            and isinstance(current["data_directory"], str) and current["data_directory"])

    @staticmethod
    def _same_starting_cluster(observation, identity):
        """Only a positively identified process with no listener may be awaited.

        UNKNOWN also covers denied access, changed identities and unidentified
        listeners. Those cases cannot authorize either waiting as this cluster
        or a second pg_ctl attempt.
        """
        current = observation.get("identity")
        keys = ("pid", "created", "executable", "data_directory", "port")
        return bool(observation.get("status") == "UNKNOWN"
            and observation.get("listeners") == [] and isinstance(identity, dict)
            and ControlRuntime._known_postgres_identity(current)
            and all(current[key] == identity.get(key) for key in keys))

    @staticmethod
    def _verified_running_cluster(observation):
        current = observation.get("identity")
        listeners = observation.get("listeners")
        return bool(observation.get("status") == "RUNNING" and observation.get("ok") is True
            and ControlRuntime._known_postgres_identity(current)
            and isinstance(listeners, list) and listeners
            and all(isinstance(row, dict) and row.get("pid") == current["pid"] for row in listeners))

    def _wait_postgres_usable(self, *, timeout=30):
        """Separate TCP and protocol acceptance, without SQL/source checks."""
        from .probe import postgres_acceptance, tcp_connectivity
        from .postgres import observe
        database = self.config.get("database", {})
        if database.get("kind") != "postgresql":
            return {"ok": True, "status": "NOT_APPLICABLE"}
        host, port = database.get("host") or "localhost", database.get("port") or 5432
        # The explicit demo adapter already verifies its own isolated cluster;
        # it must never be confused with the main installation's PostgreSQL.
        local = self.profile == "current" and host in ("localhost", "127.0.0.1", "::1")
        deadline = time.monotonic() + timeout
        last = {"ok": False, "host": host, "port": port, "addresses": []}
        while time.monotonic() < deadline:
            if local:
                observation = observe(self.root, self.config, identity=self._postgres_identity)
                if observation.get("status") != "RUNNING":
                    self._postgres_transport_verified = False
                    if self._same_starting_cluster(observation, self._postgres_identity):
                        self.postgres_state = {"status": "STARTING", "identity": self._postgres_identity,
                            "tcp_open": False, "accepting": False, "database_connected": None,
                            "reason": "Точний процес PostgreSQL ще не відкрив порт. Очікуємо його в межах поточного START; другий процес не запускається."}
                        time.sleep(.25)
                        continue
                    raise RuntimeError("PostgreSQL не підтверджено перед API: " + observation.get("reason", observation.get("status", "UNKNOWN")))
                self._postgres_identity = observation["identity"]
            last = tcp_connectivity(host, int(port))
            if last["ok"]:
                acceptance = postgres_acceptance(host, int(port), timeout=min(1.5, max(.05, deadline - time.monotonic())))
                last["postgresql"] = acceptance
                if not acceptance["ok"]:
                    self.postgres_state = {"status": "STARTING", "tcp_open": True,
                        "accepting": False, "database_connected": None,
                        "reason": "Порт відкритий, але PostgreSQL ще не приймає з'єднання: " + json.dumps(acceptance, ensure_ascii=False)}
                    if acceptance["stage"] == "not_postgresql":
                        raise RuntimeError("На порту БД не підтверджено PostgreSQL. Перевірте DATABASE_URL і власника порту; сторонню службу залишено без змін.")
                    time.sleep(.25)
                    continue
                if local:
                    fresh = observe(self.root, self.config, identity=self._postgres_identity)
                    if fresh.get("status") != "RUNNING" or fresh.get("identity") != self._postgres_identity:
                        self._postgres_transport_verified = False
                        raise RuntimeError("PostgreSQL змінився під час перевірки TCP; API не запускався. " + fresh.get("reason", ""))
                self._postgres_transport_verified = True
                self._postgres_transport_identity = dict(self._postgres_identity) if self._postgres_identity else None
                self.postgres_state = {"status": "READY", "identity": self._postgres_identity,
                    "tcp_open": True, "accepting": True, "database_connected": None,
                    "reason": "Порт відкритий; PostgreSQL приймає запити з'єднання. Доступ API до налаштованої БД ще має підтвердити /health/ready."}
                self._record_check("postgres_service", "ok", self.postgres_state, required=False)
                self._record_check("database_tcp", "ok", last)
                return last
            time.sleep(.25)
        self._postgres_transport_verified = False
        raise RuntimeError("PostgreSQL не підтвердив готовність за відведений час. Перевірте журнал PostgreSQL та адресу/порт БД: " + json.dumps(last, ensure_ascii=False))

    def _start_impl(self):
        with self._operation:
            launched = False
            self.status, self.error = "STARTING", None
            self._expected_stop = True  # A new attempt acknowledges any prior exited child.
            self.fastapi_state = {"status": "STOPPED", "reason": "Читаємо адресу запуску поточного сервера."}
            try:
                if self.profile == "existing-demo":
                    self._start_existing_demo()
                self.discover()
                self._freeze_configuration()
                self._check_cancel()
                self._check_backend_imports()
                result = {"ok": True, "config": dict(self.config), "checks": self._current_checks()}
                self._last_preflight = result
                managed = self._attach_registered()
                if not managed and not self._port_free():
                    self._record_check("port", "error", "Порт Arena API зайнятий стороннім процесом.", required=False)
                    return self._start_blocked(result, "Порт Arena API зайнятий; сторонній процес не змінюється.")
                self._record_check("port", "ok", "Порт належить точному керованому API." if managed else "Налаштований порт доступний для API.", required=False)
                if self.profile == "current" and self.config.get("database", {}).get("kind") == "postgresql":
                    from .postgres import start_existing
                    self._preparation_progress({"status": "RUNNING", "stage": "postgres_recovery", "message": "Перевіряємо власника та очікуємо готовність PostgreSQL."})
                    self.postgres_state = {"status": "STARTING", "reason": "Перевіряємо точний екземпляр PostgreSQL та погодження його запуску."}
                    try:
                        self.postgres_startup = start_existing(self.root, self.config, self.directory)
                    except Exception as exc:
                        self.postgres_startup = {"attempted": False, "started": False, "status": "BLOCKED", "reason": sanitize(exc)}
                    self._log(self.postgres_startup.get("reason", "Перевірено існуючий PostgreSQL"))
                    result["postgres_startup"] = self.postgres_startup
                    diagnosis = self.postgres_startup.get("postgres_diagnostics")
                    if diagnosis:
                        result["postgres_diagnostics"] = diagnosis
                    phase, reason = self.postgres_startup.get("status"), self.postgres_startup.get("reason", "")
                    if phase == "AWAITING_POSTGRES_APPROVAL":
                        self.status = "AWAITING_POSTGRES_APPROVAL"
                        self.postgres_state = {"status": "AWAITING_APPROVAL", "reason": reason}
                        self.fastapi_state = {"status": "STOPPED", "reason": "API очікує погодження конкретного наявного PostgreSQL."}
                        return dict(self.progress(), ok=False, preflight=result, config=dict(self.config),
                                    postgres_diagnostics=diagnosis, message=reason)
                    observation = self.postgres_startup.get("observation") or {}
                    waiting_existing = (phase == "BLOCKED" and isinstance(diagnosis, dict)
                        and diagnosis.get("configured_cluster", {}).get("valid") is True
                        and (self._same_starting_cluster(observation, observation.get("identity"))
                             or self._verified_running_cluster(observation)))
                    if phase not in ("RUNNING", "STARTED", "NOT_LOCAL") and not waiting_existing:
                        self._record_check("postgres_service", "error", self.postgres_startup, required=False)
                        self.postgres_state = {"status": "ERROR", "reason": reason}
                        self._postgres_transport_verified = False
                        return self._start_blocked(result, reason)
                    self._postgres_identity = observation["identity"] if waiting_existing else self.postgres_startup.get("identity")
                    self.postgres_state = {"status": "STARTING" if waiting_existing and observation["status"] == "UNKNOWN" else "RUNNING" if phase != "NOT_LOCAL" else "UNKNOWN",
                                           "reason": reason, "identity": self._postgres_identity}
                    self._wait_postgres_usable()
                    if waiting_existing:
                        self.postgres_startup = dict(self.postgres_startup, status="RUNNING", ok=True,
                            identity=self._postgres_identity, resumed_existing_start=True, launch_attempt_reason=reason,
                            reason="Точний процес PostgreSQL завершив запуск у межах поточного START; повторний pg_ctl не викликався.")
                        result["postgres_startup"] = self.postgres_startup
                elif self.config.get("database", {}).get("kind") == "postgresql":
                    self._wait_postgres_usable()
                self._check_cancel()
                if managed:
                    plan = self._prepare_database(plan_only=True)
                    _, ready = self._observe_readiness(timeout=2)
                    if not plan.get("needs_upgrade") and ready and self._ready_listener_owned(force=True):
                        self._check_cancel()
                        self.status = "ONLINE"
                        self.fastapi_state = {"status": "READY", "reason": "Той самий керований API готовий; SQL і поточну схему перевірено. Повторний процес не створювався."}
                        return dict(self.progress(), ok=True, reused=True, preparation=plan)
                    if not self._stop_owned():
                        raise RuntimeError("Керований API ще завершується; міграції не починалися. Повторіть START після завершення.")
                self._prepare_database()
                self._check_cancel()
                self._check_configuration()
                if not self._port_free():
                    raise RuntimeError("Порт API зайнято після підготовки БД. Другий API не запускався; перевірте власника порту.")
                self.fastapi_state = {"status": "STARTING", "reason": "БД підготовлена. Запускаємо FastAPI; очікуємо справжній /health/ready."}
                self._preparation_progress({"status": "RUNNING", "stage": "api", "message": self.fastapi_state["reason"]})
                environment = self._environment()
                if self.profile == "existing-demo":
                    from uuid import uuid4
                    stage = self.root / "artifacts/playable-client-sponsorship/demo-runtime/runs" / ("control-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:6])
                    stage.mkdir(parents=True, exist_ok=False)
                    environment["ARENA_DEMO_API_STAGE"] = str(stage)
                    environment["ARENA_CONTROL_PROFILE"] = "existing-demo"
                self._token = secrets.token_urlsafe(48)
                self._stop_file = self._registry_path.parent / ("stop-" + secrets.token_hex(16))
                self._stop_file.parent.mkdir(parents=True, exist_ok=True)
                environment.update(ARENA_CONTROL_MANAGED="true", ARENA_CONTROL_TOKEN=self._token,
                    ARENA_CONTROL_BACKEND_ROOT=str(self.backend_root),
                    ARENA_CONTROL_STOP_FILE=str(self._stop_file),
                    RUN_ALEMBIC_ON_STARTUP="false", HTTP_TRACE_BODIES="false", PYTHONUNBUFFERED="1",
                    PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
                self._process_identity = None
                self._check_cancel()
                self._process = subprocess.Popen([str(self.python), str(self.root / "scripts/server_control/runner.py")],
                    cwd=self.backend_root, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=NO_WINDOW)
                launched = True
                self._expected_stop = False
                process = self._process
                self._started_at = time.monotonic()
                # Drain this child's output even if process-metadata inspection
                # fails, so graceful EOF shutdown cannot block on a full pipe.
                threading.Thread(target=self._read_output, args=(process,), name="arena-log-reader", daemon=True).start()
                try:
                    self._process_identity = (process.pid, psutil.Process(process.pid).create_time()) if psutil else None
                except Exception:
                    # This private pipe belongs to the Popen object just created.
                    # EOF asks our runner to shut down without guessing PID
                    # ownership or signalling any process when metadata fails.
                    try:
                        if process.stdin:
                            process.stdin.close()
                    except OSError as pipe_error:
                        self._log("Не вдалося закрити приватний stdin runner: " + sanitize(pipe_error), "WARNING")
                    try:
                        process.wait(timeout=35)
                    except subprocess.TimeoutExpired:
                        self._log("Після EOF власний runner ще завершується; примусове припинення не застосовано.", "WARNING")
                    raise
                self._register_api()
                self._log(f"Запущено поточний app.main:app; PID {process.pid}. Очікування /health/ready.")
                self._preparation_progress({"stage": "readiness", "message": "Перевіряємо /health/ready та фонові задачі."})
                deadline = time.monotonic() + 70
                last = None
                while time.monotonic() < deadline:
                    self._check_cancel()
                    if process.poll() is not None:
                        raise RuntimeError(f"Сервер завершив запуск із кодом {process.returncode}; перегляньте журнал.")
                    last, ready = self._observe_readiness(timeout=1)
                    self.fastapi_state["reason"] = self.readiness_failure(last)
                    http = last.get("status_code")
                    if http is not None and 200 <= http < 500 and not ready and http != 429:
                        code = "READINESS_ROUTE_FAILED" if http != 200 else "READINESS_CONTRACT_FAILED"
                        self._preparation_progress({"stage": "readiness", "status": "FAILED",
                            "code": code, "message": self.fastapi_state["reason"]})
                        raise RuntimeError(self.fastapi_state["reason"] + f" Журнал: {self.log_path}")
                    body = last.get("data")
                    checks = body.get("checks") if isinstance(body, dict) else None
                    if not isinstance(checks, dict):
                        checks = {}
                    terminal = any(isinstance(checks.get(name), dict) and checks[name].get("ok") is False
                                   for name in ("database", "schema", "redis", "combat_v2_authority"))
                    if terminal:
                        raise RuntimeError(self.readiness_failure(last) + f" Журнал: {self.log_path}")
                    startup = checks.get("startup") or {}
                    if isinstance(startup, dict) and startup.get("code") == "BACKGROUND_TASKS_NOT_READY":
                        monitor = self._request("/control-center/status", token=True, timeout=1)
                        details = (monitor.get("data") or {}).get("startup") or {}
                        startup_checks = details.get("checks") or {}
                        task_states = details.get("tasks") or {}
                        # A worker awaiting its first heartbeat is transient;
                        # failed lifespan or a completed required task is not.
                        if monitor.get("ok") and (startup_checks.get("startup_failure")
                                or startup_checks.get("background_tasks") is False
                                or any(row.get("done") for row in task_states.values())):
                            raise RuntimeError("Фонова задача завершилася або lifespan відмовив у запуску. "
                                               f"Код BACKGROUND_TASKS_NOT_READY. Журнал: {self.log_path}")
                    if ready:
                        # The optional private monitor can identify our child.
                        # Otherwise prove the ready listener belongs to this
                        # exact Popen process tree, for every bind address.
                        control = self._request("/control-center/status", token=True)
                        identity = (control.get("data") or {}).get("identity", {})
                        identity_ok = (control.get("ok") and identity.get("pid") in self._owned_pids()
                            and identity.get("backend_root")
                            and Path(identity["backend_root"]).resolve() == self.backend_root.resolve())
                        if identity_ok:
                            self.status = "ONLINE"
                            self._preparation_progress({"status": "COMPLETE", "stage": "ready", "message": "Підготовку та готовність API підтверджено."})
                            self.fastapi_state = {"status": "READY", "reason": "Готовність і належність процесу FastAPI підтверджено.", "pid": identity["pid"]}
                            self._log("Сервер готовий. Перевірено поточний репозиторій та належність процесу.")
                            return dict(self.progress(), ok=True, pid=identity["pid"], config=dict(self.config))
                        if self._ready_listener_owned(force=True):
                            self.status = "ONLINE"
                            self._preparation_progress({"status": "COMPLETE", "stage": "ready", "message": "Підготовку та готовність API підтверджено."})
                            self.fastapi_state = {"status": "READY", "reason": "Готовність та власний listener FastAPI підтверджено.", "pid": process.pid}
                            return dict(self.progress(), ok=True, pid=process.pid, config=dict(self.config))
                    time.sleep(.35)
                raise RuntimeError("Сервер не став готовим за 70 с. " + self.readiness_failure(last or {}) + " " + json.dumps(last, ensure_ascii=False))
            except Exception as exc:
                from .lifecycle import StartupCancelled
                self.error = sanitize(exc)
                self._log(self.error, "ERROR")
                if launched and self.owned:
                    self._stop_owned(timeout=40)
                if not self.owned:
                    self._stop_existing_demo()
                cancelled = isinstance(exc, StartupCancelled)
                self.status = "OFFLINE" if cancelled else "ERROR"
                self.fastapi_state = {"status": "STOPPED" if cancelled else "ERROR", "reason": self.error}
                if cancelled:
                    self.preparation_state = dict(self.preparation_state, status="CANCELLED", message=self.error)
                else:
                    self.preparation_state = dict(self.preparation_state, status="FAILED", message=self.error)
                return dict(self.progress(), ok=False, error=self.error, preflight=self._last_preflight, config=dict(self.config))

    def _stop_owned(self, timeout=45):
        if self._peer:
            return self._stop_peer(timeout)
        process = self._process
        if not process or process.poll() is not None:
            return True
        if not self.owned:
            self._log("Належність процесу не підтверджено; зупинку скасовано.", "ERROR")
            return False
        self._expected_stop = True
        try:
            process.stdin.write("stop\n")
            process.stdin.flush()
        except (OSError, ValueError):
            pass
        try:
            process.wait(timeout=timeout)
            return True
        except subprocess.TimeoutExpired:
            self._log("Коректне завершення ще триває. Примусове припинення не застосовано; повторіть STOP.", "WARNING")
            return False

    def stop(self, _restart=False):
        if not _restart:
            self.request_stop()
        with self._operation:
            if not self.owned:
                database_stopped = self._stop_existing_demo()
                self.status = "OFFLINE"
                self._expected_stop = True
                self.fastapi_state = {"status": "STOPPED", "reason": "Немає керованого процесу API; PostgreSQL та сторонні API не змінено."}
                return dict(self.progress(), ok=database_stopped, message=self.fastapi_state["reason"])
            self.status = "STOPPING"
            self.fastapi_state = {"status": "STOPPING", "reason": "Очікуємо коректний ASGI shutdown власного процесу."}
            self._log("Надіслано коректний ASGI shutdown керованому процесу.")
            if not self._stop_owned():
                self.status = "ERROR"
                self.error = "Сервер ще завершується; процес залишено під керуванням."
                self.fastapi_state = {"status": "ERROR", "reason": self.error}
                return dict(self.progress(), ok=False, error=self.error)
            if self._process and self._process.stdin:
                self._process.stdin.close()
            self.status, self.error, self._token = "OFFLINE", None, None
            self.fastapi_state = {"status": "STOPPED", "reason": "Arena API зупинено. Основний PostgreSQL продовжує працювати."}
            database_stopped = self._stop_existing_demo()
            self._listener_cache = (0, [])
            self._log("Сервер зупинено; сторонні процеси не зачеплено.")
            return dict(self.progress(), ok=database_stopped)

    def restart(self, _ticket=None):
        from .lifecycle import generation
        ticket = generation(self.directory) if _ticket is None else _ticket
        with self._operation:
            if not self.owned:
                return {"ok": False, "error": "Перезапуск доступний лише для сервера, запущеного цим вікном."}
            stopped = self.stop(_restart=True)
            return self.start(_ticket=ticket) if stopped["ok"] else stopped

    def _observe_postgres(self):
        """Refresh liveness without opening SQL or enumerating other clusters."""
        if self.config.get("database", {}).get("kind") != "postgresql":
            self.postgres_state = {"status": "UNKNOWN", "reason": "PostgreSQL не вибрано у поточній конфігурації."}
            return dict(self.postgres_state)
        if self.profile == "existing-demo":
            from .probe import tcp_connectivity
            database = self.config["database"]
            tcp = tcp_connectivity(database.get("host") or "localhost", database.get("port") or 5432)
            accepted = bool(tcp.get("ok") and self._postgres_transport_verified)
            self.postgres_state = {"status": "READY" if accepted else "RUNNING" if tcp.get("ok") else "ERROR",
                "tcp_open": bool(tcp.get("ok")), "accepting": True if accepted else None,
                "reason": "Ізольований demo PostgreSQL: TCP доступний; протокол підтверджено при START." if accepted else "Ізольований demo PostgreSQL: підтверджено лише TCP." if tcp.get("ok") else "Ізольований demo PostgreSQL: TCP недоступний."}
            return dict(self.postgres_state)
        if self.status == "STARTING" and self.postgres_state.get("status") == "STARTING":
            return dict(self.postgres_state)
        from .postgres import observe
        try:
            observed = observe(self.root, self.config, identity=self._postgres_identity)
        except Exception as exc:
            observed = {"status": "UNKNOWN", "reason": sanitize(exc)}
        status = observed.get("status", "UNKNOWN")
        identity = observed.get("identity")
        if status == "RUNNING":
            verified = self._postgres_transport_verified and identity is not None and identity == self._postgres_transport_identity
            self._postgres_identity = identity
            self.postgres_state = dict(observed, status="READY" if verified else "RUNNING")
            self.postgres_state.update(tcp_open=True, accepting=True if verified else None)
            if verified:
                self.postgres_state["reason"] = "Той самий PostgreSQL працює та має свій listener; TCP і протокол PostgreSQL підтверджено при START."
            elif self._postgres_transport_identity != identity:
                self._postgres_transport_verified = False
        elif status == "NOT_LOCAL":
            from .probe import tcp_connectivity
            database = self.config["database"]
            tcp = tcp_connectivity(database.get("host"), database.get("port") or 5432)
            accepted = bool(tcp.get("ok") and self._postgres_transport_verified)
            self.postgres_state = {"status": "READY" if accepted else "RUNNING" if tcp.get("ok") else "ERROR",
                                  "tcp_open": bool(tcp.get("ok")), "accepting": True if accepted else None,
                                  "reason": "Віддалений PostgreSQL: TCP і протокол підтверджено при START." if accepted else "Віддалений PostgreSQL: підтверджено лише TCP." if tcp.get("ok") else "Віддалений PostgreSQL: TCP недоступний."}
        elif status == "STOPPED" and self.status == "AWAITING_POSTGRES_APPROVAL":
            self.postgres_state = dict(observed, status="AWAITING_APPROVAL", reason="Існуючий PostgreSQL зупинено; очікуємо погодження оператора.")
            self._postgres_transport_verified = False
        else:
            self.postgres_state = dict(observed)
            self._postgres_transport_verified = False
        return dict(self.postgres_state)

    def snapshot(self):
        if not self.config:
            self.discover()
        owned = self.owned
        health, ready = self._observe_readiness(timeout=1.2)
        control = self._request("/control-center/status", token=True, timeout=1.5) if owned else {}
        data = control.get("data") if control.get("ok") and isinstance(control.get("data"), dict) else {}
        identity = data.get("identity", {})
        identity_ok = bool(identity and identity.get("pid") in self._owned_pids()
                           and Path(identity.get("backend_root", "")).resolve() == self.backend_root.resolve())
        if not identity_ok:
            data = {}
            identity = {}
        metrics = dict(UNKNOWN_METRICS)
        metrics.update(data.get("metrics", {}))
        system = {"cpu_percent": None, "ram_percent": None, "process_cpu_percent": None,
                  "process_ram_mb": None, "uptime_seconds": data.get("uptime_seconds")}
        if psutil:
            system.update(cpu_percent=psutil.cpu_percent(interval=None), ram_percent=psutil.virtual_memory().percent)
            if owned:
                cpu, ram = 0.0, 0
                measured = False
                for pid in self._owned_pids():
                    try:
                        process = self._process_samples.setdefault(pid, psutil.Process(pid))
                        cpu += process.cpu_percent(None)
                        ram += process.memory_info().rss
                        measured = True
                    except psutil.Error:
                        self._process_samples.pop(pid, None)
                if measured:
                    system.update(process_cpu_percent=round(cpu, 1), process_ram_mb=round(ram / 1048576, 1))
                if system["uptime_seconds"] is None and self._started_at:
                    system["uptime_seconds"] = round(time.monotonic() - self._started_at, 1)
        if self.status not in ("STARTING", "STOPPING", "AWAITING_POSTGRES_APPROVAL"):
            unexpected_exit = (self._process is not None and self._process.poll() is not None and not self._expected_stop)
            listener_owned = owned and self._ready_listener_owned()
            if unexpected_exit:
                self.status = "ERROR"
                self.error = f"Arena API несподівано завершився з кодом {self._process.returncode}; PostgreSQL не зупинявся."
                self.fastapi_state = {"status": "ERROR", "reason": self.error, "exit_code": self._process.returncode}
            elif owned:
                self.status = "ONLINE" if ready and (identity_ok or listener_owned) else "ERROR"
                self.fastapi_state = {"status": "READY" if self.status == "ONLINE" else "ERROR",
                                      "reason": "Готовність власного FastAPI підтверджено." if self.status == "ONLINE" else "Власний FastAPI не підтвердив готовність або ідентичність."}
            elif ready and self.status != "ERROR":
                self.status = "ATTACHED"
                self.fastapi_state = {"status": "EXTERNAL", "reason": "На порту відповідає сторонній API; цей GUI не володіє ним і не перезапускає його."}
            elif self.status != "ERROR":
                self.status = "OFFLINE"
                self.fastapi_state = {"status": "STOPPED", "reason": "Arena API не запущено цим вікном."}
        health_body = health.get("data") if isinstance(health.get("data"), dict) else {}
        checks = health_body.get("checks", {})
        postgres = data.get("database") or (checks.get("database") if isinstance(checks, dict) else None)
        preflight_checks = self._current_checks()
        postgres_state = self._observe_postgres()
        database_check = checks.get("database") if isinstance(checks, dict) else None
        if owned and (identity_ok or self._ready_listener_owned()) and isinstance(database_check, dict):
            postgres_state["database_connected"] = database_check.get("ok")
            postgres_state["database_code"] = database_check.get("code")
            postgres_state["database_reason"] = "Власний API підтвердив доступ до налаштованої БД." if database_check.get("ok") else self.readiness_failure(health)
        else:
            postgres_state["database_connected"] = None
        return {"status": self.status, "owned": owned, "pid": identity.get("pid") or (self._process.pid if owned and self._process else None),
                "config": dict(self.config), "metrics": metrics, "health": health, "postgres": postgres,
                "system": system, "listeners": self.listeners(), "error": self.error,
                "monitoring_available": bool(data), "execution": data.get("execution"),
                "read_only": not owned, "identity": identity, "postgres_startup": self.postgres_startup,
                "checks": preflight_checks, "postgres_diagnostics": (self._last_preflight or {}).get("postgres_diagnostics"),
                "postgres_state": postgres_state, "fastapi_state": dict(self.fastapi_state),
                "preparation_state": dict(self.preparation_state)}

    def adapters(self):
        return adapters()

    def diagnostics(self):
        if not self.config:
            return {"ok": False, "preflight": self._last_preflight or {},
                    "snapshot": self.progress(), "error": self.error or "Налаштування сервера ще не прочитано.",
                    "messages": ["Виправте першу помилку налаштувань і натисніть «Оновити стан підключення»."],
                    "second_device_verified": False}
        state = self.snapshot()
        messages = []
        if not self.readiness_check(state["health"])["ok"]:
            if self.error:
                messages.append(self.error)
            elif self._last_preflight and not self._last_preflight.get("ok"):
                messages.append(self._blocking_diagnostic(self._last_preflight)["error"])
            else:
                messages.append("API ще не готовий. Виконайте перевірку передумов, щоб визначити конкретну причину.")
        if state["listeners"] and not state["owned"]:
            messages.append("Порт зайнятий стороннім процесом. Доступний лише моніторинг; STOP/RESTART ним не керують.")
        if self.config["host"] in ("127.0.0.1", "::1", "localhost"):
            messages.append("Сервер прив'язаний лише до loopback. Інший ноутбук не зможе підключитися; перевірте HOST у поточній конфігурації.")
        firewall = {"available": False, "profiles": None, "port_rule_verified": False}
        if os.name == "nt":
            try:
                script = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Get-NetFirewallProfile | Select-Object Name,Enabled,DefaultInboundAction | ConvertTo-Json -Compress"
                response = _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], timeout=8)
                if response.returncode == 0:
                    firewall = {"available": True, "profiles": _json_output(response.stdout), "port_rule_verified": False}
            except (OSError, subprocess.TimeoutExpired, RuntimeError):
                pass
        messages.append("Локальна HTTP-перевірка не доводить доступність з іншого ноутбука. На ньому відкрийте LAN URL /health/ready; перевірте спільну мережу, VPN та правило Windows Firewall. Правила не змінювалися.")
        return {"snapshot": state, "adapters": self.adapters(), "firewall": firewall,
                "messages": messages, "second_device_verified": False}


def existing_demo_environment(root, environment):
    """Explicit existing-demo selection; never discovers/creates replacement DBs."""
    scripts = str(Path(root) / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import demo_owned
    if demo_owned.ROOT.resolve() != Path(root).resolve():
        raise RuntimeError("Demo профіль належить іншому репозиторію")
    demo_owned.cluster_owner()
    if not (demo_owned.DATA / "PG_VERSION").is_file():
        raise RuntimeError("Існуючий demo кластер відсутній; створення нового автоматично заборонено")
    private = demo_owned.credentials()
    url = demo_owned.url_for(demo_owned.DEMO_DATABASE)
    environment = {key: value for key, value in environment.items() if not key.startswith("PG")}
    environment.update(APP_ENV="testing", DATABASE_URL=url, ARENA_TEST_DATABASE_URL=url,
        JWT_SECRET_KEY=private["jwt_secret"], HOST="0.0.0.0", PORT=str(demo_owned.API_PORT), REDIS_URL="",
        RUN_ALEMBIC_ON_STARTUP="false", CRAFT_WORKER_ENABLED="true", CRAFT_METRICS_PORT="9119",
        RAID_WRITES_ENABLED="false", RAID_V2_ENABLED="false", RAID_ADMIN_ENABLED="false",
        RAID_WORKER_ENABLED="false", RAID_COMBAT_BRIDGE_ENABLED="false", RAID_COMBAT_BRIDGE_WORKER_ENABLED="false",
        RAID_SETTLEMENT_ENABLED="false", RAID_SETTLEMENT_WORKER_ENABLED="false", RAID_OUTBOX_WORKER_ENABLED="false",
        COMBAT_V2_AUTHORITY_MODE="full_authority", COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY="false",
        COMBAT_V2_TRACE_EXPORT_ENABLED="false", DB_CONNECT_RETRIES="3", DB_CONNECT_RETRY_DELAY_SECONDS="0.2",
        HTTP_TRACE="false", HTTP_TRACE_BODIES="false")
    return environment


def adapters():
    """Rank active IPv4 adapters using real gateway evidence, retaining choices."""
    routes = {}
    if os.name == "nt":
        # Native route output supplies the actual egress interface without slow
        # WMI/CIM enumeration. Parse numeric default-route rows, independent of
        # localized headings. psutil supplies friendly adapter names and state.
        try:
            response = _run(["route.exe", "PRINT", "-4"], timeout=8)
            for line in response.stdout.splitlines():
                match = re.match(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+)\s*$", line)
                if match:
                    gateway, address, metric = match.groups()
                    previous = routes.get(address)
                    if not previous or int(metric) < previous["metric"]:
                        routes[address] = {"gateway": gateway, "address": address, "metric": int(metric)}
        except (OSError, subprocess.TimeoutExpired):
            pass
    if os.name == "nt" and not routes:
        script = """[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); $rows = @(Get-NetIPConfiguration | ForEach-Object { $c=$_; $m=(Get-NetIPInterface -InterfaceIndex $c.InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue).InterfaceMetric; foreach($a in $c.IPv4Address) { [pscustomobject]@{address=$a.IPAddress; name=$c.InterfaceAlias; description=$c.InterfaceDescription; gateway=($c.IPv4DefaultGateway.NextHop -join ','); metric=$m} } }); ConvertTo-Json -InputObject $rows -Compress"""
        try:
            response = _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], timeout=16)
            if response.returncode == 0:
                values = _json_output(response.stdout)
                for value in values if isinstance(values, list) else [values]:
                    routes[value["address"]] = value
        except (OSError, subprocess.TimeoutExpired, RuntimeError, KeyError, TypeError):
            pass
    rows = []
    if not psutil:
        return rows
    stats = psutil.net_if_stats()
    for name, addresses in psutil.net_if_addrs().items():
        status = stats.get(name)
        for entry in addresses:
            if entry.family != socket.AF_INET:
                continue
            address = ipaddress.ip_address(entry.address)
            if address.is_loopback or address.is_unspecified or address.is_link_local:
                continue
            route = routes.get(entry.address, {})
            virtual = bool(re.search(r"(?i)(vpn|virtual|vmware|vbox|hyper-v|vethernet|wsl|tailscale|zerotier|wireguard|tunnel|tap|tun\d)", name + " " + str(route.get("description", ""))))
            gateway = route.get("gateway") or None
            up = bool(status and status.isup)
            # A private IP alone is insufficient evidence: actual active adapter
            # + a default gateway beats private VPN and disconnected interfaces.
            score = (100 if up else -200) + (80 if gateway else 0) + (20 if address.is_private else 0) - (150 if virtual else 0)
            metric = route.get("metric")
            rows.append({"address": entry.address, "name": name, "netmask": entry.netmask,
                "is_up": up, "virtual": virtual, "gateway": gateway, "metric": metric,
                "recommended": False, "evidence": "active_default_gateway" if up and gateway else "adapter_state_only",
                "_score": score})
    rows.sort(key=lambda row: (-row["_score"], row["metric"] if isinstance(row["metric"], (int, float)) else 9999, row["name"]))
    # Recommend only a non-VPN, active adapter. Without a default gateway the UI
    # still exposes it for manual LAN selection and explicitly labels evidence.
    for row in rows:
        if row["is_up"] and not row["virtual"]:
            row["recommended"] = True
            break
    for row in rows:
        row.pop("_score", None)
    return rows
