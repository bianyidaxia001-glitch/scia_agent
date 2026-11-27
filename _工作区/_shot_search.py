# -*- coding: utf-8 -*-
"""截全局搜索面板。用法：python _shot_search.py out.png [query] [w] [h]"""
import asyncio, base64, importlib.util, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec); spec.loader.exec_module(shot)

async def go():
    out = sys.argv[1]
    query = sys.argv[2] if len(sys.argv) > 2 else "激光"
    w = int(sys.argv[3]) if len(sys.argv) > 3 else 1440
    h = int(sys.argv[4]) if len(sys.argv) > 4 else 900
    token = shot.login(); shot.ensure_edge(); ws = shot.page_ws()
    vp = {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(ws, [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(1.2)
    await shot.cdp(ws, [
        ("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"}),
        ("Page.navigate", {"url": f"{shot.BASE}/"}),
    ], viewport=vp)
    await asyncio.sleep(3.0)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        "window.dispatchEvent(new KeyboardEvent('keydown',{key:'k',ctrlKey:true,bubbles:true,cancelable:true}));'ok'"})], viewport=vp)
    await asyncio.sleep(0.5)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        f"(() => {{const i=document.querySelector('.gsearch__input');i.focus();i.value={query!r};"
        "i.dispatchEvent(new Event('input',{bubbles:true}));return 'ok';})()"})], viewport=vp)
    await asyncio.sleep(1.4)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        "(() => {const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;}';document.head.appendChild(s);return 'ok';})()"})], viewport=vp)
    await asyncio.sleep(0.3)
    res = await shot.cdp(ws, [("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})], viewport=vp)
    Path(out).write_bytes(base64.b64decode(res["result"]["data"]))
    print(f"{out} {w}x{h} {Path(out).stat().st_size//1024} KB")

asyncio.run(go())
