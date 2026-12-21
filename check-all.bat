@echo off
REM ============================================================
REM Full check: backend tests + frontend checks + design tokens
REM
REM NOTE: keep this file ASCII-only. cmd.exe reads .bat in the OEM
REM codepage (GBK on zh-CN); UTF-8 Chinese here would be garbled and
REM break command parsing. chcp 65001 only affects console output.
REM
REM Usage:
REM   check-all.bat                 fast path (6 stages, ~2 min)
REM   check-all.bat -Probes         + layout/UI probes (~5 min, needs backend)
REM   check-all.bat -Coverage       + coverage report (slow)
REM   check-all.bat -All            everything
REM
REM Return: 0 = all green, 1 = something failed
REM
REM ## Design-token checks (2026-11-27 gate, REMOVED 2026-12-19)
REM
REM The three design-token checks (radius / color / fontsize) used to be
REM part of step 5. 2026-12-19 (UX overhaul, batch 0 / X0-1) they were
REM taken OUT of the gate on purpose: the new UI copies Zotero / Word style
REM dense layouts and the old token vocabulary blocks it.
REM The three scripts still exist in frontend/package.json for manual
REM checks ("npm run verify:*"); they just no longer fail this script.
REM
REM ## Why the probes are opt-in
REM
REM The *_verify_*.py scripts drive a real Edge via CDP and need the
REM backend on :8000. That is 3-5 minutes and a running server, which
REM is too much for a "did I break anything" loop. They run on -Probes
REM (and in the pre-push hook, which is the right place for slow checks).
REM ============================================================

chcp 65001 >nul
setlocal
cd /d "%~dp0"

REM ---------- args (shift loop; %* in a for-loop is fragile) ----------
set "COV=0"
set "PROBES=0"

:parse_args
if "%~1"=="" goto args_done
if /i "%~1"=="-Coverage" set "COV=1"
if /i "%~1"=="-Probes" set "PROBES=1"
if /i "%~1"=="-All" (
    set "COV=1"
    set "PROBES=1"
)
shift
goto parse_args
:args_done

REM ---------- locate Python ----------
REM Order matters: explicit override -> in-repo venv -> known local path.
REM Each test is a separate statement (no nested parentheses) so that
REM %PY% expands correctly without delayed expansion.
set "PY="

if defined SCIA_PYTHON if exist "%SCIA_PYTHON%" set "PY=%SCIA_PYTHON%"
if not defined PY if exist "%CD%\backend\.venv\Scripts\python.exe" set "PY=%CD%\backend\.venv\Scripts\python.exe"
if not defined PY if exist "%CD%\.venv\Scripts\python.exe" set "PY=%CD%\.venv\Scripts\python.exe"
if not defined PY if exist "D:\WEIA\venvs\scia-backend\Scripts\python.exe" set "PY=D:\WEIA\venvs\scia-backend\Scripts\python.exe"

if not defined PY (
    echo [ERROR] Python interpreter not found. Tried, in order:
    echo           1. %%SCIA_PYTHON%%
    echo           2. %CD%\backend\.venv\Scripts\python.exe
    echo           3. %CD%\.venv\Scripts\python.exe
    echo           4. D:\WEIA\venvs\scia-backend\Scripts\python.exe
    echo         Fix: set SCIA_PYTHON to your interpreter path,
    echo         or create a venv at backend\.venv.
    exit /b 1
)
echo [INFO] Python: %PY%

echo.
echo ============================================================
echo [0/7] Python syntax gate ^(invalid escape = error^)
echo ============================================================
REM Catches invalid escape sequences in non-raw strings ("\d", "\w").
REM They are warnings today, but:
REM   1. a future Python turns them into hard errors;
REM   2. pytest passes while printing them, so logs get noisy and nobody reads;
REM   3. this actually happened here -- pasting a regex like "\d{4}-\d{2}"
REM      into a docstring produces exactly this, all tests green.
REM
REM Why a script instead of `python -m compileall`:
REM   - compileall SKIPS files whose .pyc is newer than the .py. This repo has
REM     319 .py + 319 .pyc, so `compileall -q` finished in 0.58s by compiling
REM     NOTHING. Green but useless is worse than absent. `-f` works (4.25s) but
REM     relies on mtime; the script compiles each file deterministically (0.94s).
REM   - compileall exits 0 when a directory is missing (prints "Can't list ...")
REM     -- rename backend\scripts and the gate silently disappears.
REM
REM Why not `-W error::SyntaxWarning`: that only works on 3.12+. On 3.11 an
REM invalid escape is a DeprecationWarning. The script filters by MESSAGE
REM prefix, so it behaves the same on 3.11 / 3.12 / 3.13.
REM
REM NOTE: keep this file pure ASCII. cmd.exe parses .bat in the OEM codepage;
REM UTF-8 non-ASCII here would be mangled and could break commands.
"%PY%" backend\scripts\check_syntax.py
if errorlevel 1 (
    echo.
    echo [FAILED] Python syntax gate
    exit /b 1
)

