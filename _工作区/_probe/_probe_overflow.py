# -*- coding: utf-8 -*-
"""P1-⑧ 基线：8 个路由 × 2 档分辨率的溢出测量。

判据（计划表 G2/G3）：
  ① `.layout__main` 纵向溢出 = 0
  ② 所有内层滚动容器纵向溢出 = 0

「内层滚动容器」= overflow-y 为 auto/scroll/hidden 且 scrollHeight > clientHeight 的元素。
overflow-y: visible 的元素天然不滚，不计（它的溢出会顶到父级，父级会被 ① 抓到）。

用法：python _工作区/_probe_overflow.py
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

MEASURE = r"""
(() => {
  const main = document.querySelector('.layout__main');
  if (!main) return JSON.stringify({ error: 'no .layout__main' });

  const mainOverflow = main.scrollHeight - main.clientHeight;

  const bad = [];
  for (const el of main.querySelectorAll('*')) {
    const cs = getComputedStyle(el);
    const oy = cs.overflowY;
    if (oy === 'visible') continue;
    const d = el.scrollHeight - el.clientHeight;
    if (d <= 1) continue;
    bad.push({
      cls: (el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className || '')
        .toString().trim().split(/\s+/).slice(0, 3).join('.'),
      tag: el.tagName.toLowerCase(),
      oy,
      d: Math.round(d),
      h: el.clientHeight,
      sh: el.scrollHeight,
    });
  }
  bad.sort((a, b) => b.d - a.d);

  return JSON.stringify({
    route: location.pathname,
    vp: `${innerWidth}x${innerHeight}`,
    main: { clientH: main.clientHeight, scrollH: main.scrollHeight, overflow: mainOverflow },
    innerOverflowCount: bad.length,
    innerTop: bad.slice(0, 6),
  }, null, 1);
})()
"""

ROUTES = [
    ("B 首页", "/"),
    ("B 科研IDR", "/ideas"),
    ("B 选题", "/topics"),
    ("B 实验", "/experiments"),
    ("B 多智能体", "/agents"),
    ("B 联网检索", "/search"),
    ("A 文献辅助处理", "/reader"),
    ("A 知识库", "/knowledge"),
]

VIEWPORTS = [(1440, 900), (1280, 800)]


async def go():
    os.environ.setdefault("SHOT_EMAIL", "member-a@imut.edu.cn")
    os.environ.setdefault("SHOT_PASS", "Scia-A-2026")

    token = shot.login()
    shot.ensure_edge()
    ws_url = shot.page_ws()

    print(f"{'路由':<16}{'分辨率':<11}{'main 溢出':>10}{'内层容器':>9}   最大内层溢出")
    print("-" * 74)

    summary = []
    for w, h in VIEWPORTS:
        vp = {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False}
        for label, route in ROUTES:
            cb = int(time.time() * 1000) % 100000
            await shot.cdp(
                ws_url,
                [
                    ("Page.navigate", {"url": f"{shot.BASE}/login"}),
                ],
                viewport=vp,
            )
            await asyncio.sleep(0.6)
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
                ],
                viewport=vp,
            )
            await shot.cdp(
                ws_url,
                [("Page.navigate", {"url": f"{shot.BASE}{route}?cb={cb}"})],
                viewport=vp,
            )
            await asyncio.sleep(5.0)
            r = await shot.cdp(
                ws_url,
                [("Runtime.evaluate", {"expression": MEASURE, "returnByValue": True})],
                viewport=vp,
            )
            raw = r["result"]["result"].get("value")
            d = json.loads(raw) if raw else {}
            m = d.get("main") or {}
            top = d.get("innerTop") or []
            worst = f"{top[0]['tag']}.{top[0]['cls']} +{top[0]['d']}" if top else "—"
            print(
                f"{label:<16}{w}x{h:<7}{m.get('overflow'):>10}{d.get('innerOverflowCount'):>9}   {worst}"
            )
            if top and len(top) > 1:
                for t in top[1:3]:
                    print(f"{'':<16}{'':<11}{'':>10}{'':>9}   └ {t['tag']}.{t['cls']} +{t['d']}")
            summary.append({"label": label, "route": route, "vp": f"{w}x{h}", **d})

    out = HERE / "_overflow_baseline.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n明细已写入 {out}")


if __name__ == "__main__":
    asyncio.run(go())
