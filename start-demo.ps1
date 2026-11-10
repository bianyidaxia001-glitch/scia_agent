# 演示环境一键启停脚本（Windows PowerShell）
#
# 用法：
#   .\start-demo.ps1              # 启动（单端口：页面与接口都在 http://127.0.0.1:8000）
#   .\start-demo.ps1 -Check       # 只做就绪度自检，不启动服务
#   .\start-demo.ps1 -Dev         # 前后端分离模式（改前端代码时用，需已装 Node）
#   .\start-demo.ps1 -Stop        # 停止占用 8000 / 5173 的进程
#   .\start-demo.ps1 -Status      # 查看端口与健康状态
#
# 设计说明：
# - 默认单端口模式：后端直接托管 frontend\dist（已预构建），
#   所以演示机上不需要 Node、不需要 npm install，只启动一个进程、只有一个地址。
#   前端接口全部用相对路径 /api/v1，同源即可，无需任何配置。
# - 路径全部从脚本自身位置推导，不写死绝对路径：整个文件夹拷到任何机器都能跑。
# - 数据库优先用项目内的 data\scia_demo.sqlite3（随文件夹一起拷走）；
#   若不存在则回退到原开发机路径 D:\WEIA\scia_demo.sqlite3。
# - Python 解释器可用环境变量 SCIA_PYTHON 覆盖；否则依次尝试项目内 .venv 与 D:\WEIA\venvs。
# - 后端窗口用 -NoExit 保持常驻：实测 uvicorn 会随会话结束被杀，页面报 502。

param(
    [switch]$Stop,
    [switch]$Status,
    [switch]$Check,
    [switch]$Dev
)

$ErrorActionPreference = "Stop"

# $PSScriptRoot 是脚本所在目录，天然可移植
$Root       = $PSScriptRoot
$Backend    = Join-Path $Root "backend"
$Frontend   = Join-Path $Root "frontend"
$BackendPort = 8000
$FrontendPort = 5173

# ---- Python 解释器：环境变量 > 项目内 venv > 开发机 venv ----
# 最后一条是项目开发机的绝对路径，仅为本机调试方便保留；别的机器上不存在属正常，
# 组员按 01_组员上手文档建好 .venv 后，第二条就会命中。
$PythonCandidates = @()
if ($env:SCIA_PYTHON) { $PythonCandidates += $env:SCIA_PYTHON }
$PythonCandidates += (Join-Path $Root ".venv\Scripts\python.exe")
$PythonCandidates += "D:\WEIA\venvs\scia-backend\Scripts\python.exe"
$Python = $PythonCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Python) { $Python = $PythonCandidates[-1] }

# ---- 数据库：项目内优先，其次开发机路径 ----
$DbLocal = Join-Path $Root "data\scia_demo.sqlite3"
if (Test-Path $DbLocal) {
    $DbPath = $DbLocal
} else {
    $DbPath = "D:\WEIA\scia_demo.sqlite3"
}
# 写绝对路径，避免相对路径按进程工作目录解析（config.py 也会兜底锚定到 backend\）
$DbUrl = "sqlite+pysqlite:///$($DbPath -replace '\\','/')"

# ---- 前端是否已预构建：决定走单端口还是分离模式 ----
$DistIndex = Join-Path $Frontend "dist\index.html"
$HasDist = Test-Path $DistIndex

# ---- 首次运行自动生成 .env ----
# backend\.env 被 .gitignore 忽略，拷贝时不会带上；而缺少它应用会拒绝启动。
# 与其让使用者自己去复制模板，不如在这里直接生成一份指向演示库的配置。
# 只在「完全没有 .env」时生成，绝不覆盖已有的。
$EnvFile = Join-Path $Backend ".env"
$EnvTemplate = Join-Path $Backend ".env.example"
function Initialize-EnvFile {
    if (Test-Path $EnvFile) { return $false }
    if (-not (Test-Path $EnvTemplate)) { return $false }
    Copy-Item $EnvTemplate $EnvFile
    Write-Host "  已根据 backend\.env.example 生成 backend\.env（首次运行）" -ForegroundColor Green
    Write-Host "  提示：如需大模型功能，请在 backend\.env 中填写 LLM_API_KEY" -ForegroundColor DarkGray
    return $true
}

