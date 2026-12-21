# -*- coding: utf-8 -*-
"""P3-⑱ 撤销机制验收（2026-11-25 立）。

## 三条断言

| 段 | 场景 | 要求 |
|---|---|---|
| A | 批量归属（可逆） | 计数**先真的变**（金融 −2 / 会计 +2），点撤销后**回到原值** |
| B | 删草稿（不可逆） | 1.2 秒时接口里还在（请求还没发）；撤销后再等 6.5 秒仍在 |
| C | 删草稿不撤销 | 窗口到期后真的删掉 |

A 为什么要"先真的变"：v1 只验证了 toast 里有「撤销」四个字，
选中的两篇本来就在目标方向，计数没变，"还原"当然成立 —— 等于没验证。
现在先筛到「金融」再选两篇归到「会计」，计数必须 −2/+2，撤销后必须回到原值。

## 2026-12-21 终验：数据前提又过期了（演示库 12-17 换成财经语料）
- 研究方向已不是「材料 / 金融」，而是 会计 / 审计 / 金融 / 财政税收 / 统计学 / 数字经济。
- `.lib-projects__item` 同时被「研究方向」和「智能分类」两组用；原来的
  `includes('材料')` 先命中了智能分类「待补全文的材料类」（筛出来 0 行 → rows<2）。
  改为限定在 `[aria-label="按研究方向筛选"]` 组内找。
- **演示库 6 个方向全归 admin**，而批量归属以前只认「自己的方向」→ member-a 选哪个都
  404「研究方向不存在」；同时批量归属按 `visible_condition` 选文献，能把 admin 的 team
  文献改走（后端 2026-12-21 已修：归属目标 = 同校可见方向、只改自己的文献）。
  探针随之改成**自己导入两篇文献当靶子**（自己的文献、自己的标题 → 用搜索框筛出来），
  归到 admin 的「金融」→ 撤销 → 再删掉这两篇（与 B/C「靶子必须自建」同一原则）。

## 教训：靶子必须自建

第一版直接删演示库里的真实论文草稿来验 C，两轮跑下来删掉了两篇演示论文，
**且无法恢复**（git HEAD 里的 DB 还没有 paper_drafts 表，也没有 WAL 残留）。

所以 B/C 现在先 POST /papers 造一篇「E2E 撤销测试（临时，可删）」当靶子，
测完自动清理。**验证删除逻辑的脚本，永远不要拿真实数据当靶子。**

## 用法

```bash
python _工作区/_verify_undo.py        # 三段全跑，需后端在 8000
python _工作区/_verify_undo.py a      # 只跑指定段
```

退出码：0 全通过 / 1 有失败
"""
import asyncio
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

# 用脚本自身位置反推，**不要写死绝对路径**：
# 这一处原本是 `Path(r"C:/Users/Huajixia-Li/Desktop/科研辅助agent/_工作区")`，
# 项目目录一改名就 import 失败（`_shot.py` 找不到），而报错信息只会说
# "No module named shot"，很容易被误判成脚本坏了。
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("shot", HERE / "_shot.py")
shot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shot)

ONLY = sys.argv[1] if len(sys.argv) > 1 else "all"


async def ev(ws, vp, expr, arg=None):
    # 传了 arg 就当成"函数 + 立即调用"：CLICK_PROJECT / PICK_TARGET 是这类
    code = f"({expr})({json.dumps(arg, ensure_ascii=False)})" if arg is not None else expr
    r = await shot.cdp(ws, [("Runtime.evaluate", {"expression": code,
                                                 "returnByValue": True,
                                                 "awaitPromise": True})], viewport=vp)
    res = r["result"]["result"]
    if res.get("subtype") == "error":
        return {"jsError": res.get("description", "")[:200]}
    v = res.get("value")
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


async def page(ws, vp, token, route):
    cb = int(time.time() * 1000) % 100000
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}/login"})], viewport=vp)
    await asyncio.sleep(0.4)
    await shot.cdp(ws, [("Runtime.evaluate", {"expression":
        f"localStorage.clear();localStorage.setItem('{shot.TOKEN_KEY}','{token}');'ok'"})], viewport=vp)
    await shot.cdp(ws, [("Page.navigate", {"url": f"{shot.BASE}{route}?cb={cb}"})], viewport=vp)


