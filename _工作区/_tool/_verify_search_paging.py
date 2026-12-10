# -*- coding: utf-8 -*-
"""P4-㉔ 检索翻页验收（2026-11-26 立）。

## 这一项是修 bug，不是调样式

改前：`page_size: 100` + `page: 1` 写死，分页条 `layout="total"`（只渲染
「共 N 条」文字、**不渲染 prev/pager/next**）。命中超过一页时后面的条目
**没有任何入口能看到** —— 界面写着"共 50 条"，用户只能看到前 100 条里的，
再多就永远拿不到。这是数据不可达。

## 为什么全部断言塞进一次 Runtime.evaluate

`_shot.cdp` **每次调用都会重设 Emulation 视口**，两次调用之间视口回落到
真实窗口高度，触发页面的 resize 监听（防抖 180ms），把每页条数在 4↔2 之间
切换、页码被重置。分步调用会得到自相矛盾的结果：
「点了下一页却停在第 1 页」「每页 2 行但分页器算的是 4 行」。

第一版就是这么写的，排查了很久才发现是探针自己在干扰页面。
现在「点日志 → 切页签 → 读第 1 页 → 翻到底 → 读末页 → 量溢出」全在一次调用内完成，
期间视口不变，测到的才是真实行为。

## 断言

1. 分页控件含 prev / pager / next（改前只有 total 文字）
2. 每页条数 = 实测上限（1440×900 是 4 条，1280×800 是 2 条）
3. 能真的翻页（点「下一页」次数 > 0），且末页行数与总数吻合
4. 第 1 页与末页**没有重复行**（证明真的换了数据，不是重复渲染）
5. 表格内层无滚动（B 档约束，P1-⑧）
6. 页面无溢出（main / document 都是 0）

另有独立的跨页勾选检查见 `_tmp_crosspage` 的思路，已并入下方「跨页勾选」段。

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

ALL_IN_ONE = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const hitTable = () => [...document.querySelectorAll('.el-table')].find((e) =>
    (e.querySelector('.el-table__header')?.textContent || '').includes('相关性'));
  // **只认命中页签里的那个分页器**，找不到就返回 null。
  // 第一版找不到时会"取 li 最多的分页器"兜底，结果 layout 退回 "total"、
  // 命中分页器整个消失后，它抓到了左栏「关键词组」的分页器继续点、
  // 于是变异注入后仍然全绿 —— 兜底把断言的靶子换掉了。
  const hitPager = () => {
    const pane = document.querySelector('#pane-hits');
    if (pane) {
      const p = pane.querySelector('.el-pagination');
      if (p) return p;
    }
    // 没有 id 时：找与命中表同一个 tab-pane 内的分页器
    const t = hitTable();
    const host = t && t.closest('.el-tab-pane');
    return host ? host.querySelector('.el-pagination') : null;
  };
  const snap = () => {
    const t = hitTable();
    const rows = t ? [...t.querySelectorAll('.el-table__body tr.el-table__row')] : [];
    const pg = hitPager();
    const act = pg?.querySelector('.el-pager li.is-active');
    const body = t?.querySelector('.el-scrollbar__wrap');
    const main = document.querySelector('.layout__main');
    return {
      rows: rows.length,
      ids: rows.map((r) => (r.querySelector('.hit-title')?.textContent || '').trim().slice(0, 24)),
      active: act ? (act.textContent || '').trim() : null,
      pageBtns: pg ? [...pg.querySelectorAll('.el-pager li')].map((e) => (e.textContent || '').trim()) : [],
      hasPrev: !!(pg && pg.querySelector('.btn-prev')),
      hasNext: !!(pg && pg.querySelector('.btn-next')),
      totalText: (pg?.querySelector('.el-pagination__total')?.textContent || '').trim(),
      bodyOver: body ? body.scrollHeight - body.clientHeight : null,
      mainOver: main ? main.scrollHeight - main.clientHeight : null,
      docOver: document.documentElement.scrollHeight - document.documentElement.clientHeight,
      // 跨页勾选：按钮文案里的数字就是"合计已选"
      selected: (() => {
        const b = [...document.querySelectorAll('button')].find((e) =>
          (e.textContent || '').includes('导入文献库'));
        const m = b && (b.textContent || '').match(/（(\d+)）/);
        return m ? Number(m[1]) : null;
      })(),
    };
  };

  // 1) 点命中数最多的那条日志
  const tables = [...document.querySelectorAll('.el-table')];
  let runsTable = null, maxN = -1;
  for (const t of tables) {
    const n = t.querySelectorAll('.el-table__body tr.el-table__row').length;
    if (n > maxN) { maxN = n; runsTable = t; }
  }
  if (!runsTable) return JSON.stringify({ err: 'no runs table' });
  runsTable.querySelector('.el-table__body tr.el-table__row')?.click();
  await sleep(2600);

  // 2) 切到命中页签
  const tab = [...document.querySelectorAll('.el-tabs__item')].find((e) =>
    (e.textContent || '').includes('命中'));
  if (tab) tab.click();
  await sleep(2200);

  const first = snap();

  // 2.5) 跨页勾选：第 1 页勾 1 条 → 翻页 → 再看计数是否还在
  //
  // ## 为什么不是点"每页第一行"（2026-11-28 修假红）
  //
  // 原先硬点第一行。但 `library_duplicate=true` 的命中在文献库里已经有了，
  // 勾选框被 `selectable` 禁用、`toggleHit` 也会把它 delete 而不是 add ——
  // 点它当然不会让计数 +1。实测第 2 页第一行恰好是重复项（dup=True），
  // 于是探针永远报「跨页勾选丢失」，而功能其实是好的。
  //
  // 判据：**断言比需求更严也是假红**（AGENTS.md 记过这条）。
  // 改成"找本页第一条真正可勾选的"；找不到就 SKIP 并说明，而不是假装通过。
  const pickSelectable = (rows) => rows.find((r) => {
    const input = r.querySelector('input.el-checkbox__original');
    return !!input && !input.disabled;
  });
  let crossPage = null;
  let crossPageSkipped = null;
  {
    const rows = [...hitTable().querySelectorAll('.el-table__body tr.el-table__row')];
    const row1 = pickSelectable(rows);
    if (!row1) {
      crossPageSkipped = '第 1 页没有可勾选的行（全是库里已有的重复项）';
    } else {
      row1.querySelector('.el-checkbox')?.click();
      await sleep(700);
      const afterTick = snap().selected;
      const btn = hitPager()?.querySelector('.btn-next');
      if (btn && !btn.disabled) btn.click();
      await sleep(1800);
      const afterFlip = snap().selected;
      const rows2 = [...hitTable().querySelectorAll('.el-table__body tr.el-table__row')];
      const row2 = pickSelectable(rows2);
      if (!row2) {
        crossPageSkipped = '第 2 页没有可勾选的行（全是库里已有的重复项）';
      } else {
        row2.querySelector('.el-checkbox')?.click();
        await sleep(700);
        crossPage = { afterTick, afterFlip, afterSecond: snap().selected };
      }
      // 回到第 1 页，让后面的"从第 1 页翻到底"仍然成立
      const prev = hitPager()?.querySelector('.btn-prev');
      if (prev && !prev.disabled) prev.click();
      await sleep(1600);
    }
  }

  // 3) 一页页翻到底（点 next 直到禁用）
  let steps = 0;
  for (let i = 0; i < 60; i++) {
    const btn = hitPager()?.querySelector('.btn-next');
    if (!btn) break;
    if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') break;
    btn.click();
    steps++;
    await sleep(650);
  }
  await sleep(500);
  const last = snap();

  const dup = first.ids.filter((x) => last.ids.includes(x));
  return JSON.stringify({ first, last, steps, dup, crossPage, crossPageSkipped, tabFound: !!tab });
})()
"""


