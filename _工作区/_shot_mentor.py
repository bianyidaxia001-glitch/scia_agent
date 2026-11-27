# -*- coding: utf-8 -*-
"""导师工作台专项截图：切到「对比」视图 / 打开明细弹窗。

用法：
    python _shot_mentor.py compare  out.png [w] [h]
    python _shot_mentor.py detail   out.png [w] [h]
    python _shot_mentor.py sort     out.png [w] [h]   # 切「最近有动静」
"""
import asyncio
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

# 每一档要点的按钮文字。用文字定位而不是坐标 —— 按钮排布会随窗口宽变化。
CLICK_TEXT = {
    "compare": "对比",
    "detail": "查看明细",
    "sort": "最近有动静",
}


async def go():
    mode = sys.argv[1]
    out = sys.argv[2]
    w = int(sys.argv[3]) if len(sys.argv) > 3 else 1440
    h = int(sys.argv[4]) if len(sys.argv) > 4 else 900

    token = shot.login()
    shot.ensure_edge()
    ws_url = shot.page_ws()
    vp = {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False}

    await shot.cdp(
        ws_url,
        [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login"})],
        viewport=vp,
    )
    await asyncio.sleep(1.2)
    await shot.cdp(
        ws_url,
        [
            ("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"}),
            ("Page.navigate", {"url": f"{shot.BASE}/admin/mentor"}),
        ],
        viewport=vp,
    )
    await asyncio.sleep(3.5)

    text = CLICK_TEXT[mode]
    # 找元素：先按可见文字精确匹配 button/span，再往上找到可点的 el-button
    expr = (
        "(() => {"
        f"const t = {text!r};"
        "const all = Array.from(document.querySelectorAll('button, .el-radio-button__inner, span'));"
        "const hit = all.find(e => (e.textContent||'').trim() === t);"
        "if (!hit) return 'not-found';"
        "const btn = hit.closest('button') || hit.closest('.el-radio-button') || hit;"
        "btn.click();"
        "return 'clicked';"
        "})()"
    )
    res = await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": expr, "returnByValue": True})],
        viewport=vp,
    )
    print("click:", res.get("result", {}).get("result", {}).get("value"))

    await asyncio.sleep(1.2)
    await shot.cdp(
        ws_url,
        [
            ("Runtime.evaluate", {"expression": (
                "(() => {const s=document.createElement('style');"
                "s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;}';"
                "document.head.appendChild(s);return 'ok';})()"
            )}),
        ],
        viewport=vp,
    )
    await asyncio.sleep(0.3)

    res = await shot.cdp(
        ws_url,
        [("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})],
        viewport=vp,
    )
    import base64
    Path(out).write_bytes(base64.b64decode(res["result"]["data"]))
    print(f"{out}  {w}x{h}  {Path(out).stat().st_size // 1024} KB")


if __name__ == "__main__":
    asyncio.run(go())