function Get-PortPid {
    param([int]$Port)
    $lines = netstat -ano | Select-String ":$Port\s+.*LISTENING"
    if (-not $lines) { return $null }
    $first = ($lines | Select-Object -First 1).ToString().Trim() -split '\s+'
    return [int]$first[-1]
}

function Stop-Port {
    param([int]$Port, [string]$Name)
    $procId = Get-PortPid -Port $Port
    if ($null -eq $procId) {
        Write-Host "  $Name ($Port) 未在运行" -ForegroundColor DarkGray
        return
    }
    # 只杀进程，不动工作区文件
    taskkill /PID $procId /F | Out-Null
    Write-Host "  已停止 $Name (PID $procId, 端口 $Port)" -ForegroundColor Yellow
}

function Show-Status {
    Write-Host "`n=== 端口状态 ===" -ForegroundColor Cyan
    $targets = @(@{P=$BackendPort;N="后端"})
    # 单端口模式下 5173 本来就不该占用，只做提示，避免误判为故障
    if ($Dev -or -not $HasDist) { $targets += @{P=$FrontendPort;N="前端"} }
    foreach ($item in $targets) {
        $procId = Get-PortPid -Port $item.P
        if ($null -eq $procId) {
            Write-Host ("  {0,-4} {1}  未运行" -f $item.N, $item.P) -ForegroundColor DarkGray
        } else {
            Write-Host ("  {0,-4} {1}  运行中 (PID {2})" -f $item.N, $item.P, $procId) -ForegroundColor Green
        }
    }

    Write-Host "`n=== 后端健康 ===" -ForegroundColor Cyan
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/healthz" -TimeoutSec 5
        Write-Host ("  healthz : {0} (env={1})" -f $health.status, $health.env) -ForegroundColor Green
    } catch {
        Write-Host "  healthz : 无响应（后端未启动？）" -ForegroundColor Red
    }
    # 注意：/readyz 在 degraded 时会返回 HTTP 503，Invoke-RestMethod/WebRequest 对非 2xx 都会抛异常。
    # 503 + 可解析 body 属于「服务活着但 Redis 没起」，不是故障，必须读出来而不是报"无响应"。
    $body = $null
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/readyz" -TimeoutSec 5 -UseBasicParsing
        $body = $response.Content | ConvertFrom-Json
    } catch {
        # PowerShell 5.1 下响应体在 ErrorDetails.Message 里（Response 流不可靠）
        $raw = $null
        if ($null -ne $_.ErrorDetails -and $_.ErrorDetails.Message) {
            $raw = $_.ErrorDetails.Message
        } elseif ($null -ne $_.Exception.Response) {
            try {
                $raw = (New-Object System.IO.StreamReader($_.Exception.Response.GetResponseStream())).ReadToEnd()
            } catch { $raw = $null }
        }
        if ($raw) {
            try { $body = $raw | ConvertFrom-Json } catch { $body = $null }
        }
    }
    if ($null -ne $body) {
        $redisState = if ($body.checks.redis) { "up" } else { "down（仅影响定时任务，不影响检索问答）" }
        $color = if ($body.checks.redis) { "Green" } else { "Yellow" }
        Write-Host ("  readyz  : {0} | database={1} | redis={2}" -f $body.status, $body.checks.database, $redisState) -ForegroundColor $color
    } else {
        Write-Host "  readyz  : 无响应（后端未启动或未就绪）" -ForegroundColor Red
    }

    # 页面是否可访问：单端口模式下这项最关键，它证明 dist 托管正常
    if ($HasDist) {
        try {
            $page = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/" -TimeoutSec 5 -UseBasicParsing
            Write-Host ("  页面    : HTTP {0}（单端口模式）" -f $page.StatusCode) -ForegroundColor Green
        } catch {
            Write-Host "  页面    : 无法访问（后端未启动？）" -ForegroundColor Red
        }
    }
    Write-Host ""
}

