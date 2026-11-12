#!/usr/bin/env python
"""D06 验收 4：把交付包解压到另一目录，验证能不能真的跑起来。

这条是打包流程里最容易糊弄的一环——只看「文件都在」不等于「能启动」。
所以这里解压后**真的起一个 uvicorn 进程**，依次验证：
  健康检查 → 登录 → 取文献列表 → 前端静态页 → 选题接口鉴权

用独立端口 8199，不干扰开发环境的 8000。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DELIVER_DIR = ROOT / "_交付"
PORT = 8199
BASE = f"http://127.0.0.1:{PORT}"

# 用项目 venv 的解释器（交付包里不带 venv，学长用自己的）
PYTHON = Path("D:/WEIA/venvs/scia-backend/Scripts/python.exe")


def http(method: str, path: str, *, body: dict | None = None, token: str = "") -> tuple[int, bytes]:
    url = f"{BASE}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc).encode()


def main() -> int:
    zips = sorted(DELIVER_DIR.glob("科研辅助Agent_演示包_*.zip"), key=lambda p: p.stat().st_mtime)
    if not zips:
        print("[中止] _交付 里没有演示包，先跑 _打包给学长.py")
        return 1
    pkg = zips[-1]
    print(f"包：{pkg.name}（{pkg.stat().st_size / 1024 / 1024:.1f} MB）\n")

    work = Path(tempfile.mkdtemp(prefix="scia_unzip_"))
    print(f"解压到：{work}")
    with zipfile.ZipFile(pkg) as zf:
        zf.extractall(work)

    app_root = work / "科研辅助Agent"
    if not app_root.is_dir():
        print("[中止] 解压后找不到顶层目录「科研辅助Agent」")
        return 1

    passed = 0
    failed = 0

    def check(name: str, ok: bool, extra: str = "") -> None:
        nonlocal passed, failed
        if ok:
            passed += 1
            print(f"  PASS  {name}{'  → ' + extra if extra else ''}")
        else:
            failed += 1
            print(f"  FAIL  {name}{'  → ' + extra if extra else ''}")

    # 解压后的目录结构
    print("\n目录结构：")
    for rel in ("backend/app/main.py", "backend/.env", "data/scia_demo.sqlite3", "frontend/dist/index.html"):
        check(f"存在 {rel}", (app_root / rel).is_file())

    # 起服务
    print("\n启动服务（端口 8199）…")
    env = os.environ.copy()
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
        env.pop(k, None)
    env["DATABASE_URL"] = f"sqlite+pysqlite:///{(app_root / 'data' / 'scia_demo.sqlite3').as_posix()}"

    proc = subprocess.Popen(
        [str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning"],
        cwd=str(app_root / "backend"),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    try:
        # 等就绪
        ready = False
        for _ in range(40):
            code, _ = http("GET", "/healthz")
            if code == 200:
                ready = True
                break
            if proc.poll() is not None:
                break
            time.sleep(0.5)

        check("服务能启动（/healthz 200）", ready)
        if not ready:
            out = proc.stdout.read().decode("utf-8", "ignore") if proc.stdout else ""
            print("\n--- 启动日志 ---")
            print(out[-2000:])
            return 1

        # 登录
        code, body = http(
            "POST",
            "/api/v1/auth/login",
            body={"email": "admin@imut.edu.cn", "password": "Scia2026demo"},
        )
        token = ""
        if code == 200:
            token = json.loads(body).get("access_token", "")
        check("演示账号能登录（库里有数据）", bool(token), f"{len(token)} 字符 token")

        # 文献库
        code, body = http("GET", "/api/v1/library/documents?page_size=1", token=token)
        total = json.loads(body).get("total") if code == 200 else None
        check("文献库有数据", code == 200 and (total or 0) > 0, f"共 {total} 篇")

        # 实验记录
        code, body = http("GET", "/api/v1/experiment-records?page_size=5", token=token)
        n = len(json.loads(body).get("items", [])) if code == 200 else -1
        check("实验记录接口可用", code == 200, f"{n} 条")

        # 前端静态页
        code, body = http("GET", "/")
        check("前端页面能打开（dist 已托管）", code == 200 and b"<div id=" in body, f"{len(body)} 字节")

        # 鉴权生效
        code, _ = http("POST", "/api/v1/topics/plan", body={"direction": "x", "doc_ids": []})
        check("选题接口未登录时拒绝（401）", code == 401, f"HTTP {code}")

        # 大模型 Key 可用
        code, body = http("POST", "/api/v1/topics/plan", body={"direction": "测试", "doc_ids": []}, token=token)
        check(
            "大模型可用（选题生成未报未配置）",
            code in (200, 422, 502, 504),
            f"HTTP {code}" + ("（503=Key 没配）" if code == 503 else ""),
        )
        if code == 503:
            print("        ↑ 503 说明包里的 .env 没有可用的 LLM Key")

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    # 清理
    shutil.rmtree(work, ignore_errors=True)

    print("\n" + "=" * 44)
    print(f"共 {passed + failed} 项，通过 {passed}，失败 {failed}")
    print("=" * 44)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
