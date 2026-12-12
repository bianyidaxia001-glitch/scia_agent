"""抓取财经语料元数据，落成可人工审阅的 JSON 中间文件（**不写库**）。

## 为什么分两步（先抓成 JSON，再入库）

M1 要把 230 篇放进演示库，而演示库是"第一印象"。所以中间必须有人能看的环节：
抓完先落 `_工作区/_corpus/finance_corpus.json`，看一眼标题是不是真属于这个方向，
确认了再入库。**直接抓进库里，一旦方向错了要回滚数据库。**

## 两个硬约束（都是实测出来的，见 `_probe_crossref_quality.py` 文件头）

1. **按 ISSN 过滤，不按刊名搜** —— 刊名是模糊匹配，搜 "The Accounting Review"
   会返回 Australian / Korean / European Accounting Review
2. **避开 Elsevier** —— 它一律不给 abstract。摘要为空 = 这篇在检索里等于不存在

## 用法

    # 抓（默认每个方向按配额）
    D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_tool/_fetch_finance_corpus.py

    # 只抓一个方向试水
    ... _fetch_finance_corpus.py --only 审计 --rows 5
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
MAIL = "scia-probe@example.com"
UA = f"SCIA-corpus-fetch/1.0 (mailto:{MAIL})"

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
OUT_DIR = ROOT / "_工作区" / "_corpus"
OUT_FILE = OUT_DIR / "finance_corpus.json"

#: 方向 → (目标篇数, [(刊名, ISSN, 关键词), ...])
#: ISSN 均经 `GET /journals?query=` 核对；全部避开 Elsevier。
#:
#: **为什么需要关键词（第三列）**：光按 ISSN 过滤会拿到"这本刊上被引最多的文章"，
#: 而刊的选题范围和方向名不一定一致。2026-12-12 实测 Fiscal Studies 按被引排序，
#: 前 45 篇全是 COVID-19 卫生经济学（不平等、心理健康、医疗支出）——
#: 那是公共经济学，不是财政税收。加 `query.bibliographic` 后标题才回到
#: 「税收遵从、税负分配、税收政策」。**空字符串 = 不加关键词。**
PLAN: dict[str, tuple[int, list[tuple[str, str, str]]]] = {
    "会计": (45, [
        ("The Accounting Review", "0001-4826", ""),
        ("Journal of Accounting and Economics", "0165-4101", ""),
        ("Contemporary Accounting Research", "0823-9150", ""),
        ("Review of Accounting Studies", "1380-6653", ""),
    ]),
    "审计": (45, [
        ("Auditing: A Journal of Practice & Theory", "0278-0380", ""),
        ("International Journal of Auditing", "1090-6738", ""),
        ("Managerial Auditing Journal", "0268-6902", ""),
    ]),
    "金融": (45, [
        ("Journal of Financial and Quantitative Analysis", "0022-1090", ""),
        ("Financial Management", "0046-3892", ""),
        ("Review of Financial Studies", "0893-9454", ""),
    ]),
    "财政税收": (45, [
        ("Public Finance Review", "1091-1421", "fiscal policy"),
        ("Public Finance Review", "1091-1421", "tax"),
        ("Fiscal Studies", "0143-5671", "tax"),
    ]),
    "统计学": (25, [
        ("Journal of Applied Econometrics", "0883-7252", ""),
        ("Journal of Business & Economic Statistics", "0735-0015", ""),
    ]),
    "数字经济": (25, [
        ("MIS Quarterly", "0276-7783", ""),
        ("Information Systems Research", "1047-7047", ""),
        ("Journal of Management Information Systems", "0742-1222", ""),
    ]),
}

#: Crossref 的 abstract 是 JATS XML 片段（`<jats:p>...</jats:p>`），
#: 直接入库会把尖括号带进摘要，检索和展示都会难看。这里剥成纯文本。
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def clean_abstract(raw: str | None) -> str:
    if not raw:
        return ""
    text = _TAG.sub(" ", raw)
    # JATS 里常见的实体，先替换再压缩空白
    for a, b in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#x27;", "'")):
        text = text.replace(a, b)
    return _WS.sub(" ", text).strip()


def fetch_issn(issn: str, rows: int, keywords: str = "") -> list[dict]:
    params = {
        "filter": f"issn:{issn},type:journal-article,from-pub-date:2015-01-01",
        "rows": str(rows),
        "select": "title,abstract,DOI,issued,container-title,author,subject,page,volume,issue,publisher,URL",
        "mailto": MAIL,
        # 按被引次数排，先拿到有影响力的；Crossref 支持 sort=is-referenced-by-count
        "sort": "is-referenced-by-count",
        "order": "desc",
    }
    # 关键词是「方向内聚焦」用的，不是「跨方向合并」——
    # 不加的话会拿到该刊被引最多但与方向无关的文章（Fiscal Studies 的 COVID 卫生经济）
    if keywords:
        params["query.bibliographic"] = keywords
    url = "https://api.crossref.org/works?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with _OPENER.open(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))["message"]["items"]


def to_record(item: dict, direction: str, venue_name: str) -> dict | None:
    titles = item.get("title") or []
    title = (titles[0] if titles else "").strip()
    if not title:
        return None

    abstract = clean_abstract(item.get("abstract"))
    # 没摘要的丢掉：它在库里检索不到，占位只会让「有 N 篇」变成虚数。
    # 要不要放宽到「有摘要或无摘要都收」，由 --keep-no-abstract 决定。
    authors = []
    for a in item.get("author") or []:
        name = " ".join(x for x in (a.get("given"), a.get("family")) if x).strip()
        if name:
            authors.append(name)
        if len(authors) >= 50:  # 与 DocumentImportItem 的 max_length 对齐
            break

    parts = (item.get("issued") or {}).get("date-parts") or [[None]]
    year = parts[0][0] if parts and parts[0] else None

    return {
        "title": title[:512],
        "authors": authors,
        "year": year if isinstance(year, int) else None,
        "venue": (venue_name or ((item.get("container-title") or [""])[0] or ""))[:512],
        "doi": (item.get("DOI") or "").strip()[:255] or None,
        "abstract": abstract or None,
        "keywords": [],
        "url": (item.get("URL") or "").strip()[:1024] or None,
        "direction": direction,
        # 下面几项只用于人工审阅，不入库
        "_volume": item.get("volume"),
        "_issue": item.get("issue"),
        "_page": item.get("page"),
        "_publisher": (item.get("publisher") or "")[:60],
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="只抓某个方向")
    ap.add_argument("--rows", type=int, default=0, help="覆盖每个方向的目标篇数（试水用）")
    ap.add_argument("--keep-no-abstract", action="store_true", help="没摘要的也留（默认丢）")
    args = ap.parse_args(argv)

    targets = {args.only: PLAN[args.only]} if args.only else PLAN

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # `--only` 是**增量重抓**，不是"只输出这一个方向"。
    # 2026-12-12 踩过：第一次实现直接新建空 dict，于是 `--only 财政税收`
    # 把已经抓好的 5 个方向**整个覆盖**掉了（230 篇 → 45 篇，且无任何提示）。
    # 所以 --only 时必须先把已有结果读回来合并。
    existing: dict = {}
    if args.only and OUT_FILE.is_file():
        try:
            prev = json.loads(OUT_FILE.read_text(encoding="utf-8"))
            existing = prev.get("directions") or {}
            if existing:
                print(f"增量模式：保留已有 {len(existing)} 个方向 {list(existing)}")
        except (OSError, json.JSONDecodeError) as exc:
            print(f"读已有结果失败（将只写本次方向）：{exc}")

    out: dict = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "note": "Crossref 抓取，ISSN 精确过滤，已避开 Elsevier（不给摘要）。abstract 已剥 JATS 标签。",
        "directions": dict(existing) if args.only else {},
    }

    grand = 0
    for direction, (quota, journals) in targets.items():
        want = args.rows or quota
        print(f"\n--- {direction}（目标 {want} 篇）---")
        seen_doi: set[str] = set()
        seen_title: set[str] = set()
        picked: list[dict] = []

        for venue_name, issn, keywords in journals:
            if len(picked) >= want:
                break
            # 每本刊多要一些：去重 + 丢无摘要后会有损耗，按 1.6 倍抓
            rows = min(100, max(20, int((want - len(picked)) * 1.6)))
            try:
                items = fetch_issn(issn, rows, keywords)
            except Exception as exc:  # noqa: BLE001 - 单刊失败不该中断整轮
                print(f"  {venue_name[:38]:40} 失败 {type(exc).__name__}")
                time.sleep(8)
                continue

            got = 0
            for it in items:
                if len(picked) >= want:
                    break
                rec = to_record(it, direction, venue_name)
                if rec is None:
                    continue
                if not rec["abstract"] and not args.keep_no_abstract:
                    continue
                # 同一 DOI 在多本刊重复出现（跨刊转载），按 DOI + 标题双重去重
                doi_key = (rec["doi"] or "").lower()
                title_key = re.sub(r"\W+", "", rec["title"].lower())[:120]
                if doi_key and doi_key in seen_doi:
                    continue
                if title_key in seen_title:
                    continue
                if doi_key:
                    seen_doi.add(doi_key)
                seen_title.add(title_key)
                picked.append(rec)
                got += 1

            pct = sum(1 for r in picked if r["abstract"]) / len(picked) * 100 if picked else 0
            kw = f" kw={keywords}" if keywords else ""
            print(f"  {venue_name[:34]:36}{kw:20} 取 {got:>3} 累计 {len(picked):>3}/{want}（摘要率 {pct:.0f}%）")
            time.sleep(3)  # Crossref polite pool：实测快于此会 429

        out["directions"][direction] = {
            "quota": want,
            "count": len(picked),
            "with_abstract": sum(1 for r in picked if r["abstract"]),
            "items": picked,
        }
        grand += len(picked)
        print(f"  → {direction} 完成 {len(picked)} 篇")

    OUT_FILE.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + "=" * 70)
    print(f"合计 {grand} 篇 → {OUT_FILE.relative_to(ROOT)}")
    for d, info in out["directions"].items():
        print(f"  {d:8} {info['count']:>3} 篇，有摘要 {info['with_abstract']:>3}")
    print("\n下一步：先人工看一眼标题像不像这个方向，再入库。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