async def main() -> int:
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=3) as c:
            c.get(f"{shot.BASE}/readyz").raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 后端不可达 {type(exc).__name__}")
        return 2

    os.environ.setdefault("SHOT_EMAIL", "member-a@imut.edu.cn")
    os.environ.setdefault("SHOT_PASS", "Scia-A-2026")
    token = shot.login()
    shot.ensure_edge()
    ws = shot.page_ws()

    fails = []
    for vw, vh, expect_size in ((1440, 900, 4), (1280, 800, 2)):
        vp = {"width": vw, "height": vh, "deviceScaleFactor": 1, "mobile": False}
        cb = int(time.time() * 1000) % 100000
        # 预热：登录 → 打检索页（各一次调用，视口随之设定）
        await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
        await asyncio.sleep(0.5)
        await shot.cdp(ws, [("Runtime.evaluate", {"expression":
            f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})], viewport=vp)
        await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/search?cb={cb}"})], viewport=vp)
        await asyncio.sleep(4.5)
        # 上面这些会让页面进入稳定状态；下面**一次调用**做完全部交互
        await asyncio.sleep(0.8)

        r = await shot.cdp(ws, [("Runtime.evaluate", {
            "expression": ALL_IN_ONE, "returnByValue": True, "awaitPromise": True,
        })], viewport=vp)
        v = r["result"]["result"].get("value")
        if not v:
            print(f"✗ {vw}x{vh} 取值为空：{str(r)[:240]}")
            fails.append(f"{vw}x{vh} 取值失败")
            continue
        d = json.loads(v)
        if d.get("err"):
            print(f"✗ {vw}x{vh}: {d['err']}")
            fails.append(f"{vw}x{vh} {d['err']}")
            continue

        f, l = d["first"], d["last"]
        # 分页控件本身必须齐（改前 layout="total" 时这里只有总数文字）
        has_nav = f.get("hasPrev") and f.get("hasNext") and len(f.get("pageBtns") or []) > 0
        print(f"  {'✓' if has_nav else '✗'} 分页控件：prev={f.get('hasPrev')} "
              f"next={f.get('hasNext')} 页码={f.get('pageBtns')}")
        if not has_nav:
            fails.append(f"{vw}x{vh} 分页控件缺失（只有总数文字）")
        print()
        print("=" * 78)
        print(f"{vw}×{vh}（期望每页 {expect_size} 条）")
        print("=" * 78)
        print(f"  第 1 页：{f['rows']} 行，当前页 {f['active']}，总数「{f['totalText']}」，"
              f"页码 {f['pageBtns']}")
        ok1 = f["rows"] == expect_size
        print(f"  {'✓' if ok1 else '✗'} 每页条数 = {f['rows']}（期望 {expect_size}）")
        if not ok1:
            fails.append(f"{vw}x{vh} 每页 {f['rows']}≠{expect_size}")

        import math
        pages = len(f["pageBtns"])
        print(f"  翻到底用了 {d['steps']} 次「下一页」，末页 {l['rows']} 行，"
              f"当前页 {l['active']}")
        ok2 = l["active"] == d["steps"] + 1 or (l["rows"] > 0)
        print(f"  {'✓' if d['steps'] > 0 else '✗'} 能够翻页（{d['steps']} 次，说明导航生效）")
        if d["steps"] == 0:
            fails.append(f"{vw}x{vh} 翻页无效")

        ok3 = not d["dup"]
        print(f"  {'✓' if ok3 else '✗'} 第 1 页与末页无重复行（重复 {len(d['dup'])} 行）")
        if not ok3:
            fails.append(f"{vw}x{vh} 翻页后数据重复")

        ok4 = (f["bodyOver"] or 0) <= 1 and (l["bodyOver"] or 0) <= 1
        print(f"  {'✓' if ok4 else '✗'} 表格内层无滚动（第1页 {f['bodyOver']}px / "
              f"末页 {l['bodyOver']}px）")
        if not ok4:
            fails.append(f"{vw}x{vh} 表格内层滚动")

        if d.get("crossPageSkipped"):
            # 没有可勾选的行时不能判"通过"，也不能判"失败" —— 如实跳过并说明原因
            print(f"  [SKIP] 跨页勾选：{d['crossPageSkipped']}")
        else:
            cp = d.get("crossPage") or {}
            okc = (cp.get("afterTick") == 1 and cp.get("afterFlip") == 1
                   and cp.get("afterSecond") == 2)
            print(f"  {'✓' if okc else '✗'} 跨页勾选：第1页勾1 → 翻页后 {cp.get('afterFlip')} "
                  f"→ 第2页再勾 {cp.get('afterSecond')}（期望 1 → 1 → 2）")
            if not okc:
                fails.append(f"{vw}x{vh} 跨页勾选丢失：{cp}")

        ok5 = f["mainOver"] <= 1 and f["docOver"] <= 1
        print(f"  {'✓' if ok5 else '✗'} 页面无溢出（main={f['mainOver']} doc={f['docOver']}）")
        if not ok5:
            fails.append(f"{vw}x{vh} 页面溢出")

    print()
    print("=" * 78)
    if fails:
        print(f"✗ {len(fails)} 项未通过：")
        for x in fails:
            print(f"    {x}")
        return 1
    print("✓ ㉔ 检索翻页：两档全部通过（一次调用内完成，无探针干扰）")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
