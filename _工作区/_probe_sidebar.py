# -*- coding: utf-8 -*-
"""P0-⑦ 验收：侧栏首帧溢出 / 跨角色继承 / 折叠行位置感。

为什么要单独写：`_shot_tab.py` 每次都会 `localStorage.clear()` + 只写 token，
没法构造「旧 key 残留」这个**必须专门构造**的回归场景（正常点击路径撞不到）。

用法：python _工作区/_probe_sidebar.py
"""
import asyncio
import importlib.util
import json
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

MEASURE = r"""
(() => {
  const aside = document.querySelector('.layout__aside');
  const items = [...document.querySelectorAll('.layout__menu .el-menu-item')]
    .filter((e) => e.offsetParent !== null);
  const toggle = document.querySelector('.layout__menu-group--toggle');
  const loc = toggle ? toggle.querySelector('.loc-item') : null;

  // 行距：相邻两个可见菜单项的 top 差（给源码注释用，别照抄估算值）
  let pitch = null;
  if (items.length >= 2) {
    const a = items[0].getBoundingClientRect();
    const b = items[1].getBoundingClientRect();
    pitch = Math.round((b.top - a.top) * 10) / 10;
  }

  return JSON.stringify({
    route: location.pathname,
    aside: aside ? {
      clientH: aside.clientHeight,
      scrollH: aside.scrollHeight,
      overflow: aside.scrollHeight - aside.clientHeight,
      clientW: aside.clientWidth,
      scrollW: aside.scrollWidth,
      overflowX: aside.scrollWidth - aside.clientWidth,
    } : null,
    visibleMenuItems: items.length,
    itemPitch: pitch,
    toggle: toggle ? {
      dataCurrent: toggle.getAttribute('data-current'),
      ariaCurrent: toggle.getAttribute('aria-current'),
      ariaExpanded: toggle.getAttribute('aria-expanded'),
      ariaLabel: toggle.getAttribute('aria-label'),
      title: toggle.getAttribute('title'),
      h: Math.round(toggle.getBoundingClientRect().height),
      locText: loc ? loc.textContent.trim() : null,
      locW: loc ? Math.round(loc.getBoundingClientRect().width) : null,
      locClipped: loc ? loc.scrollWidth > loc.clientWidth + 1 : null,
    } : null,
    storage: {
      legacy: localStorage.getItem('scia_menu_extra_open'),
      admin: localStorage.getItem('scia_extra_menu_open:admin'),
      member: localStorage.getItem('scia_extra_menu_open:member'),
    },
  }, null, 1);
})()
"""