REM Dependency lock consistency (2026-12-10). requirements.txt declared 4 packages
REM that were missing from requirements.lock for a month: pymupdf / python-pptx /
REM latex2mathml / mcp. All four are imported lazily inside functions, so the app
REM starts fine and every test passes -- only a user hitting PDF parsing, PPT export,
REM formula-to-Word or MCP tools sees ModuleNotFoundError. And the lockfile's own
REM header tells people to "use requirements.lock for reproducible installs".
REM
REM Runs in ~50ms, right after the syntax gate so it fails before the slow stages.
"%PY%" backend\scripts\check_lock.py
if errorlevel 1 (
    echo.
    echo [FAILED] dependency lock is out of date
    exit /b 1
)

echo.
echo ============================================================
echo [1/7] Backend tests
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
echo [2/7] Frontend type-check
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
echo [3/7] Frontend unit tests
echo ============================================================
REM test:ci (not test) - it wraps vitest and tells apart "an assertion
REM failed" from "vitest could not write its temp module cache on Windows"
REM (EPERM, cross-worker write to the same sha1 file). The plain `npm run
REM test` goes red ~1 in 6 runs on Windows with zero test failures.
REM It also refuses to pass unless all spec files actually ran.
call npm run test:ci
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] Frontend unit tests
    exit /b 1
)

echo.
echo ============================================================
echo [4/7] Frontend build ^(dist + dist-server^)
echo ============================================================
call npm run build
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] Frontend build
    exit /b 1
)
REM 2026-12-21 (audit P1-1): also rebuild the sub-path bundle (dist-server,
REM base=/scia/) so it never goes stale again. The packaging script
REM (_pack/_tool) refuses a dist-server older than src; deploy_server.sh now
REM checks freshness too. Costs ~15 s.
call npm run build:server
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] Frontend build:server ^(dist-server^)
    exit /b 1
)

echo.
echo ============================================================
echo [5/7] Tokens + docs paths ^(z-index/docpaths/pagehead/copy/enums/scoped-css^)
echo ============================================================
REM 2026-12-19: the three token checks (radius / color / fontsize) are no
REM longer part of this gate (see the header note). Manual only.
REM G3 (2026-12-10): floating layers must use var(--z-*), not raw numbers.
REM Before this gate there were 11 different z-index values (0/1/2/3/6/10/20/
REM 2000/2001/2100/2200/2599/2600/3000); a new layer could only guess a bigger
REM number, so nobody knew what covers what. Inline layers (<= 20) stay allowed.
call npm run verify:zindex
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] verify:zindex
    exit /b 1
)
REM 2026-12-13: docs must not point at scripts that no longer exist.
REM "Cleanup leaves tails" is this repo's most repeated defect: after the
REM 2026-12-12 purge, four kinds of references went stale at once (verify
REM scripts, the acceptance table, README, .env.example). 2026-12-13 the
REM AGENTS.md split found three more (_probe-reviews-overflow.mjs, two
REM smoke commands missing _tool/, the packaging script). Static scan, no browser.
call npm run verify:docpaths
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] verify:docpaths
    exit /b 1
)
REM B2-4: page header must come from PageShell (static scan, no browser needed)
call npm run verify:pagehead
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] verify:pagehead
    exit /b 1
)
REM A6: no "one-click paper" copy, and every generation page must say
REM what material it actually reads. Static scan, no browser needed.
call npm run verify:copy
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] verify:copy
    exit /b 1
)
REM D1: the scale numbers in AGENTS.md (API paths/ops, src files, routes,
REM migrations, demo-DB row counts, docs count) are checked against reality.
REM It shells out to the backend python for openapi() and sqlite, ~12s.
call npm run verify:numbers
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] verify:numbers
    exit /b 1
)
REM C2: every library-wide GET without paging params must be classified in
REM frontend/scripts/skeleton-budget.json (bounded / scoped / sensitive / exempt).
REM A new aggregate endpoint stays red until someone judges it. ~12s (imports app).
call npm run verify:skeleton
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] verify:skeleton
    exit /b 1
)
REM Backend enums must match the frontend label map one-for-one (2026-12-11).
REM A new status value with no label shows the raw English code in the UI.
call npm run verify:enums
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] verify:enums
    exit /b 1
)
REM C3/C4 (2026-12-11): a rule written inside "<style scoped src=...>" that
REM targets ANOTHER page's classes compiles fine, passes every static check,
REM and silently does nothing. Two features were dead for half an hour because
REM of it. Static scan, <1s.
call npm run verify:scoped-css
if errorlevel 1 (
    popd
    echo.
    echo [FAILED] verify:scoped-css
    exit /b 1
)
popd

