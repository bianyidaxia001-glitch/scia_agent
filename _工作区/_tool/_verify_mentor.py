# -*- coding: utf-8 -*-
"""导师工作台布局校验（B2）。

## 为什么单独写一个，不复用 `_probe_overflow.py`

那个脚本是「全站 8 个路由 × 2 档分辨率」的基线扫描，账号写死在学生端；
本次只需要量一个页面，而且必须以**导师**身份进去（学生进不去 /admin/mentor）。
把它改成多角色会把一个基线工具变成"带参数的框架"，下次读的人要多想一步。

## 三条断言

1. **页面级不出现纵向滚动**：`main.scrollHeight - main.clientHeight == 0`。
   这一页是"列表 + 每屏固定的行数"，出了滚动条说明行高或头部高度失控。
2. **表格外层不横向溢出**：`scrollWidth - clientWidth == 0`。
   B2 加了「进展」列，列宽总和超过容器就会横向滚动，把「操作」列推出视野。
3. **进展列文字不被裁**：`.sig__hint` 的 `scrollHeight <= clientHeight + 1`
   **且** `scrollWidth <= clientWidth + 1`。
   这一列写的是"停在哪一段"，被省略号截掉就等于没有这个功能。

   > **两个轴都要看**（2026-11-28 变异时发现）。第一版只比高度，
   > 而 `nowrap + overflow:hidden` 的裁剪发生在**水平方向** —— 文字被切掉一半，
   > 高度完全没变，断言照样报绿。**只测一个方向的"完整"不是完整。**

## 用法

```bash
python _工作区/_verify_mentor.py                 # 两档分辨率
python _工作区/_verify_mentor.py --mutate        # 变异自检：断言 3 必须能被触发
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
ROUTE = "/admin/mentor"
VIEWPORTS = [(1440, 900), (1280, 800)]

# 变异自检：把 hint 压成 80px 宽的单行省略号，断言 3 必须报红。
#
# ## 第一版变异没触发（2026-11-28 实测）
#
# 只加 `nowrap + height:18px` 时 `hintClipped` 仍是 0 —— 因为当前演示数据的
# 三句说明都短，单行也装得下（「八段都有记录」7 个字）。**没溢出就没裁剪**，
# 这条断言在短文案下看不见任何东西。
#
# 所以变异必须自己制造溢出：加 `max-width:80px`。它证明的是
# 「这条断言在真的发生裁剪时会红」，而不是「它现在没红」。
MUTATE_JS = (
    "(() => {"
    "const s=document.createElement('style');"
    "s.textContent='.sig__hint{white-space:nowrap!important;overflow:hidden!important;"
    "text-overflow:ellipsis!important;max-width:80px!important;}';"
    "document.head.appendChild(s);"
    "return 'mutated';"
    "})()"
)

MEASURE = r"""
(() => {
  const main = document.querySelector('.layout__main') || document.querySelector('main');
  if (!main) return JSON.stringify({error: 'no main'});
  const table = document.querySelector('.mentor-view__table .el-table__body-wrapper')
             || document.querySelector('.mentor-view__table');
  const hints = Array.from(document.querySelectorAll('.sig__hint'));
  // 两个轴都算：纵向被固定高度切、横向被 nowrap+hidden 切，是两种不同的裁法。
  const clipped = hints.filter(h =>
    h.scrollHeight > h.clientHeight + 1 || h.scrollWidth > h.clientWidth + 1
  ).length;
  const cmp = document.querySelector('.mentor-cmp');
  const rows = document.querySelectorAll('.mentor-view__table .el-table__body tr').length;
  return JSON.stringify({
    mainOver: main.scrollHeight - main.clientHeight,
    tableOverX: table ? table.scrollWidth - table.clientWidth : null,
    hintCount: hints.length,
    hintClipped: clipped,
    cmpVisible: cmp !== null,
    rows,
  });
})()
"""


async def go():
    email = os.environ.get("SHOT_EMAIL", "mentor@imut.edu.cn")
    os.environ["SHOT_EMAIL"] = email
    os.environ.setdefault("SHOT_PASS", "Scia2026demo")

    try:
        token = shot.login()
    except Exception as exc:  # noqa: BLE001 —— 环境不通要说清楚，不要抛栈给使用者
        print(f"[ENV] 登录失败（{email}）：{exc}")
        print("      检查后端是否在跑、账号密码是否正确。")
        return 2

    shot.ensure_edge()
    ws_url = shot.page_ws()

    failures = []
    print(f"{'分辨率':<12}{'main 溢出':>10}{'表格横向':>10}{'hint 数':>9}{'被裁':>7}")
    print("-" * 52)

    for w, h in VIEWPORTS:
        vp = {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False}
        cb = int(time.time() * 1000) % 100000
        await shot.cdp(
            ws_url,
            [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login"})],
            viewport=vp,
        )
        await asyncio.sleep(1.0)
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
                ("Page.navigate", {"url": f"{shot.BASE}{ROUTE}?cb={cb}"}),
            ],
            viewport=vp,
        )
        await asyncio.sleep(4.5)

        if MUTATE:
            await shot.cdp(
                ws_url,
                [("Runtime.evaluate", {"expression": MUTATE_JS})],
                viewport=vp,
            )
            await asyncio.sleep(0.4)

        r = await shot.cdp(
            ws_url,
            [("Runtime.evaluate", {"expression": MEASURE, "returnByValue": True})],
            viewport=vp,
        )
        raw = r["result"]["result"].get("value")
        d = json.loads(raw) if raw else {}
        if "error" in d:
            print(f"{w}x{h:<7}  {d['error']}")
            failures.append(f"{w}x{h}: {d['error']}")
            continue

        print(
            f"{w}x{h:<7}{d['mainOver']:>10}{str(d['tableOverX']):>10}"
            f"{d['hintCount']:>9}{d['hintClipped']:>7}"
        )
        if d["mainOver"] != 0:
            failures.append(f"{w}x{h}: 页面出现纵向滚动 {d['mainOver']}px")
        if d["tableOverX"] not in (None, 0):
            failures.append(f"{w}x{h}: 表格横向溢出 {d['tableOverX']}px（操作列会被推出视野）")
        if d["hintCount"] == 0:
            failures.append(f"{w}x{h}: 一条 .sig__hint 都没渲染（进展列没数据或没渲染）")
        if d["hintClipped"] > 0:
            failures.append(f"{w}x{h}: {d['hintClipped']} 条进展说明被裁剪")

    print()
    if failures:
        print("✗ 有失败：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("✓ 导师工作台布局通过：纵向 0 / 横向 0 / 进展说明完整")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(go()))
