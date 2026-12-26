@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion

REM =========================================
REM Game Server Startup with PostgreSQL + Alembic
REM =========================================

cd /d %~dp0

title Game Server Startup
color 0A

REM === Settings ===
set "PG_PATH=D:\Games\pgsql"
set "PG_DATA=%PG_PATH%\data"
set "PG_PORT=5432"

REM Use Python from Server\.venv exactly like the old startup script.
set "PYTHON_PATH=%~dp0.venv\Scripts\python.exe"

REM Database used by the server.
set "DB_NAME=hero_manager"
set "DB_USER=postgres"

REM API
set "API_HOST=0.0.0.0"
set "API_PORT=8081"

REM Arena V2 authoring workflow:
REM 1. Edit the arena in Godot.
REM 2. Select AuthoringRoot.
REM 3. Export Arena JSON.
REM 4. Run this script.
REM This preflight only processes an already-exported JSON file.
set "ARENA_ID=arena_skirmish_v2"
set "ARENA_JSON=%~dp0data\combat_v2\arenas\arena_skirmish_v2.json"
set "ARENA_STAMP=%~dp0data\combat_v2\arenas\.arena_skirmish_v2.validated.stamp"
set "PENDING_ARENA_CHECKSUM=sha256:0000000000000000000000000000000000000000000000000000000000000000"
set "SKIP_ARENA_CHECK=0"
if /I "%~1"=="--skip-arena-check" set "SKIP_ARENA_CHECK=1"

echo =========================================
echo   GAME SERVER STARTUP
echo =========================================
echo.

REM === 1. Check Python in .venv ===
if not exist "%PYTHON_PATH%" (
    echo [ERROR] Python not found in .venv:
    echo %PYTHON_PATH%
    echo.
    echo Create or restore Server\.venv first.
    pause
    exit /b 1
)

REM === Arena V2 checksum / validation preflight ===
if "%SKIP_ARENA_CHECK%"=="1" (
    echo [ARENA][WARN] Arena V2 preflight skipped by --skip-arena-check.
    echo.
    goto :arena_done
)

echo [ARENA] Checking Arena V2 JSON...
echo [ARENA] JSON: %ARENA_JSON%
echo [ARENA] Stamp: %ARENA_STAMP%

if not exist "%ARENA_JSON%" (
    echo [ARENA][ERROR] Arena JSON not found. Server will not start.
    echo %ARENA_JSON%
    pause
    exit /b 1
)

set "ARENA_NEEDS_PROCESSING=0"
if "%FORCE_ARENA_VALIDATE%"=="1" (
    echo [ARENA] FORCE_ARENA_VALIDATE=1 detected.
    set "ARENA_NEEDS_PROCESSING=1"
)

if not exist "%ARENA_STAMP%" (
    echo [ARENA] Validation stamp is missing.
    set "ARENA_NEEDS_PROCESSING=1"
)

findstr /C:"%PENDING_ARENA_CHECKSUM%" "%ARENA_JSON%" >nul
if %errorlevel%==0 (
    echo [ARENA] Pending checksum detected.
    set "ARENA_NEEDS_PROCESSING=1"
)

if exist "%ARENA_STAMP%" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "if ((Get-Item '%ARENA_JSON%').LastWriteTimeUtc -gt (Get-Item '%ARENA_STAMP%').LastWriteTimeUtc) { exit 2 } else { exit 0 }"
    if "!errorlevel!"=="2" (
        echo [ARENA] JSON newer than validation stamp.
        set "ARENA_NEEDS_PROCESSING=1"
    ) else if not "!errorlevel!"=="0" (
        echo [ARENA][ERROR] Could not compare arena JSON and stamp timestamps.
        pause
        exit /b 1
    )
)

if "%ARENA_NEEDS_PROCESSING%"=="0" (
    echo [ARENA] Arena JSON unchanged; skipping checksum update.
    echo [ARENA] To force validation: set FORCE_ARENA_VALIDATE=1
    echo.
    goto :arena_done
)

echo [ARENA] Updating checksum...
"%PYTHON_PATH%" scripts\update_arena_checksum.py %ARENA_ID%
if %errorlevel% neq 0 (
    echo [ARENA][ERROR] Checksum update failed. Server will not start.
    pause
    exit /b 1
)

echo [ARENA] Validating arena...
"%PYTHON_PATH%" scripts\validate_arena.py %ARENA_ID%
if %errorlevel% neq 0 (
    echo [ARENA][ERROR] Validation failed. Server will not start.
    pause
    exit /b 1
)

echo [ARENA] OK.
>"%ARENA_STAMP%" echo validated %ARENA_ID% %date% %time%
echo [ARENA] Stamp updated: %ARENA_STAMP%
echo.

:arena_done

REM === 2. Check whether PostgreSQL is already running ===
echo [1/5] Checking whether PostgreSQL is already running...
netstat -ano | findstr :%PG_PORT% >nul
if %errorlevel%==0 (
    echo PostgreSQL is already running.
) else (
    echo PostgreSQL is not running. Starting...
    "%PG_PATH%\bin\pg_ctl.exe" -D "%PG_DATA%" start
    REM Do not check errorlevel here because this local setup can return non-zero even when DB starts.
)

echo.

REM === 3. Wait for PostgreSQL readiness ===
echo [2/5] Waiting for PostgreSQL readiness...
set "DB_READY=0"

for /L %%i in (1,1,20) do (
    "%PG_PATH%\bin\psql.exe" -U %DB_USER% -d %DB_NAME% -c "SELECT 1;" >nul 2>&1
    if not errorlevel 1 (
        set "DB_READY=1"
        goto :db_ready
    )
    timeout /t 2 >nul
)

:db_ready
if "%DB_READY%"=="0" (
    echo [ERROR] PostgreSQL did not become available in time.
    echo Check:
    echo 1. whether DB_NAME is correct
    echo 2. whether PostgreSQL actually started
    echo 3. whether psql can connect to %DB_NAME%
    pause
    exit /b 1
)

echo PostgreSQL is ready.
echo.

REM === 4. Stop old uvicorn if it is running ===
echo [3/5] Checking whether uvicorn is already running...
tasklist | findstr uvicorn.exe >nul
if %errorlevel%==0 (
    echo Found running uvicorn. Stopping...
    taskkill /f /im uvicorn.exe >nul 2>&1
    timeout /t 2 >nul
) else (
    echo Uvicorn is not running.
)
echo.

REM === 5. Run Alembic migrations ===
echo [4/5] Running Alembic migrations...
"%PYTHON_PATH%" -m alembic upgrade head
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Migrations failed.
    echo Server will NOT start with an invalid DB schema.
    pause
    exit /b 1
)

echo Migrations applied successfully.
echo.

REM === 6. Start FastAPI/Uvicorn ===
echo [5/5] Starting Python server...
echo [SERVER] Starting FastAPI at http://%API_HOST%:%API_PORT%
"%PYTHON_PATH%" -m uvicorn app.main:app --host %API_HOST% --port %API_PORT% --reload

echo.
echo Server stopped.
pause
exit /b 0
