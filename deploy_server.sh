#!/usr/bin/env bash
# ============================================================================
# 科研辅助 Agent 系统 —— Linux 服务器一键部署
#
# 用法（在服务器上以登录用户身份执行，不需要 root）：
#     bash deploy_server.sh              # 安装并启动，监听 127.0.0.1:8010
#     bash deploy_server.sh --status     # 看状态
#     bash deploy_server.sh --restart    # 重启
#     bash deploy_server.sh --stop       # 停止
#
# 目录约定：
#     ~/scia-app/            项目文件（本脚本与压缩包解压到这里）
#     ~/scia-venv/           Python 虚拟环境
#     ~/scia-app/data/       演示数据库
#
# 只用 127.0.0.1 监听：对外由 nginx 反代，不直接暴露端口。
# ============================================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${HOME}/scia-venv"
PORT="${SCIA_PORT:-8010}"
PID_FILE="${APP_DIR}/.uvicorn.pid"
LOG_FILE="${APP_DIR}/.uvicorn.log"
PY_BIN="${VENV_DIR}/bin/python"

c_green() { printf '\033[32m%s\033[0m\n' "$*"; }
c_red()   { printf '\033[31m%s\033[0m\n' "$*"; }
c_blue()  { printf '\033[36m%s\033[0m\n' "$*"; }
step()    { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

# ---------------------------------------------------------------- 状态 / 停止
do_status() {
    if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
        c_green "运行中（PID $(cat "$PID_FILE"))：http://127.0.0.1:${PORT}"
        echo "--- 最近日志 ---"
        tail -n 15 "$LOG_FILE" 2>/dev/null || true
    else
        c_red "未运行"
        [[ -f "$LOG_FILE" ]] && { echo "--- 最近日志 ---"; tail -n 25 "$LOG_FILE"; }
    fi
    echo "--- 健康检查 ---"
    curl -sS -m 5 "http://127.0.0.1:${PORT}/healthz" && echo || echo "（探针无响应）"
}

do_stop() {
    if [[ -f "$PID_FILE" ]]; then
        local pid; pid="$(cat "$PID_FILE")"
        if kill -0 "$pid" 2>/dev/null; then
            kill "$pid" 2>/dev/null || true
            for _ in $(seq 1 20); do
                kill -0 "$pid" 2>/dev/null || break
                sleep 0.5
            done
            kill -9 "$pid" 2>/dev/null || true
            c_green "已停止（PID $pid）"
        fi
        rm -f "$PID_FILE"
    else
        # 兜底：按端口找
        local pid; pid="$(ss -lptn "sport = :${PORT}" 2>/dev/null | grep -oP 'pid=\K[0-9]+' | head -1 || true)"
        if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; c_green "已停止（PID $pid）"; else echo "没有在跑的实例"; fi
    fi
}

case "${1:-}" in
    --status)  do_status; exit 0 ;;
    --stop)    do_stop;   exit 0 ;;
    --restart) do_stop; sleep 1 ;;
esac

# ---------------------------------------------------------------- 1. 环境检查
step "1/6 检查 Python"
if ! command -v python3 >/dev/null 2>&1; then
    c_red "找不到 python3。请先安装："
    echo "  Ubuntu/Debian:  sudo apt install -y python3 python3-venv python3-pip"
    echo "  CentOS/Rocky:   sudo dnf install -y python3 python3-pip"
    exit 1
fi
PY_VER="$(python3 -c 'import sys;print("%d.%d"%sys.version_info[:2])')"
echo "python3 版本：${PY_VER}"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' || {
    c_red "需要 Python 3.10 及以上，当前 ${PY_VER}"; exit 1; }
c_green "OK"

# ---------------------------------------------------------------- 2. 虚拟环境
step "2/6 准备虚拟环境 ${VENV_DIR}"
if [[ ! -x "$PY_BIN" ]]; then
    python3 -m venv "$VENV_DIR" || {
        c_red "创建虚拟环境失败。多数发行版需要先装 venv 模块："
        echo "  sudo apt install -y python3-venv"
        exit 1
    }
    c_green "已创建"
else
    echo "已存在，复用"
fi

# ---------------------------------------------------------------- 3. 依赖
step "3/6 安装 Python 依赖（首次约 1-3 分钟）"
"$PY_BIN" -m pip install --upgrade pip -q
if [[ -f "${APP_DIR}/backend/requirements.txt" ]]; then
    "$PY_BIN" -m pip install -q -r "${APP_DIR}/backend/requirements.txt"
    c_green "依赖安装完成"
else
    c_red "找不到 backend/requirements.txt，确认项目文件都在 ${APP_DIR}"
    exit 1
fi

# ---------------------------------------------------------------- 4. 配置文件
step "4/6 生成后端配置 backend/.env"
ENV_FILE="${APP_DIR}/backend/.env"
if [[ -f "$ENV_FILE" && "${SCIA_FORCE_ENV:-0}" != "1" ]]; then
    echo "已存在，保留不动（要覆盖请加 SCIA_FORCE_ENV=1）"
else
    # SECRET_KEY 每台机器独立生成，绝不复用开发机的那份
    SECRET="$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')"
    cat > "$ENV_FILE" <<ENVEOF
# 由 deploy_server.sh 生成于 $(date '+%Y-%m-%d %H:%M:%S')
ENV=prod
LOG_LEVEL=INFO

# 数据库：项目内 SQLite（相对路径以 backend/ 为基准）
DATABASE_URL=sqlite+pysqlite:///../data/scia_demo.sqlite3

# 文件存储
STORAGE_DIR=./storage

