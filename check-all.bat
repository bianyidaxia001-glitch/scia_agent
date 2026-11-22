@echo off
REM ============================================================
REM Full check: backend tests + frontend type-check + unit tests + build
REM
REM NOTE: keep this file ASCII-only. cmd.exe reads .bat in the OEM
REM codepage (GBK on zh-CN); UTF-8 Chinese here would be garbled and
REM break command parsing. chcp 65001 only affects console output.
REM
REM Usage:  check-all.bat
REM Return: 0 = all green, 1 = something failed
REM ============================================================

chcp 65001 >nul
setlocal
cd /d "%~dp0"

REM Optional 5th stage: coverage report (slow). Usage: check-all.bat -Coverage
set "COV=0"
if /i "%~1"=="-Coverage" set "COV=1"

if "%SCIA_PYTHON%"=="" (
    set "PY=D:\WEIA\venvs\scia-backend\Scripts\python.exe"
) else (
    set "PY=%SCIA_PYTHON%"
)

if not exist "%PY%" (
    echo [ERROR] Python not found: %PY%
    echo         Set SCIA_PYTHON to your interpreter path.
    exit /b 1
)

echo.
echo ============================================================
echo [1/4] Backend tests
echo ============================================================
pushd backend
"%PY%" -m pytest tests -o addopts="" --tb=short
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] Backend tests
    exit /b 1
)
popd

echo.
echo ============================================================
echo [2/4] Frontend type-check
echo ============================================================
pushd frontend
call npm run type-check
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] Frontend type-check
    exit /b 1
)

echo.
echo ============================================================
echo [3/4] Frontend unit tests
echo ============================================================
call npm run test
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] Frontend unit tests
    exit /b 1
)

echo.
echo ============================================================
echo [4/4] Frontend build
echo ============================================================
call npm run build
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] Frontend build
    exit /b 1
)
popd

if "%COV%"=="1" (
    echo.
    echo ============================================================
    echo [5/5] Coverage report ^(report only, no threshold^)
    echo ============================================================
    pushd backend
    "%PY%" -m pytest tests -o addopts="" --cov=app --cov-report=term-missing:skip-covered -q
    popd
    pushd frontend
    if not exist ".tmp" mkdir ".tmp"
    set "TMPDIR=%CD%\.tmp"
    set "TEMP=%CD%\.tmp"
    set "TMP=%CD%\.tmp"
    call npx vitest run --coverage --coverage.reporter=text-summary
    popd
    echo.
    echo [INFO] Coverage written: backend .coverage.json / frontend coverage/
)

echo.
echo ============================================================
echo ALL CHECKS PASSED
echo ============================================================
exit /b 0
