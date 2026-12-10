# -*- coding: utf-8 -*-
"""真鼠标点击验证：用 CDP 的 Input.dispatchMouseEvent 点在元素坐标上。

为什么不用 element.click()：程序化 click 不理会 pointer-events / 层叠顺序，
点到的是「元素自己」而不是「视觉上压在最上面的那个东西」。要看真实命中，
必须发真正的鼠标事件。
"""
import asyncio
import importlib.util
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

JS_ENTER = """
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const item = [...document.querySelectorAll(".el-menu-item")].find((i) => i.innerText.trim() === "论文撰写与修改");
  item.click();
  await sleep(2500);
  const target = document.querySelectorAll(".draft-card")[1];
  const r = target.querySelector(".draft-card__title").getBoundingClientRect();
  window.__clickTarget = {
    x: Math.round(r.x + r.width / 2),
    y: Math.round(r.y + r.height / 2),
    title: target.querySelector(".draft-card__title").innerText.slice(0, 20),
  };
  return JSON.stringify(window.__clickTarget);
})()
"""

JS_CHECK = """
(() => {
  const active = document.querySelector(".draft-card--active");
  const head = document.querySelector(".paper-main")?.innerText.slice(0, 40) || "";
  return JSON.stringify({ active: active ? active.querySelector(".draft-card__title").innerText.slice(0, 20) : "", head });
})()
"""


async def go() -> None:
    token = shot.login()
    shot.ensure_edge()
    ws_url = shot.page_ws()
    vp = {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False}

    await shot.cdp(ws_url, [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(1.0)
    await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"})],
        viewport=vp,
    )
    await shot.cdp(ws_url, [("Page.navigate", {"url": f"{shot.BASE}/domain?cb={os.getpid()}"})], viewport=vp)
    await asyncio.sleep(2.5)

    r = await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": JS_ENTER, "returnByValue": True, "awaitPromise": True})], viewport=vp)
    info = json.loads(r["result"]["result"]["value"])
    print("目标：", info)

    for kind in ("mousePressed", "mouseReleased"):
        await shot.cdp(
            ws_url,
            [("Input.dispatchMouseEvent", {"type": kind, "x": info["x"], "y": info["y"], "button": "left", "clickCount": 1})],
            viewport=vp,
        )
        await asyncio.sleep(0.08)
    await asyncio.sleep(1.5)

    r = await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": JS_CHECK, "returnByValue": True})], viewport=vp)
    print("点击后：", r["result"]["result"]["value"])


if __name__ == "__main__":
    asyncio.run(go())
