@echo off
REM ============================================================
REM  One-click push: GitHub (origin) + Gitee (gitee)
REM
REM  WHY THIS FILE WAS REWRITTEN (2026-12-03)
REM  ----------------------------------------
REM  The old version pushed a hard-coded branch name "main".
REM  The actual work moved to the branch "ui-redesign", so
REM  `git push origin main` answered "Everything up-to-date"
REM  and exited 0 -- the script printed DONE while nothing was
REM  uploaded at all. It did not crash, it silently did nothing.
REM
REM  Two rules this version follows:
REM    1. Push the branch you are ON, never a hard-coded name.
REM    2. Never trust the exit code. After each push, compare
REM       the local sha with the remote sha and say so.
REM
REM  NOTE: keep this file ASCII-only.  cmd.exe reads .bat files
REM  in the OEM code page (936 on zh-CN), so UTF-8 Chinese here
REM  would be garbled and can break command parsing.
REM
REM  USAGE  (the file name is Chinese, so it is not written here
REM          to keep this file pure ASCII)
REM    double-click            normal push
REM    ... /dry                everything runs, nothing is really
REM                            uploaded (safe self-test)
REM      aliases: --dry-run, -n, /dryrun
REM    ... /auto               skip the final pause
REM
REM  2026-12-09: before this fix, "--dry-run" (the spelling used in
REM  AGENTS.md) was silently ignored and the run pushed for real.
REM  Never let an option fall through again: unknown -> warn.
REM ============================================================

setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0"

set "AUTO="
set "DRY="
set "BAD="
set "BADLIST="
set "MISMATCH="
REM Accept /auto, -auto or auto (the slash can be eaten by MSYS
REM path conversion when the script is launched from Git Bash).
for %%a in (%*) do (
    set "OPT=%%~a"
    set "OPT=!OPT:/=!"
    set "OPT=!OPT:-=!"
    set "OKOPT=0"
    if /i "!OPT!"=="auto"    set "AUTO=1" & set "OKOPT=1"
    if /i "!OPT!"=="nopause" set "AUTO=1" & set "OKOPT=1"
    if /i "!OPT!"=="dry"     set "DRY=1"  & set "OKOPT=1"
    if /i "!OPT!"=="dryrun"  set "DRY=1"  & set "OKOPT=1"
    if /i "!OPT!"=="n"       set "DRY=1"  & set "OKOPT=1"
    if "!OKOPT!"=="0" if not "!OPT!"=="" (
        echo       [WARN] unknown option "%%~a" - ignored
        echo              valid: /auto  /dry  (aliases -auto --dry-run -n)
    )
)

echo ============================================================
echo   Push to GitHub + Gitee
echo ============================================================
echo   Repo: %CD%
echo.

where git >nul 2>nul
if errorlevel 1 (
    echo [FAIL] git not found. Install Git for Windows first:
    echo        https://git-scm.com/download/win
    set "BAD=1"
    goto :summary
)

git rev-parse --git-dir >nul 2>nul
if errorlevel 1 (
    echo [FAIL] This folder is not a git repository.
    echo        The script must sit inside the repo folder.
    set "BAD=1"
    goto :summary
)

set "BRANCH="
for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD 2^>nul') do set "BRANCH=%%b"
if not defined BRANCH (
    echo [FAIL] Cannot read the current branch.
    set "BAD=1"
    goto :summary
)
if /i "!BRANCH!"=="HEAD" (
    echo [FAIL] Detached HEAD - no branch is checked out.
    echo        Fix with:  git switch ui-redesign
    set "BAD=1"
    goto :summary
)

echo   Branch : !BRANCH!
if defined DRY echo   Mode   : DRY RUN - nothing will be uploaded
echo.

REM ---------- 1. demo database ----------
REM A single login rewrites data/scia_demo.sqlite3 (audit rows,
REM session rows).  That noise must not travel with the push.
REM If the backend is running we skip the restore: deleting the
REM file under a live SQLite connection causes a race.
echo [1/4] Demo database
netstat -ano | findstr ":8000" | findstr LISTENING >nul
if errorlevel 1 (
    git checkout -- data/scia_demo.sqlite3 2>nul
    echo       restored from HEAD - safe, it is only login noise
) else (
    echo       backend is listening on 8000 - skipped the restore
    echo       ^(only audit rows differ, it will not block a push^)
)

