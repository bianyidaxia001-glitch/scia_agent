@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   Backup  -  database + file storage
echo ============================================
echo   Repo : %CD%
echo.

set "PY=D:/WEIA/venvs/scia-backend/Scripts/python.exe"
if not exist "%PY%" (
    echo [ERROR] Python not found at %PY%
    echo         Edit this file and set PY to your interpreter.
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
