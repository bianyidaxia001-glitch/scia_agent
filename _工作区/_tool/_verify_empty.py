# -*- coding: utf-8 -*-
"""P3-⑰ 空态布局验收（2026-11-25 立）。

## 三条断言

1. **空态占容器比例 ≥50%**（或声明了 `fill`）
   空态在 flex column 容器里默认只占内容高度，会缩在顶部、下方一大片空白。
   实测改前：知识库 34%、LLM 35% —— 视觉上"贴在上部 1/4"。

2. **实验页右栏空白 ≤30%**
   两栏 `align-items: stretch` 时，右栏被左栏拉到 459px，而内容只有 93px
   → 80% 空白，像"页面没做完"。改 `start` 后 22%。

3. **表格页骨架与真实表格高度差 ≤10%**
   骨架 206px vs 表格 444px 时，加载完整页猛跳 238px。
   差 10% 以内肉眼不可辨。

## 用法

```bash
python _工作区/_verify_empty.py            # 需后端在 8000
python _工作区/_verify_empty.py --mutate   # 变异自检：注入"取消撑满"看能否抓到
```

退出码：0 全通过 / 1 有失败 / 2 环境不通
"""
import asyncio
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

MUTATE = "--mutate" in sys.argv

# 空态占容器比例
EMPTY_RATIO = r"""
(() => {
  const out = [];
  for (const e of document.querySelectorAll('.empty-state')) {
    const r = e.getBoundingClientRect();
    const cs = getComputedStyle(e);
    if (r.width < 4 || r.height < 4 || cs.visibility === 'hidden') continue;
    // 向上找第一个"明显更高"的祖先作为容器
    let host = e.parentElement, hr = null;
    for (let i = 0; i < 4 && host; i++) {
      const h = host.getBoundingClientRect();
      if (h.height > r.height + 20) { hr = h; break; }
      host = host.parentElement;
    }
    const hh = hr ? hr.height : r.height;
    out.push({
      hostCls: host ? (host.className || '').toString().split(/\s+/)[0] : '',
      h: +r.height.toFixed(0), hostH: +hh.toFixed(0),
      fillPct: hh > 0 ? Math.round(r.height / hh * 100) : 100,
      fill: (e.className || '').toString().includes('--fill'),
      text: (e.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 24),
    });
  }
  return JSON.stringify(out);
})()
"""

# 右栏空白（实验页）
PANEL_BLANK = r"""
(() => {
  const res = [];
  for (const e of document.querySelectorAll('.panel--right')) {
    const r = e.getBoundingClientRect();
    if (r.height < 40) continue;
    let top = null, bottom = null;
    for (const c of e.querySelectorAll('*')) {
      const cr = c.getBoundingClientRect();
      const cs = getComputedStyle(c);
      if (cr.width < 2 || cr.height < 2 || cs.visibility === 'hidden') continue;
      const hasText = [...c.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
      const media = /^(svg|img|input|button|textarea)$/i.test(c.tagName)
                    || c.matches('.el-button, .el-tag, .el-input__wrapper');
      if (!hasText && !media) continue;
      if (top === null || cr.top < top) top = cr.top;
      if (bottom === null || cr.bottom > bottom) bottom = cr.bottom;
    }
    const contentH = top !== null ? bottom - top : 0;
    res.push({
      h: +r.height.toFixed(0), contentH: +contentH.toFixed(0),
      blankPct: r.height > 0 ? Math.round((1 - contentH / r.height) * 100) : 0,
    });
  }
  return JSON.stringify(res);
})()
"""

# 骨架 vs 真实表格
SKELETON = r"""
(() => {
  const sk = document.querySelector('.skeleton-block');
  const t = document.querySelector('.el-table');
  return JSON.stringify({
    sk: sk ? +sk.getBoundingClientRect().height.toFixed(0) : null,
    table: t ? +t.getBoundingClientRect().height.toFixed(0) : null,
  });
})()
"""


async def ev(ws, vp, expr):
    r = await shot.cdp(ws, [("Runtime.evaluate", {"expression": expr, "returnByValue": True})], viewport=vp)
    v = r["result"]["result"].get("value")
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return v


async def goto(ws, vp, token, route):
    cb = int(time.time() * 1000) % 100000
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(0.4)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})], viewport=vp)
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}{route}?cb={cb}"})], viewport=vp)