REM Uncommitted work is NOT pushed by git.  Say it out loud,
REM otherwise "the script ran" gets mistaken for "the code is up".
REM Counted with a FOR loop, NOT with `find /c /v ""`: on a machine
REM with Git installed, `find` resolves to Git's usr/bin/find.exe
REM (GNU find) instead of the Windows one in System32, and GNU
REM find rejects /c and walks the disk.  Measured 2026-12-03.
set "DIRTY=0"
for /f "delims=" %%n in ('git status --porcelain 2^>nul') do set /a DIRTY+=1
if not "!DIRTY!"=="0" (
    echo.
    echo       NOTE: !DIRTY! uncommitted change^(s^) will stay local.
    echo             Commit them first if they should be pushed.
)

REM ---------- 2. what is going to be pushed ----------
echo.
echo [2/4] Pending commits
call :pending origin
call :pending gitee

REM ---------- 3. push ----------
echo.
echo [3/4] Pushing
echo       If this run touched frontend/ a ~90 second pre-push
echo       check runs first. Do not close this window.
set "PROXY_DOWN="
netstat -ano | findstr ":7890" | findstr LISTENING >nul
if errorlevel 1 (
    set "PROXY_DOWN=1"
    echo.
    echo       NOTE: nothing is listening on 127.0.0.1:7890.
    echo             GitHub normally needs the proxy here.
    echo             Gitee uses SSH and does not.
    echo             This run retries origin DIRECTLY if the
    echo             proxied attempt fails.
)
echo.
call :push origin
call :push gitee

REM ---------- 4. summary ----------
:summary
echo.
echo ============================================================
if defined BAD (
    echo   RESULT : FAILED
    if defined BADLIST echo            remotes that failed:!BADLIST!
    echo.
    echo   The working tree was NOT changed. Fix the cause shown
    echo   above and run this file again.
) else if defined MISMATCH (
    echo   RESULT : pushed, but the sha check did not match
    echo            read the WARN lines above before trusting it
) else (
    if defined DRY (
        echo   RESULT : DRY RUN finished - nothing was uploaded
    ) else (
        echo   RESULT : OK - both remotes now point at !BRANCH!
    )
)
echo ============================================================
echo.

if not defined AUTO pause
if defined BAD (exit /b 1)
exit /b 0

REM ============================================================
REM  :pending  - print how many commits the remote is missing
REM ============================================================
:pending
set "R=%~1"
set "RSHA="
for /f "tokens=1" %%s in ('git ls-remote %R% refs/heads/!BRANCH! 2^>nul') do set "RSHA=%%s"
if not defined RSHA (
    REM Empty output means EITHER "remote has no such branch" OR
    REM "ls-remote failed".  Only the exit code tells them apart -
    REM 2026-12-09 a dead proxy made this print "branch does not
    REM exist - will be created" for a branch that existed all along.
    git ls-remote %R% refs/heads/!BRANCH! >nul 2>&1
    if errorlevel 1 (
        echo       %R% : UNREACHABLE - cannot query this remote
        echo             ^(network or proxy; branch state unknown^)
    ) else (
        echo       %R% : branch "!BRANCH!" does not exist there yet - will be created
    )
    goto :eof
)
set "AHEAD=0"
for /f "tokens=*" %%c in ('git rev-list --count !RSHA!..HEAD 2^>nul') do set "AHEAD=%%c"
call set "RSHORT=%%RSHA:~0,7%%"
if not defined RSHA set "RSHORT=(unknown)"
if "!AHEAD!"=="0" (
    echo       %R% : already up to date  ^(!RSHORT!^)
) else (
    echo       %R% : !AHEAD! commit^(s^) to push
)
goto :eof

REM ============================================================
REM  :push  - push current branch, one retry, then verify
REM ============================================================
:push
set "R=%~1"
set "LOG=%TEMP%\scia_push_%R%.log"
set "TRIES=0"
set "PUSHOPT="
if defined DRY set "PUSHOPT=--dry-run"
:push_retry
set /a TRIES+=1
echo   --- %R% attempt !TRIES! ---
if "!TRIES!"=="1" (
    git push !PUSHOPT! %R% !BRANCH! > "!LOG!" 2>&1
) else (
    REM Second attempt differs on purpose.
    REM
    REM (a) PROXY_DOWN: global http.proxy points at a dead port
    REM     (2026-12-09 measured - 7890 configured, nothing
    REM     listening). Every git call then dies with "Could not
    REM     connect to server" no matter how often you retry.
    REM     Clearing the proxy for this one command goes direct;
    REM     verified 3/3 against github.com.
    REM (b) Otherwise keep the proxy but drop to HTTP/1.1:
    REM     HTTP/2 through a local proxy usually causes
    REM     "schannel: failed to receive handshake".
    if defined PROXY_DOWN (
        git -c http.proxy= -c http.version=HTTP/1.1 push !PUSHOPT! %R% !BRANCH! > "!LOG!" 2>&1
    ) else (
        git -c http.version=HTTP/1.1 push !PUSHOPT! %R% !BRANCH! > "!LOG!" 2>&1
    )
)
if not errorlevel 1 goto :push_ok
type "!LOG!"
echo.
if !TRIES! lss 2 (
    echo       attempt failed - retrying over HTTP/1.1 ...
    goto :push_retry
)
call :explain %R% "!LOG!"
set "BAD=1"
set "BADLIST=!BADLIST! %R%"
goto :eof

