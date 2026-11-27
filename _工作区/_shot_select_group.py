# -*- coding: utf-8 -*-
"""截「全选本页 + 箭头菜单」：收起态 / 展开态（2026-11-28 A 方案）。

用法：
    python _shot_select_group.py out.png            # 收起态（已选 1 条）
    python _shot_select_group.py out.png --menu     # 展开菜单
"""
import asyncio
import base64
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

PREPARE = r"""
async () => {
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const tables = [...document.querySelectorAll('.el-table')];
  let best = null, max = -1;
  for (const t of tables) {
    const n = t.querySelectorAll('.el-table__body tr.el-table__row').length;
    if (n > max) { max = n; best = t; }
  }
  best?.querySelector('tr.el-table__row td')?.click();
  await sleep(2400);
  const tab = [...document.querySelectorAll('.el-tabs__item')].find(e => (e.textContent || '').includes('命中'));
  tab?.click();
  await sleep(2400);
  const rows = [...document.querySelectorAll('#pane-hits .el-table__body tr.el-table__row')];
  const row = rows.find(r => { const i = r.querySelector('input.el-checkbox__original'); return i && !i.disabled; });
  row?.querySelector('.el-checkbox').click();
  await sleep(500);
  return 'ready';
}
"""


async def go():
    out = sys.argv[1]
    open_menu = "--menu" in sys.argv
    w, h = 1280, 800
    token = shot.login()
    shot.ensure_edge()
    ws = shot.page_ws()
    vp = {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(ws, [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(1.1)
    await shot.cdp(ws, [
        ("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"}),
        ("Page.navigate", {"url": f"{shot.BASE}/search"}),
    ], viewport=vp)
    await asyncio.sleep(4.0)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression": f"({PREPARE})()", "awaitPromise": True, "returnByValue": True})], viewport=vp)
    if open_menu:
        await shot.cdp(ws, [("Runtime.evaluate", {"expression": "(() => {document.querySelector('#pane-hits .hit-select__caret')?.click(); return 1;})()"})], viewport=vp)
        await asyncio.sleep(1.0)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression": "(() => {const s=document.createElement('style');s.textContent='*,*::before,*::after{animation:none!important;transition:none!important;}';document.head.appendChild(s);return 1;})()"})], viewport=vp)
    await asyncio.sleep(0.3)
    res = await shot.cdp(ws, [("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})], viewport=vp)
    Path(out).write_bytes(base64.b64decode(res["result"]["data"]))
    print(out, "saved", f"{w}x{h}")


asyncio.run(go())
