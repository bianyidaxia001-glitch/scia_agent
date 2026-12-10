# -*- coding: utf-8 -*-
"""可访问性快检（2026-11-27，审计用，不进 CI）。

只查 5 类最容易出问题、且能自动判定的：
1. 可点控件没有可访问名（按钮/链接）
2. 输入框没有关联 label
3. html[lang] 缺失
4. 标题层级跳跃
5. 可见文字小于 11px

**不用 axe-core 的原因**：这里没有安装它，而它报告的多数是 WCAG AAA 项，
对本项目（学生/导师内部系统）噪音大于信号。这 5 条是会真正影响读屏的。
"""
import asyncio
import importlib.util
import json
import os
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

A11Y = r"""
(() => {
  const issues = [];
  for (const el of document.querySelectorAll('button, a[href], [role=button]')) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const name = (el.getAttribute('aria-label') || el.innerText || el.getAttribute('title') || '').trim();
    if (!name) issues.push('无名控件:' + (el.className || '').toString().split(/\s+/)[0]);
  }
  for (const el of document.querySelectorAll('input:not([type=hidden]), textarea, select')) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const id = el.id;
    const hasLabel = (id && document.querySelector('label[for="' + id + '"]'))
      || el.getAttribute('aria-label') || el.getAttribute('aria-labelledby')
      || el.closest('label');
    if (!hasLabel) issues.push('无label输入:' + (el.className || '').toString().split(/\s+/)[0]);
  }
  const hs = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6')].map((h) => +h.tagName[1]);
  let jump = null;
  for (let i = 1; i < hs.length; i++) {
    if (hs[i] - hs[i - 1] > 1) { jump = hs[i - 1] + '→' + hs[i]; break; }
  }
  let tiny = 0;
  for (const e of document.querySelectorAll('*')) {
    if (!e.textContent.trim() || e.children.length) continue;
    if (parseFloat(getComputedStyle(e).fontSize) < 11) tiny++;
  }
  return JSON.stringify({
    lang: document.documentElement.lang || null,
    issueCount: issues.length,
    issues: [...new Set(issues)].slice(0, 6),
    headingJump: jump,
    tinyText: tiny,
  });
})()
"""


async def ev(ws, vp, expr):
    r = await shot.cdp(ws, [("Runtime.evaluate", {"expression": expr, "returnByValue": True})],
                       viewport=vp)
    v = r["result"]["result"].get("value")
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return v


async def main():
    os.environ["SHOT_EMAIL"] = "member-a@imut.edu.cn"
    os.environ["SHOT_PASS"] = "Scia-A-2026"
    token = shot.login()
    shot.ensure_edge()
    ws = shot.page_ws()
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}
    for route in ["/", "/library", "/ideas", "/papers", "/ideas"]:
        cb = int(time.time() * 1000) % 100000
        await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
        await asyncio.sleep(0.4)
        await shot.cdp(ws, [("Runtime.evaluate", {"expression":
            f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})], viewport=vp)
        await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}{route}?cb={cb}"})], viewport=vp)
        await asyncio.sleep(4.6)
        d = await ev(ws, vp, A11Y)
        print(f"{route:12s} {json.dumps(d, ensure_ascii=False)}")


if __name__ == "__main__":
    asyncio.run(main())
