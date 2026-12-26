@echo off
setlocal

REM Generate runtime contract snapshot.
REM
REM Usage (server machine):
REM   scripts\generate_runtime_contract.bat "D:\Games\Server"
REM   scripts\generate_runtime_contract.bat "D:\Games\Server" "D:\Games\Server\docs\runtime_contract_snapshot.md"
REM
REM Usage (workspace default):
REM   scripts\generate_runtime_contract.bat

cd /d "%~dp0\.."

set "SERVER_DIR=%~1"
set "OUT_PATH=%~2"

REM Allow overriding python launcher (example: set PYTHON_EXE=C:\Python311\python.exe)
if "%PYTHON_EXE%"=="" set "PYTHON_EXE=python"

if "%SERVER_DIR%"=="" (
  "%PYTHON_EXE%" scripts\generate_runtime_contract.py
) else (
  if "%OUT_PATH%"=="" (
    "%PYTHON_EXE%" scripts\generate_runtime_contract.py --server-dir "%SERVER_DIR%"
  ) else (
    "%PYTHON_EXE%" scripts\generate_runtime_contract.py --server-dir "%SERVER_DIR%" --output "%OUT_PATH%"
  )
)

endlocal