function Invoke-Check {
    # 返回值只用 $script:LastCheckOk 传出，函数不产生任何管道输出：
    # 若用 return $true/$false，PowerShell 会把子进程 stdout 也并入返回值，
    # 导致调用方赋值时"吞掉"整份报告（实测踩过）。
    Write-Host "`n=== 演示就绪度自检 ===" -ForegroundColor Cyan
    Push-Location $Backend
    try {
        $env:DATABASE_URL = $DbUrl
        # PYTHONIOENCODING 必须设：Windows 下 stdout 被重定向时 Python 默认用 GBK，
        # 脚本里的中文报告会变成乱码（实测踩过）。
        $env:PYTHONIOENCODING = "utf-8"
        & $Python "scripts\verify_demo_ready.py" --strict
        $code = $LASTEXITCODE
    } finally {
        Remove-Item Env:\PYTHONIOENCODING -ErrorAction SilentlyContinue
        Pop-Location
    }
    $script:LastCheckOk = ($code -eq 0)
    if (-not $script:LastCheckOk) {
        Write-Host "自检未通过，请先修复上面列出的 FAIL 项。" -ForegroundColor Red
        return
    }

    # 体检通过后再跑端到端彩排：verify 看「数据够不够」，rehearse 看「连起来通不通」。
    # 彩排需要后端在跑；-Check 时若后端未启动，这一步会明确报错而不是静默跳过。
    Write-Host "`n=== 端到端彩排 ===" -ForegroundColor Cyan
    Push-Location $Backend
    try {
        $env:PYTHONIOENCODING = "utf-8"
        & $Python "scripts\rehearse_demo.py" --strict
        $code2 = $LASTEXITCODE
    } finally {
        Remove-Item Env:\PYTHONIOENCODING -ErrorAction SilentlyContinue
        Pop-Location
    }
    $script:LastCheckOk = ($code2 -eq 0)
    if (-not $script:LastCheckOk) {
        Write-Host "彩排未通过：后端可能未启动，或主链路有阻断项。" -ForegroundColor Red
    }
}

# ---------------- 前置检查 ----------------

if (-not (Test-Path $Python)) {
    Write-Host "找不到 Python 解释器。" -ForegroundColor Red
    Write-Host "依次尝试过：" -ForegroundColor Yellow
    $PythonCandidates | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkGray }
    Write-Host "其中 D:\WEIA\... 是开发机路径，你的电脑上没有是正常的。" -ForegroundColor DarkGray
    Write-Host "请在项目根目录下建虚拟环境并装依赖：" -ForegroundColor Yellow
    Write-Host "  python -m venv .venv" -ForegroundColor DarkGray
    Write-Host "  .\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt" -ForegroundColor DarkGray
    Write-Host "（用 requirements-dev.txt，它含 pytest；requirements.txt 只有运行依赖）" -ForegroundColor DarkGray
    Write-Host "或把解释器路径写进环境变量 SCIA_PYTHON。" -ForegroundColor Yellow
    exit 1
}

if (-not (Test-Path $DbPath)) {
    Write-Host "找不到数据库：$DbPath" -ForegroundColor Red
    Write-Host "项目自带的演示库应在 data\scia_demo.sqlite3；请确认整个文件夹被完整复制。" -ForegroundColor Yellow
    exit 1
}

# ---------------- 分支 ----------------

if ($Stop) {
    Write-Host "`n=== 停止演示服务 ===" -ForegroundColor Cyan
    Stop-Port -Port $BackendPort -Name "后端"
    Stop-Port -Port $FrontendPort -Name "前端"
    Write-Host ""
    exit 0
}

if ($Status) {
    Show-Status
    exit 0
}

if ($Check) {
    # 不能写 `Invoke-Check | Out-Null`：那会把自检报告一起吞掉，
    # 只留下标题行，用户看不到任何检查项。
    $null = Initialize-EnvFile
    Invoke-Check
    if (-not $script:LastCheckOk) { exit 1 }
    exit 0
}

# ---------------- 启动 ----------------

Write-Host "`n=== 启动演示环境 ===" -ForegroundColor Cyan