:push_ok
type "!LOG!"
echo.
if defined DRY (
    echo       [OK] dry run accepted by %R% - nothing uploaded
    goto :eof
)
call :verify %R%
goto :eof

REM ============================================================
REM  :verify  - the remote really has the commit we think it has
REM ============================================================
:verify
set "R=%~1"
set "LOCAL="
for /f "delims=" %%s in ('git rev-parse HEAD 2^>nul') do set "LOCAL=%%s"
set "RSHA="
for /f "tokens=1" %%s in ('git ls-remote %R% refs/heads/!BRANCH! 2^>nul') do set "RSHA=%%s"
REM Short sha: delayed expansion does NOT support substring syntax.
REM "!LOCAL:~0,7!" is parsed as variable "LOCAL:" then literal "~0,7",
REM so the summary printed "~0,7" instead of the sha (2026-12-09).
REM "call set" re-parses the line, turning %%V:~0,7%% into %V:~0,7%.
call set "LSHORT=%%LOCAL:~0,7%%"
call set "RSHORT=%%RSHA:~0,7%%"
REM Guard: substring of an UNDEFINED var yields the literal "~0,7",
REM not empty (measured).  Replace it with a readable marker.
if not defined LOCAL set "LSHORT=(unknown)"
if not defined RSHA  set "RSHORT=(unknown)"
if /i "!LOCAL!"=="!RSHA!" (
    echo       [OK] %R% !BRANCH! = !LSHORT!
) else (
    echo       [WARN] %R% !BRANCH! = !RSHORT!  but local = !LSHORT!
    echo              push claimed success yet the sha differs
    set "MISMATCH=1"
)
goto :eof

REM ============================================================
REM  :explain  - turn git's error into one actionable sentence
REM ============================================================
:explain
set "R=%~1"
set "LOG=%~2"
echo   [FAIL] push to %R% failed.
findstr /i /c:"pre-push" "!LOG!" >nul
if not errorlevel 1 (
    echo          CAUSE: the pre-push checks rejected this push.
    echo                 Scroll up - it names the failing check
    echo                 ^(type-check / unit tests / radius / color /
    echo                  font size^).  Full suite: check-all.bat
    echo                 One-off bypass: add --no-verify
    goto :eof
)
findstr /i /c:"schannel" /c:"SSL" /c:"TLS" /c:"Failed to connect" /c:"Could not resolve" /c:"timed out" /c:"unexpected eof" /c:"Connection refused" "!LOG!" >nul
if not errorlevel 1 (
    echo          CAUSE: network or proxy.
    echo                 1^) Make sure the proxy client is running
    echo                    and 127.0.0.1:7890 is listening.
    echo                    (this run already tried direct, see (a))
    echo                 1b^) If GitHub stays unreachable the repo is
    echo                     still safe: gitee uses SSH and pushes
    echo                     on its own.
    echo                 2^) Try again - the handshake failure is
    echo                    often a one-second flake.
    goto :eof
)
findstr /i /c:"Authentication failed" /c:"Permission denied" /c:"could not read Username" /c:"Support for password authentication" "!LOG!" >nul
if not errorlevel 1 (
    echo          CAUSE: login rejected.
    echo                 GitHub: a login window may be waiting in
    echo                 the taskbar - finish it, then run again.
    echo                 Gitee: your SSH key is not accepted.
    goto :eof
)
findstr /i /c:"rejected" /c:"non-fast-forward" /c:"fetch first" "!LOG!" >nul
if not errorlevel 1 (
    echo          CAUSE: the remote has commits you do not have.
    echo                 Someone else pushed to this branch.
    echo                 Run:  git pull --rebase gitee !BRANCH!
    goto :eof
)
echo          CAUSE: not recognised - read the message above.
echo          Full log: !LOG!
goto :eof
