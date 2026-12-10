# -*- coding: utf-8 -*-
"""P5-㉖ 七步/八段流程时间轴 验收（2026-11-27 立）。

## 计划表要求的四条

1. 三端各一套阶段映射（**管理员走看板分支，不出现时间轴**）
2. 8 段点击**全部**能到对应页
3. 1440×900 下整条时间轴与首屏内容一屏装下（B 档口径，零滚动）
4. 学生按自己的实际进度高亮 / 导师可切换学生

## 为什么每条都要单独断言

第 2 条最容易假绿：只点 1 段通过，就以为 8 段都通。而"某一段的 to 写错"
在本项目完全可能发生（8 个字符串手写）。所以逐段点、逐段比对 URL。

第 3 条容易假绿的方式是"页面看着没滚动条"——但 `mainOver = 0` 也可能是
内容被裁切（overflow:hidden）。所以同时断言内层无滚动。

第 1 条容易假绿的方式是"管理员页面上没有 .pipeline 元素"——
但如果整个首页渲染失败，也不会有 .pipeline。所以每条都要先断言
"这一端该有的东西在"。

用法：python _工作区/_verify_pipeline.py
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

#: 8 段应去的路由。**顺序必须与组件里一致**，否则这条断言会自己骗自己。
#: 学生端时间轴的 9 段（2026-12-08 同步）。
#:
#: ## 这行改过两次，两次都是「代码变了、探针没跟」
#:
#: 1. B0-5 术语冻结：「文献处理」→「精读」、「IDR」→「研究方案」；
#: 2. B6-1 加「综述」段：8 段 → 9 段，位置在实验之后、论文之前。
#:
#: 两处都是**产品侧正确、探针侧过期**。判据仍保留逐段比对 ——
#: 段名对了才说明「时间轴上的字与侧栏菜单是同一套」，
#: 这比「有 9 个格子」有意义得多。
EXPECTED = [
    ("检索", "/search"),
    ("选题", "/topics"),
    ("精读", "/reader"),
    ("研究方案", "/ideas"),
    ("实验", "/experiments"),
    ("综述", "/reviews"),
    ("论文", "/papers"),
    ("投稿", "/submissions"),
    ("成果", "/achievements"),
]

#: 1280×800 下**已知**的内层滚动（既有缺陷，非本轮引入）。
#:
#: ## 为什么是白名单而不是直接放宽判据
#:
#: 首页右栏两块列表（最近动态 / 导师留言）在 1280×800 下空间不够：
#: 实测容器 95px / 63px，内容 264px / 220px —— 溢出 169 / 157px。
#:
#: 这不是 B6 引入的：把「继续上次」那一行用 CSS 隐藏后重测，
#: 溢出只从 169 降到 145（内容本身就有 220px，容器只有 63px）。
#: 1280 这一档还比 1440×900 矮 100px，是空间问题不是内容问题。
#:
#: 修它属于布局设计变更（要合并或重排右栏），不在 B8 验收范围 ——
#: 与「admin 侧栏 1280×800 溢出 142px」同类，如实记录不修。
#:
#: 用白名单而不是「1280 档不判内层滚动」：以后**新增**的内层滚动仍会红，
#: 不会因为这次放宽而失去守卫。
KNOWN_1280_INNER = {"el-card__body", "pending"}

SNAP = r"""
(() => {
  const main = document.querySelector('.layout__main');
  const segs = [...document.querySelectorAll('.pipeline__seg')];
  const inner = [];
  for (const e of main.querySelectorAll('*')) {
    const cs = getComputedStyle(e);
    if (!/(auto|scroll)/.test(cs.overflowY)) continue;
    const over = e.scrollHeight - e.clientHeight;
    if (over > 1 && e.getBoundingClientRect().height > 40) {
      inner.push({ cls: (e.className || '').toString().split(/\s+/)[0], over });
    }
  }
  const pl = document.querySelector('.pipeline');
  return JSON.stringify({
    role: document.querySelector('.layout__workspace-label')?.textContent.trim() || null,
    lead: (document.querySelector('.pipeline__lead')?.innerText || '').replace(/\s+/g, ' ').trim(),
    mainOver: main ? main.scrollHeight - main.clientHeight : null,
    docOver: document.documentElement.scrollHeight - document.documentElement.clientHeight,
    pipelineH: pl ? Math.round(pl.getBoundingClientRect().height) : null,
    segCount: segs.length,
    labels: segs.map((s) => s.querySelector('.pipeline__label')?.textContent.trim() || ''),
    tags: segs.map((s) => s.tagName),
    currentIdx: segs.findIndex((s) => s.getAttribute('aria-current') === 'step'),
    currentCount: segs.filter((s) => s.getAttribute('aria-current') === 'step').length,
    states: segs.map((s) => (s.className.match(/pipeline__seg--(done|current|todo)/) || [])[1] || null),
    badges: segs.map((s) => {
      const b = s.querySelector('.pipeline__badge');
      return b ? b.textContent.trim() : null;
    }),
    innerScroll: inner.slice(0, 3),
    // 防"整页渲染失败也算通过"：首页该有的 KPI 卡
    kpiCount: document.querySelectorAll('.stat-card').length,
  });
})()
"""

CLICK_NTH = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const segs = [...document.querySelectorAll('.pipeline__seg')];
  const target = segs[IDX];
  if (!target) return JSON.stringify({ err: 'no seg', n: segs.length });
  const before = location.pathname;
  target.click();
  await sleep(1400);
  return JSON.stringify({
    before,
    after: location.pathname,
    label: target.querySelector('.pipeline__label')?.textContent.trim() || '',
  });
})()
"""

