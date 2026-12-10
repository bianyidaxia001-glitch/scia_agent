"""B8-5：三端 RBAC 菜单项计数 + 去重（2026-12-08）。

## 为什么单独写一个

B8-5 要求「三端 RBAC（admin / mentor / member）+ 菜单去重
（过滤 `offsetParent !== null`）」。

`offsetParent !== null` 是关键：侧栏有折叠组（扩展工具），
折叠时子项**在 DOM 里但不可见**。不按可见性过滤，三端都会多数几项，
而「多数几项」不会报错 —— 只会让基线数字变得对不上。

## 数字与计划表写的不同

计划表记的是 21 / 19 / 18（2026-12-06）。之后有两处变化：

- 「扩展工具」改成折叠组（折叠时子项不计数）
- B6-8 把「大模型对比」移出到用户菜单（-1）

所以数字要重新实测。**基线以本文件输出为准**，下次再变就更新这里，
不要在两处各写一份。

## 用法

```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_verify_rbac.py
```
"""

import asyncio
import importlib.util
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

COUNT = r"""
(() => {
  const box = document.querySelector('.layout__aside');
  if (!box) return JSON.stringify({ err: 'no aside' });
  const items = [...box.querySelectorAll('a[href], [role="menuitem"]')]
    .filter(e => e.offsetParent !== null);
  const labels = items.map(e => (e.textContent || '').replace(/\s+/g, ' ').trim());
  const seen = new Map();
  for (const t of labels) seen.set(t, (seen.get(t) || 0) + 1);
  const dup = [...seen.entries()].filter(([, n]) => n > 1);
  return JSON.stringify({
    count: items.length,
    labels,
    dup,
    folded: box.querySelectorAll('.layout__menu-group--toggle').length,
  });
})()
"""


async def ev(ws, vp, expr):
    r = await shot.cdp(
        ws, [("Runtime.evaluate", {"expression": expr, "returnByValue": True})], viewport=vp
    )
    v = r["result"]["result"].get("value")
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return v


async def goto(ws, vp, token, route):
    cb = int(time.time() * 1000) % 100000
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(0.4)
    await shot.cdp(
        ws,
        [
            (
                "Runtime.evaluate",
                {
                    "expression": (
                        "localStorage.clear();"
                        f"localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"
                    )
                },
            )
        ],
        viewport=vp,
    )
    await shot.cdp(
        ws, [("Page.navigate", {"url": f"{shot.BASE}{route}?cb={cb}"})], viewport=vp
    )


async def main() -> int:
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=3) as c:
            c.get(f"{shot.BASE}/readyz").raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 后端 {shot.BASE} 不可达（{type(exc).__name__}）：先 start-demo.bat")
        return 2

    shot.ensure_edge()
    ws = shot.page_ws()
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(
        ws,
        [("Network.enable", {}), ("Network.setCacheDisabled", {"cacheDisabled": True})],
        viewport=vp,
    )

    fails: list[str] = []
    counts: dict[str, int] = {}
    try:
        for role, email, password in (
            ("admin", "admin@imut.edu.cn", "Scia2026demo"),
            ("mentor", "mentor@imut.edu.cn", "Scia2026demo"),
            ("member", "member-a@imut.edu.cn", "Scia-A-2026"),
        ):
            import httpx

            with httpx.Client(trust_env=False, timeout=10) as c:
                r = c.post(
                    f"{shot.BASE}/api/v1/auth/login",
                    json={"email": email, "password": password},
                )
                r.raise_for_status()
                token = r.json()["access_token"]

            await goto(ws, vp, token, "/")
            await asyncio.sleep(4.5)
            d = await ev(ws, vp, COUNT)
            if not isinstance(d, dict) or "count" not in d:
                fails.append(f"{role} 取不到菜单（{d}）")
                continue
            counts[role] = d["count"]
            print(f"{role:8s} 菜单 {d['count']:2d} 项  折叠组 {d['folded']}")
            if d["dup"]:
                fails.append(f"{role} 菜单重复：{d['dup']}")
            else:
                print("         ✓ 无重复")
            if d["count"] < 10:
                fails.append(f"{role} 只有 {d['count']} 项，疑似渲染不全")
    finally:
        #  不管浏览器生命周期（进程留着，下次 ensure_edge 复用）。
        # 跑完不用手动关 —— 与  同一套约定。
        pass

    print()
    if fails:
        print("✗ 失败：")
        for item in fails:
            print(f"  - {item}")
        return 1
    print(f"✓ 三端菜单无重复（{counts}）")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
