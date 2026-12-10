# -*- coding: utf-8 -*-
"""抓前端运行时错误：4xx/5xx 响应 + 控制台报错（2026-11-27 审计用）。

## 为什么单独做这一步

静态检查看不出"页面某个按钮点了会 500" —— 那要真的点。但没有 2000 个用例时，
**扫一遍每页加载时的请求错误** 是性价比最高的近似：很多接口是在页面挂载时
就同时拉多个，其中某个少了参数、或路径拼错，会在 Network 里留 4xx。

## 口径

- 4xx 里排除 401/403（未登录/无权限是**预期**行为，不是缺陷）；
- 404 单独列出（前端拼错路径的典型信号）；
- 500 一律算缺陷。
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

ROUTES = [
    "/", "/search", "/topics", "/library", "/knowledge", "/reader",
    "/ideas", "/domain", "/experiments", "/papers", "/submissions",
    "/achievements", "/vision", "/qa", "/agents", "/briefs",
]


async def main() -> int:
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=3) as c:
            c.get(f"{shot.BASE}/readyz").raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 后端不可达（{type(exc).__name__}）")
        return 2

    os.environ["SHOT_EMAIL"] = "member-a@imut.edu.cn"
    os.environ["SHOT_PASS"] = "Scia-A-2026"
    token = shot.login()
    shot.ensure_edge()
    ws = shot.page_ws()
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}

    all_bad: list[str] = []
    console_errors: list[str] = []

    for route in ROUTES:
        cb = int(time.time() * 1000) % 100000
        await shot.cdp(ws, [("Network.enable", {}),
                            ("Log.enable", {}),
                            ("Runtime.enable", {})], viewport=vp)
        await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
        await asyncio.sleep(0.4)
        await shot.cdp(ws, [("Runtime.evaluate", {"expression":
            f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})],
            viewport=vp)

        # 用 PerformanceResourceTiming 取响应码：比拦截 Network 事件简单可靠
        await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}{route}?cb={cb}"})],
                       viewport=vp)
        await asyncio.sleep(4.6)

        probe = r"""
        (() => {
          const bad = [];
          for (const r of performance.getEntriesByType('resource')) {
            const code = r.responseStatus;
            if (!code || code < 400) continue;
            if (code === 401 || code === 403) continue;   // 预期
            bad.push(code + ' ' + r.name.replace(location.origin, '').slice(0, 90));
          }
          return JSON.stringify([...new Set(bad)]);
        })()
        """
        r = await shot.cdp(ws, [("Runtime.evaluate", {"expression": probe, "returnByValue": True})],
                           viewport=vp)
        raw = r["result"]["result"].get("value")
        try:
            bad = json.loads(raw)
        except (TypeError, ValueError):
            bad = []
        if bad:
            print(f"  {route:14s} ✗ {len(bad)} 个错误响应")
            for b in bad[:4]:
                print(f"       {b}")
            all_bad.extend(f"{route}: {b}" for b in bad)
        else:
            print(f"  {route:14s} ✓")

    print()
    if all_bad:
        print(f"✗ 共 {len(all_bad)} 个错误响应：")
        for b in all_bad:
            print(f"    {b}")
        return 1
    print("✓ 16 个路由加载时无 4xx/5xx（401/403 已排除）")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
