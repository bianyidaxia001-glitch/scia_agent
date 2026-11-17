@echo off
REM Install Python dependencies for the demo. Double-click to run.
REM This file must stay ASCII-only (cmd.exe reads .bat as GBK on zh-CN).

chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================================
echo   Installing Python dependencies (one time, about 3-5 min)
echo ============================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python not found in PATH.
    echo.
    echo   Please install Python 3.12 or newer from:
    echo     https://www.python.org/downloads/
    echo   IMPORTANT: check "Add python.exe to PATH" during install.
    echo   Then close this window, open a new one, and run again.
    echo.
    pause
    exit /b 1
)

python --version
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create venv.
        pause
        exit /b 1
    )
) else (
    echo [1/2] Virtual environment already exists, skipping.
)

echo.
echo [2/2] Installing dependencies...
echo   Using a China mirror for speed. This may take a few minutes.
echo   Includes runtime + test dependencies (requirements-dev.txt).
echo.
.venv\Scripts\python.exe -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple
.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

if errorlevel 1 (
    echo.
    echo [ERROR] Installation failed. See messages above.
    echo   Try running this file again, or check your network.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo   Done. Now double-click start-demo.bat to launch.
echo ============================================================
echo.
pause
endlocal
