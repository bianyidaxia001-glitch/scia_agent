# -*- coding: utf-8 -*-
"""查重对话框布局校验（B3）。

## 为什么需要它（这条脚本是被一个真 bug 逼出来的）

第一版把 `.dedup-scan .el-dialog__body { max-height }` 写在 `<style scoped>` 里，
**完全不生效** —— `el-dialog` 被 teleport 到 body，`[data-v-xxx]` 属性不会跟过去。
症状很隐蔽：代码看着完全正确、`vue-tsc` 与 683 条单测全绿，
但 1280×800 下第一组的「合并这一组」按钮落在**视口下方 37px**，
用户得先滚页面才能点到（而且弹窗本身不该滚）。

所以这条脚本量的是**几何**，不是"有没有渲染出来"。

## 三条断言

1. 弹窗底部不超出视口：`dlgBottom <= vh`
2. 每组最后一个按钮不超出视口：`lastBtnBottom <= vh`（第 1 条通过也可能这个失败 ——
   按钮在 body 内，body 有 overflow:hidden 时会被静默裁掉）
3. 组内列表的滚动发生在**列表内**：`listScroll > 0` 时列表必须自己可滚
   （`overflow-y: auto`），而不是把整个弹窗撑高

## 用法

```bash
python _工作区/_verify_dedup.py                # 两档分辨率
python _工作区/_verify_dedup.py --mutate       # 变异自检：去掉高度约束，
                                               # 断言 1/2 必须变红
```

退出码：0 全通过 / 1 有失败 / 2 环境不通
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

MUTATE = "--mutate" in sys.argv
VIEWPORTS = [(1440, 900), (1280, 800)]

# 变异：**精确复现修复前的状态** —— EP 默认 `margin-top: 15vh` + body 无高度约束
# （即"规则写在 scoped 块里、编译后匹配不上"的实际效果）。
#
# ## 第一版变异没触发（2026-11-28 实测）
#
# 只加 `max-height: none` 时三条断言仍是绿的 —— 演示库只有 2 组，
# 内容高度 746px 在 900 高的屏幕上本来就装得下。**没溢出就没失败**。
# 所以变异必须同时把 margin 打回 15vh：那是修复前真实存在的问题，
# 也是"弹窗被顶出视口"的主因（800 高的屏幕光上边距就吃掉 120px）。
# ## 第二版变异也没触发（同一天，第二个坑）
#
# 拼字符串时在 `.el-dialog__body{...}'` 后面漏了一个分号，整段 JS **语法错误**，
# `Runtime.evaluate` 直接抛异常、什么样式都没注入 —— 而脚本不检查返回值，
# 于是照样打印"✓ 通过"。
#
# 这是"变异验证本身失效"的典型形态：**变异没生效** 和 **断言没看东西**
# 表现完全一样（都是绿）。所以下面 `_apply_mutation` 会读回返回值，
# 拿不到 'mutated' 就当环境问题退出 2，绝不当通过。
MUTATE_JS = (
    "(() => {"
    "const s=document.createElement('style');"
    "s.textContent='.dedup-scan{margin-top:15vh!important;margin-bottom:15vh!important;}"
    ".dedup-scan .el-dialog__body{max-height:none!important;overflow:visible!important;}';"
    "document.head.appendChild(s);"
    "return 'mutated';"
    "})()"
)


async def _apply_mutation(ws, vp) -> bool:
    """注入变异样式，并把返回值读回来。

    只发命令不看结果，是上面第二个坑的成因 —— CDP 的 `Runtime.evaluate`
    在表达式有语法错误时不会让 Python 侧报错，它把 `exceptionDetails`
    放在返回体里。必须自己判。
    """
    res = await shot.cdp(
        ws, [("Runtime.evaluate", {"expression": MUTATE_JS, "returnByValue": True})], viewport=vp
    )
    body = res.get("result", {})
    if body.get("exceptionDetails"):
        print(f"[ENV] 变异注入失败：{body['exceptionDetails'].get('text')}")
        return False
    value = body.get("result", {}).get("value")
    if value != "mutated":
        print(f"[ENV] 变异注入返回异常值：{value!r}")
        return False
    return True

MEASURE = r"""
(() => {
  const dlg = document.querySelector('.dedup-scan');
  if (!dlg) return JSON.stringify({error: 'dialog not open'});
  const r = dlg.getBoundingClientRect();
  const list = dlg.querySelector('.dedup-scan__list');
  const btns = Array.from(dlg.querySelectorAll('.dedup-card__actions .el-button'));
  const last = btns.length ? btns[btns.length - 1].getBoundingClientRect() : null;
  const cs = list ? getComputedStyle(list) : null;
  return JSON.stringify({
    vh: window.innerHeight,
    dlgBottom: Math.round(r.bottom),
    groupCount: dlg.querySelectorAll('.dedup-card').length,
    btnCount: btns.length,
    lastBtnBottom: last ? Math.round(last.bottom) : null,
    listScroll: list ? list.scrollHeight - list.clientHeight : 0,
    listOverflowY: cs ? cs.overflowY : null,
  });
})()
"""


async def open_dialog(ws, vp, token):
    await shot.cdp(
        ws,
        [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login"})],
        viewport=vp,
    )
    await asyncio.sleep(1.0)
    await shot.cdp(
        ws,
        [
            ("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"}),
            ("Page.navigate", {"url": f"{shot.BASE}/library"}),
        ],
        viewport=vp,
    )
    await asyncio.sleep(3.2)
    res = await shot.cdp(
        ws,
        [
            (
                "Runtime.evaluate",
                {
                    "expression": (
                        "(() => {"
                        "const b = Array.from(document.querySelectorAll('button'))"
                        ".find(x => (x.textContent||'').trim() === '查重');"
                        "if (!b) return 'no-button';"
                        "b.click(); return 'clicked';"
                        "})()"
                    ),
                    "returnByValue": True,
                },
            )
        ],
        viewport=vp,
    )
    clicked = res["result"]["result"].get("value")
    await asyncio.sleep(2.2)
    return clicked


async def go():
    try:
        token = shot.login()
    except Exception as exc:  # noqa: BLE001
        print(f"[ENV] 登录失败：{exc}")
        print("      检查后端是否在跑、账号密码（SHOT_EMAIL / SHOT_PASS）是否正确。")
        return 2

    shot.ensure_edge()
    ws = shot.page_ws()
    failures = []

    print(f"{'分辨率':<12}{'组数':>5}{'弹窗底':>9}{'末按钮底':>10}{'列表内滚':>10}{'overflowY':>12}")
    print("-" * 62)

    for w, h in VIEWPORTS:
        vp = {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False}
        clicked = await open_dialog(ws, vp, token)
        if clicked != "clicked":
            print(f"{w}x{h:<7}  找不到「查重」按钮（{clicked}）")
            failures.append(f"{w}x{h}: 找不到查重按钮")
            continue

        if MUTATE:
            if not await _apply_mutation(ws, vp):
                return 2
            await asyncio.sleep(0.4)

        r = await shot.cdp(
            ws, [("Runtime.evaluate", {"expression": MEASURE, "returnByValue": True})], viewport=vp
        )
        d = json.loads(r["result"]["result"]["value"])
        if "error" in d:
            print(f"{w}x{h:<7}  {d['error']}")
            failures.append(f"{w}x{h}: {d['error']}")
            continue

        print(
            f"{w}x{h:<7}{d['groupCount']:>5}{d['dlgBottom']:>9}{str(d['lastBtnBottom']):>10}"
            f"{d['listScroll']:>10}{str(d['listOverflowY']):>12}"
        )
        if d["dlgBottom"] > d["vh"]:
            failures.append(f"{w}x{h}: 弹窗底部超出视口 {d['dlgBottom'] - d['vh']}px")
        if d["lastBtnBottom"] is not None and d["lastBtnBottom"] > d["vh"]:
            failures.append(
                f"{w}x{h}: 最后一组按钮超出视口 {d['lastBtnBottom'] - d['vh']}px（点不到）"
            )
        if d["listScroll"] > 0 and d["listOverflowY"] not in ("auto", "scroll"):
            failures.append(
                f"{w}x{h}: 列表内容超出 {d['listScroll']}px 但不可滚（overflow-y={d['listOverflowY']}）"
            )
        if d["groupCount"] == 0:
            failures.append(f"{w}x{h}: 一组都没渲染（演示库应有 2 组，检查阈值或数据）")

    print()
    if failures:
        print("✗ 有失败：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("✓ 查重对话框布局通过：弹窗与按钮都在视口内，超长内容在列表内滚动")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(go()))
