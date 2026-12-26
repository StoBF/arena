@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ARENA_DIAG_HOME=D:\Games"
if exist "%~dp0pgsql\data\PG_VERSION" if exist "%~dp0Server\" set "ARENA_DIAG_HOME=%~dp0."
set "ARENA_DIAG_PY="
for %%F in ("%ARENA_DIAG_HOME%\Server\.venv\Scripts\python.exe" "%ARENA_DIAG_HOME%\Server.venv\Scripts\python.exe" "%ARENA_DIAG_HOME%\runtime\python\python.exe") do if not defined ARENA_DIAG_PY if exist "%%~fF" (
    "%%~fF" -I -B -c "import psutil" >nul 2>nul
    if not errorlevel 1 set "ARENA_DIAG_PY=%%~fF"
)
if not defined ARENA_DIAG_PY (
    echo Cannot run diagnostics: Arena Python with psutil was not found under "%ARENA_DIAG_HOME%".
    pause
    exit /b 1
)
"%ARENA_DIAG_PY%" -I -B -X utf8 -c "import pathlib,sys; p=pathlib.Path(sys.argv[1]); src=p.read_text(encoding='utf-8-sig').split('\n#==ARENA_PYTHON==\n',1)[1]; exec(compile(src,str(p),'exec'))" "%~f0"
set "ARENA_DIAG_RESULT=%errorlevel%"
pause
exit /b %ARENA_DIAG_RESULT%
#==ARENA_PYTHON==
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import psutil

root = Path(os.environ["ARENA_DIAG_HOME"]).resolve()
data = root / "pgsql" / "data"

def iso(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat()

def read(action):
    try:
        return action()
    except (OSError, ValueError, OverflowError, psutil.Error) as exc:
        return {"error": type(exc).__name__}

def pid_file():
    lines = (data / "postmaster.pid").read_text(encoding="utf-8-sig").splitlines()
    def field(index):
        return lines[index] if len(lines) > index else None
    return {"pid": field(0), "data_directory": field(1), "start_epoch": field(2),
            "port": field(3), "status": field(7)}

def owner(pid):
    process = psutil.Process(pid)
    values = {"pid": pid, "name": read(process.name), "exe": read(process.exe),
              "created_utc": read(lambda: iso(process.create_time()))}
    if str(values["name"]).lower() in ("postgres.exe", "pg_ctl.exe"):
        def data_arg():
            args = process.cmdline()
            return next((args[i + 1] for i in range(len(args) - 1) if args[i] == "-D"), None)
        values["data_argument"] = read(data_arg)
    return values

def postgres_processes():
    result = []
    for proc in psutil.process_iter(["name"]):
        if str(proc.info["name"]).lower() in ("postgres.exe", "pg_ctl.exe"):
            result.append(read(lambda: owner(proc.pid)))
    return result

def listeners(ports):
    result = []
    for item in psutil.net_connections(kind="tcp"):
        if item.status == psutil.CONN_LISTEN and item.laddr.port in ports:
            row = {"address": item.laddr.ip, "port": item.laddr.port, "pid": item.pid}
            row["owner"] = read(lambda: owner(item.pid)) if item.pid else None
            result.append(row)
    return result

def services():
    result = []
    for entry in psutil.win_service_iter():
        details = read(entry.as_dict)
        if "error" in details:
            result.append({"service": entry.name(), "inspection": details})
            continue
        if any("postgres" in str(details.get(key, "")).lower() or
               "pg_ctl" in str(details.get(key, "")).lower() for key in ("name", "display_name", "binpath")):
            result.append({key: details.get(key) for key in ("name", "status", "pid")})
    return result

def snapshot():
    record = read(pid_file)
    ports = {5432, 8081}
    if str(record.get("port", "")).isdigit():
        ports.add(int(record["port"]))
    pid = record.get("pid")
    return {"time_utc": iso(time.time()), "pid_file": record,
            "pid_file_process": read(lambda: owner(int(pid))) if str(pid or "").isdigit() and int(pid)>0 else None,
            "postgres_processes": read(postgres_processes), "tcp_listeners": read(lambda: listeners(ports))}

def disk_info(path):
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "modified_utc": iso(path.stat().st_mtime)}

def main():
    report = {"installation": str(root), "postgres_data_checked": str(data),
              "expected_postgres_exe": str(root / "pgsql/bin/postgres.exe"),
              "diagnostic_python": sys.executable, "snapshots": [snapshot()]}
    report["postgres_services"] = read(services)
    report["files_on_disk_only"] = {
        str(path.relative_to(root)): read(lambda: disk_info(path))
        for path in (root / "start_server.bat", root / "scripts/server_control/postgres.py",
                     root / "scripts/server_control/runtime.py", root / "scripts/server_control_bootstrap.py")
    }
    time.sleep(2)
    report["snapshots"].append(snapshot())
    name = "arena-postgres-check-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json"
    for folder in (Path(sys.argv[1]).resolve().parent, Path(tempfile.gettempdir())):
        path = folder / name
        try:
            with path.open("x", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2)
        except OSError:
            continue
        print("Report saved:", path, flush=True)
        return
    print(json.dumps(report, ensure_ascii=True, indent=2))
    raise SystemExit("Cannot save the report. The findings are printed above.")

if __name__ == "__main__":
    main()
