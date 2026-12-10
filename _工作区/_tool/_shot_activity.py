# -*- coding: utf-8 -*-
"""截「我的操作历史」抽屉。"""
import asyncio, base64, importlib.util, sys
from pathlib import Path
HERE = Path(".").resolve()
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec); spec.loader.exec_module(shot)

async def ev(ws, vp, expr):
    r = await shot.cdp(ws, [("Runtime.evaluate", {"expression": expr, "returnByValue": True})], viewport=vp)
    b = r.get("result", {})
    if b.get("exceptionDetails"):
        return "EXC"
    return b.get("result", {}).get("value")

async def go():
    out = sys.argv[1] if len(sys.argv) > 1 else "_shots_activity.png"
    w, h = 1440, 900
    token = shot.login(); shot.ensure_edge(); ws = shot.page_ws()
    vp = {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(ws, [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(1.2)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"}),
                        ("Page.navigate", {"url": f"{shot.BASE}/"})], viewport=vp)
    await asyncio.sleep(3.5)
    print("open:", await ev(ws, vp, """(() => {
      window.dispatchEvent(new KeyboardEvent('keydown',{key:'h',ctrlKey:true,bubbles:true,cancelable:true}));
      return 'sent';
    })()"""))
    await asyncio.sleep(2.0)
    state = await ev(ws, vp, """(() => {
      const d = document.querySelector('.activity');
      if (!d) return JSON.stringify({open:false});
      const items = d.querySelectorAll('.activity__item');
      const groups = Array.from(d.querySelectorAll('.activity__day')).map(x=>x.textContent.trim());
      return JSON.stringify({open:true, items: items.length, groups: groups.slice(0,4),
        summary: d.querySelector('.activity__summary')?.textContent.trim()});
    })()""")
    print("state:", state)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression": "(() => {const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;}';document.head.appendChild(s);return 1;})()"})], viewport=vp)
    await asyncio.sleep(0.4)
    res = await shot.cdp(ws, [("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})], viewport=vp)
    Path(out).write_bytes(base64.b64decode(res["result"]["data"]))
    print("saved", out)

asyncio.run(go())