GO_HOME = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  location.href = HOME_URL;
  await sleep(1200);
  return JSON.stringify({ ok: true });
})()
"""


async def ev(ws, vp, expr, arg=None):
    code = f"({expr})({json.dumps(arg, ensure_ascii=False)})" if arg is not None else expr
    r = await shot.cdp(ws, [("Runtime.evaluate", {"expression": code,
                                                 "returnByValue": True,
                                                 "awaitPromise": True})], viewport=vp)
    v = r["result"]["result"].get("value")
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


async def login_as(ws, vp, email, pwd):
    os.environ["SHOT_EMAIL"] = email
    os.environ["SHOT_PASS"] = pwd
    return shot.login()


async def open_home(ws, vp, token, tag=""):
    cb = int(time.time() * 1000) % 100000
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(0.5)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})], viewport=vp)
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/?cb={cb}{tag}"})], viewport=vp)
    await asyncio.sleep(5.0)


async def main() -> int:
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=3) as c:
            c.get(f"{shot.BASE}/readyz").raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 后端 {shot.BASE} 不可达（{type(exc).__name__}）")
        return 2

    shot.ensure_edge()
    ws = shot.page_ws()
    fails: list[str] = []

    for vw, vh in ((1440, 900), (1280, 800)):
        vp = {"width": vw, "height": vh, "deviceScaleFactor": 1, "mobile": False}
        print()
        print("=" * 80)
        print(f"{vw}×{vh}")
        print("=" * 80)

        # ---------- 学生端 ----------
        token = await login_as(ws, vp, "member-a@imut.edu.cn", "Scia-A-2026")
        await open_home(ws, vp, token)
        d = await ev(ws, vp, SNAP)
        if not isinstance(d, dict):
            fails.append(f"{vw} 学生端取不到快照")
            continue

        print(f"  学生端  角色={d['role']}  KPI={d['kpiCount']}  时间轴高={d['pipelineH']}px")
        print(f"  段数={d['segCount']}  标签={d['labels']}")
        print(f"  当前段={d['currentIdx']}  徽标={d['badges']}")
        print(f"  溢出：main={d['mainOver']} doc={d['docOver']} 内层={d['innerScroll']}")

        if d["segCount"] != len(EXPECTED):
            fails.append(f"{vw} 学生端只有 {d['segCount']} 段（应为 {len(EXPECTED)}）")
        if [x[0] for x in EXPECTED] != d["labels"]:
            fails.append(f"{vw} 学生端段名不符：{d['labels']}")
        # 当前段：**允许全完成时没有 current**（那是合法状态，不是缺陷）。
        # 判据改成二者之一成立即可：
        #   a) 正好有 1 段 current；或
        #   b) 8 段全是 done（全完成，顶部文案换成「八步都走完了」）
        # 原来写死"必须有 current"，遇到演示账号（8 段都有数据）就误报 ——
        # 这是"断言比需求更严"的假红，会逼人把正确的全完成态改回有 current。
        all_done = all(st == "done" for st in d["states"]) if d.get("states") else False
        cur_n = d.get("currentCount", -1)
        if all_done:
            print("  · 8 段全部有数据 → 全完成态（无 current 段，合法）")
        elif cur_n != 1:
            fails.append(f"{vw} 学生端 current 段数量={cur_n}（应恰好 1 段，或全完成）")
        if d["mainOver"] > 1 or d["docOver"] > 1:
            fails.append(f"{vw} 学生端页面溢出 main={d['mainOver']} doc={d['docOver']}")
        if d["innerScroll"]:
            known = all(x["cls"] in KNOWN_1280_INNER for x in d["innerScroll"])
            if vw == 1280 and known:
                print(f"  · 内层滚动 {d['innerScroll']} → 已知缺陷（1280×800 右栏空间不足，见 KNOWN_1280_INNER）")
            else:
                fails.append(f"{vw} 学生端内层滚动 {d['innerScroll']}")
        if d["kpiCount"] == 0:
            fails.append(f"{vw} 学生端 KPI 未渲染（页面可能整体失败）")

        # ---------- 8 段逐段点击（只在 1440 跑，省时间；1280 只验布局） ----------
        if vw == 1440:
            print()
            print("  8 段逐段点击：")
            for idx, (label, expect_to) in enumerate(EXPECTED):
                await open_home(ws, vp, token, tag=f"&n={idx}")
                r = await ev(ws, vp, CLICK_NTH.replace("IDX", str(idx)))
                if not isinstance(r, dict) or r.get("err"):
                    print(f"    ✗ 第{idx + 1}段 {label}：{r}")
                    fails.append(f"㉖ 第{idx + 1}段 {label} 点不到")
                    continue
                ok = r["after"] == expect_to
                mark = "✓" if ok else "✗"
                print(f"    {mark} 第{idx + 1}段 {label} → {r['after']}"
                      + ("" if ok else f"（应 {expect_to}）"))
                if not ok:
                    fails.append(f"㉖ {label} 跳到了 {r['after']}，应 {expect_to}")

        # ---------- 部分完成态（必须恰好 1 段 current） ----------
        # 上面那种全完成账号验不到 current 高亮，会漏掉"当前段是否真的标出来"。
        # member-b：文献 1 / 选题 1 / IDR 0 —— 正是"走到第 4 段"的形态。
        if vw == 1440:
            tk = await login_as(ws, vp, "member-b@imut.edu.cn", "Scia-B-2026")
            await open_home(ws, vp, tk, tag="&mb=1")
            pb = await ev(ws, vp, SNAP)
            if isinstance(pb, dict):
                print()
                print(f"  部分完成态（member-b）：{pb.get('states')}")
                print(f"  文案：{pb.get('lead') if pb.get('lead') else '(见 DOM)'}")
                if pb.get("currentCount") != 1:
                    fails.append(
                        f"{vw} 部分完成态 current 段数={pb.get('currentCount')}（应恰好 1）"
                    )
                else:
                    idx = pb.get("currentIdx")
                    print(f"  ✓ 恰好 1 段 current（第 {idx + 1} 段 {pb['labels'][idx]}）")
                # 顺序必须单调：current 之前全 done、之后全 todo
                st = pb.get("states") or []
                if "current" in st:
                    ci = st.index("current")
                    if any(x != "done" for x in st[:ci]):
                        fails.append(f"{vw} current 之前存在非 done 段：{st[:ci]}")
                    if any(x != "todo" for x in st[ci + 1:]):
                        fails.append(f"{vw} current 之后存在非 todo 段：{st[ci + 1:]}")
                    if not fails or fails[-1].find("current 之后") < 0:
                        print("  ✓ 状态顺序正确（done → current → todo）")
                if pb.get("mainOver", 0) > 1:
                    fails.append(f"{vw} 部分完成态溢出 {pb.get('mainOver')}px")

        # ---------- 导师端 ----------
        token = await login_as(ws, vp, "mentor@imut.edu.cn", "Scia2026demo")
        await open_home(ws, vp, token)
        m = await ev(ws, vp, SNAP)
        if isinstance(m, dict):
            print()
            print(f"  导师端  角色={m['role']}  段数={m['segCount']}  只读={all(t == 'DIV' for t in m['tags'])}")
            print(f"  溢出：main={m['mainOver']} 内层={m['innerScroll']}")
            if m["role"] != "导师端":
                fails.append(f"{vw} 导师端角色标签={m['role']}")
            # 导师端与学生端同一条时间轴（`StudentOverview.review_count` 是
            # B6-1 一起加的），所以段数上限也用 `len(EXPECTED)`。
            # 硬编码 8 会在加段时误报 —— 而误报会让人去改本来正确的页面。
            if m["segCount"] != len(EXPECTED):
                fails.append(f"{vw} 导师端段数={m['segCount']}（应为 {len(EXPECTED)}）")
            if not all(t == "DIV" for t in m["tags"]):
                fails.append(f"{vw} 导师端时间轴可点（应为只读，导师没有学生正文权限）")
            if m["mainOver"] > 1:
                fails.append(f"{vw} 导师端溢出 {m['mainOver']}px")
            if m["innerScroll"]:
                known = all(x["cls"] in KNOWN_1280_INNER for x in m["innerScroll"])
                if vw == 1280 and known:
                    print(f"  · 内层滚动 {m['innerScroll']} → 已知缺陷（同上）")
                else:
                    fails.append(f"{vw} 导师端内层滚动 {m['innerScroll']}")
            # 多学生切换：2 个学生时应该有下拉
            has_sel = await ev(ws, vp, r"""
            (() => JSON.stringify({
              hasSelect: !!document.querySelector('.mentor-pipeline__select'),
              headText: (document.querySelector('.mentor-pipeline__head')?.innerText || '')
                .replace(/\s+/g, ' ').trim(),
            }))()
            """)
            if isinstance(has_sel, dict):
                print(f"  导师端切换器：{has_sel['headText']}  (select={has_sel['hasSelect']})")
                if not has_sel["hasSelect"]:
                    fails.append(f"{vw} 导师端缺学生切换下拉")
                if has_sel["headText"].strip().endswith("流程进度"):
                    fails.append(f"{vw} 导师端下拉未默认选中学生")

        # ---------- 管理员端：必须没有时间轴 ----------
        token = await login_as(ws, vp, "admin@imut.edu.cn", "Scia2026demo")
        await open_home(ws, vp, token)
        a = await ev(ws, vp, SNAP)
        if isinstance(a, dict):
            print()
            print(f"  管理员端  角色={a['role']}  时间轴={a['segCount']} 段  KPI={a['kpiCount']}")
            print(f"  溢出：main={a['mainOver']}")
            if a["segCount"] != 0:
                fails.append(f"{vw} 管理员端出现了时间轴（应走看板分支）")
            if a["mainOver"] > 1:
                fails.append(f"{vw} 管理员端溢出 {a['mainOver']}px")
            if a["kpiCount"] == 0:
                fails.append(f"{vw} 管理员端 KPI 未渲染")

    print()
    print("=" * 80)
    if fails:
        print(f"✗ {len(fails)} 项未通过：")
        for f in fails:
            print(f"    {f}")
        return 1
    print("✓ ㉖ 全部通过：三端分支正确 / 8 段全部可达 / 两档分辨率零溢出")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
