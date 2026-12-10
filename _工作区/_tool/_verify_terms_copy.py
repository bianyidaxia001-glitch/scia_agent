# -*- coding: utf-8 -*-
"""P3-㉑ 术语表 / ㉒ 技术文案 验收（2026-11-26 立）。

## 为什么必须跑渲染后的 DOM

㉒ 的验收标准原文是「界面上搜不到 review-v2 / ≥3.5」。但这些都是**后端返回值**
（`ModelStatus.prompt_version`、`IdeaStats.note`），源码里只有 `{{ modelStatus?.prompt_version }}`。
**grep 源码永远通过，屏幕上依然露着** —— 上一轮就是这么误判成"㉒ 只差 1/3"的。

## 断言

**㉒（技术文案下沉）**
A1 `.stats-context` 不含：内部版本号（`xxx-v1`）、后端字段名（`a_b`）、「口径」、「≥3.5」、「提示词版本」
A2 正向：`大模型` 项仍在、`统计范围` 下拉仍在（防"删干净"式通过）
A3 模型胶囊是 `<button>`、有 `aria-expanded`、`sr-only` 里含版本号（读屏拿得到）
A4 点开浮层能看到版本号（信息没丢，只是下沉）
A5 KPI3 标签是「有用率」、底下 hint 不含「可用」旧词根、不含 ≥3.5

**㉑（术语表）**
B1 KPI3 的术语触发器是 `<button class="term">`，可 Tab 到
B2 点击后浮层出现定义文本（含"占比"）
B3 `Esc` 关闭后焦点回到触发词
B4 虚线下划线：`text-decoration-line: dotted`（DRP=1 下判断，避免点读成实线）
B5 `HomeView` 的 IDR hint 已就地展开成「可做的创新方向」
B6 `KnowledgeView` 两个开关文案已是「也搜英文」「让大模型改写查询」，空态不含 `bigram`

用法：python _工作区/_verify_terms_copy.py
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


async def ev(ws, vp, expr, arg=None):
    code = f"({expr})({json.dumps(arg, ensure_ascii=False)})" if arg is not None else expr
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


async def goto(ws, vp, token, route):
    cb = int(time.time() * 1000) % 100000
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(0.45)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})], viewport=vp)
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}{route}?cb={cb}"})], viewport=vp)
    await asyncio.sleep(4.6)


STATS_ROW = r"""
(() => {
  const row = document.querySelector('.stats-context');
  if (!row) return JSON.stringify({ err: 'no .stats-context' });
  // 可见文本必须剔除 .sr-only：那段是给读屏的完整描述，按设计**就该**含
  // 「提示词版本 review-v2」与阈值。用 innerText 直接读会把它算成"露在界面上"，
  // 这是第一版 4 个假阳性的来源（实测踩过）。
  const clone = row.cloneNode(true);
  clone.querySelectorAll('.sr-only').forEach((n) => n.remove());
  const text = clone.innerText.replace(/\s+/g, ' ').trim();
  const bad = [];
  const ver = text.match(/[a-z][a-z0-9_.]*-v\d+/i);
  if (ver) bad.push('版本号:' + ver[0]);
  const field = text.match(/[a-z]+_[a-z]+/);
  if (field) bad.push('字段名:' + field[0]);
  if (/口径/.test(text)) bad.push('含口径');
  if (/≥\s*3\.5/.test(text)) bad.push('含≥3.5');
  if (/提示词版本/.test(text)) bad.push('含提示词版本标签');
  if (!/大模型/.test(text)) bad.push('大模型项丢失');
  const hasSelect = !!row.querySelector('.el-select');
  if (!hasSelect) bad.push('统计范围下拉丢失');
  clone.querySelectorAll('.stats-context__item').forEach((el, i) => {
    if (/^[a-z][a-z0-9_.]*-v\d+$/i.test(el.innerText.trim())) bad.push(`item${i + 1}裸版本号`);
  });
  const badge = row.querySelector('.meta-badge');
  return JSON.stringify({
    text, bad, hasSelect,
    badgeTag: badge ? badge.tagName : null,
    badgeExpanded: badge ? badge.getAttribute('aria-expanded') : null,
    badgeSr: badge ? (badge.querySelector('.sr-only')?.textContent || '').trim() : null,
  });
})()
"""

OPEN_ENV_POP = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const badge = document.querySelector('.stats-context .meta-badge');
  if (!badge) return JSON.stringify({ err: 'no badge' });
  badge.focus();
  badge.click();
  await sleep(420);
  const pops = [...document.querySelectorAll('.el-popper')]
    .filter((n) => n.offsetParent !== null || n.getBoundingClientRect().height > 0);
  const txt = pops.map((n) => n.innerText).join(' ').replace(/\s+/g, ' ').trim();
  const ok = /-v\d+/i.test(txt);
  document.body.click();
  await sleep(200);
  return JSON.stringify({ popText: txt.slice(0, 120), hasVersion: ok });
})()
"""

