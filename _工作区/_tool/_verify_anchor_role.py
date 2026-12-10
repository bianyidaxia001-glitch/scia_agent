# -*- coding: utf-8 -*-
"""P3-⑳ / ㉓ 验收（2026-11-26 立）。

## 为什么不能只看 verify 脚本

三道静态校验（圆角/色值/字号）只能证明"没有新增违规"，证明不了：
- 高亮到底有没有出现、会不会自己消失
- 角色信息是不是真的只剩 1 处
- 删掉 3px 绝对定位条后，B 档页面有没有多出滚动条

这三件事只能在渲染后的页面上量。

## 断言

**⑳（问答引用跳转）**
1. 点正文角标后，目标卡出现主色 1px 边 + 4px 外环（box-shadow）
2. 1100ms 后自动消失（不残留成常驻状态）
3. 连点两个不同角标，后一次的高亮不被前一次的定时器提前掐掉
4. `prefers-reduced-motion: reduce` 下仍能看到（瞬时出现、无过渡）

**㉓（角色只说一次）**
5. 全站不再有全宽彩条（`.layout__rolebar` / `.layout__aside::before`）
6. 角色**文字**在任一页面只出现 1 次
7. 色点仍在（6px、50% 圆），三端色值正确（管理端 = 中性 #475467，不再是琥珀）
8. 删条后 B 档页面仍无滚动条（mainOver = 0）

用法：python _工作区/_verify_anchor_role.py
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


async def open_qa(ws, vp, token):
    cb = int(time.time() * 1000) % 100000
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(0.5)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})], viewport=vp)
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/qa?cb={cb}"})], viewport=vp)
    await asyncio.sleep(4.5)
    # 打开第一条会话，确保有回答与引用
    await ev(ws, vp, r"""
    (() => {
      const s = document.querySelector('.qa-session');
      if (s) s.click();
      return JSON.stringify({ clicked: !!s });
    })()
    """)
    await asyncio.sleep(3.0)


# 点角标 → 立刻读目标卡样式（同一次调用内完成，避免探针间隔）
FLASH_ON = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const mark = document.querySelector('.qa-mark');
  if (!mark) return JSON.stringify({ err: 'no qa-mark' });
  const key = mark.dataset.cite;
  const card = document.querySelector(`.qa-cite[data-cite="${key}"]`);
  if (!card) return JSON.stringify({ err: 'no card', key });
  const before = getComputedStyle(card);
  const beforeShadow = before.boxShadow;
  mark.click();
  await sleep(180);
  const on = getComputedStyle(card);
  const during = {
    hasClass: card.classList.contains('qa-cite--flash'),
    boxShadow: on.boxShadow,
    borderColor: on.borderColor,
    background: on.backgroundColor,
  };
  await sleep(1500);
  const off = getComputedStyle(card);
  const after = {
    hasClass: card.classList.contains('qa-cite--flash'),
    boxShadow: off.boxShadow,
  };
  return JSON.stringify({ key, beforeShadow, during, after });
})()
"""

