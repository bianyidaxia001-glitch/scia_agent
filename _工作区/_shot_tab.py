# -*- coding: utf-8 -*-
"""切到「领域知识」的指定页签后截图（S2-2 拆分回归用）。

用法：
    python _工作区/_shot_tab.py 知识图谱 _工作区/_dom_new.png [高] [宽]

与 _shot.py 的区别只有两步：登录后先把页签点开，再截。
否则截到的永远是默认的「工艺参数与缺陷」页签。
"""
import asyncio
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)


async def go():
    tab = sys.argv[1]
    out = sys.argv[2]
    h = int(sys.argv[3]) if len(sys.argv) > 3 else 800
    w = int(sys.argv[4]) if len(sys.argv) > 4 else 1280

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
    # 加 ?cb=：Edge 复用同一个 profile，index.html 会被缓存，指向上一版已删除的
    # 哈希 chunk —— 表现是「DOM 是旧的、CSS 是新的」，样式整块不生效。
    import os
    import time as _t

    cb = int(_t.time())
    route = os.environ.get("SHOT_ROUTE", "/domain")
    await shot.cdp(
        ws_url,
        [
            (
                "Runtime.evaluate",
                {
                    "expression": (
                        "localStorage.clear();"
                        f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}');'ok'"
                    )
                },
            ),
            ("Page.navigate", {"url": f"{shot.BASE}{route}?cb={cb}"}),
        ],
        viewport=vp,
    )
    await asyncio.sleep(3.0)

    click = (
        "(() => {"
        f"const el = [...document.querySelectorAll('.el-tabs__item')].find(e => e.textContent.trim() === '{tab}');"
        "if (!el) return 'no-tab';"
        "el.click();"
        "return 'clicked';"
        "})()"
    )
    r = await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": click, "returnByValue": True})], viewport=vp)
    print("tab:", r["result"]["result"].get("value"))

    # 关掉动画，等图表 / 表格渲染完成
    await shot.cdp(
        ws_url,
        [
            ("Runtime.evaluate", {
                "expression": (
                    "(() => {const s = document.createElement('style');"
                    "s.textContent = '*,*::before,*::after{animation:none!important;transition:none!important;}';"
                    "document.head.appendChild(s); return 'ok';})()"
                )
            }),
        ],
        viewport=vp,
    )
    await asyncio.sleep(1.2)

    info = (
        "(() => {"
        "const m = document.querySelector('.layout__main');"
        "const p = document.querySelector('.el-tabs__content');"
        "return JSON.stringify({main: m ? m.clientHeight : -1, mainScroll: m ? m.scrollHeight : -1,"
        " pane: p ? p.clientHeight : -1, paneScroll: p ? p.scrollHeight : -1});"
        "})()"
    )
    r = await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": info, "returnByValue": True})], viewport=vp)
    print("dims:", r["result"]["result"].get("value"))

    # 给了 SHOT_JS 就只跑脚本、不截图（复用同一套登录 + 点页签流程）。
    # 注意：不能用 _probe.py —— 它会 localStorage.clear()，本站只清 token 不写
    # user 缓存，清完再进来会被路由守卫踢回 /login。
    import os

    js = os.environ.get("SHOT_JS")
    if js:
        expr = Path(js).read_text(encoding="utf-8")
        r = await shot.cdp(
            ws_url,
            [("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})],
            viewport=vp,
        )
        res = r["result"]
        if "exceptionDetails" in res:
            print("JS ERROR:", str(res["exceptionDetails"])[:800])
        else:
            print(res["result"].get("value"))
        if not os.environ.get("SHOT_KEEP"):
            return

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
