# -*- coding: utf-8 -*-
"""用 headless Edge + CDP 截站内页面（带登录态）。

用法：
    python _shot.py <路由路径> <输出文件> [宽] [高] [等待秒]

例：
    python _shot.py / home.png
    python _shot.py /library library.png 1280 800 3

为什么走 CDP 而不是 msedge --screenshot：
    鉴权是 Bearer token 存在 localStorage，命令行截图无法注入登录态。
"""
import asyncio
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import httpx
import websockets

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 9227
# 端口可覆盖：跑两个后端（旧的在 :8000、验证新版在 :8010）时不必改脚本。
BASE = os.environ.get("SCIA_BASE", "http://127.0.0.1:8000")
USER_DATA = Path(os.environ["TEMP"]) / "scia_shot_profile"
TOKEN_KEY = "scia_access_token"


def http_json(url: str):
    """CDP 的 HTTP 端点。先试 IPv4，再回退 IPv6（Edge 有时只绑 [::1]）。"""
    for host in ("127.0.0.1", "[::1]"):
        try:
            u = url.replace("127.0.0.1", host)
            with urllib.request.urlopen(u, timeout=3) as r:
                return json.loads(r.read())
        except Exception:
            continue
    return None


async def cdp(ws_url: str, calls, viewport=None):
    """按顺序发 CDP 命令，返回最后一个的结果。

    viewport 每次连接都重设一次：Emulation 覆盖是挂在 target 上的，
    但如果拿到的是另一个 tab，之前设的就白设了 —— 表现是页面按
    headless 默认窗口渲染（窄屏布局），而截图本身看不出错。
    """
    try:
        ws = await websockets.connect(ws_url, max_size=50 * 1024 * 1024)
    except TypeError:
        ws = await websockets.connect(ws_url)
    out = None
    async with ws:
        i = 0
        if viewport:
            i += 1
            await ws.send(
                json.dumps(
                    {
                        "id": i,
                        "method": "Emulation.setDeviceMetricsOverride",
                        "params": viewport,
                    }
                )
            )
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
                if msg.get("id") == i:
                    break
        for method, params in calls:
            i += 1
            await ws.send(json.dumps({"id": i, "method": method, "params": params}))
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
                if msg.get("id") == i:
                    out = msg
                    break
    return out


def login() -> str:
    """默认 admin；用 SHOT_EMAIL / SHOT_PASS 可换角色。

    三个端看到的布局差异很大（侧栏项数、下半区内容、rolebar 颜色），
    验收学生端必须真登学生账号，不能用 admin 的只读视图顶替。
    """
    email = os.environ.get("SHOT_EMAIL", "admin@imut.edu.cn")
    password = os.environ.get("SHOT_PASS", "Scia2026demo")
    r = httpx.post(
        f"{BASE}/api/v1/auth/login",
        json={"email": email, "password": password},
        timeout=10,
        trust_env=False,
    )
    r.raise_for_status()
    return r.json()["access_token"]


def ensure_edge():
    if http_json(f"http://127.0.0.1:{PORT}/json/version"):
        return
    USER_DATA.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        [
            EDGE,
            "--headless=new",
            f"--remote-debugging-port={PORT}",
            f"--user-data-dir={USER_DATA}",
            "--no-first-run",
            "--disable-gpu",
            "--hide-scrollbars",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(40):
        if http_json(f"http://127.0.0.1:{PORT}/json/version"):
            return
        time.sleep(0.25)
    raise RuntimeError("Edge 调试端口没起来")


def page_ws() -> str:
    """固定返回站内那个 tab 的 ws 地址。

    不能只看 pages[0]：Edge 启动时会留一个 about:blank，
    它的位置不固定 —— 连错 tab 的表现是「命令都成功、截图是空白或窄屏」，
    排查很费时间。
    """
    tabs = http_json(f"http://127.0.0.1:{PORT}/json/list") or []
    pages = [t for t in tabs if t.get("type") == "page"]
    if not pages:
        raise RuntimeError("没有可用的 page target")
    for t in pages:
        if BASE.split("//")[-1] in (t.get("url") or ""):
            return t["webSocketDebuggerUrl"]
    # 还没导航过：用第一个，并且由调用方负责导航
    return pages[0]["webSocketDebuggerUrl"]


async def main():
    route = sys.argv[1] if len(sys.argv) > 1 else "/"
    out = sys.argv[2] if len(sys.argv) > 2 else "shot.png"
    w = int(sys.argv[3]) if len(sys.argv) > 3 else 1280
    h = int(sys.argv[4]) if len(sys.argv) > 4 else 800
    wait = float(sys.argv[5]) if len(sys.argv) > 5 else 2.5

    token = login()
    ensure_edge()
    ws_url = page_ws()
    vp = {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False}

    await cdp(
        ws_url,
        [
            ("Page.enable", {}),
            ("Page.navigate", {"url": f"{BASE}/login"}),
        ],
        viewport=vp,
    )
    await asyncio.sleep(1.5)

    await cdp(
        ws_url,
        [
            ("Runtime.evaluate",
             {"expression": f"localStorage.setItem('{TOKEN_KEY}', '{token}')"}),
            ("Page.navigate", {"url": BASE + route}),
        ],
        viewport=vp,
    )
    await asyncio.sleep(wait)

    # 关掉所有动画/过渡再截图。
    # 原因：headless + --disable-gpu 下合成器不一定推进 CSS 动画帧，
    # 截图会停在入场动画的中途（表现为卡片发白、内容像没渲染）。
    # 这不是页面缺陷 —— 真实浏览器 280ms 后就是终态。
    await cdp(
        ws_url,
        [
            ("Runtime.evaluate",
             {"expression": (
                 "(() => {"
                 "const s = document.createElement('style');"
                 "s.textContent = '*,*::before,*::after{animation:none!important;"
                 "transition:none!important;}';"
                 "document.head.appendChild(s);"
                 "return 'ok';"
                 "})()"
             )}),
        ],
        viewport=vp,
    )
    await asyncio.sleep(0.3)

    res = await cdp(
        ws_url,
        [("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})],
        viewport=vp,
    )
    data = res["result"]["data"]
    Path(out).write_bytes(base64.b64decode(data))
    print(f"{out}  {w}x{h}  {Path(out).stat().st_size // 1024} KB  <- {route}")


if __name__ == "__main__":
    asyncio.run(main())