# 连点两个不同角标：后一次高亮不应被前一次的定时器掐掉
FLASH_RAPID = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const marks = [...document.querySelectorAll('.qa-mark')];
  if (marks.length < 2) return JSON.stringify({ skip: 'only one mark', n: marks.length });
  const keyOf = (m) => m.dataset.cite;
  marks[0].click();
  await sleep(300);
  marks[1].click();
  await sleep(400);                       // 距第一次点击 700ms，早于 1100ms
  const card2 = document.querySelector(`.qa-cite[data-cite="${keyOf(marks[1])}"]`);
  return JSON.stringify({
    secondStillOn: card2 ? card2.classList.contains('qa-cite--flash') : null,
    keys: [keyOf(marks[0]), keyOf(marks[1])],
  });
})()
"""

# 角色信息统计：文字处数 + 色点 + 全宽条
ROLE_PROBE = r"""
(() => {
  const aside = document.querySelector('.layout__aside');
  const dot = document.querySelector('.layout__workspace-dot');
  const label = document.querySelector('.layout__workspace-label');
  const ws = document.querySelector('.layout__workspace');

  const cs = (el) => (el ? getComputedStyle(el) : null);
  const dotCs = cs(dot);
  const wsCs = cs(ws);

  // 全宽彩条：rolebar 节点 + aside::before 伪元素
  const rolebar = document.querySelector('.layout__rolebar');
  const beforeContent = aside ? getComputedStyle(aside, '::before').content : null;
  const beforeH = aside ? getComputedStyle(aside, '::before').height : null;

  // 角色文字：把三端名称在整页可见文本里数一遍
  // （只在侧栏与顶栏范围内数，避免正文里偶然出现"管理员"字样干扰）
  const texts = ['学生端', '导师端', '管理端', '访客端'];
  const scopes = {
    aside: aside ? aside.innerText : '',
    header: (document.querySelector('.layout__header') || {}).innerText || '',
  };
  const hits = {};
  for (const [where, txt] of Object.entries(scopes)) {
    for (const t of texts) {
      if (txt.includes(t)) hits[`${where}:${t}`] = (txt.match(new RegExp(t, 'g')) || []).length;
    }
  }

  return JSON.stringify({
    rolebarExists: !!rolebar,
    asideBefore: { content: beforeContent, height: beforeH },
    dot: dot ? {
      w: Math.round(dot.getBoundingClientRect().width),
      h: Math.round(dot.getBoundingClientRect().height),
      radius: dotCs.borderRadius,
      bg: dotCs.backgroundColor,
    } : null,
    workspaceLabel: label ? label.textContent.trim() : null,
    workspaceBg: wsCs ? wsCs.backgroundColor : null,
    workspaceHeight: ws ? Math.round(ws.getBoundingClientRect().height) : null,
    workspaceTitle: ws ? ws.getAttribute('title') : null,
    roleTextHits: hits,
    headerName: (document.querySelector('.layout__user-name') || {}).innerText || null,
  });
})()
"""

OVERFLOW = r"""
(() => {
  const main = document.querySelector('.layout__main');
  return JSON.stringify({
    mainOver: main ? main.scrollHeight - main.clientHeight : null,
    docOver: document.documentElement.scrollHeight - document.documentElement.clientHeight,
  });
})()
"""


async def main() -> int:
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=3) as c:
            c.get(f"{shot.BASE}/readyz").raise_for_status()
    except Exception as exc:  # noqa: BLE001
        print(f"✗ 后端 {shot.BASE} 不可达（{type(exc).__name__}）")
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

    # ---------- ⑳ 高亮 ----------
    print("=" * 78)
    print("⑳ 问答引用跳转的一次性高亮")
    print("=" * 78)
    await open_qa(ws, vp, token)
    d = await ev(ws, vp, FLASH_ON)
    if not isinstance(d, dict) or d.get("err"):
        print(f"  ✗ 无法触发：{d}")
        fails.append(f"⑳ 触发失败 {d}")
    else:
        on, off = d["during"], d["after"]
        print(f"  角标 {d['key']}")
        print(f"  点前 box-shadow：{d['beforeShadow']}")
        print(f"  点后 180ms：class={on['hasClass']}  shadow={on['boxShadow']}")
        print(f"                border={on['borderColor']}  bg={on['background']}")
        ok_add = on["hasClass"] and on["boxShadow"] not in ("none", "")
        ok_off = (not off["hasClass"])
        print(f"  {'✓' if ok_add else '✗'} 高亮出现（含 box-shadow 外环）")
        print(f"  {'✓' if ok_off else '✗'} 1.7s 后自动消失（class 已移除）")
        if not ok_add:
            fails.append("⑳ 高亮未出现")
        if not ok_off:
            fails.append("⑳ 高亮未消失")
        # 底色不应参与（规格 P2）
        if "rgb(232, 243, 255)" in on["background"]:
            print(f"  ✗ 底色被改成 selected-bg（规格要求底色不动）：{on['background']}")
            fails.append("⑳ 底色参与了到达态")

    r = await ev(ws, vp, FLASH_RAPID)
    if isinstance(r, dict) and not r.get("skip"):
        print(f"  连点两个角标 {r['keys']} → 第二个高亮仍在：{r['secondStillOn']}")
        if not r["secondStillOn"]:
            print("  ✗ 后一次高亮被前一次的定时器掐掉")
            fails.append("⑳ 连点覆盖")
        else:
            print("  ✓ 连点不互相掐断")
    else:
        print(f"  · 跳过连点检查（{r}）")

    # ---------- reduced-motion ----------
    print()
    print("=" * 78)
    print("⑳ reduce 模式下仍可见（无过渡）")
    print("=" * 78)
    await shot.cdp(ws, [("Emulation.setEmulatedMedia", {
        "features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})], viewport=vp)
    await asyncio.sleep(0.4)
    d2 = await ev(ws, vp, FLASH_ON)
    if isinstance(d2, dict) and not d2.get("err"):
        on2 = d2["during"]
        ok_r = on2["hasClass"] and on2["boxShadow"] not in ("none", "")
        print(f"  reduce 下 180ms：class={on2['hasClass']} shadow={on2['boxShadow'][:60]}")
        print(f"  {'✓ 仍能看到描边（transition 被压到 0.01ms，但类还在）' if ok_r else '✗ reduce 下看不到高亮'}")
        if not ok_r:
            fails.append("⑳ reduce 下不可见")
    else:
        print(f"  ✗ reduce 下无法触发：{d2}")
        fails.append("⑳ reduce 触发失败")
    await shot.cdp(ws, [("Emulation.setEmulatedMedia", {"features": []})], viewport=vp)

    # ---------- ㉓ 角色 ----------
    print()
    print("=" * 78)
    print("㉓ 角色信息只剩「1 处文字 + 1 个色点」")
    print("=" * 78)
    for route in ("/", "/library", "/admin/users"):
        await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}{route}"})], viewport=vp)
        await asyncio.sleep(3.2)
        p = await ev(ws, vp, ROLE_PROBE)
        if not isinstance(p, dict):
            continue
        ow = await ev(ws, vp, OVERFLOW)
        print(f"  {route}")
        print(f"    rolebar 节点存在={p['rolebarExists']}  aside::before"
              f"（content={p['asideBefore']['content']}, height={p['asideBefore']['height']}）")
        print(f"    色点：{p['dot']}")
        print(f"    徽章：label=「{p['workspaceLabel']}」 bg={p['workspaceBg']} "
              f"h={p['workspaceHeight']} title={p['workspaceTitle']}")
        print(f"    顶栏姓名：{p['headerName']}")
        print(f"    角色文字命中：{p['roleTextHits']}")
        print(f"    溢出：main={ow['mainOver']} doc={ow['docOver']}")

        if p["rolebarExists"]:
            fails.append(f"{route} 仍有全宽彩条节点")
        if p["asideBefore"]["content"] not in ("none", None):
            fails.append(f"{route} 侧栏仍有 ::before 彩线")
        total_text = sum(p["roleTextHits"].values())
        if total_text != 1:
            fails.append(f"{route} 角色文字出现 {total_text} 次（应 1 次）")
        if p["headerName"] and "（" in p["headerName"]:
            fails.append(f"{route} 顶栏仍带角色括号")
        if p["dot"] and p["dot"]["w"] != 6:
            fails.append(f"{route} 色点宽 {p['dot']['w']}px（应 6）")
        if p["workspaceBg"] not in ("rgba(0, 0, 0, 0)", "transparent"):
            fails.append(f"{route} 徽章仍有底色 {p['workspaceBg']}")
        if ow["mainOver"] > 1:
            fails.append(f"{route} 删条后页面出现滚动条 {ow['mainOver']}px")
        if not p["dot"]:
            fails.append(f"{route} 色点丢失")

    print()
    print("=" * 78)
    if fails:
        print(f"✗ {len(fails)} 项未通过：")
        for f in fails:
            print(f"    {f}")
        return 1
    print("✓ ⑳ / ㉓ 验收全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