if ($HasDist) {
    Write-Host "  模式：单端口（页面 + 接口同源，无需 Node）" -ForegroundColor White
} else {
    Write-Host "  模式：前后端分离（未找到 frontend\dist，需 Node 环境）" -ForegroundColor Yellow
    Write-Host "        如需单端口演示，先在 frontend 目录执行 npm run build" -ForegroundColor DarkGray
}

$backendPid = Get-PortPid -Port $BackendPort
if ($null -ne $backendPid) {
    Write-Host "  后端已在运行 (PID $backendPid)，跳过启动" -ForegroundColor Yellow
} else {
    $null = Initialize-EnvFile
    # 用 Start-Process 开独立控制台窗口：后端进程不挂在当前终端下，
    # 本脚本退出后它继续运行（双击 bat 启动时，bat 结束不会带走后端）。
    $backendCmd = "`$env:DATABASE_URL='$DbUrl'; Set-Location '$Backend'; & '$Python' -m uvicorn app.main:app --host 127.0.0.1 --port $BackendPort"
    Start-Process -FilePath "powershell.exe" `
        -ArgumentList "-NoExit", "-NoProfile", "-Command", $backendCmd `
        -WindowStyle Normal | Out-Null
    Write-Host "  后端已在独立窗口启动，等待就绪…" -ForegroundColor Green
}

$needFrontend = $Dev -or (-not $HasDist)
if ($needFrontend) {
    $frontendPid = Get-PortPid -Port $FrontendPort
    if ($null -ne $frontendPid) {
        Write-Host "  前端已在运行 (PID $frontendPid)，跳过启动" -ForegroundColor Yellow
    } else {
        $frontendCmd = "Set-Location '$Frontend'; npm run dev"
        Start-Process -FilePath "powershell.exe" `
            -ArgumentList "-NoExit", "-NoProfile", "-Command", $frontendCmd `
            -WindowStyle Normal | Out-Null
        Write-Host "  前端已在独立窗口启动" -ForegroundColor Green
    }
}

# 等后端起来（最多 40 秒）
Write-Host "`n  等待后端响应…" -NoNewline
$ready = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 1
    Write-Host "." -NoNewline
    try {
        $null = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/healthz" -TimeoutSec 2
        $ready = $true
        break
    } catch { }
}
Write-Host ""

if (-not $ready) {
    Write-Host "后端 40 秒内未就绪，请查看它自己的窗口输出。" -ForegroundColor Red
    exit 1
}

if ($needFrontend) {
    # 等前端 vite 起来（最多 60 秒；首次启动要编译依赖，会比后端慢）
    Write-Host "  等待前端响应…" -NoNewline
    $frontReady = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        Write-Host "." -NoNewline
        try {
            $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$FrontendPort/" -TimeoutSec 3 -UseBasicParsing
            if ($resp.StatusCode -eq 200) {
                $frontReady = $true
                break
            }
        } catch {
            # 502 说明 vite 已在监听但后端代理未通；此时后端已就绪，再等一轮
            if ($null -ne $_.Exception.Response) {
                $frontReady = $true
                break
            }
        }
    }
    Write-Host ""

    if (-not $frontReady) {
        Write-Host "前端 60 秒内未就绪，请查看它自己的窗口输出（可能缺依赖，试 cd frontend; npm install）。" -ForegroundColor Yellow
    }
}

Show-Status

Write-Host "=== 可以开始演示 ===" -ForegroundColor Green
if ($needFrontend) {
    Write-Host "  页面地址 : http://localhost:$FrontendPort/" -ForegroundColor White
} else {
    Write-Host "  页面地址 : http://localhost:$BackendPort/" -ForegroundColor White
}
Write-Host "  接口文档 : http://localhost:$BackendPort/docs" -ForegroundColor White
Write-Host "  登录账号 : admin@imut.edu.cn / Scia2026demo" -ForegroundColor White
Write-Host ""
Write-Host "提示：后端窗口不要关闭；演示结束用 .\start-demo.ps1 -Stop 统一停止。" -ForegroundColor DarkGray
Write-Host ""
