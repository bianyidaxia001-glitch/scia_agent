@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================
echo   同步最新代码
echo ============================================
echo.

where git >nul 2>nul
if errorlevel 1 (
    echo [错误] 没有找到 git，请先安装 Git for Windows
    echo        下载地址 https://git-scm.com/download/win
    goto :end
)

for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD 2^>nul') do set BRANCH=%%b
if "%BRANCH%"=="" (
    echo [错误] 这个文件夹不是 git 仓库
    echo        请确认你在 scia_agent 文件夹里运行本脚本
    goto :end
)
if "%BRANCH%"=="main" (
    echo [提醒] 你现在在 main 分支上
    echo        改代码请在 dev-a 或 dev-b 上做，不要直接改 main
    echo.
)

echo 当前分支：%BRANCH%
echo.

echo [1/3] 丢弃本地数据库改动 ...
git checkout -- data/scia_demo.sqlite3 2>nul
echo       完成（这个文件每次登录都会变，丢弃是安全的）
echo.

echo [2/3] 从 GitHub 取最新提交 ...
git fetch origin
if errorlevel 1 (
    echo.
    echo [错误] 连不上 GitHub，检查网络或代理后重试
    goto :end
)
echo       完成
echo.

echo [3/3] 合并 main 的最新改动 ...
git merge origin/main
if errorlevel 1 (
    echo.
    echo [注意] 合并没有成功，把上面的红字截图发给我，不要自己乱试
    goto :end
)
echo.

echo ============================================
echo   同步结束
echo ============================================
echo   提示 Already up to date 就是本来就是最新的
echo   如果这次改动了 package.json，还要再跑一次 npm install
echo.

:end
pause
