@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
set "ARENA_ROOT=%~dp0"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
cd /d "%ARENA_ROOT%"
title ARENA SERVER CONTROL CENTER
rem The panel owns its GUI interpreter; START resolves the backend interpreter separately.
for %%P in ("%ARENA_ROOT%runtime\python\python.exe" "%ARENA_ROOT%.codex-venv\Scripts\python.exe" "%ARENA_ROOT%Server\.venv\Scripts\python.exe" "%ARENA_ROOT%Server\venv\Scripts\python.exe" "%ARENA_ROOT%Server.venv\Scripts\python.exe" "%ARENA_ROOT%.venv\Scripts\python.exe" "%ARENA_ROOT%venv\Scripts\python.exe" "%ARENA_ROOT%Server\.venv-baseline\Scripts\python.exe") do (
  if exist "%%~P" (
    "%%~P" -B "%ARENA_ROOT%scripts\server_control_bootstrap.py"
    if errorlevel 1 goto launch_failed
    exit /b 0
  )
)
rem Recognized source layout: this named panel folder sits beside Server.
rem An existing broken own Server must never fall through to a sibling install.
if exist "%ARENA_ROOT%Server" goto no_python
for %%R in ("%ARENA_ROOT:~0,-1%") do set "ARENA_DIR_NAME=%%~nxR"
if /I "%ARENA_DIR_NAME%"=="ARENA_SERVER_ONE_LUNCHER" goto recognized_split
if /I "%ARENA_DIR_NAME%"=="ARENA_SERVER_CONTROL_CENTER" goto recognized_split
goto no_python
:recognized_split
if not exist "%ARENA_ROOT%..\Server\app\main.py" goto no_python
for %%P in ("%ARENA_ROOT%..\Server\.venv\Scripts\python.exe" "%ARENA_ROOT%..\Server\venv\Scripts\python.exe" "%ARENA_ROOT%..\Server.venv\Scripts\python.exe" "%ARENA_ROOT%..\.codex-venv\Scripts\python.exe" "%ARENA_ROOT%..\.venv\Scripts\python.exe" "%ARENA_ROOT%..\venv\Scripts\python.exe" "%ARENA_ROOT%..\Server\.venv-baseline\Scripts\python.exe") do (
  if exist "%%~P" (
    "%%~P" -B "%ARENA_ROOT%scripts\server_control_bootstrap.py"
    if errorlevel 1 goto launch_failed
    exit /b 0
  )
)
:no_python
echo [ПОМИЛКА] Не знайдено Python цієї установки.
echo Відновіть Server\.venv або runtime\python. Див. OPERATOR_GUIDE_UK.txt
pause
exit /b 11
:launch_failed
set "ARENA_EXIT=%errorlevel%"
echo [ПОМИЛКА] Вибраний Python або консоль не запустилися. Причина наведена вище.
pause
exit /b %ARENA_EXIT%

