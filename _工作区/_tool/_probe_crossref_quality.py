"""探针：Crossref 抓到的财经文献，元数据够不够撑起「可检索 / 可精读」？

## 这个脚本验证出了两条硬结论（2026-12-12 实测，别再重新踩）

### ① 按刊名搜会跑偏，必须用 ISSN

`query.container-title` 是**模糊匹配**，实测结果：

| 你搜的刊 | 实际返回的刊 |
|---|---|
| The Accounting Review | Australian / Korean / European / Pacific Accounting Review（**没有一篇是目标刊**） |
| The Journal of Finance | `Finance`（另一本刊） |
| Journal of Public Economics | `Public Sector Economics` |
| Journal of Financial Economics | `Financial Economics Research` 等（不是目标刊） |

改成 `filter=issn:0001-4826` 之后，20/20 全是目标刊。
**ISSN 不要靠记忆写** —— 先用 `GET /journals?query=<刊名>` 核对（本脚本的 `resolve_issn()` 就是干这个的）。

### ② 摘要覆盖率由**出版社**决定，不是由学科决定

同一批 ISSN 精确过滤、同样 rows=25、2015 年起：

| 出版社 | 例刊 | 摘要率 |
|---|---|---|
| Elsevier | Journal of Financial Economics / Journal of Public Economics / Journal of Econometrics / JBES | **0%** |
| Wiley | Auditing: AJPT 68% / Financial Management 85% / Fiscal Studies 85% / JAE 95% / Econometrica 15%（例外） | 多数 68–95% |
| Cambridge | JFQA **90%** | 高 |
| Oxford | Review of Financial Studies 55% | 中 |
| AAA / INFORMS | The Accounting Review 65% / MIS Quarterly **100%** / ISR 80% | 高 |

六个方向原始选刊合计只有 **36%** 有摘要；**把 Elsevier 那几本换掉之后，每个方向都能做到 ≥55%**。

## 为什么摘要率是硬指标，不是"锦上添花"

库里没有 `file_key` 的文献，`ensure_chunks` 切的就是**摘要**——那是它唯一可检索的内容。
摘要为空 = 这篇文献在检索里几乎不存在，点进阅读器也只有「还没挂原文」的空态。

所以**抓文献时先看摘要率，再谈篇数**。200 篇没摘要的，不如 80 篇有摘要的。

## 用法

    D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_tool/_probe_crossref_quality.py
    # 加 --resolve "Journal of Finance"  → 只查某个刊名的 ISSN

只读外部 API，不写库、不需要后端在跑。
"""

from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter

# 本机有代理（7890），urllib 默认会读环境变量里的代理，行为不稳定。
# Crossref 在公网，不需要代理，显式绕开。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
MAIL = "scia-probe@example.com"
UA = f"SCIA-corpus-probe/1.0 (mailto:{MAIL})"
WORKS = "https://api.crossref.org/works"
JOURNALS = "https://api.crossref.org/journals"

#: **已避开 Elsevier**（它一律不给摘要）。ISSN 均经 `resolve_issn()` 核对过。
TARGETS: dict[str, list[tuple[str, str]]] = {
    "会计": [("The Accounting Review", "0001-4826"), ("Journal of Accounting and Economics", "0165-4101")],
    "审计": [("Auditing: AJPT", "0278-0380"), ("International Journal of Auditing", "1090-6738")],
    "金融": [("Journal of Financial and Quantitative Analysis", "0022-1090"), ("Financial Management", "0046-3892")],
    "财税": [("Fiscal Studies", "0143-5671")],
    "统计": [("Journal of Applied Econometrics", "0883-7252")],
    "数字经济": [("MIS Quarterly", "0276-7783"), ("Information Systems Research", "1047-7047")],
}


def _get(url: str, timeout: int = 40) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with _OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def resolve_issn(name: str) -> list[tuple[str, list[str]]]:
    """按刊名查 ISSN。**不要靠记忆写 ISSN**，先用这个核对。"""
    url = f"{JOURNALS}?" + urllib.parse.urlencode({"query": name, "rows": 3, "mailto": MAIL})
    data = _get(url)
    return [
        ((it.get("title") or "")[:46], it.get("ISSN") or [])
        for it in data["message"]["items"]
    ]


def fetch(issn: str, rows: int = 25) -> list[dict]:
    params = {
        # 只要期刊论文，排除会议摘要 / 数据集 / 组件
        "filter": f"issn:{issn},type:journal-article,from-pub-date:2015-01-01",
        "rows": str(rows),
        "select": "title,abstract,DOI,issued,container-title",
        "mailto": MAIL,
    }
    return _get(f"{WORKS}?" + urllib.parse.urlencode(params))["message"]["items"]


def report(issn: str, rows: int = 25) -> tuple[int, int]:
    """返回 (总条数, 有摘要条数)。"""
    items = fetch(issn, rows)
    if not items:
        return 0, 0
    has_abs = sum(1 for it in items if (it.get("abstract") or "").strip())
    years = []
    for it in items:
        parts = (it.get("issued") or {}).get("date-parts") or [[None]]
        y = parts[0][0] if parts and parts[0] else None
        if isinstance(y, int):
            years.append(y)
    venues = Counter(((it.get("container-title") or [""])[0] or "")[:40] for it in items)
    pct = has_abs / len(items) * 100
    top = venues.most_common(1)[0] if venues else ("?", 0)
    print(
        f"  {issn:12} n={len(items):>3} 摘要={has_abs:>3}({pct:>3.0f}%) "
        f"年 {min(years) if years else '?'}-{max(years) if years else '?'} "
        f"| 刊名核对 {top[1]}/{len(items)}× {top[0][:30]}"
    )
    return len(items), has_abs


def main(argv: list[str]) -> int:
    if "--resolve" in argv:
        name = argv[argv.index("--resolve") + 1]
        print(f"查询「{name}」的 ISSN：")
        for title, issns in resolve_issn(name):
            print(f"  {title:48} {issns}")
        return 0

    print("=" * 78)
    print("Crossref 元数据质量探针（只读，不写库）")
    print("=" * 78)

    total = with_abs = 0
    for direction, journals in TARGETS.items():
        print(f"\n--- {direction} ---")
        for name, issn in journals:
            print(f"  {name}：")
            try:
                n, a = report(issn)
            except Exception as exc:  # noqa: BLE001 - 探测要能继续跑
                print(f"     抓取失败：{type(exc).__name__}: {exc}")
                time.sleep(6)  # 429 时退让
                continue
            total += n
            with_abs += a
            time.sleep(3)  # Crossref polite pool：慢一点更稳，快了我这边实测会 429

    pct = with_abs / total * 100 if total else 0
    print("\n" + "=" * 78)
    print(f"合计 {total} 条，有摘要 {with_abs} 条（{pct:.0f}%）")
    if pct >= 70:
        print("判定：够建库。摘要能撑起检索，可直接开工。")
    elif pct >= 50:
        print("判定：可用，但把 0% 那几本刊换掉会更好（换刊看本文件头的出版社对照表）。")
    else:
        print("判定：不够。先查是不是混进了 Elsevier 的刊（它们一律不给摘要）。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
