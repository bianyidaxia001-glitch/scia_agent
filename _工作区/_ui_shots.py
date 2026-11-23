"""UI 诊断用批量截图：一次会话截多页，落 _工作区/_ui/*.png

用法：python _ui_shots.py
"""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import os
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

OUT = HERE / "_ui"
OUT.mkdir(exist_ok=True)

# (文件名, 路由, 菜单文案) —— 菜单文案为空表示直接导航
PAGES = [
    ("01-home", "/", "工作台"),
    ("02-library", "/library", "文献库"),
    ("03-ideas", "/ideas", "科研 IDR"),
    ("04-graph", "/graph", "绘图与图谱"),
    ("05-domain", "/domain", ""),
    ("06-experiments", "/experiments", "实验对比"),
    ("07-llm", "/llm-compare", "大模型对比"),
    ("08-agents", "/agents", "多智能体协作"),
    ("09-topics", "/topics", "科研选题"),
    ("10-papers", "/papers", "论文撰写与修改"),
]

VIEWPORT = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}


async def main() -> None:
    token = shot.login()
    shot.ensure_edge()
    ws = shot.page_ws()

    await shot.cdp(ws, [("Page.enable", {})], viewport=VIEWPORT)
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=VIEWPORT)
    await asyncio.sleep(1.2)
    await shot.cdp(
        ws,
        [("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"})],
        viewport=VIEWPORT,
    )
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/?cb={int(time.time())}"})], viewport=VIEWPORT)
    await asyncio.sleep(3.0)

    for name, route, label in PAGES:
        clicked = "nav"
        if label:
            js = (
                "(() => {"
                f"const l = {label!r};"
                "const el = [...document.querySelectorAll('.el-menu-item')]"
                ".find(i => i.innerText.trim() === l);"
                "if (!el) return 'no-menu';"
                "el.click(); return 'ok';"
                "})()"
            )
            res = await shot.cdp(
                ws, [("Runtime.evaluate", {"expression": js, "returnByValue": True})], viewport=VIEWPORT
            )
            clicked = res["result"]["result"].get("value")
            await asyncio.sleep(2.8)
        else:
            await shot.cdp(
                ws,
                [("Page.navigate", {"url": f"{shot.BASE}{route}?cb={int(time.time()*1000)}"})],
                viewport=VIEWPORT,
            )
            await asyncio.sleep(3.0)

        metrics = await shot.cdp(
            ws,
            [
                (
                    "Runtime.evaluate",
                    {
                        "expression": (
                            "(() => {const m = document.querySelector('.layout__main');"
                            "return JSON.stringify({path: location.pathname,"
                            "scroll: m ? m.scrollHeight - m.clientHeight : -1,"
                            "nodes: document.querySelectorAll('.layout__main *').length});})()"
                        ),
                        "returnByValue": True,
                    },
                )
            ],
            viewport=VIEWPORT,
        )
        png = await shot.cdp(ws, [("Page.captureScreenshot", {"format": "png"})], viewport=VIEWPORT)
        data = png["result"]["data"]
        path = OUT / f"{name}.png"
        path.write_bytes(base64.b64decode(data))
        print(f"{name:16s} {clicked:8s} {metrics['result']['result'].get('value')}  {path.stat().st_size//1024}KB")


asyncio.run(main())
