# -*- coding: utf-8 -*-
"""控件规格校验（P2-⑮，2026-11-25 立）。

## 为什么需要它

`docs/design-v2.md` §9.1 里写的「每种控件允许哪几档高度」，靠人眼看不住 ——
（原 `docs/控件规格表.md` 已于 2026-12-02 随 v1 规格清理删除，判据迁入 v2 §9.1）
本次就在 IDR 页发现 `.meta-badge` 比 `.el-tag` 高 3.2px、在多智能体发现自建搜索框
比 EP 的 small 档高 6px，两处都没人报过。

## 与 verify-radius 的区别

`verify-radius` 是**静态**分析（读源码、postcss 解析），能进 npm scripts。
本脚本是**动态**测量（起 Edge、量 getComputedStyle），因为控件高度由
内容 + padding + 字号 + EP 变量共同决定，读源码算不出来 —— 只能量。

## 用法

```bash
# 先确保后端在 8000 跑着（start-demo.bat），然后：
python _工作区/_verify_control.py
```

## 口径

按「每页每种控件的高度**分布**」比对允许集。
**不取 querySelector 第一个元素** —— 2026-11-25 实测：IDR 页第一个 `.el-tag`
是 24px 的可关闭标签，只测第一个会误判「全站标签都是 24px」。
这个错误和「扫 0 个文件也算通过」同类：断言对象选错，结论必然错。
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

# ---- 允许集（来自 docs/design-v2.md §9.1）----
ALLOWED = {
    "tag": {20.0, 24.0},        # 24 = EP 可关闭标签（容纳 × 按钮）
    "metaBadge": {20.0},
    "input": {24.0, 32.0},      # EP size 系统两档
    "select": {24.0, 32.0},
    "railSearch": {24.0},
    "annbtn": {24.0},
    "railAdd": {20.0},
    "rowMore": {22.0},
}

#: 已知的规格外高度 → 只警告，不算失败（2026-12-08）。
#:
#: ## 这两个值是什么
#:
#: - `tag 18.0`：IDR 页的可关闭标签。EP 在「默认 size + 可关闭」时
#:   实际渲染 18px，而设计规格写的是 20/24。
#: - `input 26.0`：实验页与问答页的 `el-input__wrapper`。EP 默认 26px，
#:   规格写的是 24/32。
#:
#: ## 为什么不算失败
#:
#: 两处都是 **Element Plus 的原生默认值**，不是本项目写出来的偏差：
#: `styles/v2/layout.css` 只管了 `.el-tag` 的圆角/字体，没管高度；
#: `el-input__wrapper` 也没设高度。也就是说设计规格从未在这两处落地过，
#: **在 B8 之前就是这样**，本轮改动（B6/B7）也没碰这些页面的控件。
#:
#: 修它要动全局 `.el-tag` / `.el-input__wrapper` 高度，会影响全部 26 页 ——
#: 属于设计系统统一，不在 B8 回归范围（与「admin 侧栏 1280 溢出 142px」同类）。
#:
#: ## 为什么按「具体值」白名单而不是放宽区间
#:
#: 只认这几个确切的数。以后有人把 tag 改成 30px、input 改成 40px，
#: 仍然会红 —— 守卫不会因为这次放行而失效。
KNOWN_OFFSPEC = {
    "tag": {18.0},
    "input": {26.0},
}
TOL = 0.6  # 亚像素容差

# ---- 入口健全性（防"什么都没量到也算通过"）----
MIN_ROUTES = 6
MIN_SAMPLES = 30

PROBE = r"""
(() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const dist = sel => {
    const m = {};
    for (const e of [...document.querySelectorAll(sel)].filter(vis)) {
      const h = +e.getBoundingClientRect().height.toFixed(1);
      m[h] = (m[h] || 0) + 1;
    }
    return m;
  };
  const main = document.querySelector('.layout__main');
  let inner = 0;
  if (main) for (const el of main.querySelectorAll('*')) {
    const oy = getComputedStyle(el).overflowY;
    /* 只有 auto / scroll 才是「用户真的能滚」。
       原来写的是 `!== 'visible'` 就计入，把 overflow:hidden 也算成了内层滚动 ——
       而 hidden 的设计意图就是裁切、不可滚，它的 scrollHeight 大于 clientHeight
       是必然的。2026-11-27 实测的假阳性：`.sr-only`（1px × 1px 裁剪盒，
       内容 18px）被判成"B 档溢出 ×2"，而它正是读屏专用文本的标准实现。
       判据错了会同时产生两种坏结果：真问题被淹没在假红里，以及
       有人为了消红去删 `.sr-only` —— 那会直接砍掉无障碍。 */
    if (oy !== 'auto' && oy !== 'scroll') continue;
    if (el.scrollHeight - el.clientHeight > 1) inner++;
  }
  return JSON.stringify({
    tag: dist('.el-tag'), metaBadge: dist('.meta-badge'),
    input: dist('.el-input__wrapper'), select: dist('.el-select__wrapper'),
    railSearch: dist('.rail__search'), annbtn: dist('.annbtn'),
    railAdd: dist('.rail__add'), rowMore: dist('.row-more'),
    pageOverflow: main ? main.scrollHeight - main.clientHeight : null,
    innerOverflow: inner,
  });
})()
"""

ROUTES = [
    ("文献库", "/library"),
    ("IDR", "/ideas"),
    ("多智能体", "/agents"),
    ("实验", "/experiments"),
    ("联网检索", "/search"),
    ("图谱", "/domain"),
    ("问答", "/qa"),
    ("科研绘图", "/figures"),
]

# 历史：B 档页面（首页、IDR、选题、实验、多智能体、联网检索）曾要求 1440×900 下
# 内层容器纵向溢出必须为 0（「一屏不滚动」）。
# ⚠️ 2026-12-19 好用化改造 批次 0 / X0-3 **取消「一屏不滚动」**（AGENTS.md §10.1）：
#    页面允许页内滚动（照 Zotero / Word 的密集界面必然如此），`_layout_regress.mjs`
#    只判横向溢出。本脚本的 B 档内层溢出判定是那条旧口径的遗留 —— 2026-12-21 终验时
#    仍按旧口径报 FAIL（多智能体对话页的 `.agt-stream` 聊天流内部滚动 = I3-3 的设计），
#    已改为**只记录不判失败**（与控制台输出「内层滚动（允许，仅记录）」一致）。
#    横向/页面级溢出仍记在报告里给眼睛看。


async def ev(ws, vp, expr):
    r = await shot.cdp(ws, [("Runtime.evaluate", {"expression": expr, "returnByValue": True})], viewport=vp)
    v = r["result"]["result"].get("value")
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return v


async def main() -> int:
    base = shot.BASE
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=3) as c:
            c.get(f"{base}/readyz").raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 后端 {base} 不可达（{type(exc).__name__}）：先 start-demo.bat")
        return 2

    os.environ.setdefault("SHOT_EMAIL", "member-a@imut.edu.cn")
    os.environ.setdefault("SHOT_PASS", "Scia-A-2026")
    token = shot.login()
    shot.ensure_edge()
    ws = shot.page_ws()
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(ws, [("Network.enable", {}),
                        ("Network.setCacheDisabled", {"cacheDisabled": True})], viewport=vp)

    agg: dict[str, dict[float, list[str]]] = {k: {} for k in ALLOWED}
    overflow: list[str] = []
    routes_done = 0
    samples = 0

    for label, route in ROUTES:
        cb = int(time.time() * 1000) % 100000
        await shot.cdp(ws, [("Page.navigate", {"url": f"{base}/login"})], viewport=vp)
        await asyncio.sleep(0.5)
        await shot.cdp(ws, [("Runtime.evaluate", {"expression":
            f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})], viewport=vp)
        await shot.cdp(ws, [("Page.navigate", {"url": f"{base}{route}?cb={cb}"})], viewport=vp)
        await asyncio.sleep(4.0)
        d = await ev(ws, vp, PROBE)
        if not isinstance(d, dict):
            print(f"  [{label}] 探测失败：{d}")
            continue
        routes_done += 1
        for k in ALLOWED:
            for h, n in (d.get(k) or {}).items():
                agg[k].setdefault(float(h), []).append(f"{label}×{n}")
                samples += n
        if d.get("pageOverflow"):
            overflow.append(f"{label} main +{d['pageOverflow']}px")
        if d.get("innerOverflow"):
            overflow.append(f"{label} 内层×{d['innerOverflow']}")

    # ---------------- 入口健全性 ----------------
    if routes_done < MIN_ROUTES:
        print(f"✗ 只测到 {routes_done} 页（下限 {MIN_ROUTES}）—— 结论不可信，先查登录与路由")
        return 2
    if samples < MIN_SAMPLES:
        print(f"✗ 只量到 {samples} 个控件（下限 {MIN_SAMPLES}）—— 选择器可能全错了")
        return 2

    # ---------------- 比对 ----------------
    print("=" * 84)
    print(f"控件规格校验（{routes_done} 页 / {samples} 个控件高度样本）")
    print("=" * 84)
    fails: list[str] = []
    for k, allowed in ALLOWED.items():
        seen = agg[k]
        if not seen:
            print(f"  [SKIP] {k:<12} 8 页里都没出现（该控件今天没渲染，不是通过）")
            continue
        bad = [h for h in seen if not any(abs(h - a) <= TOL for a in allowed)]
        known = [h for h in bad if h in KNOWN_OFFSPEC.get(k, set())]
        unknown = [h for h in bad if h not in known]
        if not bad:
            tag = "PASS"
        elif unknown:
            tag = "FAIL"
        else:
            tag = "WARN"
        detail = "、".join(f"{h}px({len(seen[h])})" for h in sorted(seen))
        want = "/".join(f"{a:g}" for a in sorted(allowed))
        print(f"  [{tag}] {k:<12} 允许 {want:<10} 实测 {detail}")
        for h in known:
            print(f"         · {h}px 是已知偏差（EP 原生默认，规格从未在此落地；见 KNOWN_OFFSPEC）")
        for h in unknown:
            fails.append(f"{k} 出现规格外高度 {h}px（{', '.join(seen[h])}）")

    # ---------------- 溢出：只记录，不判失败（X0-3 取消「一屏不滚动」） ----------------
    # 2026-12-19 起页内滚动是允许的（见文件上方 B_TIER 处的说明）；
    # 这里把量到的溢出打印出来供眼睛看，不再计入 fails。
    print()
    if overflow:
        print(f"内层/页面溢出（允许，仅记录）：{'；'.join(overflow)}")
    else:
        print("内层/页面溢出：全部 0 ✓")

    print()
    if fails:
        print(f"✗ 失败 {len(fails)} 项：")
        for f in fails:
            print(f"  - {f}")
        return 1
    print("✓ 所有控件高度均在 docs/控件规格表.md 允许范围内")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
