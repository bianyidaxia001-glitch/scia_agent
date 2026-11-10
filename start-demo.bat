@echo off
REM One-click demo launcher (double-click to run).
REM Arguments are passed through to start-demo.ps1, e.g.:
REM   start-demo.bat -Stop
REM   start-demo.bat -Status
REM   start-demo.bat -Check
REM   start-demo.bat -Dev      (two-port mode, needs Node installed)
REM
REM -ExecutionPolicy Bypass only affects this single invocation;
REM it does not change the machine-wide setting.
REM
REM NOTE 1: keep this file ASCII-only. cmd.exe reads .bat in the OEM
REM codepage (GBK on zh-CN), so UTF-8 Chinese here would be garbled
REM and break command parsing.
REM
REM NOTE 2: chcp 65001 switches the console to UTF-8 so that the
REM Chinese output of start-demo.ps1 and the Python check script
REM renders correctly instead of mojibake.

chcp 65001 >nul
setlocal
cd /d "%~dp0"

where powershell >nul 2>nul
if errorlevel 1 (
    echo [ERROR] powershell.exe not found. Please run this on Windows.
    pause
    exit /b 1
)

set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-demo.ps1" %*

if errorlevel 1 (
    echo.
    echo [ERROR] Startup reported an error. See the output above.
    pause
)
endlocal
