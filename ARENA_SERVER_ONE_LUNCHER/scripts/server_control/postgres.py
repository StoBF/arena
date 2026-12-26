"""Conservative startup of an existing portable PostgreSQL installation.

No initdb, CREATE DATABASE, migration, service changes, or automatic shutdown.
The configured existing database remains the sole target after startup.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile

import psutil


def _captured_command(arguments, *, timeout=12, env=None, cwd=None):
    # Windows pg_ctl creates a long-lived CMD/postmaster descendant with
    # inherited output handles. PIPE EOF can outlive pg_ctl and even defeat
    # subprocess.run's timeout cleanup. Regular files require no reader thread
    # or descendant EOF; wait only for the invoked command's bounded lifetime.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            result = subprocess.run([str(value) for value in arguments], stdout=stdout, stderr=stderr,
                timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=env, cwd=cwd)
        except subprocess.TimeoutExpired as exc:
            stdout.seek(0)
            stderr.seek(0)
            exc.stdout = stdout.read().decode("utf-8", errors="replace")
            exc.stderr = stderr.read().decode("utf-8", errors="replace")
            raise
        stdout.seek(0)
        stderr.seek(0)
        return subprocess.CompletedProcess(result.args, result.returncode,
            stdout.read().decode("utf-8", errors="replace"), stderr.read().decode("utf-8", errors="replace"))


def _command(arguments, timeout=12):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    environment.update(LC_ALL="C", LC_MESSAGES="C")
    result = _captured_command(arguments, timeout=timeout, env=environment)
    if result.returncode:
        from .runtime import sanitize
        raise RuntimeError(f"PostgreSQL перевірка {Path(arguments[0]).name} завершилась із кодом {result.returncode}: "
                           + sanitize(result.stderr.strip() or result.stdout.strip() or "діагностика відсутня"))
    return result.stdout.strip()


def _paths(root, config):
    root = Path(root).resolve()
    home = Path(config.get("postgres_home") or root / "pgsql")
    if not home.is_absolute():
        home = root / home
    data = Path(config.get("postgres_data") or home / "data")
    if not data.is_absolute():
        data = root / data
    return home.resolve(), data.resolve()


def _command_paths(command):
    """Extract only nonsecret executable/data paths, never publish raw commands."""
    executable = re.match(r'^\s*(?:"([^"]+)"|(\S+))', command or "")
    data = re.search(r'(?:^|\s)-D\s+(?:"([^"]+)"|(\S+))', command or "", re.I)
    return (next((v for v in executable.groups() if v), None) if executable else None,
            next((v for v in data.groups() if v), None) if data else None)


def _inventory():
    """Bounded OS metadata inspection; access denial remains visible evidence."""
    services, processes, listeners, errors = [], [], [], []
    if os.name == "nt":
        try:
            for service in psutil.win_service_iter():
                name = service.name()
                try:
                    info = service.as_dict()
                    command = info.get("binpath", "")
                    if not re.search(r"postgres|pg_ctl", name + " " + info.get("display_name", "") + " " + command, re.I):
                        continue
                    executable, data = _command_paths(command)
                    services.append({"name": name, "display_name": info.get("display_name"),
                        "status": info.get("status"), "start_type": info.get("start_type"),
                        "pid": info.get("pid"), "executable": executable, "data_directory": data})
                except (psutil.Error, OSError) as exc:
                    # Do not infer 'no service' when service metadata is denied.
                    errors.append(f"Служба {name}: {type(exc).__name__}")
        except (psutil.Error, OSError) as exc:
            errors.append(f"Перелік служб: {type(exc).__name__}")
    try:
        for process in psutil.process_iter(["pid", "name"]):
            if (process.info.get("name") or "").lower() not in ("postgres.exe", "pg_ctl.exe", "postgres", "pg_ctl"):
                continue
            row = {"pid": process.pid, "name": process.info["name"], "executable": None, "data_directory": None}
            try:
                row["executable"] = process.exe()
                row["created"] = process.create_time()
                row["parent_pid"] = process.ppid()
                args = process.cmdline()
                if "-D" in args and args.index("-D") + 1 < len(args):
                    row["data_directory"] = args[args.index("-D") + 1]
            except (psutil.Error, OSError) as exc:
                row["inspection_error"] = type(exc).__name__
            processes.append(row)
    except (psutil.Error, OSError) as exc:
        errors.append(f"Перелік процесів: {type(exc).__name__}")
    try:
        pids = {row["pid"] for row in processes}
        for connection in psutil.net_connections(kind="tcp"):
            if connection.status == psutil.CONN_LISTEN and connection.pid in pids:
                listeners.append({"host": connection.laddr.ip, "port": connection.laddr.port, "pid": connection.pid})
    except (psutil.Error, OSError) as exc:
        errors.append(f"Порти PostgreSQL: {type(exc).__name__}")
    return {"services": services, "processes": processes, "listeners": listeners, "errors": errors}


def _same_path(left, right):
    return bool(left and right and os.path.normcase(str(Path(left).resolve())) == os.path.normcase(str(Path(right).resolve())))


def _validate_cluster(root, config):
    """Validate physical identity without starting PostgreSQL or opening a DB."""
    home, data = _paths(root, config)
    database = config.get("database", {})
    binary, pg_ctl, control = (home / "bin" / name for name in ("postgres.exe", "pg_ctl.exe", "pg_controldata.exe"))
    required = [binary, pg_ctl, control, data / "PG_VERSION", data / "postgresql.conf",
                data / "pg_hba.conf", data / "global/pg_control"]
    missing = [str(path) for path in required if not path.is_file()]
    missing.extend(str(path) for path in (data / "base", data / "pg_wal") if not path.is_dir())
    if missing:
        raise RuntimeError("Існуючий кластер не підтверджено; створення заборонено. Відсутні: " + ", ".join(missing))
    major = (data / "PG_VERSION").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", major):
        raise RuntimeError("Некоректний PG_VERSION; кластер залишено без змін")
    version = _command([binary, "--version"])
    server_release = re.search(r"PostgreSQL\)?\s+(\d+(?:\.\d+){0,2})", version)
    release_parts = server_release.group(1).split(".") if server_release else []
    # Since PostgreSQL 10 the first component identifies the major version;
    # older releases use two (9.6). Never match a cluster major against a
    # binary's minor component, e.g. PG_VERSION=17 versus PostgreSQL 15.17.
    binary_major = ".".join(release_parts[:2] if release_parts and int(release_parts[0]) < 10 else release_parts[:1])
    if binary_major != major:
        raise RuntimeError(f"Версія postgres.exe не відповідає PG_VERSION={major}; оновлення кластера не виконувалось")
    ctl_version = _command([pg_ctl, "--version"])
    ctl_release = re.search(r"PostgreSQL\)?\s+(\d+(?:\.\d+){0,2})", ctl_version)
    if not server_release or not ctl_release or server_release.group(1) != ctl_release.group(1):
        raise RuntimeError("Версії pg_ctl.exe та postgres.exe відрізняються або не підтверджені; запуск скасовано")
    # PostgreSQL permits read-only -C under a Windows administrator token only
    # when it is argv[1]. Keep this before -D; startup/ownership checks remain
    # independent and no privilege-changing fallback is attempted on failure.
    actual_data = Path(_command([binary, "-C", "data_directory", "-D", data]))
    if not actual_data.is_absolute():
        actual_data = data / actual_data
    if not _same_path(actual_data, data):
        raise RuntimeError("postgresql.conf спрямовує до іншого data_directory; потрібна перевірка оператора")
    configured_port = int(_command([binary, "-C", "port", "-D", data]))
    port = int(database.get("port") or 5432)
    if configured_port != port:
        # A running cluster may have been started with an explicit -p/-o
        # override. Its verified PID/data/executable/listener establish the
        # live port; the on-disk default is relevant only to a future start.
        # Never rewrite configuration or reuse an unowned occupied socket.
        current = observe(root, config)
        if current.get("status") != "RUNNING":
            raise RuntimeError(f"Порт у конфігурації існуючого кластера {configured_port} відрізняється від DATABASE_URL {database.get('port')}; точний процес на потрібному порту не підтверджено. Автоматичну зміну заборонено")
    details = _command([control, "-D", data])
    match = re.search(r"^Database system identifier:\s*(\d+)\s*$", details, re.M)
    if not match:
        raise RuntimeError("pg_controldata не підтвердив системний ідентифікатор наявного кластера")
    return {"home": str(home), "data_directory": str(data), "binary": str(binary), "pg_ctl": str(pg_ctl),
        "binary_version": server_release.group(1), "pg_ctl_version": ctl_release.group(1),
        "port": port, "major_version": major, "system_identifier": match.group(1),
        "database": {key: database.get(key) for key in ("kind", "host", "port", "name")}}


def diagnose(root: Path, config: dict):
    """Inspect only known paths/services; PG_VERSION never proves DB existence."""
    root = Path(root).resolve()
    home, data = _paths(root, config)
    database = config.get("database", {})
    inventory = _inventory()
    selected_service = str(config.get("postgres_service") or "").casefold()
    selected_services = [row for row in inventory["services"] if _same_path(row.get("data_directory"), data)
                         or (selected_service and row["name"].casefold() == selected_service)]
    unknown_services = [row for row in inventory["services"] if not row.get("data_directory")]
    selected = {"home": str(home), "data_directory": str(data), "binary": str(home / "bin/postgres.exe"),
        "port": database.get("port"), "expected_database": database.get("name"),
        "exists": data.is_dir(), "valid": False, "eligible": False, "matching_services": selected_services}
    local = database.get("kind") == "postgresql" and database.get("host") in ("localhost", "127.0.0.1", "::1")
    if local:
        try:
            identity = _validate_cluster(root, config)
            selected.update({key: value for key, value in identity.items() if key != "database"})
            selected.update(valid=True, approval_identity=identity)
            # A service -D argument may identify a configuration directory whose
            # data_directory points elsewhere. Resolve it read-only before
            # treating a physically valid portable candidate as unregistered.
            for service in inventory["services"]:
                if service in selected_services or service in unknown_services:
                    continue
                executable = service.get("executable")
                if not executable:
                    unknown_services.append(service)
                    continue
                server = Path(executable).with_name("postgres.exe")
                try:
                    actual = Path(_command([server, "-C", "data_directory", "-D", service["data_directory"]]))
                    if not actual.is_absolute():
                        actual = Path(service["data_directory"]) / actual
                    service["effective_data_directory"] = str(actual.resolve())
                    if _same_path(actual, data):
                        selected_services.append(service)
                except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    from .runtime import sanitize
                    service["data_directory_inspection_error"] = type(exc).__name__
                    detail = str(exc)
                    if isinstance(exc, subprocess.TimeoutExpired):
                        captured = exc.stderr or exc.stdout
                        if isinstance(captured, bytes):
                            captured = captured.decode("utf-8", errors="replace")
                        if captured:
                            detail += "; " + str(captured)
                    service["data_directory_inspection_detail"] = sanitize(detail)
                    unknown_services.append(service)
            if selected_services:
                selected["reason"] = "Кластер належить службі Windows; pg_ctl start із панелі заборонено."
            elif selected_service:
                selected["reason"] = "Вказану ARENA_POSTGRES_SERVICE не знайдено; перевірте точну назву служби."
            elif unknown_services:
                selected["reason"] = "Не встановлено каталог даних служб PostgreSQL: " + ", ".join(row["name"] for row in unknown_services) + ". Прямий запуск заблоковано до перевірки оператора."
                details = [row["data_directory_inspection_detail"] for row in unknown_services
                           if row.get("data_directory_inspection_detail")]
                if details:
                    from .runtime import sanitize
                    selected["reason"] += " Причина: " + sanitize(details[0], limit=900) + ". Перевірте права читання каталогу конфігурації служби; повна причина доступна в діагностиці PostgreSQL."
            elif inventory["errors"]:
                selected["reason"] = "Повноту переліку служб не підтверджено; погодження запуску недоступне."
            else:
                selected.update(eligible=True, reason="Фізичний кластер перевірено. Наявність запитаної БД ще не доведено.")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            from .runtime import sanitize
            selected["reason"] = sanitize(exc)
    else:
        selected["reason"] = "База даних не є локальним PostgreSQL цього комп'ютера."
    candidates = [(data, "selected")]
    candidates += [(Path(row["data_directory"]), "windows_service:" + row["name"]) for row in inventory["services"] if row.get("data_directory")]
    candidates += [(Path(row["data_directory"]), "running_process") for row in inventory["processes"] if row.get("data_directory")]
    candidates += [(root / ".codex-tools/postgresql15/data", "development_test_service"),
                   (root / "artifacts/playable-client-sponsorship/demo-runtime/pgdata", "disposable_demo"),
                   (root / "Server/test-results/phase2h-raid-production-conditions/postgresql15-cluster", "test_results")]
    # Standard install roots only, one version-directory level; no disk scan.
    for base in (Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "PostgreSQL",):
        try:
            if base.is_dir():
                candidates += [(child / "data", "standard_installation") for child in list(base.iterdir())[:32] if child.is_dir()]
        except OSError as exc:
            inventory["errors"].append(f"Відомий каталог {base}: {type(exc).__name__}")
    known, seen = [], set()
    for path, source in candidates:
        key = os.path.normcase(str(path.resolve()))
        if key in seen:
            continue
        seen.add(key)
        try:
            if not path.is_dir():
                continue
            entry = {"data_directory": str(path.resolve()), "source": source, "database_verified": False}
            version = path / "PG_VERSION"
            if version.is_file():
                entry["major_version"] = version.read_text(encoding="ascii").strip()
            pid = path / "postmaster.pid"
            if pid.is_file():
                lines = pid.read_text(encoding="utf-8").splitlines()
                if len(lines) > 3:
                    entry.update(pid_from_file=int(lines[0]), port_from_file=int(lines[3]))
            known.append(entry)
        except (OSError, ValueError) as exc:
            known.append({"data_directory": str(path), "source": source, "database_verified": False,
                          "inspection_error": type(exc).__name__})
    observation = None
    if not local:
        status, ok = "external", None
        action = "Перевірте доступ до вибраної БД; локальний PostgreSQL автоматично не запускається."
    elif selected_services:
        running = any(row.get("status") == "running" for row in selected_services)
        status, ok = ("running", True) if running else ("stopped", False)
        names = ", ".join(row["name"] for row in selected_services)
        action = ("Служба працює; перевірте TCP і справжнє підключення до БД: " if running else
                  "Після перевірки оператора запустіть саме цю наявну службу у Windows Services: ") + names
    elif selected.get("valid"):
        observation = observe(root, config)
        observed_status = observation["status"]
        status = {"RUNNING": "running", "STOPPED": "stopped", "ERROR": "error"}.get(observed_status, "unknown")
        ok = observation.get("ok")
        if observed_status == "RUNNING":
            action = "Точний наявний PostgreSQL уже працює; START використає його та перевірить справжнє SQL-з'єднання. Повторний запуск кластера не потрібний."
        elif observed_status == "STOPPED" and selected.get("eligible"):
            action = "Натисніть START: панель запропонує підтвердити точний кластер, якщо погодження ще не збережено, потім запустить PostgreSQL і перевірить БД."
        elif observed_status == "STOPPED":
            action = selected.get("reason") or "Усуньте перешкоду запуску наявного кластера, потім повторіть START."
        else:
            action = observation["reason"]
    else:
        status, ok = ("unknown", None) if inventory["errors"] else ("missing", False)
        action = "Вибраний кластер не підтверджено. Вкажіть ARENA_POSTGRES_HOME і ARENA_POSTGRES_DATA для вашого наявного кластера; інші знайдені екземпляри не підміняють його."
    return dict(inventory, configured_cluster=selected, known_clusters=known, status=status, ok=ok, action=action,
                observation=observation)


def approve_existing(root: Path, config: dict, receipt_directory: Path, *, expected_identity=None):
    """Call only after operator confirms this exact identity in the GUI."""
    diagnostic = diagnose(root, config)
    selected = diagnostic["configured_cluster"]
    if expected_identity is None or selected.get("approval_identity") != expected_identity:
        raise RuntimeError("Ідентичність кластера змінилася після перегляду або не була передана; повторіть перевірку та погодження.")
    observation = diagnostic.get("observation") or observe(root, config)
    if observation["status"] == "RUNNING":
        return {"approved": True, "persisted": False, "started": False, "already_running": True,
                "status": "RUNNING", "identity": expected_identity,
                "reason": "Точний кластер уже працює; погодження запуску не потрібне та не записувалося. START продовжить перевірку БД."}
    if observation["status"] != "STOPPED":
        raise RuntimeError(observation["reason"])
    if not selected.get("eligible"):
        raise RuntimeError(selected.get("reason") or diagnostic["action"])
    receipt_directory = Path(receipt_directory)
    receipt_directory.mkdir(parents=True, exist_ok=True)
    receipt = {"version": 1, "operator_approved": True, "identity": selected["approval_identity"]}
    target = receipt_directory / "postgres-approved.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)
    return {"approved": True, "persisted": True, "identity": receipt["identity"], "started": False,
            "reason": "Погодження точного наявного кластера збережено. PostgreSQL ще не запускався; натисніть START."}


def _listening(host, port):
    try:
        with socket.create_connection((host, port), timeout=.7):
            return True
    except OSError:
        return False


class _PidObservationError(RuntimeError):
    def __init__(self, code, reason, evidence):
        super().__init__(reason)
        self.code, self.evidence = code, evidence


def _pid_record(path):
    before = path.stat()
    raw = path.read_bytes()
    after = path.stat()
    stamp = lambda stat: (stat.st_ino, stat.st_mtime_ns, stat.st_size)
    if stamp(before) != stamp(after):
        raise RuntimeError("postmaster.pid змінився під час читання; повторіть START.")
    lines = raw.decode("utf-8").splitlines()
    record = {"path": str(path), "mtime_utc": datetime.fromtimestamp(after.st_mtime, timezone.utc).isoformat()}
    if len(lines) >= 4:
        record.update(pid=int(lines[0]), data_directory=lines[1], recorded_start=int(lines[2]), port=int(lines[3]))
    return lines, (stamp(after), raw), record


def _pid_token(path):
    try:
        return _pid_record(path)[1]
    except FileNotFoundError:
        return None


def cluster_identity(data: Path, binary: Path, port: int, *, evidence=None):
    data = Path(data).resolve()
    evidence = evidence if evidence is not None else {}
    path = data / "postmaster.pid"
    lines, token, evidence["pid_file"] = _pid_record(path)
    if len(lines) < 6 or not _same_path(lines[1], data) or int(lines[3]) != port:
        raise RuntimeError("postmaster.pid не відповідає очікуваним каталогу/порту; запуск заборонено")
    operation = "lookup"
    try:
        process = psutil.Process(int(lines[0]))
        observed = evidence["process"] = {"pid": process.pid}
        operation = "is_running"
        if not process.is_running():
            raise _PidObservationError("PROCESS_NOT_RUNNING", "Процес із postmaster.pid уже не працює; повторіть перевірку START.", evidence)
        operation = "executable"
        observed["executable"] = executable = process.exe()
        if not isinstance(executable, str) or not executable or not Path(executable).is_absolute():
            observed["executable"] = None
            raise _PidObservationError("UNKNOWN_EXECUTABLE", "Шлях процесу з postmaster.pid не підтверджено; стан невідомий. Перевірте права інспекції та повторіть START.", evidence)
        operation = "name"
        name = process.name()
        observed["name"] = name if isinstance(name, str) else None
        operation = "create_time"
        observed["created"] = created = process.create_time()
        if not isinstance(created, (int, float)) or isinstance(created, bool) or not math.isfinite(created) or created <= 0:
            observed["created"] = None
            raise _PidObservationError("INVALID_CREATION_TIME", "Час створення процесу не підтверджено; стан невідомий. Перевірте права інспекції та повторіть START.", evidence)
        if not _same_path(executable, binary):
            pg_names = {"postgres", "postgres.exe", "pg_ctl", "pg_ctl.exe"}
            if not isinstance(name, str) or not name or name.casefold() in pg_names or Path(executable).name.casefold() in pg_names:
                raise _PidObservationError("UNEXPECTED_POSTGRES_EXECUTABLE", "Не підтверджено точний postgres.exe: PID може належати іншому PostgreSQL. Перевірте шлях процесу; запуск заблоковано.", evidence)
            operation = "foreign_data_directory_argument"
            arguments = process.cmdline()
            foreign_cwd = None
            for index, argument in enumerate(arguments[1:], 1):
                if argument in ("-D", "--pgdata"):
                    value = arguments[index + 1] if index + 1 < len(arguments) else ""
                elif argument.startswith("--pgdata="):
                    value = argument.partition("=")[2]
                elif argument.startswith("-D"):
                    value = argument[2:]
                else:
                    continue
                if not value:
                    raise _PidObservationError("AMBIGUOUS_DATA_OWNER", "Аргумент каталогу іншого процесу неповний; володіння не з'ясовано. Перевірте процес; другий запуск заблоковано.", evidence)
                candidate = Path(value)
                if not candidate.is_absolute():
                    foreign_cwd = process.cwd()
                    if not foreign_cwd or not Path(foreign_cwd).is_absolute():
                        raise _PidObservationError("AMBIGUOUS_DATA_OWNER", "Робочий каталог іншого процесу не підтверджено; другий запуск заблоковано.", evidence)
                    candidate = Path(foreign_cwd) / candidate
                if _same_path(candidate, data):
                    raise _PidObservationError("AMBIGUOUS_DATA_OWNER", "Інший executable має аргумент вибраного каталогу PostgreSQL; володіння не з'ясовано. Перевірте процес; другий запуск заблоковано.", evidence)
            # psutil caches creation time per object; use a fresh Process.
            operation = "foreign_identity_recheck"
            again = psutil.Process(process.pid)
            if (not again.is_running() or again.exe() != executable or again.name() != name
                    or again.create_time() != created or again.cmdline() != arguments
                    or (foreign_cwd is not None and again.cwd() != foreign_cwd) or _pid_record(path)[1] != token):
                raise _PidObservationError("IDENTITY_CHANGED", "PID або postmaster.pid змінився під час перевірки; повторіть START.", evidence)
            raise _PidObservationError("FOREIGN_LIVE_PID", "PID із postmaster.pid достовірно належить сторонньому процесу, а не PostgreSQL.", evidence)
        if abs(created - int(lines[2])) > 5:
            raise _PidObservationError("POSTGRES_START_TIME_MISMATCH", "PID PostgreSQL повторно використано або час процесу відрізняється", evidence)
        operation = "data_directory_argument"
        arguments = process.cmdline()
        if "-D" not in arguments or arguments.index("-D") + 1 >= len(arguments):
            raise RuntimeError("Процес PostgreSQL не має підтвердженого аргументу -D; автоматичний запуск заборонено")
        if not _same_path(arguments[arguments.index("-D") + 1], data):
            raise RuntimeError("Процес PostgreSQL використовує інший каталог даних; запуск заборонено")
        observed["data_directory"] = arguments[arguments.index("-D") + 1]
        if _pid_record(path)[1] != token:
            raise _PidObservationError("IDENTITY_CHANGED", "postmaster.pid змінився під час перевірки; повторіть START.", evidence)
    except (PermissionError, psutil.AccessDenied) as exc:
        evidence["inspection_error"] = {"operation": operation, "type": type(exc).__name__}
        raise _PidObservationError("ACCESS_DENIED", "Доступ до метаданих PID обмежено; особу процесу не встановлено. Перевірте права оператора та повторіть START.", evidence) from None
    except psutil.NoSuchProcess as exc:
        evidence["inspection_error"] = {"operation": operation, "type": type(exc).__name__}
        code = "PID_ABSENT_AT_LOOKUP" if operation == "lookup" else "EXITED_DURING_INSPECTION"
        raise _PidObservationError(code, "Процес із postmaster.pid відсутній." if operation == "lookup" else "Процес завершився під час перевірки; повторіть START.", evidence) from None
    except FileNotFoundError:
        raise _PidObservationError("IDENTITY_CHANGED", "postmaster.pid зник під час перевірки; повторіть START.", evidence) from None
    return {"pid": process.pid, "created": created, "executable": str(binary.resolve()),
            "data_directory": str(data), "port": port}


def _separate_service_members(inventory, selected_data, selected_port):
    """Prove a different running SCM cluster without requiring its private argv.

    A service PID alone is not enough. Require its exact live pg_ctl, a direct
    postmaster with matching ready lock, start time, data path and listener,
    and only direct postgres children of that postmaster. Never grant ownership
    of the selected cluster or infer absence from an inspection error.
    """
    proven = {}
    if os.name != "nt" or not selected_port:
        return proven
    processes = {row["pid"]: row for row in inventory["processes"] if row.get("pid")}
    for service in inventory["services"]:
        if service.get("status") != "running" or not service.get("pid"):
            continue
        try:
            ctl = processes[service["pid"]]
            binary = Path(service["executable"])
            directory = Path(service["data_directory"])
            if (not binary.is_absolute() or binary.name.lower() != "pg_ctl.exe"
                    or not directory.is_absolute() or _same_path(directory, selected_data)
                    or not _same_path(ctl["executable"], binary)):
                continue
            path = directory / "postmaster.pid"
            lines, token, record = _pid_record(path)
            if (len(lines) < 8 or lines[7].strip() != "ready"
                    or not _same_path(record["data_directory"], directory)
                    or record["port"] == int(selected_port)):
                continue
            master = processes[record["pid"]]
            server = binary.with_name("postgres.exe")
            if (not _same_path(master["executable"], server)
                    or not any(row["pid"] == master["pid"] and row["port"] == record["port"]
                               for row in inventory["listeners"])):
                continue

            def check(row, executable, parent=None):
                proc = psutil.Process(row["pid"])
                if (not proc.is_running() or not _same_path(proc.exe(), executable)
                        or not math.isfinite(row['created']) or row['created'] <= 0
                        or proc.create_time() != row["created"]
                        or (parent and (proc.ppid() != parent["pid"] or row["created"] < parent["created"]))):
                    raise ValueError("unconfirmed service member")

            check(ctl, binary)
            check(master, server, ctl)
            if abs(master["created"] - record["recorded_start"]) > 5:
                continue
            # The service -D may point to a config directory or have been
            # reconfigured since it started. Reuse the read-only PostgreSQL
            # probe, not the SCM path alone. An ambiguous redirect stays blocked.
            effective = Path(_command([server, "-C", "data_directory", "-D", directory]))
            if not effective.is_absolute() or not _same_path(effective, directory):
                continue
            members = [ctl, master]
            for row in processes.values():
                if row.get("parent_pid") == master["pid"] and _same_path(row.get("executable"), server):
                    check(row, server, master)
                    members.append(row)
            latest = psutil.win_service_get(service["name"]).as_dict()
            latest_binary, latest_data = _command_paths(latest["binpath"])
            if (latest["status"] != "running" or latest["pid"] != ctl["pid"]
                    or not _same_path(latest_binary, binary) or not _same_path(latest_data, directory)):
                continue
            check(ctl, binary)
            check(master, server, ctl)
            if _pid_token(path) != token:
                continue
            for row in members:
                proven[row["pid"]] = {"service_pid": ctl["pid"], "postmaster_pid": master["pid"],
                                      "port": record["port"], "data_directory": str(directory)}
        except (psutil.Error, OSError, TypeError, KeyError, ValueError, RuntimeError, subprocess.TimeoutExpired):
            # Incomplete corroboration leaves the original inspection error blocking.
            continue
    return proven


def _stopped_inventory_blocker(inventory, data, port=None):
    """A listener-free postmaster/pg_ctl is not a stopped cluster."""
    if inventory["errors"]:
        return "Повноту переліку служб/процесів/портів не підтверджено: " + "; ".join(inventory["errors"]) + ". Перевірте права інспекції та повторіть START."
    for service in inventory["services"]:
        if not service.get("data_directory") or _same_path(service["data_directory"], data):
            return "Службове володіння кластером не виключено; перевірте службу PostgreSQL у Windows Services."
    if port and any(entry.get("port") == int(port) for entry in inventory["listeners"]):
        return "Порт вибраного кластера вже прослуховує інший PostgreSQL; другий запуск заблоковано."
    separate = None
    for process in inventory["processes"]:
        if (process.get("inspection_error") == "AccessDenied" and process.get("executable")
                and not process.get("data_directory") and process.get("created") and process.get("parent_pid")):
            if separate is None:
                separate = _separate_service_members(inventory, data, port)
            if process.get("pid") in separate:
                process["verified_other_service"] = separate[process["pid"]]
                continue
        if process.get("inspection_error") or not process.get("executable") or not process.get("data_directory"):
            return f"Метадані PostgreSQL/pg_ctl PID {process.get('pid')} неповні ({process.get('inspection_error') or 'невідомий executable/data_directory'}); стан кластера невідомий. Перевірте права та повторіть START."
        if _same_path(process["data_directory"], data):
            return "Процес PostgreSQL/pg_ctl уже використовує вибраний каталог, навіть якщо порту ще немає. Дочекайтеся запуску; другий процес не запускається."
    return None


def _port_listeners(host, port):
    """Relevant loopback/wildcard bindings, including foreign/unknown owners."""
    # An IPv6 wildcard can also accept IPv4 on a dual-stack socket. Inspect
    # both wildcard families even for an explicit 127.0.0.1 target.
    addresses = {"0.0.0.0", "::"}
    addresses.update({"127.0.0.1"} if host == "127.0.0.1" else {"::1"} if host == "::1" else {"127.0.0.1", "::1"})
    return [{"host": row.laddr.ip, "port": row.laddr.port, "pid": row.pid}
            for row in psutil.net_connections(kind="tcp")
            if row.status == psutil.CONN_LISTEN and row.laddr.port == int(port) and row.laddr.ip in addresses]


def observe(root: Path, config: dict, identity=None):
    """Cheap read-only process observation; never implies authentication/DB health.

    Exact-process polling uses no services/subprocesses/SQL. Resolving a stale
    PID naming a foreign process additionally requires a fresh OS inventory.
    A listening socket alone cannot identify an existing PostgreSQL.
    """
    database = config.get("database", {})
    host, port = database.get("host"), database.get("port") or 5432
    if database.get("kind") != "postgresql" or host not in ("localhost", "127.0.0.1", "::1"):
        return {"status": "NOT_LOCAL", "ok": None, "reason": "База даних не є локальним PostgreSQL."}
    home, data = _paths(root, config)
    evidence = {}
    result = {"status": "UNKNOWN", "ok": None, "data_directory": str(data), "port": port,
              "database_connected": False, "listeners": [], "pid_evidence": evidence}
    try:
        result["listeners"] = listeners = _port_listeners(host, port)
        pid_file = data / "postmaster.pid"
        try:
            current = cluster_identity(data, home / "bin/postgres.exe", int(port), evidence=evidence)
        except _PidObservationError as exc:
            evidence["code"] = exc.code
            if exc.code not in ("FOREIGN_LIVE_PID", "PID_ABSENT_AT_LOOKUP"):
                return dict(result, status="ERROR" if exc.code in ("UNEXPECTED_POSTGRES_EXECUTABLE", "POSTGRES_START_TIME_MISMATCH") else "UNKNOWN",
                            reason=str(exc))
            if listeners:
                return dict(result, status="UNKNOWN" if any(row["pid"] is None for row in listeners) else "ERROR",
                    reason="Порт PostgreSQL зайнятий, але точний процес вибраного кластера не підтверджено. Перевірте власника порту; сторонній процес залишено без змін.")
            if exc.code == "FOREIGN_LIVE_PID":
                inventory = _inventory()
                result["stopped_check"] = inventory
                blocker = _stopped_inventory_blocker(inventory, data, port)
                if blocker:
                    return dict(result, reason=blocker)
                result["listeners"] = _port_listeners(host, port)
                if result["listeners"]:
                    return dict(result, status="UNKNOWN" if any(row["pid"] is None for row in result["listeners"]) else "ERROR",
                        reason="Під час перевірки з'явився власник порту PostgreSQL; повторний запуск заблоковано. Перевірте PID listener.")
                confirmation = {}
                try:
                    cluster_identity(data, home / "bin/postgres.exe", int(port), evidence=confirmation)
                except _PidObservationError as recheck:
                    if recheck.code != "FOREIGN_LIVE_PID" or confirmation != {key: value for key, value in evidence.items() if key != "code"}:
                        result["pid_recheck"] = dict(confirmation, code=recheck.code)
                        return dict(result, reason="Ідентичність PID змінилася після перевірки служб/процесів; повторіть START.")
                else:
                    return dict(result, reason="PostgreSQL з'явився під час перевірки; повторіть START для його повторного використання, без другого pg_ctl.")
            return dict(result, status="STOPPED", ok=False, stale_pid_file=True,
                reason="Вибраний PostgreSQL зупинено: " + str(exc) + " PID-файл не змінено; його блокування перевірить сам PostgreSQL через pg_ctl.")
        except (FileNotFoundError, psutil.NoSuchProcess):
            if listeners:
                return dict(result, status="ERROR", ok=False, reason="Порт PostgreSQL зайнятий, але точний процес вибраного кластера не підтверджено. Сторонній процес залишено без змін.")
            return dict(result, status="STOPPED", ok=False, stale_pid_file=pid_file.exists(),
                        reason="Вибраний PostgreSQL не працює; PID-файли не видалялися.")
        result["identity"] = current
        if any(row["pid"] is None for row in listeners):
            return dict(result, reason="Власника порту PostgreSQL не вдалося визначити; доступ до процесів обмежено.")
        if any(row["pid"] != current["pid"] for row in listeners):
            return dict(result, status="ERROR", ok=False, reason="Порт належить іншому процесу, ніж postmaster.pid вибраного кластера; підміна екземпляра заборонена.")
        if not listeners:
            return dict(result, reason="Точний процес PostgreSQL існує, але його порт ще не слухає. Другий процес не запускається; перевірте журнал або повторіть перевірку.")
        if identity and any(identity.get(key) != current.get(key) for key in ("pid", "created", "executable", "data_directory", "port")):
            return dict(result, reason="Процес PostgreSQL змінився після попередньої перевірки; повторіть перевірку з'єднання через START або RESTART для працюючого API.")
        if cluster_identity(data, home / "bin/postgres.exe", int(port)) != current:
            return dict(result, reason="Ідентичність процесу змінилася під час перевірки; повторіть START.")
        return dict(result, status="RUNNING", ok=True,
                    reason="Підтверджено PID, час створення, postgres.exe, каталог даних і власника порту; з'єднання з БД перевіряється окремо.")
    except (PermissionError, psutil.AccessDenied) as exc:
        evidence["inspection_error"] = {"operation": "pid_file_or_listeners", "type": type(exc).__name__}
        return dict(result, reason=f"Доступ до PID/процесу/порту PostgreSQL обмежено ({type(exc).__name__}); стан невідомий.")
    except psutil.NoSuchProcess:
        return dict(result, reason="PostgreSQL завершився під час перевірки; повторіть START.")
    except (OSError, ValueError, RuntimeError) as exc:
        from .runtime import sanitize
        return dict(result, status="ERROR", ok=False, reason=sanitize(exc))


def _pid_reason(reason, observation):
    """The existing runtime logger receives reason, not the full result."""
    evidence = (observation or {}).get("pid_evidence")
    if not evidence:
        return reason
    from .runtime import sanitize
    return sanitize(reason + " Діагностика PID: " + json.dumps(dict(evidence, listeners=observation.get("listeners", [])), ensure_ascii=False))


def start_existing(root: Path, config: dict, receipt_directory: Path):
    database = config.get("database", {})
    host, port = database.get("host"), database.get("port") or 5432
    base = {"attempted": False, "started": False, "automatic_stop": False}
    if database.get("kind") != "postgresql" or host not in ("localhost", "127.0.0.1", "::1"):
        return dict(base, status="NOT_LOCAL", ok=True, reason="PostgreSQL не є локальною залежністю цього комп'ютера")
    home, data = _paths(root, config)
    diagnostic = diagnose(root, config)
    selected = diagnostic["configured_cluster"]
    base["postgres_diagnostics"] = diagnostic

    def blocked(reason, **extra):
        return dict(base, status="BLOCKED", ok=False,
                    reason=_pid_reason(reason, extra.get("observation") or diagnostic.get("observation")), **extra)

    def running(observation, **extra):
        return dict(base, status="RUNNING", ok=True, identity=observation["identity"],
                    cluster_identity=selected["approval_identity"], observation=observation,
                    reason=_pid_reason("Повторно використовується точний наявний PostgreSQL. Перевіряємо справжнє з'єднання з БД.", observation), **extra)

    observation = diagnostic.get("observation") or observe(root, config)
    if observation["status"] in ("ERROR", "UNKNOWN"):
        return blocked(observation["reason"], observation=observation)
    if not selected.get("valid"):
        return dict(base, status="MISSING" if not home.is_dir() or not data.is_dir() else "BLOCKED", ok=False,
                    reason=selected.get("reason") or diagnostic["action"], observation=observation)
    if observation["status"] == "RUNNING":
        # Reuse performs no mutation, so a prior startup approval is unnecessary.
        # Physical identity and ownership of the listening socket were proved.
        return running(observation)
    if not selected.get("eligible"):
        return blocked(selected.get("reason") or diagnostic["action"], observation=observation)
    if not config.get("postgres_autostart", True):
        return dict(base, status="DISABLED", ok=False, reason="ARENA_POSTGRES_AUTOSTART вимкнено; вибраний PostgreSQL зупинено.", observation=observation)
    receipt_directory = Path(receipt_directory)
    approval_path = receipt_directory / "postgres-approved.json"
    approval_problem = None
    try:
        approval = json.loads(approval_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        approval_problem = "Існуючий кластер ще не погоджено оператором. Підтвердьте показаний точний кластер, щоб продовжити START."
    except (OSError, ValueError):
        approval_problem = "Не вдалося прочитати погодження кластера; підтвердьте його перевірену ідентичність повторно."
    else:
        if not isinstance(approval, dict) or approval.get("version") != 1 or approval.get("operator_approved") is not True or approval.get("identity") != selected["approval_identity"]:
            approval_problem = "Збережене погодження не відповідає поточному кластеру/версії/порту/БД. Потрібне повторне підтвердження."
    if approval_problem:
        return dict(base, status="AWAITING_POSTGRES_APPROVAL", ok=False, approval_required=True,
                    reason=_pid_reason(approval_problem, observation), observation=observation)
    binary, pg_ctl = home / "bin/postgres.exe", home / "bin/pg_ctl.exe"
    # postmaster.opts records a previous invocation. PostgreSQL only reuses its
    # contents in pg_ctl restart mode; they do not select a fresh start's binary
    # or data directory. In particular, copied clusters can retain old paths.
    # Never read, execute, rewrite or remove those historical options here.
    # The current binary/data/port/system identifier and approval are verified
    # independently above and again immediately before this explicit start.
    # Recheck service ownership, physical identity and live PID immediately before
    # the sole mutating command. A concurrently started exact cluster is reused.
    fresh = diagnose(root, config)
    if fresh["configured_cluster"].get("approval_identity") != selected["approval_identity"]:
        return blocked("Кластер змінився під час START; запуск скасовано. Повторіть START та перевірте нову ідентичність.")
    observation = fresh.get("observation") or observe(root, config)
    if observation["status"] == "RUNNING":
        return running(observation, raced_existing_start=True)
    if observation["status"] != "STOPPED":
        return blocked(observation["reason"], observation=observation)
    if not fresh["configured_cluster"].get("eligible"):
        return blocked(fresh["configured_cluster"].get("reason") or fresh["action"])
    # Confirm stopped ownership for every cold start, including missing PID
    # files. A postmaster may already be starting without a listening socket.
    try:
        pid_token = _pid_token(data / "postmaster.pid")
    except (OSError, ValueError, RuntimeError) as exc:
        return blocked(f"Не вдалося перевірити postmaster.pid перед запуском ({type(exc).__name__}); перевірте права та повторіть START.", observation=observation)
    final_inventory = _inventory()
    blocker = _stopped_inventory_blocker(final_inventory, data, port)
    if blocker:
        return blocked(blocker, observation=observation, start_inventory=final_inventory)
    service_keys = ("name", "executable", "data_directory", "status", "pid", "start_type")
    service_state = lambda rows: sorted((tuple(str(row.get(key)) for key in service_keys) for row in rows))
    if service_state(final_inventory["services"]) != service_state(fresh["services"]):
        return blocked("Перелік або стан служб PostgreSQL змінився перед запуском. Повторіть START і перевірте службове володіння.")
    try:
        final_listeners = _port_listeners(host, port)
    except (OSError, psutil.AccessDenied) as exc:
        return blocked(f"Не вдалося перевірити власника порту PostgreSQL перед запуском ({type(exc).__name__}). Перевірте права інспекції та повторіть START.", observation=observation)
    if final_listeners:
        observation = observe(root, config)
        if observation["status"] == "RUNNING":
            return running(observation, raced_existing_start=True)
        return blocked("Порт PostgreSQL зайнятий перед запуском. " + observation["reason"], observation=observation)
    try:
        changed_pid = _pid_token(data / "postmaster.pid") != pid_token
    except (OSError, ValueError, RuntimeError) as exc:
        return blocked(f"Не вдалося повторно прочитати postmaster.pid ({type(exc).__name__}); запуск скасовано. Перевірте права та повторіть START.", observation=observation)
    if changed_pid:
        observation = observe(root, config)
        if observation["status"] == "RUNNING":
            return running(observation, raced_existing_start=True)
        return blocked("postmaster.pid змінився перед запуском. " + observation["reason"], observation=observation)
    receipt_directory.mkdir(parents=True, exist_ok=True)
    # PostgreSQL's own server log stays a private operator artifact, never copied
    # into GUI/exported logs. Application GUI logs use the redaction pipeline.
    log = receipt_directory / "postgres-start.log"
    try:
        _command([pg_ctl, "-D", data, "-p", binary, "-l", log, "start", "-w", "-t", "30"], timeout=36)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        from .runtime import sanitize
        observation = observe(root, config)
        # A timeout may leave PostgreSQL starting/running. Never retry pg_ctl,
        # remove a PID file, or kill the process. A later START observes first.
        return dict(base, status="BLOCKED", ok=False, attempted=True, observation=observation,
                    log_path=str(log), reason=_pid_reason("pg_ctl не підтвердив готовність: " + sanitize(exc)
                    + f". Журнал PostgreSQL: {log}. Процеси не завершувалися. Повторний START спочатку перевірить наявний процес.", observation))
    observation = observe(root, config)
    if observation["status"] != "RUNNING":
        return dict(base, status="BLOCKED", ok=False, attempted=True, observation=observation,
                    log_path=str(log), reason=_pid_reason("pg_ctl завершився, але точний процес і власника порту не підтверджено: "
                    + observation["reason"] + f". Журнал PostgreSQL: {log}.", observation))
    receipt = {"status": "STARTED", "ok": True, "attempted": True, "started": True, "identity": observation["identity"],
               "cluster_identity": selected["approval_identity"], "observation": observation,
               "database": database, "automatic_stop": False,
               "reason": "Існуючий PostgreSQL запущено; STOP зупиняє лише Arena API, спільна БД продовжить працювати."}
    target = receipt_directory / "postgres-started.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)
    return receipt


def main():
    """Standalone read-only diagnostics for the target laptop."""
    import argparse
    import sys
    parser = argparse.ArgumentParser(description="Read-only Arena PostgreSQL diagnostics; never starts a cluster")
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    # Support direct execution by the backend interpreter on a portable install.
    scripts = str(Path(__file__).resolve().parents[1])
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from server_control.probe import inspect
    from server_control.postgres import diagnose as diagnostic
    from server_control.runtime import sanitize
    try:
        config = inspect(args.root, full=False)["config"]
        result = {"config": config, "postgres": diagnostic(args.root, config), "readonly": True}
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "readonly": True, "error": sanitize(exc)}, ensure_ascii=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