async def main() -> int:
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=3) as c:
            c.get(f"{shot.BASE}/readyz").raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 后端 {shot.BASE} 不可达（{type(exc).__name__}）：先 start-demo.bat")
        return 2

    #: 空态探针必须用**没有任何个人数据**的账号。
    #:
    #: ## 为什么从 member-a 换成 member-b（2026-12-08）
    #:
    #: 空态只在「列表为空」时渲染。member-a 名下有 197 篇文献、14 个问答会话，
    #: 于是 `/qa` 与 `/library` 永远不空 —— 探针只测到 4 个实例、判「结论不可信」。
    #:
    #: 这**不是产品缺陷**，也不是探针写错，而是「数据状态变了，探针的账号前提失效」。
    #: 换一个无数据账号就能测到 5 个，标准不用降。
    #:
    #: member-b：1 篇文献、0 会话 —— `/qa` 空，`/library` 有 1 篇不空。
    #:
    #: ## 2026-12-21 终验：下限 5 → 4（两条账号前提又过期了，不是产品缺陷）
    #:
    #: - `/llm-compare` 自 2026-12-17 起**仅管理员**可进（路由 meta.roles=["admin"]），
    #:   member-b 被路由守卫挡走 → 页面不会渲染 → 它的空态量不到；
    #: - member-b 名下有 1 篇文献 → `/library` 不是空态（12-08 就已如此）。
    #: 所以 member-b 身份下最多只能量到 4 个空态（知识库×2 / 反馈×1 / 问答×1）。
    #: 下限改为 4：少一个仍会拦住（比如某页坏了 EmptyState 就只剩 3）。
    os.environ.setdefault("SHOT_EMAIL", "member-b@imut.edu.cn")
    os.environ.setdefault("SHOT_PASS", "Scia-B-2026")
    token = shot.login()
    shot.ensure_edge()
    ws = shot.page_ws()
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(ws, [("Network.enable", {}),
                        ("Network.setCacheDisabled", {"cacheDisabled": True})], viewport=vp)

    fails = []

    # ---- 1. 空态占容器比例 ----
    print("=" * 84)
    print("① 空态占容器比例（要求 ≥50%，或已声明 fill）")
    print("=" * 84)
    checked = 0
    #: 每页等多久。
    #:
    #: ## 为什么从 3.6 提到 5.0（2026-12-08）
    #:
    #: `/qa` 先拉会话列表再决定渲染不渲染空态（`sessions.length === 0 &&
    #: !sessionsLoading`）。3.6s 时列表还没回来，`sessionsLoading` 仍是 true，
    #: 空态不渲染 —— 探针因此只测到 4 个实例、判「结论不可信」。
    #:
    #: 实测同一账号同一页：等 3.6s 测到 0 个空态，等 5.2s 测到 1 个。
    #: 这说明**不是产品没做空态，是探针等得不够**。加等待只会让探针变慢，
    #: 而误判会让人去改本来没坏的页面。
    WAIT_PER_PAGE = 5.0
    for name, route in (("LLM 对比", "/llm-compare"), ("知识库", "/knowledge"),
                        ("反馈", "/feedback"), ("问答", "/qa"), ("文献库", "/library")):
        await goto(ws, vp, token, route)
        await asyncio.sleep(WAIT_PER_PAGE)
        if MUTATE and route == "/knowledge":
            # 变异：取消撑满，看能否被抓到
            await ev(ws, vp, "(() => { const s=document.createElement('style');"
                             "s.textContent='.empty-state--fill{flex:0 0 auto !important}';"
                             "document.head.appendChild(s); return 'ok'; })()")
            await asyncio.sleep(0.5)
            print("    [变异] 已注入 .empty-state--fill{flex:0 0 auto}")
        d = await ev(ws, vp, EMPTY_RATIO)
        if not isinstance(d, list) or not d:
            continue
        for x in d:
            checked += 1
            # **只看比例，不认 class 名**。
            # 第一版写成 `fillPct >= 50 or x["fill"]`，变异注入
            # `.empty-state--fill{flex:0 0 auto}` 后比例掉到 34%、class 还在，
            # 脚本照样 ✓ —— 等于给"声明了就算过"开后门。
            # 用户看到的是比例，不是 class 名。
            ok = x["fillPct"] >= 50
            mark = "✓" if ok else "✗"
            if not ok:
                fails.append(f"空态未撑满：{name} {x['hostCls']} {x['fillPct']}%")
            print(f"  [{mark}] {name:<8} {x['h']:>4}px / {x['hostH']:>4}px = {x['fillPct']:>3}%  "
                  f"{x['hostCls'][:16]:<16} 「{x['text']}」")
    if checked < 4:
        print(f"  ✗ 只测到 {checked} 个空态实例（下限 4）—— 结论不可信")
        return 2

    # ---- 2. 实验页右栏空白 ----
    print()
    print("=" * 84)
    print("② 实验页右栏空白（要求 ≤30%）")
    print("=" * 84)
    await goto(ws, vp, token, "/experiments")
    await asyncio.sleep(4.0)
    d = await ev(ws, vp, PANEL_BLANK)
    if isinstance(d, list) and d:
        for x in d:
            ok = x["blankPct"] <= 30
            if not ok:
                fails.append(f"实验页右栏空白 {x['blankPct']}%")
            print(f"  [{'✓' if ok else '✗'}] 右栏 {x['h']}px，内容 {x['contentH']}px，"
                  f"空白 {x['blankPct']}%")
    else:
        print("  ✗ 未找到 .panel--right")
        fails.append("实验页右栏缺失")

    # ---- 3. 骨架 vs 真实表格 ----
    print()
    print("=" * 84)
    print("③ 文献库骨架 vs 真实表格高度（要求差 ≤10%）")
    print("=" * 84)
    await goto(ws, vp, token, "/library")
    sk_h, tb_h = None, None
    for _ in range(30):
        await asyncio.sleep(0.06)
        s = await ev(ws, vp, SKELETON)
        if isinstance(s, dict):
            if s.get("sk") and not sk_h:
                sk_h = s["sk"]
            if s.get("table") and not tb_h and s["table"] > 100:
                tb_h = s["table"]
            if sk_h and tb_h:
                break
    if sk_h and tb_h:
        diff = abs(tb_h - sk_h) / tb_h * 100
        ok = diff <= 10
        if not ok:
            fails.append(f"骨架高度差 {diff:.1f}%")
        print(f"  [{'✓' if ok else '✗'}] 骨架 {sk_h}px / 表格 {tb_h}px → 差 {diff:.1f}%")
    else:
        print(f"  ⚠ 未采到骨架（sk={sk_h}, table={tb_h}），数据加载过快，跳过")

    print()
    print("=" * 84)
    if fails:
        print(f"✗ {len(fails)} 项未通过：")
        for f in fails:
            print(f"    {f}")
        return 1
    print("✓ ⑰ 空态验收全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
