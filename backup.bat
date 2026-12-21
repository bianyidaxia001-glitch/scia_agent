@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   Backup  -  database + file storage
echo ============================================
echo   Repo : %CD%
echo.

REM Locate Python (2026-12-21): no longer hard-wired to one dev machine path.
REM Order: SCIA_PYTHON env -> in-repo venv -> known local venv -> python on PATH.
set "PY="
if defined SCIA_PYTHON if exist "%SCIA_PYTHON%" set "PY=%SCIA_PYTHON%"
if not defined PY if exist "%CD%\backend\.venv\Scripts\python.exe" set "PY=%CD%\backend\.venv\Scripts\python.exe"
if not defined PY if exist "%CD%\.venv\Scripts\python.exe" set "PY=%CD%\.venv\Scripts\python.exe"
if not defined PY if exist "D:\WEIA\venvs\scia-backend\Scripts\python.exe" set "PY=D:\WEIA\venvs\scia-backend\Scripts\python.exe"
if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo [ERROR] Python not found.
    echo         Fix: set SCIA_PYTHON to your python.exe, or create a venv at backend\.venv.
    pause
    exit /b 1
)

"%PY%" backend\scripts\backup.py %*
set RC=%ERRORLEVEL%
echo.
if %RC% neq 0 (
    echo BACKUP FAILED - see message above
) else (
    echo Backup is done. Copies are kept in _backups\
)
echo.
pause
exit /b %RC%
