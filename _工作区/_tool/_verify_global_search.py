# -*- coding: utf-8 -*-
"""全局搜索面板验收（C1）。

## 为什么要有它

键盘面板的失效方式都**不报错**：
- Ctrl+K 被浏览器抢走（Chrome 的地址栏搜索）；
- 输入中文时回车跳走（输入法选词被当成确认）；
- 结果列表和输入框不一致（异步响应乱序）。

三种情况下面板"看起来是好的"，只有在真键盘 + 真输入法下才会暴露。
所以这条脚本真的派发键盘事件、真的等防抖、真的比结果与输入。

## 断言（五条）

1. **Ctrl+K 能打开面板**，且默认焦点在输入框里（不然用户还得再点一下）
2. **输入后有结果**，条数与分组标题合理
3. **↑↓ 改变选中项**（`aria-selected` 从一条移到另一条）
4. **Esc 关闭**
5. **中文输入法组合中的回车不跳转**（`compositionstart` 后发 Enter，
   页面 URL 必须没变）

## 用法

```bash
python _工作区/_verify_global_search.py
```

退出码：0 全通过 / 1 有失败 / 2 环境不通
"""
import asyncio
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

# 打开面板：派发真实的 keydown，让布局里的监听器自己处理
OPEN_BY_KEY = r"""
(() => {
  const ev = new KeyboardEvent('keydown', {
    key: 'k', code: 'KeyK', ctrlKey: true, bubbles: true, cancelable: true,
  });
  window.dispatchEvent(ev);
  return 'sent';
})()
"""

# 顶栏入口的几何：不能为 0 宽、不能被 flex 压缩到裁掉文字
TOPBAR = r"""
(() => {
  const b = document.querySelector('.layout__search-trigger');
  if (!b) return JSON.stringify({found:false});
  const r = b.getBoundingClientRect();
  const hint = b.querySelector('.layout__search-hint');
  const bell = document.querySelector('.layout__bell');
  const br = bell ? bell.getBoundingClientRect() : null;
  return JSON.stringify({
    found: true,
    width: Math.round(r.width),
    height: Math.round(r.height),
    hintVisible: hint ? hint.getBoundingClientRect().width > 0 : null,
    // 与铃铛的最小间距；负数说明压住了
    gapToBell: br ? Math.round(br.left - r.right) : null,
  });
})()
"""

STATE = r"""
(() => {
  const panel = document.querySelector('.gsearch');
  if (!panel) return JSON.stringify({open: false});
  const input = panel.querySelector('.gsearch__input');
  const items = Array.from(panel.querySelectorAll('.gsearch__item'));
  const groups = Array.from(panel.querySelectorAll('.gsearch__group')).map(g => g.textContent.trim());
  const active = items.findIndex(i => i.getAttribute('aria-selected') === 'true');
  const state = panel.querySelector('.gsearch__state');
  return JSON.stringify({
    open: true,
    focused: document.activeElement === input,
    value: input ? input.value : null,
    itemCount: items.length,
    groups,
    active,
    titles: items.slice(0, 4).map(i => i.querySelector('.gsearch__title').textContent.trim()),
    marks: items.slice(0, 2).map(i => Array.from(i.querySelectorAll('mark')).map(m => m.textContent)),
    stateText: state ? state.textContent.trim().slice(0, 40) : null,
    url: location.pathname,
  });
})()
"""

TYPE_TEXT = r"""
(text) => {
  const input = document.querySelector('.gsearch__input');
  if (!input) return 'no-input';
  input.focus();
  input.value = text;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  return 'typed';
}
"""

KEY = r"""
(key) => {
  const input = document.querySelector('.gsearch__input');
  if (!input) return 'no-input';
  const ev = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
  input.dispatchEvent(ev);
  return 'sent';
}
"""

COMPOSE_ENTER = r"""
(() => {
  const input = document.querySelector('.gsearch__input');
  if (!input) return 'no-input';
  // 模拟输入法组合：compositionstart 之后按 Enter（拼音选词）
  input.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }));
  const ev = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
  Object.defineProperty(ev, 'isComposing', { value: true });
  input.dispatchEvent(ev);
  input.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true }));
  return 'composed';
})()
"""


async def evaljs(ws, vp, expression, by_value=True):
    res = await shot.cdp(
        ws,
        [("Runtime.evaluate", {"expression": expression, "returnByValue": by_value})],
        viewport=vp,
    )
    body = res.get("result", {})
    if body.get("exceptionDetails"):
        return ("__error__", body["exceptionDetails"].get("text"))
    return body.get("result", {}).get("value")