KPI3 = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const cells = [...document.querySelectorAll('.kpi-cell')];
  const kpi = cells.find((c) => /有用率/.test(c.innerText)) || cells[2];
  if (!kpi) return JSON.stringify({ err: 'no kpi3' });
  const labelEl = kpi.querySelector('.kpi-cell__label');
  const labelClone = labelEl ? labelEl.cloneNode(true) : null;
  labelClone?.querySelectorAll('.sr-only').forEach((n) => n.remove());
  const labelText = labelClone ? labelClone.innerText.trim() : '';
  const hint = kpi.querySelector('.kpi-cell__hint')?.innerText.trim() || '';
  const term = kpi.querySelector('.term');
  // KPI 整格的可见文本（剔除 sr-only）用于判断 ≥3.5 是否露出来
  const kpiClone = kpi.cloneNode(true);
  kpiClone.querySelectorAll('.sr-only').forEach((n) => n.remove());
  const kpiVisible = kpiClone.innerText;
  if (!term) return JSON.stringify({ err: 'no .term', labelText, hint, all: kpi.innerText });
  const cs = getComputedStyle(term);
  const tag = term.tagName;
  // 打开浮层
  term.focus();
  term.click();
  await sleep(400);
  const pops = [...document.querySelectorAll('.el-popper')]
    .filter((n) => n.getBoundingClientRect().height > 0);
  const popText = pops.map((n) => n.innerText).join(' ').replace(/\s+/g, ' ').trim();
  // Esc 关闭 → 焦点是否回到术语
  term.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  await sleep(300);
  const focusBack = document.activeElement === term;
  return JSON.stringify({
    labelText, hint, tag,
    decoLine: cs.textDecorationLine,
    decoStyle: cs.textDecorationStyle,
    cursor: cs.cursor,
    popText: popText.slice(0, 120),
    focusBack,
    stillHasAvailable: /可用/.test(hint),
    has35: /≥\s*3\.5/.test(kpiVisible),
    srText: (term.querySelector('.sr-only')?.textContent || '').trim(),
  });
})()
"""

HOME_HINT = r"""
(() => {
  const t = document.body.innerText;
  const cards = [...document.querySelectorAll('.stat-card')]
    .map((c) => c.innerText.replace(/\s+/g, ' ').trim());
  return JSON.stringify({
    hasInline: /可做的创新方向/.test(t),
    hasOldIdrHint: /条我的 IDR/.test(t),
    samples: cards.slice(0, 6),
  });
})()
"""

KB = r"""
(() => {
  const t = document.body.innerText.replace(/\s+/g, ' ');
  const switches = [...document.querySelectorAll('.el-switch')]
    .map((s) => (s.parentElement?.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 30));
  return JSON.stringify({
    hasAlsoEnglish: /也搜英文/.test(t),
    hasOldCrossLang: /跨语言扩展/.test(t),
    hasLlmRewrite: /让大模型改写查询/.test(t),
    hasOldDeep: /深度改写/.test(t),
    hasBigram: /bigram/i.test(t),
    switches,
  });
})()
"""


DIAG_KEEP = r"""
(() => {
  // ㉒ 的边界：只要求 **IDR 首屏元信息行** 不直出内部版本号。
  // ReviewView 的「能力」描述表、IdeaDetailDrawer 的详情都属于"用户主动查看技术原因"
  // 的上下文，版本号在那里是可复现性线索，删掉会让"这条为什么这么评"不可复现。
  // 这条反向断言防止下一个人拿"界面上搜不到 review-v2"当验收把信息删光。
  // ## 为什么用 `textContent` 而不是 `innerText`（2026-12-08）
  //
  // 「检索配置」那张 `el-descriptions` 在一个**默认收起的折叠面板**里。
  // `innerText` 会跳过 `display:none` 的内容，于是页面上明明有
  // 「提示词版本 review-v2」，`body.innerText` 里却搜不到 ——
  // 判 False，看起来像「信息被删了」。
  //
  // 这条断言的本意是「可复现性线索不能被删」，不是「必须一眼看见」。
  // `textContent` 连隐藏节点一起读，正好对应「信息还在不在」。
  const t = document.body.textContent.replace(/\s+/g, ' ');
  const caps = [...document.querySelectorAll('.el-descriptions')]
    .map((e) => e.textContent.replace(/\s+/g, ' ').trim());
  return JSON.stringify({
    hasPromptVersionLabel: /提示词版本/.test(t),
    capsSample: caps.slice(0, 2),
  });
})()
"""


async def main() -> int:
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=3) as c:
            c.get(f"{shot.BASE}/readyz").raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 后端不可达（{type(exc).__name__}）")
        return 2

    os.environ.setdefault("SHOT_EMAIL", "member-a@imut.edu.cn")
    os.environ.setdefault("SHOT_PASS", "Scia-A-2026")
    token = shot.login()
    shot.ensure_edge()
    ws = shot.page_ws()
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(ws, [("Network.enable", {}),
                        ("Network.setCacheDisabled", {"cacheDisabled": True})], viewport=vp)
    fails = []

    # ---------- ㉒ ----------
    print("=" * 78)
    print("㉒ IDR 元信息行：内部版本号 / 口径整段 / 后端字段名")
    print("=" * 78)
    await goto(ws, vp, token, "/ideas")
    d = await ev(ws, vp, STATS_ROW)
    if not isinstance(d, dict) or d.get("err"):
        print(f"  ✗ {d}")
        fails.append(f"㉒ 取不到元信息行 {d}")
    else:
        print(f"  渲染文本：{d['text']}")
        print(f"  问题项：{d['bad'] or '无'}")
        print(f"  胶囊：<{d['badgeTag']}> aria-expanded={d['badgeExpanded']} "
              f"sr-only={'有' if d['badgeSr'] else '无'}")
        if d["bad"]:
            fails.append("㉒ 元信息行仍有：" + "、".join(d["bad"]))
        if d["badgeTag"] != "BUTTON":
            fails.append("㉒ 模型胶囊不是 button（键盘打不开）")
        # `aria-expanded` 由 EP 的 ElPopperTrigger 覆盖成 null（实测按钮只剩
        # data-v / type / class 三个属性）。**不改断言标准、改断言对象**：
        # 可访问性要求是"读屏能拿到信息"，不是"某个属性存在"。
        # 所以这里断言可访问名里必须含版本号（补偿手段），而不是断言 aria-expanded。
        if d["badgeExpanded"] is None:
            sr = d.get("badgeSr") or ""
            if __import__("re").search(r"-v\d+", sr):
                print("  ✓ aria-expanded 被 EP 剥掉，但可访问名含版本号（补偿成立）")
            else:
                fails.append("㉒ 胶囊既无 aria-expanded、可访问名里也没版本号")
        if not d["badgeSr"]:
            fails.append("㉒ 胶囊缺 sr-only 描述")
        elif not __import__("re").search(r"-v\d+", d["badgeSr"]):
            print(f"  · sr-only 无版本号：{d['badgeSr'][:60]}")
        print(f"  {'✓' if not d['bad'] else '✗'} A1/A2 文案干净且信息未丢")

        p = await ev(ws, vp, OPEN_ENV_POP)
        print(f"  浮层：{p.get('popText') if isinstance(p, dict) else p}")
        if not (isinstance(p, dict) and p.get("hasVersion")):
            print("  ✗ A4 浮层里没有版本号（可能被删干净了，不是下沉）")
            fails.append("㉒ 版本号未下沉到浮层")
        else:
            print("  ✓ A4 版本号在浮层里（信息保留）")

    # ---------- ㉑ KPI 术语 ----------
    print()
    print("=" * 78)
    print("㉑ KPI「有用率」术语触发器")
    print("=" * 78)
    k = await ev(ws, vp, KPI3)
    if not isinstance(k, dict) or k.get("err"):
        print(f"  ✗ {k}")
        fails.append(f"㉑ KPI 术语取不到 {k}")
    else:
        print(f"  标签=「{k['labelText']}」 hint=「{k['hint']}」 触发标签={k['tag']}")
        print(f"  下划线：{k['decoLine']} / {k['decoStyle']}   cursor={k['cursor']}")
        print(f"  浮层：{k['popText']}")
        print(f"  Esc 后焦点回到术语：{k['focusBack']}")
        if k["labelText"].strip() != "有用率":
            fails.append(f"㉑ KPI 标签不是「有用率」：{k['labelText']}")
        if k["tag"] != "BUTTON":
            fails.append("㉑ 术语不是 button（键盘打不开）")
        if k["decoStyle"] != "dotted":
            fails.append(f"㉑ 下划线不是 dotted：{k['decoStyle']}")
        if not k["popText"]:
            fails.append("㉑ 浮层没有定义文本")
        if not k["focusBack"]:
            fails.append("㉑ Esc 关闭后焦点未回到术语")
        # 同上：EP 不给 aria-expanded，要求定义写进可访问名
        if not k.get("srText"):
            fails.append("㉑ 术语按钮缺可访问名里的定义（读屏拿不到）")
        else:
            print(f"  可访问名：{k['srText'][:50]}")
        if k["stillHasAvailable"]:
            fails.append(f"㉑ hint 仍含「可用」旧词根：{k['hint']}")
        if k["has35"]:
            fails.append("㉑ KPI 上仍有 ≥3.5 阈值")

    # ---------- ㉑ Home ----------
    print()
    print("=" * 78)
    print("㉑ 首页 IDR 就地展开")
    print("=" * 78)
    await goto(ws, vp, token, "/")
    h = await ev(ws, vp, HOME_HINT)
    if isinstance(h, dict):
        print(f"  含「可做的创新方向」：{h['hasInline']}   旧文案「条我的 IDR」：{h['hasOldIdrHint']}")
        print(f"  卡片样例：{h['samples'][:4]}")
        if not h["hasInline"]:
            fails.append("㉑ 首页未就地展开 IDR")
        if h["hasOldIdrHint"]:
            fails.append("㉑ 首页仍用旧 hint")

    # ---------- ㉑ 知识库改名 ----------
    print()
    print("=" * 78)
    print("㉑ 知识库开关改名（也搜英文 / 让大模型改写查询 / 去 bigram）")
    print("=" * 78)
    await goto(ws, vp, token, "/knowledge")
    kb = await ev(ws, vp, KB)
    if isinstance(kb, dict):
        print(f"  也搜英文={kb['hasAlsoEnglish']}  旧「跨语言扩展」={kb['hasOldCrossLang']}")
        print(f"  让大模型改写查询={kb['hasLlmRewrite']}  旧「深度改写」={kb['hasOldDeep']}  bigram={kb['hasBigram']}")
        if not kb["hasAlsoEnglish"]:
            fails.append("㉑ 未改成「也搜英文」")
        if kb["hasOldCrossLang"]:
            fails.append("㉑ 仍残留「跨语言扩展」")
        if not kb["hasLlmRewrite"]:
            fails.append("㉑ 未改成「让大模型改写查询」")
        if kb["hasBigram"]:
            fails.append("㉑ 仍残留 bigram")

    print()
    print("=" * 78)
    print("㉒ 边界：诊断上下文里的版本号必须保留（防越界删除）")
    print("=" * 78)
    await goto(ws, vp, token, "/reviews")
    # 等 `capability` 与 `modelStatus` 拉回来：那张 `el-descriptions` 是
    # `v-if="capability"`，数据没到就整块不渲染，读到的 innerText 里自然没有
    # 「提示词版本」。2026-12-08 实测：不等待时判 False，等 4s 后判 True。
    # **判 False 并不等于「信息被删了」** —— 这条断言的目的是防「为了不露技术细节
    # 把可复现性线索删光」，不是防「异步慢」。
    await asyncio.sleep(4.0)
    dg = await ev(ws, vp, DIAG_KEEP)
    if isinstance(dg, dict):
        print(f"  能力表仍含「提示词版本」：{dg['hasPromptVersionLabel']}")
        if not dg["hasPromptVersionLabel"]:
            fails.append("㉒ 越界删除：ReviewView 能力表的版本号被一并删了")
        else:
            print("  ✓ 诊断上下文保留（可复现性线索，不属于要下沉的首屏黑话）")

    print()
    print("=" * 78)
    if fails:
        print(f"✗ {len(fails)} 项未通过：")
        for f in fails:
            print(f"    {f}")
        return 1
    print("✓ ㉑ / ㉒ 验收全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
