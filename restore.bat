@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================
echo   Restore  -  database + file storage
echo ============================================
echo   Repo : %CD%
echo.
echo   Stop the backend BEFORE restoring.
echo   (restore refuses to run while port 8000 is busy)
echo.

set "PY=D:/WEIA/venvs/scia-backend/Scripts/python.exe"
if not exist "%PY%" (
    echo [ERROR] Python not found at %PY%
    pause
    exit /b 1
)

"%PY%" backend\scripts\restore.py --list
echo.
set /p PICK=Type backup folder name (or press Enter for LATEST): 
echo.

if "%PICK%"=="" (
    "%PY%" backend\scripts\restore.py --latest
) else (
    "%PY%" backend\scripts\restore.py --from %PICK%
)
set RC=%ERRORLEVEL%

echo.
if %RC% neq 0 (
    echo RESTORE FAILED - see message above
) else (
    echo Restore finished. Start the backend again: start-demo.bat
)
echo.
pause
exit /b %RC%