CLICK_PROJECT = r"""
(name) => {
  const group = document.querySelector('[aria-label="按研究方向筛选"]') || document;
  const items = [...group.querySelectorAll('.lib-projects__item')];
  const hit = items.find(e => (e.textContent || '').includes(name));
  if (!hit) return JSON.stringify({ err: 'not found', names: items.map(e => (e.textContent||'').trim().slice(0,12)) });
  hit.click();
  return JSON.stringify({ clicked: (hit.textContent || '').trim().slice(0, 20) });
}
"""

SELECT_TWO = r"""
(() => {
  const rows = [...document.querySelectorAll('.el-table__body .el-checkbox')];
  if (rows.length < 2) return JSON.stringify({ err: 'rows<2', n: rows.length });
  rows[0].click(); rows[1].click();
  return JSON.stringify({ ok: true, rows: rows.length });
})()
"""

OPEN_BATCH_SELECT = r"""
(() => {
  const sel = [...document.querySelectorAll('.el-select')].find(e =>
    (e.querySelector('.el-select__placeholder')?.textContent || '').trim() === '归到…');
  if (!sel) return JSON.stringify({ err: 'no batch select' });
  const w = sel.querySelector('.el-select__wrapper') || sel;
  w.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
  w.click();
  return JSON.stringify({ ok: true });
})()
"""

PICK_TARGET = r"""
(name) => {
  const items = [...document.querySelectorAll('.el-select-dropdown__item')]
    .filter(e => e.getBoundingClientRect().height > 0)
    .filter(e => (e.textContent || '').includes('篇'));
  const hit = items.find(e => (e.textContent || '').includes(name));
  if (!hit) return JSON.stringify({ err: 'no target', labels: items.map(e => (e.textContent||'').trim()) });
  hit.click();
  return JSON.stringify({ picked: (hit.textContent || '').trim() });
}
"""

SEARCH = r"""
(q) => {
  const inp = document.querySelector('.face-bar__search input');
  if (!inp) return JSON.stringify({ err: 'no search input' });
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  set.call(inp, q);
  inp.dispatchEvent(new Event('input', { bubbles: true }));
  const btn = [...document.querySelectorAll('.face-bar .el-input-group__append button')]
    .find(b => (b.textContent || '').trim() === '查询');
  if (btn) btn.click(); else inp.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', bubbles: true }));
  return JSON.stringify({ ok: true });
}
"""

CLICK_UNDO = r"""
(() => {
  const btns = [...document.querySelectorAll('.undo-toast__btn')]
    .filter(e => e.getBoundingClientRect().height > 0);
  if (!btns.length) return JSON.stringify({ err: 'no undo btn' });
  btns[btns.length - 1].click();
  return JSON.stringify({ ok: true });
})()
"""

TOASTS = r"""
(() => JSON.stringify([...document.querySelectorAll('.el-message')]
  .filter(e => e.getBoundingClientRect().height > 0)
  .map(e => (e.textContent || '').trim().slice(0, 50))))()
"""

DRAFT_DELETE_BY_TITLE = r"""
(title) => {
  /* 2026-12-08 更新选择器：论文页在 B4/B5 重做过，草稿从「卡片」
     （`.draft-card`）改成轴内列表行（`.draft-row`）。旧类名**已从代码里
     完全消失**，所以 `card not found` 且 `have: []` —— 看起来像功能坏了，
     实际是探针找不到元素。
     判断依据：`useUndoable` + 「5 秒撤销 toast」在 PaperView 里仍在。 */
  const cards = [...document.querySelectorAll('.draft-row')];
  const card = cards.find(c => (c.querySelector('.draft-row__title')?.textContent || '').includes(title));
  if (!card) return JSON.stringify({ err: 'card not found', have: cards.map(c => (c.querySelector('.draft-row__title')?.textContent||'').trim().slice(0,16)) });
  const btn = [...card.querySelectorAll('.el-button')].find(b => (b.textContent || '').includes('删除'));
  if (!btn) return JSON.stringify({ err: 'no btn' });
  btn.click();
  return JSON.stringify({ ok: true, title: (card.querySelector('.draft-card__title')?.textContent || '').trim() });
}
"""


def api_counts(token, names):
    import httpx

    with httpx.Client(trust_env=False, timeout=8,
                      headers={"Authorization": f"Bearer {token}"}) as c:
        projs = c.get(f"{shot.BASE}/api/v1/library/projects").json()["items"]
        out = {p["name"]: p["document_count"] for p in projs}
        return {n: next((v for k, v in out.items() if n in k), None) for n in names}, out


