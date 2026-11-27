# -*- coding: utf-8 -*-
"""无障碍扫描：注入 axe-core，跑 WCAG 2.1 AA 规则，按页输出违规项。

用法：
    python _工作区/_a11y.py /domain [/library ...]

每条输出：规则 id / 影响级别 / 命中数 / 第一个元素选择器 / 一句说明。
只扫「critical + serious」，moderate/minor 另给计数（配色类多为 minor）。
"""
import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

#: 侧栏标签 → 路由。用标签点菜单而不是改 location：
#: 直接硬加载子路由会被路由守卫踢回 /login（token 在 localStorage，首帧读不到）。
#: 2026-11-26 按 router/index.ts 校正。原来这张表是旧的：
#: /experiment→/experiments、/paper→/papers、/process→/vision、
#: /topics→/topic（实际是 topics，但菜单标签不同）、
#: /submission→/submissions、/achievement→/achievements。
#: 旧表下除首页外**每个路由都查不到菜单项**，于是打印 nav: no-menu:
#: 却仍然扫了 /domain 那一页 —— 输出看着像"这个页面 0 违规"，
#: 其实扫的根本不是它。这种"假绿"比报错危险。
ROUTE_LABELS = {
    "/": "工作台",
    "/topics": "科研选题",
    "/search": "联网文献检索",
    "/library": "文献库",
    "/knowledge": "知识库",
    "/reader": "文献辅助处理",
    "/ideas": "科研 IDR",
    "/experiments": "实验对比",
    "/figures": "绘图与图谱",
    "/qa": "知识库问答",
    "/llm-compare": "大模型对比",
    "/agents": "多智能体协作",
    "/papers": "论文撰写与修改",
    "/submissions": "投稿状态监测",
    "/achievements": "成果展示与 PPT",
    "/briefs": "文献简报",
    "/reviews": "RAG 检索与综述",
    "/feedback": "反馈与迭代",
    "/domain": "领域知识",
}

AXE = (HERE / "_a11y" / "node_modules" / "axe-core" / "axe.min.js").read_text(encoding="utf-8")

RUN = """
(async () => {
  const r = await axe.run(document, {
    runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] },
    resultTypes: ["violations"],
  });
  return JSON.stringify(r.violations.map((v) => ({
    id: v.id,
    impact: v.impact,
    n: v.nodes.length,
    sample: v.nodes[0].target.join(" "),
    full: v.nodes[0].target.join(" > "),
    help: v.help,
    nodes: v.nodes.slice(0, 6).map((n) => ({
      target: n.target.join(" "),
      text: (n.html || "").slice(0, 300),
      why: (n.any[0] && n.any[0].message) || (n.all[0] && n.all[0].message) || "",
    })),
  })));
})()
"""


