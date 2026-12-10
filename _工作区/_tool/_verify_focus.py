# -*- coding: utf-8 -*-
"""P3-⑲ 焦点可见验收（2026-11-26 立）。

## 为什么 axe 不够

axe 只跑 WCAG A/AA 规则集，里面**没有**"元素挂了 click 但不可聚焦"这条
（`focusable-content` 不是默认启用规则）。所以 `li @click` 这种
「鼠标能点、键盘到不了」的缺陷，axe 报 0 违规 —— 假绿。

唯一能证明"键盘能用"的办法是**发真键**：真实 Tab 走过去、真实 Enter 触发。

## 四条断言

1. 实验页 `li.rec`：能用 Tab 到达，且到达时**有可见焦点环**
2. 问答页 `.qa-session`：同上
3. 问答页 `.qa-cite__key`：能 Tab 到（已是真 button）
4. 窄屏抽屉：打开后按 Esc 能关，且焦点回到汉堡按钮
5. 侧栏「扩展工具」aria-label 含可见文本（axe serious 的回归）

## 用法

```bash
python _工作区/_verify_focus.py        # 需后端在 8000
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

# 当前焦点元素的描述 + 是否真的画出了焦点环
WHO = r"""
(() => {
  const el = document.activeElement;
  if (!el || el === document.body) return JSON.stringify({ tag: 'body' });
  const cs = getComputedStyle(el);
  const r = el.getBoundingClientRect();
  return JSON.stringify({
    tag: el.tagName.toLowerCase(),
    cls: (el.className || '').toString().split(/\s+/).slice(0, 2).join('.'),
    text: (el.innerText || '').trim().slice(0, 20),
    outlineW: cs.outlineWidth,
    outlineS: cs.outlineStyle,
    outlineC: cs.outlineColor,
    w: Math.round(r.width), h: Math.round(r.height),
  });
})()
"""

TAB_SWEEP = r"""
(n) => {
  // 用 JS 的 focus 顺序模拟不行 —— 必须真键。这里只作为辅助：拿可聚焦元素清单
  const all = [...document.querySelectorAll('*')].filter(e => {
    if (e.disabled) return false;
    const ti = e.getAttribute('tabindex');
    if (ti !== null && parseInt(ti, 10) >= 0) return true;
    return /^(a|button|input|select|textarea)$/i.test(e.tagName)
      && (e.tagName.toLowerCase() !== 'a' || e.hasAttribute('href'));
  });
  return JSON.stringify(all.slice(0, 80).map(e => ({
    tag: e.tagName.toLowerCase(),
    cls: (e.className || '').toString().split(/\s+/)[0],
    ti: e.getAttribute('tabindex'),
  })));
}
"""


async def ev(ws, vp, expr, arg=None):
    code = f"({expr})({json.dumps(arg)})" if arg is not None else expr
    r = await shot.cdp(ws, [("Runtime.evaluate", {"expression": code,
                                                 "returnByValue": True,
                                                 "awaitPromise": True})], viewport=vp)
    res = r["result"]["result"]
    v = res.get("value")
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def make_keys(ws, vp):
    """返回 tab/esc/enter。

    **vp 必须与当前页面实际视口一致**：`shot.cdp` 每次调用都会重设
    Emulation 指标，用桌面 vp 在窄屏页面里发按键会把视口弹回 1440 宽，
    汉堡按钮随即 display:none，focus() 静默失败 —— 这一步踩过。
    """
    async def key(kind, code, key_name="", vk=0, text=""):
        params = {"type": kind, "key": key_name, "code": code, "windowsVirtualKeyCode": vk}
        if text:
            params["text"] = text
        await shot.cdp(ws, [("Input.dispatchKeyEvent", params)], viewport=vp)

    async def tab(n=1):
        for _ in range(n):
            await key("keyDown", "Tab", "Tab", 9)
            await key("keyUp", "Tab", "Tab", 9)
            await asyncio.sleep(0.09)
        return await ev(ws, vp, WHO)

    async def esc():
        await key("keyDown", "Escape", "Escape", 27)
        await key("keyUp", "Escape", "Escape", 27)
        await asyncio.sleep(0.4)

    async def enter():
        await key("keyDown", "Enter", "Enter", 13)
        await key("keyUp", "Enter", "Enter", 13)
        await asyncio.sleep(0.5)

    return tab, esc, enter


async def page(ws, vp, token, route):
    cb = int(time.time() * 1000) % 100000
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(0.4)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})], viewport=vp)
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}{route}?cb={cb}"})], viewport=vp)


async def tab_until(ws, vp, tab, match_cls, limit=90):
    """一直 Tab 直到焦点落在 match_cls 上（或超限）。

    先把焦点放到 main 开头，避免每次都从地址栏/侧栏几十个链接数起。
    """
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        "(() => { const m=document.querySelector('.layout__main');"
        "if(!m) return 'no main'; m.setAttribute('tabindex','-1'); m.focus();"
        "m.addEventListener('blur',()=>m.removeAttribute('tabindex'),{once:true}); return 'ok'; })()",
        "returnByValue": True})], viewport=vp)
    await asyncio.sleep(0.15)
    for i in range(limit):
        info = await tab()
        if not isinstance(info, dict):
            continue
        cls = info.get("cls") or ""
        if match_cls in cls:
            return i + 1, info
    return None, None


async def main() -> int:
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=3) as c:
            c.get(f"{shot.BASE}/readyz").raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 后端 {shot.BASE} 不可达（{type(exc).__name__}）")
        return 2

    os.environ.setdefault("SHOT_EMAIL", "member-a@imut.edu.cn")
    os.environ.setdefault("SHOT_PASS", "Scia-A-2026")
    token = shot.login()
    shot.ensure_edge()
    ws = shot.page_ws()

    fails = []
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(ws, [("Network.enable", {}),
                        ("Network.setCacheDisabled", {"cacheDisabled": True})], viewport=vp)
    tab, esc, enter = make_keys(ws, vp)

    # ---- 1. 实验页 rec ----
    print("=" * 84)
    print("① 实验页「实验记录」项：Tab 能否到达 + 有没有焦点环")
    print("=" * 84)
    await page(ws, vp, token, "/experiments")
    await asyncio.sleep(4.2)
    n, info = await tab_until(ws, vp, tab, "rec")
    if not info:
        print("  ✗ Tab 90 次也没到达 .rec —— 键盘用户到不了实验记录列表")
        fails.append("实验记录项 Tab 到不了")
    else:
        ring = (info["outlineS"] not in ("none", "")) and info["outlineW"] not in ("0px", "")
        print(f"  Tab {n} 次到达：{info['tag']}.{info['cls']}  「{info['text']}」")
        print(f"  焦点环：style={info['outlineS']} width={info['outlineW']} color={info['outlineC']}")
        if not ring:
            print("  ✗ 到了但看不见焦点环")
            fails.append("实验记录项无焦点环")
        else:
            print("  ✓ 可达且有焦点环")

    # ---- 2. 问答页 qa-session ----
    print()
    print("=" * 84)
    print("② 问答页「会话列表」项：Tab 能否到达 + 焦点环")
    print("=" * 84)
    await page(ws, vp, token, "/qa")
    await asyncio.sleep(4.2)
    n, info = await tab_until(ws, vp, tab, "qa-session")
    if not info:
        print("  ✗ Tab 90 次也没到达 .qa-session")
        fails.append("会话列表项 Tab 到不了")
    else:
        ring = (info["outlineS"] not in ("none", "")) and info["outlineW"] not in ("0px", "")
        print(f"  Tab {n} 次到达：{info['tag']}.{info['cls']}  「{info['text']}」")
        print(f"  焦点环：style={info['outlineS']} width={info['outlineW']}")
        if not ring:
            print("  ✗ 到了但看不见焦点环")
            fails.append("会话列表项无焦点环")
        else:
            print("  ✓ 可达且有焦点环")

    # ---- 3. 问答页引用编号 ----
    print()
    print("=" * 84)
    print("③ 问答页「引用编号」：是否已是可真聚焦的 button")
    print("=" * 84)
    d = await ev(ws, vp, r"""
    (() => {
      const keys = [...document.querySelectorAll('.qa-cite__key')];
      return JSON.stringify({
        n: keys.length,
        tags: [...new Set(keys.map(e => e.tagName.toLowerCase()))],
        disabled: keys.filter(e => e.disabled).length,
      });
    })()
    """)
    if isinstance(d, dict) and d.get("n"):
        ok = d["tags"] == ["button"]
        print(f"  引用编号 {d['n']} 个，标签={d['tags']}，disabled={d['disabled']}")
        print(f"  {'✓ 全部是真 button（可 Tab、可 Enter）' if ok else '✗ 仍有非 button 的引用编号'}")
        if not ok:
            fails.append("引用编号不是 button")
    else:
        print("  （本页当前没有引用编号，跳过）")

    # ---- 4. 窄屏抽屉 Esc ----
    print()
    print("=" * 84)
    print("④ 窄屏抽屉：打开后 Esc 能否关闭，焦点是否回到汉堡")
    print("=" * 84)
    vp_m = {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True}
    await shot.cdp(ws, [("Emulation.setDeviceMetricsOverride", {
        "width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True})], viewport=vp_m)
    # 窄屏必须换一套按键函数，否则按 Esc 会把视口弹回桌面（见 make_keys 注释）
    tab_m, esc_m, _enter_m = make_keys(ws, vp_m)
    await page(ws, vp_m, token, "/library")
    await asyncio.sleep(3.6)
    opened = await ev(ws, vp_m, r"""
    (() => {
      const b = document.querySelector('[data-nav-toggle]');
      if (!b) return JSON.stringify({ err: 'no burger' });
      if (b.getBoundingClientRect().height === 0) return JSON.stringify({ err: 'burger hidden' });
      b.click();
      return JSON.stringify({ ok: true });
    })()
    """)
    print("  打开抽屉:", opened)
    await asyncio.sleep(0.6)
    shown = await ev(ws, vp_m, r"""
    (() => {
      const b = document.querySelector('[data-nav-toggle]');
      const s = document.querySelector('.layout__scrim');
      return JSON.stringify({
        expanded: b ? b.getAttribute('aria-expanded') : null,
        scrimVisible: s ? s.getBoundingClientRect().height > 0 : false,
      });
    })()
    """)
    print("  抽屉状态:", shown)
    if not (isinstance(shown, dict) and shown["expanded"] == "true" and shown["scrimVisible"]):
        print("  ✗ 抽屉没真正打开，后面的 Esc 断言无意义")
        fails.append("窄屏抽屉打不开")
    await esc_m()
    after = await ev(ws, vp_m, r"""
    (() => {
      const b = document.querySelector('[data-nav-toggle]');
      const a = document.activeElement;
      // 不能只看 scrim 是否存在：宽屏下 .layout__scrim 被 media query 设成
      // display:none，判断"不存在"会假通过。aria-expanded 在两种宽度下都有效。
      return JSON.stringify({
        expanded: b ? b.getAttribute('aria-expanded') : null,
        scrimVisible: (() => { const s = document.querySelector('.layout__scrim');
                               return s ? s.getBoundingClientRect().height > 0 : false; })(),
        focusTag: a ? a.tagName.toLowerCase() : 'none',
        focusIsBurger: !!(a && a.hasAttribute('data-nav-toggle')),
      });
    })()
    """)
    print("  Esc 之后:", after)
    esc_ok = (isinstance(after, dict)
              and after["expanded"] == "false"
              and not after["scrimVisible"])
    focus_ok = isinstance(after, dict) and after["focusIsBurger"]
    print(f"  {'✓' if esc_ok else '✗'} Esc 关闭抽屉    {'✓' if focus_ok else '✗'} 焦点回到汉堡")
    if not esc_ok:
        fails.append("抽屉 Esc 关不掉")
    if not focus_ok:
        fails.append("抽屉关闭后焦点没回汉堡")
    await shot.cdp(ws, [("Emulation.clearDeviceMetricsOverride", {})], viewport=vp)

    # ---- 5. 侧栏 aria-label 子串 ----
    print()
    print("=" * 84)
    print("⑤ 侧栏「扩展工具」：aria-label 是否含可见文本")
    print("=" * 84)
    await page(ws, vp, token, "/qa")
    await asyncio.sleep(3.6)
    d = await ev(ws, vp, r"""
    (() => {
      const el = document.querySelector('.layout__menu-group--toggle');
      if (!el) return JSON.stringify({ err: 'not found' });
      const label = (el.getAttribute('aria-label') || '').trim();
      const vis = (el.innerText || '').replace(/\s+/g, ' ').trim();
      return JSON.stringify({ label, vis, contains: label.includes(vis.replace(/ /g, ' ')) });
    })()
    """)
    if isinstance(d, dict) and d.get("label"):
        print(f"  可见文本：{d['vis']}")
        print(f"  aria-label：{d['label']}")
        print(f"  {'✓ 包含' if d['contains'] else '✗ 不包含（axe 会判 label-content-name-mismatch）'}")
        if not d["contains"]:
            fails.append("aria-label 不含可见文本")
    else:
        print("  未找到扩展工具折叠行（可能该角色菜单里没有）")

    print()
    print("=" * 84)
    if fails:
        print(f"✗ {len(fails)} 项未通过：")
        for f in fails:
            print(f"    {f}")
        return 1
    print("✓ ⑲ 焦点可见验收全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