def _project_id_by_name(token, name: str) -> str:
    import httpx

    with httpx.Client(trust_env=False, timeout=8,
                      headers={"Authorization": f"Bearer {token}"}) as c:
        items = c.get(f"{shot.BASE}/api/v1/library/projects").json()["items"]
        hit = next((p for p in items if p["name"] == name), None)
        if hit is None:
            raise RuntimeError(f"找不到方向「{name}」：{[p['name'] for p in items]}")
        return hit["id"]


def create_fixture_docs(token, title_prefix: str, project_id: str, n: int = 2) -> list[str]:
    """造 n 篇**自己的一次性文献**当靶子（归进 project_id）。"""
    import httpx

    ids: list[str] = []
    with httpx.Client(trust_env=False, timeout=15,
                      headers={"Authorization": f"Bearer {token}"}) as c:
        for i in range(n):
            r = c.post(f"{shot.BASE}/api/v1/library/documents/import", json={
                "source_type": "manual",
                "items": [{"title": f"{title_prefix}-{i + 1}", "authors": ["E2E"], "year": 2026}],
                "project_id": project_id,
            })
            if r.status_code not in (200, 201):
                raise RuntimeError(f"建夹具文献失败 {r.status_code}: {r.text[:160]}")
            ids.extend(x["id"] for x in r.json()["created"])
    return ids


def delete_fixture_docs(token, doc_ids: list[str]) -> None:
    import httpx

    with httpx.Client(trust_env=False, timeout=15,
                      headers={"Authorization": f"Bearer {token}"}) as c:
        for did in doc_ids:
            c.delete(f"{shot.BASE}/api/v1/library/documents/{did}")


def create_fixture_draft(token) -> str:
    """造一篇**一次性**草稿当靶子。

    为什么必须自建：上一版直接删真实草稿，两轮跑下来把演示库的两篇论文删掉了，
    而且没有备份可恢复（HEAD 里的 DB 还没有 paper_drafts 表）。
    **验证删除逻辑的测试，绝不能拿真实数据当靶子** —— 这就是教训。
    """
    import httpx

    with httpx.Client(trust_env=False, timeout=10,
                      headers={"Authorization": f"Bearer {token}"}) as c:
        r = c.post(f"{shot.BASE}/api/v1/papers",
                   json={"title": "E2E 撤销测试（临时，可删）", "target_venue": None})
        if r.status_code not in (200, 201):
            raise RuntimeError(f"建夹具失败 {r.status_code}: {r.text[:160]}")
        return r.json()["id"]


def delete_fixture_draft(token, draft_id: str) -> None:
    import httpx

    with httpx.Client(trust_env=False, timeout=10,
                      headers={"Authorization": f"Bearer {token}"}) as c:
        c.delete(f"{shot.BASE}/api/v1/papers/{draft_id}")


def draft_count(token):
    """草稿总数。**接口异常必须抛** —— 第一版路径写错返回 None，
    结果 `None == None` 让断言空过，"撤销有效"是假的。"""
    import httpx

    with httpx.Client(trust_env=False, timeout=8,
                      headers={"Authorization": f"Bearer {token}"}) as c:
        r = c.get(f"{shot.BASE}/api/v1/papers", params={"page": 1, "page_size": 100})
        if r.status_code != 200:
            raise RuntimeError(f"GET /api/v1/papers → {r.status_code}: {r.text[:120]}")
        body = r.json()
        items = body.get("items", body if isinstance(body, list) else [])
        total = body.get("total", len(items))
        return int(total)