async def scan(route: str) -> None:
    token = shot.login()
    shot.ensure_edge()
    ws_url = shot.page_ws()
    vp = {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False}
    base = shot.BASE

    await shot.cdp(ws_url, [("Page.enable", {}), ("Page.navigate", {"url": f"{base}/login"})], viewport=vp)
    await asyncio.sleep(1.0)
    await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"})],
        viewport=vp,
    )

    if route == "/login":
        await shot.cdp(ws_url, [("Page.navigate", {"url": f"{base}/login?cb={os.getpid()}"})], viewport=vp)
        await asyncio.sleep(2.2)
    else:
        # 先落到 /domain 再站内跳转：直接硬加载子路由会被路由守卫踢回 /login
        await shot.cdp(ws_url, [("Page.navigate", {"url": f"{base}/domain?cb={os.getpid()}"})], viewport=vp)
        await asyncio.sleep(2.5)
        if route != "/domain":
            label = ROUTE_LABELS.get(route, "")
            js = (
                "(() => {"
                f"const label = {json.dumps(label)};"
                "const el = [...document.querySelectorAll('.el-menu-item')]"
                ".find(i => i.innerText.trim() === label);"
                "if (!el) return 'no-menu:' + label;"
                "el.click(); return 'clicked:' + label;"
                "})()"
            )
            r = await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": js, "returnByValue": True})], viewport=vp)
            got = r["result"]["result"].get("value")
            print("  nav:", got)
            # 找不到菜单项时**先尝试直接跳转**（P3-⑲ 2026-11-26）。
            # 老页面 /briefs /reviews /feedback /domain 已从菜单移除但路由保留，
            # 点菜单永远找不到 —— 这类页面直接改 URL 即可（token 已在 localStorage）。
            # 之前的做法是 raise，导致这几页完全扫不到，属于"静默漏检"。
            if isinstance(got, str) and got.startswith("no-menu"):
                await shot.cdp(ws_url, [("Page.navigate", {"url": f"{base}{route}?cb={os.getpid()}"})], viewport=vp)
                await asyncio.sleep(3.0)
                here = await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": "location.pathname",
                                                                    "returnByValue": True})], viewport=vp)
                path_now = here["result"]["result"].get("value") or ""
                print(f"  nav: 直接跳转 → {path_now}")
                if not path_now.startswith(route):
                    raise SystemExit(
                        f"✗ 路由 {route} 既不在菜单、直接跳转也落到 {path_now}，已中止以免误报"
                    )
            # 多等一会儿：有些页面用 v-loading 的遮罩，遮罩期间整块内容 opacity 变浅，
            # 这时扫出来的对比度是「加载中」的假阳性（首页统计卡踩过）。
            await asyncio.sleep(4.0)

    # 等骨架屏/遮罩消失再扫：加载中的灰块对比度天然不达标，扫出来是假阳性
    wait_js = (
        "(() => { const busy = document.querySelector('.el-skeleton, .el-loading-mask');"
        "return busy ? 'busy' : 'idle'; })()"
    )
    for _ in range(16):
        rr = await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": wait_js, "returnByValue": True})], viewport=vp)
        if rr["result"]["result"].get("value") == "idle":
            break
        await asyncio.sleep(0.5)

    # 关掉入场动画：kpi-row 这类 stagger 淡入期间，文字颜色是「半透明叠背景」，
    # axe 会把动画中间态当成最终色，扫出一堆假阳性（首页统计卡踩过）。
    await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": (
            "(() => {const s = document.createElement('style');"
            "s.textContent = '*,*::before,*::after{animation:none!important;transition:none!important;opacity:1!important;}';"
            "document.head.appendChild(s); return 'ok';})()"
        )})],
        viewport=vp,
    )
    await asyncio.sleep(0.3)

    await shot.cdp(ws_url, [("Runtime.evaluate", {"expression": AXE})], viewport=vp)
    res = await shot.cdp(
        ws_url,
        [("Runtime.evaluate", {"expression": RUN, "returnByValue": True, "awaitPromise": True})],
        viewport=vp,
    )
    value = res["result"]["result"].get("value")
    if not value:
        print(f"[{route}] 扫描失败：", str(res)[:300])
        return
    rows = json.loads(value)
    hard = [r for r in rows if r["impact"] in {"critical", "serious"}]
    soft = [r for r in rows if r["impact"] not in {"critical", "serious"}]
    print(f"\n[{route}] critical+serious {len(hard)} 条 / 其它 {len(soft)} 条")
    for r in hard:
        print(f"  ✗ {r['id']:<28} {r['impact']:<9} n={r['n']:<3} {r['sample'][:70]}")
        print(f"    {r['help'][:90]}")
        for node in r.get("nodes", [])[:4]:
            print(f"      - {node['target'][:110]}")
            print(f"        html: {node['text'][:220]}")
            if node["why"]:
                print(f"        why : {node['why'][:110]}")
    for r in soft:
        print(f"  · {r['id']:<28} {r['impact']:<9} n={r['n']:<3}")


async def main() -> None:
    routes = sys.argv[1:] or ["/login", "/domain"]
    for route in routes:
        await scan(route)


if __name__ == "__main__":
    asyncio.run(main())
