"""启动自检：确认服务起来了、数据在、主链路通。

用途：由 start-demo.ps1 的 -Check 参数调用。原 verify_demo_ready.py（16 项）
与 rehearse_demo.py（11 环节彩排）已随项目调整删除，本脚本只保留最必要的判断，
保证「双击启动 → 自检 → 能用」这条路径不断。

判定标准只有一条：**打开系统的人会不会撞墙**。所以只查四件事：
  1. 后端活着（/healthz）
  2. 库里有文献（否则文献库、检索、问答全空）
  3. 登录接口通（否则连不上就先卡在登录页）
  4. 前端页面能返回（单端口模式下 dist 是否托管成功）

任一失败退出码 1；不做「警告」这种模棱两可的结论——警告等于没结论。

用法：
    python scripts/preflight.py                 # 需后端已启动
    python scripts/preflight.py --base-url http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO_ROOT / "data" / "scia_demo.sqlite3"

# 与 start-demo.ps1 首启账号一致；仅在 .env 未指定时用于登录探测
DEFAULT_EMAIL = "admin@imut.edu.cn"
DEFAULT_PASSWORD = "Scia2026demo"

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    results.append((ok, name, detail))
    mark = "PASS" if ok else "FAIL"
    line = f"  [{mark}] {name}"
    if detail:
        line += f"  → {detail}"
    print(line, flush=True)
    return ok


def http_get(url: str, timeout: float = 5.0) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except Exception as exc:  # 连接被拒、超时、DNS 等统统算失败
        return 0, f"{type(exc).__name__}: {exc}"


def http_post_json(url: str, payload: dict, timeout: float = 10.0) -> tuple[int, str]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except Exception as exc:
        return 0, f"{type(exc).__name__}: {exc}"


def check_database() -> None:
    """直连 SQLite 数一遍。库文件不在就没必要再问接口了。"""
    db_path = Path(os.environ.get("PREFLIGHT_DB") or DEFAULT_DB)
    if not db_path.exists():
        check(False, "数据库文件存在", f"找不到 {db_path}")
        return
    check(True, "数据库文件存在", f"{db_path.name}，{db_path.stat().st_size / 1024 / 1024:.1f} MB")

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        docs = conn.execute("SELECT count(*) FROM documents").fetchone()[0]
        chunks = conn.execute("SELECT count(*) FROM document_chunks").fetchone()[0]
    except sqlite3.Error as exc:
        check(False, "文献表可读", str(exc))
        return
    finally:
        conn.close()

    check(docs > 0, "文献库非空", f"{docs} 篇")
    check(chunks > 0, "分块非空", f"{chunks} 个（检索与问答依赖它）")


def main() -> int:
    parser = argparse.ArgumentParser(description="启动自检")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default=os.environ.get("PREFLIGHT_EMAIL", DEFAULT_EMAIL))
    parser.add_argument(
        "--password", default=os.environ.get("PREFLIGHT_PASSWORD", DEFAULT_PASSWORD)
    )
    args = parser.parse_args()

    base = args.base_url.rstrip("/")

    print("\n=== 启动自检 ===", flush=True)

    # 1. 数据侧：先看库，接口挂了也能给出有用信息
    check_database()

    # 2. 后端活着
    status, body = http_get(f"{base}/healthz")
    check(status == 200, "后端存活 /healthz", f"HTTP {status}" if status else body[:80])

    # 3. 登录可用。走 /healthz 通过才登录，否则会拿连接失败当「登录坏了」
    if status == 200:
        code, resp = http_post_json(
            f"{base}/api/v1/auth/login",
            {"email": args.email, "password": args.password},
        )
        token = ""
        if code == 200:
            try:
                token = json.loads(resp).get("access_token", "")
            except json.JSONDecodeError:
                token = ""
        check(
            code == 200 and bool(token),
            "登录接口可用",
            f"token {len(token)} 字符" if token else f"HTTP {code} {resp[:80]}",
        )

        # 4. 带 token 拿一次文献库，确认「登录 → 读数据」这条链真的通
        if token:
            req = urllib.request.Request(
                f"{base}/api/v1/library/documents?page=1&page_size=1",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=8) as r:
                    payload = json.loads(r.read().decode("utf-8", "replace"))
                total = payload.get("total", payload.get("total_count", 0))
                check(total > 0, "文献接口返回数据", f"total={total}")
            except Exception as exc:
                check(False, "文献接口返回数据", f"{type(exc).__name__}: {exc}")
    else:
        print("  [SKIP] 登录与文献接口（后端未响应）", flush=True)

    # 5. 前端页面。单端口模式下由后端托管 dist
    status, body = http_get(f"{base}/")
    looks_like_page = status == 200 and ("<div id=\"app\"" in body or "<!DOCTYPE html" in body.upper() or "<html" in body.lower())
    check(looks_like_page, "前端页面可访问", f"HTTP {status}")

    passed = sum(1 for ok, _, _ in results if ok)
    total_n = len(results)
    print("\n" + "=" * 32, flush=True)
    print(f"共 {total_n} 项，通过 {passed}，失败 {total_n - passed}", flush=True)
    print("=" * 32, flush=True)

    if passed != total_n:
        print("\n失败项怎么修，看 docs/启动与运维手册.md 第四节。", flush=True)
        return 1
    print("\n可以用了。浏览器打开上面的地址，用账号页上的邮箱登录。", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