REM ---------- optional: layout / UI probes ----------
if "%PROBES%"=="0" (
    echo.
    echo [INFO] Layout probes skipped. Add -Probes to run them
    echo        ^(needs backend on :8000, ~5 min^).
    goto probes_done
)

echo.
echo ============================================================
echo [6/7] Layout probes ^(needs backend on :8000^)
echo ============================================================
"%PY%" -c "import sys,httpx;sys.exit(0 if httpx.get('http://127.0.0.1:8000/readyz',trust_env=False,timeout=5).status_code==200 else 1)" 2>nul
if errorlevel 1 (
    echo [SKIP] Backend not reachable on :8000.
    echo        Start it first: start-demo.bat
    goto probes_done
)

REM Each probe exits 1 on failure. Order: fast/structural first, then
REM the heavier DOM-driving ones, so a trivial break fails early.
REM
REM The two _smoke_*_get.py scripts are the API sweep (2026-12-09):
REM   _smoke_all_get.py   - 78 path-param-free GETs, catches HTTP_404 / 5xx
REM   _smoke_param_get.py - 61 GETs with real ids from the DB, prefers the
REM                         caller's own rows so a 404 means a real defect
REM Both judge by the business `code` field, not the status: `HTTP_404`
REM means "route not mounted", `XXX_NOT_FOUND` is a normal permission deny.
REM
REM The probe directory name is non-ASCII (Chinese), and it must NOT
REM appear as a literal in this file - cmd.exe parses .bat in the OEM
REM codepage, so a UTF-8 Chinese path here would be garbled and the
REM commands would break. Find the directory by a known file instead.
REM D4 (2026-12-10): probes moved into a "_tool" subdirectory, so the sentinel
REM file is now "<dir>/_tool/_verify_empty.py". Keep looking for that one file --
REM it is the cheapest way to find the dir without spelling its Chinese name.
set "PROBEDIR="
for /d %%D in (*) do if exist "%%D\_tool\_verify_empty.py" set "PROBEDIR=%%D"

if not defined PROBEDIR (
    echo [SKIP] probe directory not found ^(no */_tool/_verify_empty.py^)
    goto probes_done
)
echo [INFO] Probe directory: %PROBEDIR%\_tool

REM B3 (2026-12-10): _smoke_write_path.py is in this list. It starts its own
REM throwaway backend on :8011 against a COPY of the demo DB, so it neither
REM needs :8000 nor touches the real data. Slow (~3 min). It fails when an
REM endpoint is writable with someone else's id, or broken for its own owner.
for %%P in (
    _verify_layout.py
    _verify_empty.py
    _verify_undo.py
    _verify_focus.py
    _verify_anchor_role.py
    _verify_terms_copy.py
    _verify_search_paging.py
    _verify_pipeline.py
    _verify_control.py
    _smoke_all_get.py
    _smoke_param_get.py
    _smoke_write_path.py
) do (
    echo.
    echo --- %%P ---
    "%PY%" "%PROBEDIR%\_tool\%%P"
    if errorlevel 1 (
        echo.
        echo [FAILED] %%P
        exit /b 1
    )
)

:probes_done

if "%COV%"=="1" (
    echo.
    echo ============================================================
    echo [COV] Coverage report ^(report only, no threshold^)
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
