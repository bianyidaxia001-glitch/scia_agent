# -*- coding: utf-8 -*-
"""「全选本页 + 清空已选」合成控件验收（2026-11-28 A 方案）。

三条断言，对应三个"错了不会报错"的风险：

1. **清空已选还能走通**：它从独立按钮挪进了箭头菜单。若菜单打不开
   （teleport/样式/事件问题），用户就再也清不掉跨页勾选，而页面看起来"正常"。
2. **本页 0 条可选时箭头仍能点**：这是不用 `split-button` 的唯一理由。
   演示库第 2 页全是已入库的重复项（selectableCount = 0），
   若箭头跟着主按钮一起禁用，清空就彻底失效。
3. **几何**：工具栏折叠后命中表可用高度 ≥ 96px（2 行 × 48）且无内层滚动。

用法：
    python _verify_select_group.py            # 1280×800
    python _verify_select_group.py --1440     # 1440×900
"""
import asyncio
import importlib.util
import json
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
  return 'ready';
}
"""

# 选中本页第一条可勾选的行（跨页累积用的就是这套勾选）
SELECT_ONE = r"""
() => {
  const rows = [...document.querySelectorAll('#pane-hits .el-table__body tr.el-table__row')];
  const row = rows.find(r => {
    const i = r.querySelector('input.el-checkbox__original');
    return i && !i.disabled;
  });
  if (!row) return JSON.stringify({ok: false, reason: '本页没有可勾选的行'});
  row.querySelector('.el-checkbox').click();
  return JSON.stringify({ok: true});
}
"""

STATE = r"""
() => {
  const tab = document.querySelector('#pane-hits');
  const caret = tab?.querySelector('.hit-select__caret');
  const btn = [...(tab?.querySelectorAll('button') || [])].find(b => (b.textContent || '').includes('文献库'));
  const m = btn && (btn.textContent || '').match(/（(\d+)）/);
  const t = tab?.querySelector('.el-table');
  const wrap = t ? t.querySelector('.el-scrollbar__wrap') : null;
  return JSON.stringify({
    hasCaret: !!caret,
    caretDisabled: caret ? (caret.disabled || caret.classList.contains('is-disabled')) : null,
    selected: m ? Number(m[1]) : null,
    tableClientH: wrap ? wrap.clientHeight : null,
    tableOver: wrap ? wrap.scrollHeight - wrap.clientHeight : null,
  });
}
"""

# 菜单项在 body 下的 popper 里（teleport），不在 .hit-select 内
MENU = r"""
() => {
  const items = [...document.querySelectorAll('.el-dropdown-menu__item')];
  const hit = items.find(i => (i.textContent || '').includes('清空已选'));
  if (!hit) return JSON.stringify({open: false, count: items.length});
  return JSON.stringify({open: true, count: items.length, text: hit.textContent.trim(), disabled: hit.classList.contains('is-disabled')});
}
"""

# 从第 1 页翻到第 2 页（演示库第 2 页整页都是库内已有的重复项）
NEXT_PAGE = r"""
() => {
  const pg = document.querySelector('#pane-hits .el-pagination');
  const b = pg?.querySelector('.btn-next');
  if (!b || b.disabled) return 'no-next';
  b.click();
  return 'ok';
}
"""


async def ev(ws, vp, expr, await_promise=False):
    payload = {"expression": expr, "returnByValue": True}
    if await_promise:
        payload["awaitPromise"] = True
    r = await shot.cdp(ws, [("Runtime.evaluate", payload)], viewport=vp)
    block = r.get("result", {})
    if block.get("exceptionDetails"):
        return {"__exception__": block["exceptionDetails"].get("text")}
    return block.get("result", {}).get("value")


async def go():
    w, h = (1440, 900) if "--1440" in sys.argv else (1280, 800)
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
    await ev(ws, vp, f"({PREPARE})()", await_promise=True)

    fails = []

    def check(cond, label, detail=""):
        print(("  ✓ " if cond else "  ✗ ") + label + (f"　{detail}" if detail else ""))
        if not cond:
            fails.append(label + (f"（{detail}）" if detail else ""))

    # ---- 1. 折叠后的「清空已选」仍可达 ----
    print("[1] 选出 1 条，再用箭头菜单清空")
    r = json.loads(await ev(ws, vp, f"({SELECT_ONE})()"))
    check(r.get("ok") is True, "已勾选 1 条", str(r.get("reason", "")))
    await asyncio.sleep(0.6)
    s = json.loads(await ev(ws, vp, f"({STATE})()"))
    check(s["selected"] == 1, "计数变为 1", f"selected={s['selected']}")
    check(s["hasCaret"] is True, "箭头存在")

    # 点箭头展开菜单（Element Plus 的 caret 按钮在 mousedown/click 上都能开）
    await ev(ws, vp, """(() => {
      const c = document.querySelector('#pane-hits .hit-select__caret');
      c?.click(); return 'ok';
    })()""")
    await asyncio.sleep(1.0)
    menu = json.loads(await ev(ws, vp, f"({MENU})()"))
    check(menu.get("open") is True, "菜单已展开且含「清空已选」", f"共 {menu.get('count')} 项")
    check(menu.get("disabled") is False, "选中 1 条时该项可用")
    check("（1）" in (menu.get("text") or ""), "菜单项带当前条数", menu.get("text"))

    await ev(ws, vp, """(() => {
      const items = [...document.querySelectorAll('.el-dropdown-menu__item')];
      const hit = items.find(i => (i.textContent || '').includes('清空已选'));
      hit?.click(); return 'ok';
    })()""")
    await asyncio.sleep(0.8)
    s = json.loads(await ev(ws, vp, f"({STATE})()"))
    check(s["selected"] == 0, "清空后计数归零", f"selected={s['selected']}")

    # ---- 2. 本页 0 条可选时箭头仍可点 ----
    print("[2] 翻到整页都是重复项的第 2 页：主按钮禁用，箭头必须仍可用")
    flipped = await ev(ws, vp, f"({NEXT_PAGE})()")
    await asyncio.sleep(2.0)
    s = json.loads(await ev(ws, vp, f"({STATE})()"))
    print("    state:", json.dumps(s, ensure_ascii=False))
    if flipped == "ok":
        check(s["caretDisabled"] is False, "箭头未被一起禁用（split-button 会犯这个错）")
    else:
        print("    [SKIP] 第 2 页不存在或已到末页")

    # ---- 3. 几何：命中表可用高度 ≥ 96px（2 行 × 48） ----
    print("[3] 几何")
    check(
        s["tableClientH"] is not None and s["tableClientH"] >= 96,
        "命中表可用高度 ≥ 96px（2 行可见）",
        f"clientH={s['tableClientH']}",
    )
    check(s["tableOver"] == 0, "表格无内层滚动", f"over={s['tableOver']}")

    print()
    if fails:
        print("✗ 有失败：")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print(f"✓ 选择控件验收通过（{w}×{h}）")


asyncio.run(go())
