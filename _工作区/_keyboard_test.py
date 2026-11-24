# -*- coding: utf-8 -*-
"""键盘可达性验证：用 CDP 发真实的 Tab / Enter，记录焦点落点。

为什么必须发真键：`element.focus()` 只测「能不能聚焦」，测不出
「Tab 顺序对不对」「能不能不靠鼠标走到下一步」。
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

WHO = """
(() => {
  const el = document.activeElement;
  if (!el || el === document.body) return "body";
  const name =
    (el.getAttribute("aria-label") || "").trim() ||
    (el.innerText || "").trim().slice(0, 24) ||
    el.getAttribute("placeholder") ||
    el.getAttribute("type") ||
    el.tagName;
  return `${el.tagName.toLowerCase()} · ${name}`;
})()
"""


async def main() -> None:
    token = shot.login()
    shot.ensure_edge()
    ws_url = shot.page_ws()
    vp = {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False}

    async def key(kind: str, code: str, key_name: str = "", text: str = "") -> None:
        params = {"type": kind, "key": key_name, "code": code, "windowsVirtualKeyCode": 0}
        if key_name == "Tab":
            params["windowsVirtualKeyCode"] = 9
        if key_name == "Enter":
            params["windowsVirtualKeyCode"] = 13
        if text:
            params["text"] = text
        await shot.cdp(ws_url, [("Input.dispatchKeyEvent", params)], viewport=vp)

    async def tab(n: int = 1) -> str:
        for _ in range(n):
            await key("keyDown", "Tab", "Tab")
            await key("keyUp", "Tab", "Tab")
            await asyncio.sleep(0.12)
        r = await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": WHO, "returnByValue": True})], viewport=vp)
        return r["result"]["result"]["value"]

    # 1) 登录页的 Tab 顺序
    await shot.cdp(ws_url, [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login?cb={os.getpid()}"})], viewport=vp)
    await asyncio.sleep(2.0)
    order = []
    for _ in range(4):
        order.append(await tab())
    print("登录页 Tab 顺序：", json.dumps(order, ensure_ascii=False))

    # 2) 纯键盘登录：聚焦邮箱 → 输入 → Tab 到密码 → 输入 → Enter
    await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": "document.querySelector('[data-testid=login-email]').focus()"})],
        viewport=vp,
    )
    await shot.cdp(
        ws_url,
        [("Input.insertText", {"text": "admin@imut.edu.cn"})],
        viewport=vp,
    )
    await asyncio.sleep(0.3)
    await tab()
    await shot.cdp(ws_url, [("Input.insertText", {"text": "Scia2026demo"})], viewport=vp)
    await asyncio.sleep(0.3)
    # 停在密码框直接回车（表单 submit 路径），全程不碰鼠标
    await key("keyDown", "Enter", "Enter")
    await key("keyUp", "Enter", "Enter")
    await asyncio.sleep(3.0)

    r = await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": "location.pathname", "returnByValue": True})], viewport=vp)
    print("登录后路径：", r["result"]["result"]["value"])

    # 3) 首个 Tab 应该是「跳到主内容」
    print("登录后首个 Tab：", await tab())

    # 4) 切到文献库，看筛选行是否都能 Tab 到
    await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": '[...document.querySelectorAll(".el-menu-item")].find(i => i.innerText.trim() === "文献库").click()'})],
        viewport=vp,
    )
    await asyncio.sleep(2.2)
    await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": "document.body.focus()"})], viewport=vp)
    seq = []
    for _ in range(14):
        seq.append(await tab())
    print("文献库 Tab 序列：", json.dumps(seq, ensure_ascii=False))

    # 5) 领域知识：Tab 到页签后能否用方向键切换
    await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": '[...document.querySelectorAll(".el-menu-item")].find(i => i.innerText.trim() === "领域知识").click()'})],
        viewport=vp,
    )
    await asyncio.sleep(2.2)
    await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": 'document.querySelector("[role=tab][aria-selected=true]").focus()'})],
        viewport=vp,
    )
    before = await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": '([...document.querySelectorAll("[role=tab]")].find(e => e.getAttribute("aria-selected") === "true") || {}).innerText || "?"', "returnByValue": True})],
        viewport=vp,
    )
    await key("rawKeyDown", "ArrowRight", "ArrowRight")
    await key("keyUp", "ArrowRight", "ArrowRight")
    await asyncio.sleep(0.6)
    after = await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": '([...document.querySelectorAll("[role=tab]")].find(e => e.getAttribute("aria-selected") === "true") || {}).innerText || "?"', "returnByValue": True})],
        viewport=vp,
    )
    print("页签方向键切换：", before["result"]["result"]["value"], "→", after["result"]["result"]["value"])


if __name__ == "__main__":
    asyncio.run(main())
