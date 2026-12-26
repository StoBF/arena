"""Managed preparation and cross-window ownership for the existing runtime."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import queue
import secrets
import subprocess
import threading
import time

from . import lifecycle


class StartupMixin:
    def _init_startup(self):
        self._dependency_state = {}
        self._startup_environment = None
        self._initial_configuration = None
        self._prepare_process = None
        self._cancel_sent = False
        self._stop_requested = threading.Event()
        self._peer = None
        self._stop_file = None
        self.preparation_state = {"status": "IDLE", "stage": "idle", "message": "Підготовку ще не виконано."}

    def request_stop(self):
        """Nonblocking GUI operation; DDL finishes at a transaction boundary."""
        lifecycle.request_stop(self.directory)
        self._stop_requested.set()
        self.preparation_state = dict(self.preparation_state, message="STOP: очікуємо безпечну межу транзакції; API не запускатиметься.")
        return {"ok": True, "deferred": True}

    def _cancelled(self):
        return self._stop_requested.is_set() or lifecycle.generation(self.directory) != self._start_generation

    def _check_cancel(self):
        if self._cancelled():
            raise lifecycle.StartupCancelled("START скасовано командою STOP. API не запускався; завершену резервну копію збережено.")

    def start_action(self, restart=False):
        """Capture the UI click before its worker is queued, including early STOP."""
        ticket = lifecycle.generation(self.directory)
        return (lambda: self.restart(_ticket=ticket)) if restart else (lambda: self.start(_ticket=ticket))

    def start(self, _ticket=None):
        from .dependencies import ensure_runtime, DependencyError
        from .runtime import find_python, sanitize
        ticket = lifecycle.generation(self.directory) if _ticket is None else _ticket
        with self._operation:
            try:
                self._start_generation = ticket
                self._stop_requested.clear()
                self._initial_configuration = None
                with lifecycle.startup_lock(self.directory, cancelled=self._cancelled):
                    self._check_cancel()
                    self.status, self.error = "STARTING", None
                    self.startup_attempt += 1
                    self._checks = {}
                    self._last_preflight = {"ok": False, "checks": self._current_checks(), "startup_attempt": self.startup_attempt}
                    self.preparation_state = {"status": "RUNNING", "stage": "dependencies", "message": "Перевіряємо залежності вибраного backend."}
                    self.python = self.python or find_python(self.root)
                    self._startup_environment = self._environment()
                    try:
                        receipt = ensure_runtime(self.python, self.backend_root, self._startup_environment,
                                       state=self._dependency_state, log=self._log,
                                       progress=self._preparation_progress)
                    except DependencyError as exc:
                        self._record_dependency_receipt(exc.receipt)
                        raise
                    self._record_dependency_receipt(receipt)
                    self._remember_initial_configuration(receipt)
                    self._check_cancel()
                    return self._start_impl()
            except Exception as exc:
                self.error = sanitize(exc)
                self.status = "OFFLINE" if isinstance(exc, lifecycle.StartupCancelled) else "ERROR"
                self.preparation_state = dict(self.preparation_state, status="CANCELLED" if self.status == "OFFLINE" else "FAILED", message=self.error)
                self.fastapi_state = {"status": "STOPPED", "reason": self.error}
                self._log(self.error, "WARNING" if self.status == "OFFLINE" else "ERROR")
                return dict(self.progress(), ok=False, error=self.error)
            finally:
                self._startup_environment = None
                self._initial_configuration = None

    def _remember_initial_configuration(self, receipt):
        """Keep the first loader result, before a second child reads dotenv."""
        required = ("configuration_file", "settings_module", "settings_signature", "config_sha256")
        if not isinstance(receipt, dict) or any(name not in receipt for name in required):
            raise RuntimeError("Перевірка backend не повернула повний snapshot конфігурації. "
                               "START зупинено до міграцій та API; оновіть сумісні файли панелі й backend.")
        for name in ("configuration_file", "settings_module"):
            if not isinstance(receipt[name], str) or not Path(receipt[name]).is_absolute():
                raise RuntimeError("Backend не підтвердив абсолютний шлях конфігурації. START зупинено до міграцій та API.")
        if not isinstance(receipt["settings_signature"], str) or not receipt["settings_signature"]:
            raise RuntimeError("Backend не підтвердив snapshot налаштувань. START зупинено до міграцій та API.")
        self._initial_configuration = {name: receipt[name] for name in required}

    def _freeze_configuration(self):
        initial = self._initial_configuration
        mapping = {"configuration_file": "config_file", "settings_module": "settings_module",
                   "config_sha256": "config_sha256", "settings_signature": "settings_signature"}
        changed = []
        if not initial:
            raise RuntimeError("Немає початкового snapshot конфігурації backend; START зупинено до міграцій та API.")
        for source, target in mapping.items():
            expected, actual = initial[source], self.config.get(target)
            if source in ("configuration_file", "settings_module"):
                same = isinstance(actual, str) and Path(actual).resolve() == Path(expected).resolve()
            else:
                same = actual == expected
            if not same:
                changed.append(source)
        if changed:
            message = ("Налаштування backend змінилися між перевіркою залежностей та запуском. "
                       "START зупинено до міграцій та API. Збережіть зміни й повторіть START. "
                       "Змінені поля: " + ", ".join(changed) + f". Журнал: {self.log_path}")
            self._preparation_progress({"status": "FAILED", "stage": "configuration", "code": "BACKEND_CONFIGURATION_CHANGED_DURING_START", "message": message})
            self._record_check("configuration", "error", {"code": "BACKEND_CONFIGURATION_CHANGED_DURING_START", "changed_fields": changed, "message": message})
            raise RuntimeError(message)
        if self._dependency_state.get("settings_source"):
            self.config["settings_source"] = dict(self._dependency_state["settings_source"])
        file = Path(self.config["config_file"])
        self._configuration_digest = self.config.get("config_sha256")
        # Dependencies returned the effective dotenv/process environment over a
        # private pipe. Pin an empty dotenv for later children so edits/new files
        # cannot inject new values between this check and app import. No secret
        # configuration copy is persisted.
        empty = self._registry_path.parent / "frozen-environment.env"
        empty.parent.mkdir(parents=True, exist_ok=True)
        empty.write_text("# Effective configuration is inherited privately.\n", encoding="utf-8")
        self._startup_environment["ARENA_ENV_FILE"] = str(empty)

    def _preparation_progress(self, event):
        self.preparation_state = dict(self.preparation_state, **event)

    def _check_configuration(self):
        file = Path(self.config["config_file"])
        digest = hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else None
        if digest != self._configuration_digest:
            raise RuntimeError("Конфігурація змінилася під час START. API не запускався; повторіть START для нового читання налаштувань.")

    def _check_backend_imports(self):
        """Import the real managed app in its Python; never enter its lifespan."""
        from .runtime import _run, _json_output, sanitize
        environment = self._environment()
        environment.update(ARENA_CONTROL_MANAGED="true", RUN_ALEMBIC_ON_STARTUP="false",
                           ARENA_CONTROL_BACKEND_ROOT=str(self.backend_root), HTTP_TRACE_BODIES="false")
        for attempt in range(2):
            self._check_cancel()
            self._preparation_progress({"stage": "backend_imports", "status": "RUNNING",
                "code": "BACKEND_IMPORTS_RUNNING", "message": "Перевіряємо імпорт FastAPI без запуску сервера."})
            started = time.monotonic()
            try:
                checked = _run([self.python, "-B", self.root / "scripts/server_control/runner.py", "--check-imports"],
                               cwd=self.backend_root, env=environment, timeout=40)
            except subprocess.TimeoutExpired as exc:
                message = (f"Імпорт FastAPI не завершився за {exc.timeout} с. Перевірте доступ до файлів "
                           f"вибраного Python та навантаження системи. Журнал: {self.log_path}")
                detail = {"ok": False, "code": "BACKEND_IMPORTS_TIMEOUT", "timeout_s": exc.timeout,
                          "elapsed_s": round(time.monotonic() - started, 3), "error": message}
                self._record_check("backend_imports", "error", detail)
                self._preparation_progress({"stage": "backend_imports", "code": detail["code"], "status": "FAILED", "message": message})
                raise RuntimeError(message) from None
            try:
                data = _json_output(checked.stdout)
            except RuntimeError:
                data = {"ok": False, "error": sanitize(checked.stderr or checked.stdout)}
            data.update(elapsed_s=round(time.monotonic() - started, 3), timeout_s=40, probe_exit_code=checked.returncode)
            missing = data.get("missing_module")
            if (attempt == 0 and data.get("error_type") == "ModuleNotFoundError"
                    and isinstance(missing, str) and missing and missing != "app" and not missing.startswith("app.")):
                from .dependencies import ensure_runtime
                self._record_check("backend_imports", "error", data)
                self._log("Імпорт API виявив відсутню залежність: " + sanitize(missing))
                repaired = ensure_runtime(self.python, self.backend_root, self._startup_environment,
                    state=self._dependency_state, log=self._log, progress=self._preparation_progress,
                    required_imports=(missing,))
                repaired = dict(repaired, configuration_file=self.config["config_file"],
                                settings_source=self.config.get("settings_source", {}))
                self._record_dependency_receipt(repaired)
                environment.update(self._environment())
                environment.update(ARENA_CONTROL_MANAGED="true", RUN_ALEMBIC_ON_STARTUP="false",
                                   ARENA_CONTROL_BACKEND_ROOT=str(self.backend_root), HTTP_TRACE_BODIES="false")
                continue
            break
        if checked.returncode or not data.get("ok"):
            self._record_check("backend_imports", "error", data)
            raise RuntimeError("Імпорти встановленого FastAPI не пройшли перевірку: " + sanitize(data.get("error") or checked.stderr or checked.stdout))
        self._record_check("backend_imports", "ok", data)

    def _prepare_database(self, *, plan_only=False):
        from .runtime import NO_WINDOW, sanitize
        self._check_cancel()
        self._check_configuration()
        database = self.config["database"]
        diagnosis = (self.postgres_startup or {}).get("postgres_diagnostics") or {}
        cluster = diagnosis.get("configured_cluster") or {}
        identity = self._postgres_identity or {}
        data_directory = identity.get("data_directory") or cluster.get("data_directory")
        executable = identity.get("executable") or cluster.get("binary")
        home = self.config.get("postgres_home")
        pg_dump = Path(executable).with_name("pg_dump.exe") if executable else Path(home) / "bin/pg_dump.exe" if home else None
        if pg_dump is None or not pg_dump.is_file():
            # Use only the selected installation's binary inventory.
            inventory = diagnosis.get("inventory") or {}
            for candidate in inventory.get("candidates", []):
                binary = candidate.get("postgres_exe") if isinstance(candidate, dict) else None
                if binary and Path(binary).with_name("pg_dump.exe").is_file():
                    pg_dump = Path(binary).with_name("pg_dump.exe")
                    break
        request = {"protocol": 1, "plan_only": plan_only,
                   "expected": {"database": database.get("name"), "host": database.get("host"),
                                "port": database.get("port"), "data_directory": data_directory,
                                "system_identifier": cluster.get("system_identifier")},
                   "pg_dump_exe": str(pg_dump) if pg_dump else "",
                   "backup_directory": str(self.directory / "database-backups"),
                   "lock_timeout_seconds": 120, "backup_timeout_seconds": 600,
                   "migration_timeout_seconds": 900}
        process = subprocess.Popen([str(self.python), "-B", "-m", "app.services.control_center_prepare"],
            cwd=self.backend_root, env=self._environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=NO_WINDOW)
        self._prepare_process = process
        self._cancel_sent = False
        events = queue.Queue()
        def read():
            try:
                for line in process.stdout:
                    events.put(line)
            finally:
                process.stdout.close()
                events.put(None)
        threading.Thread(target=read, name="arena-preparation-output", daemon=True).start()
        result = None
        try:
            process.stdin.write(json.dumps(request) + "\n")
            process.stdin.flush()
            eof = False
            while not eof or process.poll() is None:
                if self._cancelled() and not self._cancel_sent:
                    try:
                        process.stdin.write('{"command":"cancel"}\n')
                        process.stdin.flush()
                    except (OSError, ValueError):
                        pass
                    self._cancel_sent = True
                try:
                    line = events.get(timeout=.1)
                except queue.Empty:
                    continue
                if line is None:
                    eof = True
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    self._log(sanitize(line))
                    continue
                if not isinstance(event, dict) or event.get("event") not in ("progress", "result"):
                    self._log(sanitize(line))
                    continue
                # The child emits only a public, credential-free protocol.
                def safe(value):
                    if isinstance(value, dict):
                        return {key: safe(item) for key, item in value.items()}
                    if isinstance(value, list):
                        return [safe(item) for item in value]
                    return sanitize(value) if isinstance(value, str) else value
                event = safe(event)
                if event.get("revision_after") or event.get("revision_before"):
                    event.setdefault("current_revision", event.get("revision_after") or event["revision_before"])
                if isinstance(event.get("backup"), dict) and event["backup"].get("path"):
                    event.setdefault("backup_path", event["backup"]["path"])
                self.preparation_state = dict(self.preparation_state, **event,
                    status="COMPLETE" if event.get("ok") else "FAILED" if event.get("complete") else "RUNNING")
                self._log(event.get("message", event.get("code", "Підготовка БД")) + " " + json.dumps(
                    {key: event[key] for key in ("code", "revision", "current_revision", "required_revision", "backup_path") if key in event}, ensure_ascii=False))
                if event["event"] == "result":
                    result = event
            process.wait()
        finally:
            try:
                process.stdin.close()
            except (OSError, ValueError):
                pass
            finally:
                self._prepare_process = None
        if not result:
            raise RuntimeError(f"Підготовка БД завершилася без результату (код {process.returncode}). Журнал: {self.log_path}")
        if result.get("ok") and process.returncode != 0:
            raise RuntimeError(f"Підготовка БД повернула успіх, але процес завершився з кодом {process.returncode}. API не запускався. Журнал: {self.log_path}")
        if not result.get("ok"):
            database_stage = result.get("stage") == "database"
            check = "schema"
            if database_stage:
                check = {"CONTROL_DATABASE_MISSING": "database_existence",
                         "DATABASE_AUTHENTICATION_FAILED": "database_authentication"}.get(
                             result.get("code"), "database_preparation")
                self.postgres_state.update(database_connected=False, database_code=result.get("code"),
                                           database_reason=result.get("message"))
            self._record_check(check, "error", result)
            if result.get("cancelled"):
                raise lifecycle.StartupCancelled(result.get("message", "START скасовано командою STOP."))
            if database_stage:
                raise RuntimeError(f"Етап database, {result.get('code')}: {result.get('message')} Журнал: {self.log_path}")
            raise RuntimeError(f"Етап {result.get('stage')}, {result.get('code')}: {result.get('message')}. "
                               f"Ревізія: {result.get('failed_revision') or result.get('current_revision')}; "
                               f"backup: {result.get('backup_path') or 'не створено'}. Журнал: {self.log_path}")
        self._check_cancel()
        self.postgres_state.update(database_connected=True, database_code="DATABASE_OK")
        for name in ("database_authentication", "database_existence", "schema"):
            self._record_check(name, "ok", {key: result[key] for key in ("database", "current_revision", "required_revision", "needs_upgrade", "backup_path") if key in result})
        return result

    @property
    def _registry_path(self):
        return self.directory / ".private" / "managed-api.json"

    def _target(self):
        return json.loads(json.dumps({key: self.config.get(key) for key in ("backend_root", "host", "port", "database", "config_sha256", "settings_signature")}))

    def _peer_pids(self):
        from .runtime import psutil
        if not self._peer or not psutil:
            return set()
        try:
            process = psutil.Process(self._peer["pid"])
            if process.create_time() != self._peer["created"] or process.exe() != self._peer["executable"]:
                return set()
            return {process.pid, *(child.pid for child in process.children(recursive=True))}
        except psutil.AccessDenied:
            raise RuntimeError("AccessDenied: неможливо перевірити належність зареєстрованого API; зупинку та повторний запуск заблоковано.") from None
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return set()

    def _attach_registered(self):
        if self.owned:
            if getattr(self, "_launched_target", None) != self._target():
                self._quiesce_reconfigured_api()
                return False
            return True
        try:
            record = json.loads(self._registry_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(record, dict) or not isinstance(record.get("target"), dict):
            return False
        target = record["target"]
        if not all(key in record for key in ("pid", "created", "executable", "token", "stop_file")) or not isinstance(record["token"], str) or len(record["token"]) < 32:
            return False
        if not all(key in target for key in ("backend_root", "host", "port")):
            return False
        if target.get("backend_root") != self.config.get("backend_root"):
            return False
        self._peer = record
        self._token = record.get("token")
        new_config = self.config
        self.config = dict(new_config, **target)
        host = self.config["host"]
        local = "127.0.0.1" if host in ("0.0.0.0", "::", "localhost") else host
        self.config["base_url"] = f"http://{'[' + local + ']' if ':' in local else local}:{self.config['port']}"
        try:
            control = self._request("/control-center/status", token=True)
            listener_owned = self._ready_listener_owned(force=True)
        finally:
            self.config = new_config
        identity = (control.get("data") or {}).get("identity") or {}
        if (control.get("ok") and identity.get("pid") in self._peer_pids()
                and Path(identity.get("backend_root", "")).resolve() == self.backend_root.resolve()
                and identity.get("managed") is True and listener_owned):
            self._launched_target = record["target"]
            if target != self._target():
                self._quiesce_reconfigured_api()
                return False
            return True
        self._peer, self._token = None, None
        return False

    def _quiesce_reconfigured_api(self):
        # A foreign new target must not cause shutdown of a healthy old target.
        if not self._port_free() and not self._ready_listener_owned(force=True):
            raise RuntimeError("Новий порт Arena API зайнятий стороннім процесом. Власний попередній API залишено працювати; другий API не запускався.")
        self._check_cancel()
        self._log("Налаштування змінилися. Коректно завершуємо точний керований API перед повторною підготовкою в цьому START.")
        if not self._stop_owned():
            raise RuntimeError("Попередній керований API ще завершується. Підготовка нової цілі не починалася.")
        self._check_cancel()

    def _register_api(self):
        from .runtime import psutil
        process = psutil.Process(self._process.pid)
        record = {"pid": process.pid, "created": process.create_time(), "executable": process.exe(),
                  "target": self._target(), "token": self._token, "stop_file": str(self._stop_file)}
        path = self._registry_path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record), encoding="utf-8")
        os.chmod(temporary, 0o600)
        temporary.replace(path)
        self._launched_target = self._target()

    def _stop_peer(self, timeout=45):
        if not self._peer_pids():
            self._peer = None
            return True
        path = Path(self._peer["stop_file"])
        if path.parent.resolve() != self._registry_path.parent.resolve():
            raise RuntimeError("Не підтверджено приватний канал зупинки керованого API.")
        path.write_text(self._token, encoding="utf-8")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self._peer_pids():
                self._peer = None
                return True
            time.sleep(.1)
        return False