SCENARIOS = [
    {
        "name": "A 旧 key 残留（旧=1，新 key 全空）→ 进 /llm-compare",
        "email": "admin@imut.edu.cn",
        "pwd": "Scia2026demo",
        "route": "/llm-compare",
        "set": {"scia_menu_extra_open": "1"},
        "del": ["scia_extra_menu_open:admin", "scia_extra_menu_open:member"],
        "expect": "溢出 0；折叠行标出当前页",
    },
    {
        "name": "B admin 首页，折叠态",
        "email": "admin@imut.edu.cn",
        "pwd": "Scia2026demo",
        "route": "/",
        "set": {},
        "del": ["scia_menu_extra_open", "scia_extra_menu_open:admin"],
        "expect": "溢出 0",
    },
    {
        "name": "C admin 主动展开（新 key=1）",
        "email": "admin@imut.edu.cn",
        "pwd": "Scia2026demo",
        "route": "/",
        "set": {"scia_extra_menu_open:admin": "1"},
        "del": ["scia_menu_extra_open"],
        "expect": "溢出出现（用户主动选择，可接受）",
    },
    {
        "name": "D 学生端展开（新 key=1）",
        "email": "member-a@imut.edu.cn",
        "pwd": "Scia-A-2026",
        "route": "/",
        "set": {"scia_extra_menu_open:member": "1"},
        "del": ["scia_menu_extra_open", "scia_extra_menu_open:admin"],
        "expect": "溢出 0",
    },
    {
        "name": "E 学生展开过 → 换 admin（admin key 为空）",
        "email": "admin@imut.edu.cn",
        "pwd": "Scia2026demo",
        "route": "/agents",
        "set": {"scia_extra_menu_open:member": "1"},
        "del": ["scia_menu_extra_open", "scia_extra_menu_open:admin"],
        "expect": "admin 折叠态，溢出 0（不继承学生端选择）",
    },
    {
        "name": "F admin 1280×800 进 /llm-compare（折叠）",
        "email": "admin@imut.edu.cn",
        "pwd": "Scia2026demo",
        "route": "/llm-compare",
        "set": {},
        "del": ["scia_menu_extra_open", "scia_extra_menu_open:admin"],
        "expect": "溢出 0",
        "vp": (1280, 800),
    },
    {
        "name": "G 学生 1280×800 展开",
        "email": "member-a@imut.edu.cn",
        "pwd": "Scia-A-2026",
        "route": "/",
        "set": {"scia_extra_menu_open:member": "1"},
        "del": ["scia_menu_extra_open"],
        "expect": "溢出 0（计划表口径，需复核）",
        "vp": (1280, 800),
    },
    {
        "name": "H 学生 1280×800 折叠",
        "email": "member-a@imut.edu.cn",
        "pwd": "Scia-A-2026",
        "route": "/",
        "set": {},
        "del": ["scia_menu_extra_open", "scia_extra_menu_open:member"],
        "expect": "溢出 0",
        "vp": (1280, 800),
    },
]


async def run_one(ws_url, sc):
    # _shot.login() 只认环境变量，不接参数
    import os

    os.environ["SHOT_EMAIL"] = sc["email"]
    os.environ["SHOT_PASS"] = sc["pwd"]
    token = shot.login()
    vp = {
        "width": (sc.get("vp") or (1440, 900))[0],
        "height": (sc.get("vp") or (1440, 900))[1],
        "deviceScaleFactor": 1,
        "mobile": False,
    }
    cb = int(time.time() * 1000) % 100000

    await shot.cdp(ws_url, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(0.8)

    stmts = [
        "localStorage.clear()",
        f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')",
    ]
    for k, v in sc["set"].items():
        stmts.append(f"localStorage.setItem('{k}', '{v}')")
    for k in sc["del"]:
        stmts.append(f"localStorage.removeItem('{k}')")
    await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": ";".join(stmts) + ";'ok'"})],
        viewport=vp,
    )

    await shot.cdp(
        ws_url,
        [("Page.navigate", {"url": f"{shot.BASE}{sc['route']}?cb={cb}"})],
        viewport=vp,
    )
    await asyncio.sleep(3.2)

    r = await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": MEASURE, "returnByValue": True})],
        viewport=vp,
    )
    val = r["result"]["result"].get("value")
    return json.loads(val) if val else {}


async def go():
    shot.ensure_edge()
    ws_url = shot.page_ws()

    for sc in SCENARIOS:
        data = await run_one(ws_url, sc)
        aside = data.get("aside") or {}
        tog = data.get("toggle") or {}
        print(f"\n=== {sc['name']} ===")
        print(f"  预期：{sc['expect']}")
        print(f"  路由 {data.get('route')}  菜单项 {data.get('visibleMenuItems')}  行距 {data.get('itemPitch')}px")
        print(f"  侧栏 client={aside.get('clientH')} scroll={aside.get('scrollH')} 溢出={aside.get('overflow')}"
              f"  横向溢出={aside.get('overflowX')}")
        print(f"  折叠行 h={tog.get('h')} data-current={tog.get('dataCurrent')} aria-current={tog.get('ariaCurrent')}")
        print(f"         aria-expanded={tog.get('ariaExpanded')} loc={tog.get('locText')} locW={tog.get('locW')} 省略={tog.get('locClipped')}")
        print(f"         title={tog.get('title')}")
        print(f"         aria-label={tog.get('ariaLabel')}")
        print(f"  存储 {data.get('storage')}")


if __name__ == "__main__":
    asyncio.run(go())