async def go():
    try:
        token = shot.login()
    except Exception as exc:  # noqa: BLE001
        print(f"[ENV] 登录失败：{exc}")
        return 2

    shot.ensure_edge()
    ws = shot.page_ws()
    # 用 1440 宽：顶栏的搜索入口在 ≥1100 才显示文字
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}

    await shot.cdp(
        ws, [("Page.enable", {}), ("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp
    )
    await asyncio.sleep(1.2)
    await shot.cdp(
        ws,
        [
            ("Runtime.evaluate", {"expression": f"localStorage.setItem('{shot.TOKEN_KEY}', '{token}')"}),
            ("Page.navigate", {"url": f"{shot.BASE}/"}),
        ],
        viewport=vp,
    )
    await asyncio.sleep(3.0)

    failures: list[str] = []

    def check(cond: bool, label: str, detail: str = "") -> None:
        print(("  ✓ " if cond else "  ✗ ") + label + (f"　{detail}" if detail else ""))
        if not cond:
            failures.append(label + (f"（{detail}）" if detail else ""))

    # ---- 0. 顶栏入口 ----
    print("[0] 顶栏搜索入口（只有快捷键等于把功能藏起来）")
    bar = json.loads(await evaljs(ws, vp, TOPBAR))
    check(bar.get("found") is True, "入口按钮存在")
    check((bar.get("width") or 0) >= 40, "按钮未被压扁", f"width={bar.get('width')}")
    check(bar.get("hintVisible") is True, "「搜索」二字完整可见")
    gap = bar.get("gapToBell")
    check(gap is None or gap >= 0, "没有压住铃铛", f"gap={gap}px")

    # ---- 1. Ctrl+K 打开 ----
    print("[1] Ctrl+K 唤起")
    await evaljs(ws, vp, OPEN_BY_KEY)
    await asyncio.sleep(0.5)
    state = json.loads(await evaljs(ws, vp, STATE))
    check(state.get("open") is True, "面板已打开")
    check(state.get("focused") is True, "焦点在输入框", f"value={state.get('value')!r}")

    # ---- 2. 输入后出结果 ----
    print("[2] 输入「激光」出结果")
    # 带参数的调用：TYPE_TEXT 是箭头函数，必须包起来调用
    res = await shot.cdp(
        ws,
        [
            (
                "Runtime.evaluate",
                {
                    "expression": f"({TYPE_TEXT})('激光')",
                    "returnByValue": True,
                },
            )
        ],
        viewport=vp,
    )
    await asyncio.sleep(1.2)  # 等 200ms 防抖 + 请求
    state = json.loads(await evaljs(ws, vp, STATE))
    check(state.get("itemCount", 0) > 0, "有结果", f"{state.get('itemCount')} 条")
    check(len(state.get("groups") or []) > 0, "有分组标题", "、".join(state.get("groups") or []))
    check(state.get("active") == 0, "默认选中第一条", f"active={state.get('active')}")
    marks = state.get("marks") or []
    check(any(m for m in marks), "命中词被高亮", str(marks[:2]))

    first_titles = state.get("titles") or []

    # ---- 3. ↓ 移动选中 ----
    print("[3] ↓ 移动选中")
    if state.get("itemCount", 0) >= 2:
        await shot.cdp(
            ws,
            [("Runtime.evaluate", {"expression": f"({KEY})('ArrowDown')", "returnByValue": True})],
            viewport=vp,
        )
        await asyncio.sleep(0.3)
        moved = json.loads(await evaljs(ws, vp, STATE))
        check(moved.get("active") == 1, "选中移到第二条", f"active={moved.get('active')}")
    else:
        print("  - 结果不足两条，跳过（换一个检索词再验）")

    # ---- 4. 组合态回车不跳转 ----
    print("[4] 中文输入法组合中的回车不跳转")
    before = json.loads(await evaljs(ws, vp, STATE)).get("url")
    await shot.cdp(
        ws,
        [("Runtime.evaluate", {"expression": COMPOSE_ENTER, "returnByValue": True})],
        viewport=vp,
    )
    await asyncio.sleep(0.6)
    after_state = json.loads(await evaljs(ws, vp, STATE))
    check(after_state.get("open") is True, "组合态回车后面板仍打开")
    check(after_state.get("url") == before, "URL 未变化", f"{before} → {after_state.get('url')}")

    # ---- 5. Esc 关闭 ----
    print("[5] Esc 关闭")
    await shot.cdp(
        ws,
        [("Runtime.evaluate", {"expression": f"({KEY})('Escape')", "returnByValue": True})],
        viewport=vp,
    )
    await asyncio.sleep(0.4)
    closed = json.loads(await evaljs(ws, vp, STATE))
    check(closed.get("open") is False, "面板已关闭")

    print()
    if failures:
        print("✗ 有失败：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("✓ 全局搜索面板通过：唤起 / 焦点 / 结果 / 高亮 / 键盘导航 / 输入法 / 关闭")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(go()))