# 大模型（OpenAI 兼容协议）
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=${SCIA_LLM_KEY:-}
LLM_MODEL=deepseek-flash
LLM_TIMEOUT_SECONDS=240

# Redis 不装也能跑，只是定时任务不可用
REDIS_HOST=127.0.0.1
REDIS_PORT=6379

# 令牌签名密钥（本机独立生成，勿外传）
SECRET_KEY=${SECRET}
ENVEOF
    chmod 600 "$ENV_FILE"
    c_green "已生成 ${ENV_FILE}（权限 600）"
    if [[ -z "${SCIA_LLM_KEY:-}" ]]; then
        echo "  提示：未提供大模型密钥，问答/综述/Idea 会不可用。"
        echo "        补上：echo 'LLM_API_KEY=你的key' >> ${ENV_FILE}  然后 --restart"
    fi
fi

# ---------------------------------------------------------------- 5. 数据库
step "5/6 检查演示数据库"
DB_FILE="${APP_DIR}/data/scia_demo.sqlite3"
if [[ -f "$DB_FILE" ]]; then
    SIZE="$(du -h "$DB_FILE" | cut -f1)"
    c_green "已就位（${SIZE}）"
else
    c_red "缺少 data/scia_demo.sqlite3 —— 请把整个项目文件夹一起上传，不要只传 backend/"
    exit 1
fi

# 迁库与启动都用绝对路径，避免相对路径随工作目录漂移
export DATABASE_URL="sqlite+pysqlite:///${APP_DIR}/data/scia_demo.sqlite3"

# 迁移到最新（幂等）
cd "${APP_DIR}/backend"
"$PY_BIN" -m alembic upgrade head 2>&1 | tail -3 || {
    c_red "数据库迁移失败，见上方输出"; exit 1; }

# ---------------------------------------------------------------- 6. 启动
# 先查子路径产物：缺了它后端会「正常启动」但托管一个空目录，
# 表现是 /scia/ 返回 404 或白屏，日志里只有一行不显眼的 info，极难排查。
# 所以宁可在启动前直接拒绝。
if [[ ! -f "${APP_DIR}/frontend/dist-server/index.html" ]]; then
    c_red "缺少 frontend/dist-server/index.html"
    echo "  这个目录是给 nginx 子路径（/scia/）用的构建产物，不是普通的 frontend/dist。"
    echo "  二选一："
    echo "    A) 用交付包重传（交付包已含 dist-server）"
    echo "    B) 在服务器上构建（需要 Node 18+）："
    echo "         cd ${APP_DIR}/frontend && npm ci && npm run build:server"
    exit 1
fi

# 新鲜度检查（2026-12-21，全面检查 P1-1）：只查「存在」不查「新鲜」会出事 ——
# 产物在、内容却是几天前的旧 UI：后端接口都是新的，但页面不调它们，
# 表现是「服务器上怎么没有这个功能」，日志里一行错都没有。
# 判据与 _工作区/_tool/_打包交付.py 的 check_dist_server() 一致：
# index.html 必须比 frontend/src 里最新的 .vue / .ts / .css 更晚。
STALE_SRC="$(find "${APP_DIR}/frontend/src" -type f \
    \( -name '*.vue' -o -name '*.ts' -o -name '*.css' \) \
    -newer "${APP_DIR}/frontend/dist-server/index.html" -print -quit 2>/dev/null || true)"
if [[ -n "$STALE_SRC" ]]; then
    c_red "frontend/dist-server 比源码旧（有更新的源文件：${STALE_SRC#"${APP_DIR}/frontend/src/"})"
    echo "  二选一："
    echo "    A) 在服务器上重建（需要 Node 18+）："
    echo "         cd ${APP_DIR}/frontend && npm run build:server"
    echo "    B) 在开发机重建后把 frontend/dist-server 整个目录重传上来。"
    exit 1
fi

step "6/6 启动服务（127.0.0.1:${PORT}）"
do_stop >/dev/null 2>&1 || true

cd "${APP_DIR}/backend"
# FRONTEND_DIST 指向子路径构建产物：前端资源带 /scia/ 前缀，与 nginx 的 location 对上
export FRONTEND_DIST="${APP_DIR}/frontend/dist-server"

# 单 worker：SQLite 写锁是库级独占，多 worker 并发写会报 "database is locked"。
# 演示场景并发很低，1 个 worker 更稳（也省内存）。
nohup "$PY_BIN" -m uvicorn app.main:app \
    --host 127.0.0.1 --port "$PORT" \
    --workers 1 --proxy-headers \
    > "$LOG_FILE" 2>&1 &
echo $! > "$PID_FILE"

echo "等待启动…"
for i in $(seq 1 40); do
    sleep 1
    if curl -sS -m 2 "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then
        c_green "启动成功（${i}s）"
        break
    fi
    if ! kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
        c_red "进程已退出，日志如下："
        tail -n 40 "$LOG_FILE"
        exit 1
    fi
    [[ $i -eq 40 ]] && { c_red "40 秒未就绪，日志如下："; tail -n 40 "$LOG_FILE"; exit 1; }
done

echo
curl -sS "http://127.0.0.1:${PORT}/healthz" && echo
echo
c_green "=============================================="
c_green " 部署完成"
c_green "=============================================="
cat <<TIP

本机访问： http://127.0.0.1:${PORT}/
对外访问： 需要 nginx 反代（见 NGINX 配置说明）
账号：     admin@imut.edu.cn / Scia2026demo

常用命令：
  bash deploy_server.sh --status    查看状态
  bash deploy_server.sh --restart   重启（改了配置后用）
  bash deploy_server.sh --stop      停止
  tail -f ${LOG_FILE}               看实时日志

TIP
