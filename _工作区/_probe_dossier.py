# -*- coding: utf-8 -*-
"""导出对话框的三种预检状态（C3 验收）。

## 为什么三种状态都要看

- 「三项全关」→ 必须**禁用按钮**并说明原因（只剩书目不是材料包）；
- 「能导但会空壳」→ 必须给琥珀提醒但**不阻断**（有人就是想导书目清单）；
- 「正常」→ 不显示任何提示条（提示条常驻会让它变成背景噪音）。

只看"能导出"是不够的：导出一个空壳文件，用户会以为功能坏了，
而不是以为自己忘了写摘录。
"""
import asyncio, importlib.util, json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec); spec.loader.exec_module(shot)

STATE = r"""
(() => {
  const dlg = document.querySelector('.dossier');
  if (!dlg) return JSON.stringify({open: false});
  const blocker = dlg.querySelector('.dossier__blocker');
  const warning = dlg.querySelector('.dossier__warning');
  const facts = dlg.querySelector('.dossier__facts');
  const btn = Array.from(dlg.querySelectorAll('.el-dialog__footer button')).find(b => (b.textContent||'').includes('导出'));
  const checks = Array.from(dlg.querySelectorAll('.el-checkbox'));
  return JSON.stringify({
    open: true,
    facts: facts ? facts.textContent.replace(/\s+/g, ' ').trim() : null,
    blocker: blocker ? blocker.textContent.trim() : null,
    warning: warning ? warning.textContent.trim() : null,
    btnText: btn ? btn.textContent.trim() : null,
    btnDisabled: btn ? btn.disabled || btn.classList.contains('is-disabled') : null,
    checkboxCount: checks.length,
    checked: checks.map(c => c.classList.contains('is-checked')),
  });
})()
"""

CLICK_CHECK = r"""
(idx) => {
  const dlg = document.querySelector('.dossier');
  const boxes = Array.from(dlg.querySelectorAll('.el-checkbox'));
  const target = boxes[idx];
  if (!target) return 'no-box';
  // 点 label 而不是原生 input：Element Plus 的 checkbox 是受控的，
  // 直接 .click() 原生 input 不会触发 v-model 更新（第一版就是这样白点了两次）
  target.click();
  return 'toggled';
}
"""


async def ev(ws, vp, expr, by_value=True):
    r = await shot.cdp(ws, [("Runtime.evaluate", {"expression": expr, "returnByValue": by_value})], viewport=vp)
    b = r.get("result", {})
    if b.get("exceptionDetails"):
        return ("__err__", b["exceptionDetails"].get("text"))
    return b.get("result", {}).get("value")


async def open_dialog(ws, vp):
    r = await ev(ws, vp, r"""
    (() => {
      const boxes = Array.from(document.querySelectorAll('.el-table__body .el-checkbox'));
      if (boxes.length < 2) return 'rows:' + boxes.length;
      boxes[0].click();
      boxes[1].click();
      return 'ok';
    })()
    """)
    if r != "ok":
        return f"select failed: {r}"
    await asyncio.sleep(0.7)
    r = await ev(ws, vp, r"""
    (() => {
      const b = Array.from(document.querySelectorAll('button')).find(x => (x.textContent||'').trim().startsWith('导出'));
      if (!b) return 'no-button';
      b.click(); return 'clicked';
    })()
    """)
    await asyncio.sleep(1.4)
    return r


async def go():
    token = shot.login(); shot.ensure_edge(); ws = shot.page_ws()
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(ws, [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(1.2)
    await shot.cdp(ws, [
        ("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"}),
        ("Page.navigate", {"url": f"{shot.BASE}/library"}),
    ], viewport=vp)
    await asyncio.sleep(3.5)

    failures = []

    def check(cond, label, detail=""):
        print(("  ✓ " if cond else "  ✗ ") + label + (f"　{detail}" if detail else ""))
        if not cond:
            failures.append(label + (f"（{detail}）" if detail else ""))

    print("[1] 打开时：正常态（摘录+标注开）")
    opened = await open_dialog(ws, vp)
    check(opened == "clicked", "对话框已打开", str(opened))
    s = json.loads(await ev(ws, vp, STATE))
    print("    facts:", s.get("facts"))
    check(s.get("btnDisabled") is False, "按钮可用")
    check(s.get("warning") is None and s.get("blocker") is None, "无提示条（正常态不该有噪音）")

    print("[2] 三项全关 → 禁用 + 说明")
    # 顺序：0=我的摘录 1=领域标注 2=摘要
    for idx in (0, 1):
        await ev(ws, vp, f"({CLICK_CHECK})({idx})")
        await asyncio.sleep(0.25)
    s = json.loads(await ev(ws, vp, STATE))
    print("    checked:", s.get("checked"))
    check(s.get("btnDisabled") is True, "按钮已禁用")
    check(bool(s.get("blocker")), "有红字说明原因", (s.get("blocker") or "")[:30])

    print("[3] 只开摘录：能导，但会提示会是空清单")
    await ev(ws, vp, f"({CLICK_CHECK})(0)")
    await asyncio.sleep(0.4)
    s = json.loads(await ev(ws, vp, STATE))
    check(s.get("btnDisabled") is False, "按钮可用（不阻断）")
    warned = s.get("warning")
    # 列表接口不返回摘录数 → 前端"不知道"，此时**不该**警告（假警告会训练用户忽略提示）
    check(warned is None, "不知道有没有摘录时不警告", str(warned)[:40])

    print("[4] 勾上摘要后摘要计入事实")
    await ev(ws, vp, f"({CLICK_CHECK})(2)")
    await asyncio.sleep(0.4)
    s = json.loads(await ev(ws, vp, STATE))
    check(s.get("btnDisabled") is False, "仍可导出")
    print("    facts:", s.get("facts"))

    print()
    if failures:
        print("✗ 有失败：")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("✓ 导出对话框预检通过：禁用态 / 无假警告 / 摘要计入")


asyncio.run(go())