async def main():
    shot.ensure_edge()
    ws = shot.page_ws()
    os.environ["SHOT_EMAIL"] = "member-a@imut.edu.cn"
    os.environ["SHOT_PASS"] = "Scia-A-2026"
    token = shot.login()
    vp = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}
    await shot.cdp(ws, [("Network.enable", {}),
                        ("Network.setCacheDisabled", {"cacheDisabled": True})], viewport=vp)

    results = {}

    if ONLY in ("all", "a"):
        print("=" * 84)
        print("A. 批量归属 + 撤销（要求计数先真的变、再回到原值）")
        print("=" * 84)
        TITLE = "E2E 撤销测试文献"
        fin_pid = _project_id_by_name(token, "金融")
        acc_pid = _project_id_by_name(token, "会计")
        fx_ids = create_fixture_docs(token, TITLE, fin_pid, 2)
        print(f"  夹具文献 2 篇（归在「金融」，自己所有，测完删）：{[i[:8] for i in fx_ids]}")
        before, _ = api_counts(token, ("金融", "会计"))
        print(f"  改前：{before}")

        await page(ws, vp, token, "/library")
        await asyncio.sleep(4.2)
        print("  搜夹具标题:", await ev(ws, vp, SEARCH, TITLE))
        await asyncio.sleep(2.4)
        print("  选前两行:", await ev(ws, vp, SELECT_TWO))
        await asyncio.sleep(0.9)
        print("  开下拉:", await ev(ws, vp, OPEN_BATCH_SELECT))
        await asyncio.sleep(0.9)
        print("  选目标:", await ev(ws, vp, PICK_TARGET, "会计"))
        await asyncio.sleep(2.0)

        mid, _ = api_counts(token, ("金融", "会计"))
        toast = await ev(ws, vp, TOASTS)
        print(f"  改后：{mid}   toast={toast}")
        changed = (mid["金融"] == (before["金融"] or 0) - 2 and mid["会计"] == (before["会计"] or 0) + 2)
        has_undo = isinstance(toast, list) and any("撤销" in t for t in toast)
        print(f"  计数真的变了: {changed}   有撤销按钮: {has_undo}")

        print("  点撤销:", await ev(ws, vp, CLICK_UNDO))
        await asyncio.sleep(2.6)
        after, _ = api_counts(token, ("金融", "会计"))
        print(f"  撤销后：{after}")
        restored = after == before
        print(f"  → 还原到原值: {restored}")
        results["A"] = bool(changed and has_undo and restored)
        delete_fixture_docs(token, fx_ids)
        print("  夹具文献已删除")

    if ONLY in ("all", "b", "c"):
        print()
        print("=" * 84)
        print("B/C. 删草稿：撤销则保留，不撤销则 5 秒后真删")
        print("==== 靶子是自己新建的一次性草稿，不碰演示数据 ====")
        print("=" * 84)
        FIXTURE = "E2E 撤销测试"
        real_before = draft_count(token)
        fx_id = create_fixture_draft(token)
        print(f"  新建夹具草稿 {fx_id[:8]}…；演示库原有 {real_before} 篇")

        await page(ws, vp, token, "/papers")
        await asyncio.sleep(4.6)

        # --- B：删了立刻撤销 ---
        print("  点删除:", await ev(ws, vp, DRAFT_DELETE_BY_TITLE, FIXTURE))
        await asyncio.sleep(1.2)
        toast = await ev(ws, vp, TOASTS)
        print(f"  toast：{toast}")
        has_undo = isinstance(toast, list) and any("撤销" in t for t in toast)
        n1 = draft_count(token)
        print(f"  1.2 秒时草稿数：{n1}（含夹具，应仍为 {real_before + 1}，请求还没发）")

        print("  点撤销:", await ev(ws, vp, CLICK_UNDO))
        await asyncio.sleep(6.5)        # 越过 5 秒窗口
        n2 = draft_count(token)
        print(f"  撤销并等 6.5 秒后：{n2}（夹具应仍在 → {real_before + 1}）")
        b_ok = bool(has_undo and n1 == real_before + 1 and n2 == real_before + 1)
        print(f"  → B {'✓ 撤销有效，且窗口过后没有偷偷删' if b_ok else '✗ 失败'}")
        results["B"] = b_ok

        # --- C：删了不撤销，窗口到期应真删 ---
        print("  再点删除（这次不撤销）:", await ev(ws, vp, DRAFT_DELETE_BY_TITLE, FIXTURE))
        await asyncio.sleep(7.0)
        n3 = draft_count(token)
        print(f"  7 秒后：{n3}（应回到 {real_before}）")
        c_ok = n3 == real_before
        print(f"  → C {'✓ 到期后确实删除了' if c_ok else '✗ 到期没有删除'}")
        results["C"] = c_ok

        # 保险：夹具若还在，清掉，别留在演示库
        if n3 == real_before + 1:
            delete_fixture_draft(token, fx_id)
            print("  （夹具残留，已清理）")

    print()
    print("=" * 84)
    print("  ".join(f"{k}={'通过' if v else '失败'}" for k, v in results.items()))
    print("=" * 84)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
