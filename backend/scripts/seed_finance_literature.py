"""把金融/财务领域文献入库（A1）。

## 为什么需要这一步

11.15 会议需求方指定用《金融市场一体化对企业合规发展的影响研究》做演示主线，
但库里 91 篇文献**全是材料科学**（LPBF 增材制造），
「金融 / 企业 / 合规 / 票据 / 上市公司」关键词命中数全部为 0。
检索、IDR、实验对比、论文都会命中材料文献，整条演示链路自相矛盾。

## 两个来源（决策 D-03「混合」）

1. **Crossref 抓英文真实文献**：官方 API，无需 key，返回 DOI / 期刊 / 年份 / 摘要。
   选金融经济类关键词，目标是 60-70 篇。
2. **参考论文的 38 条中文参考文献**：从 PDF 末尾 `参考文献` 段解析。
   只有题录（标题/作者/期刊/年），**没有摘要** —— 如实标注，不编造。

## 为什么走 HTTP API 而不是直接写库

`POST /library/documents/import` 里已经做了去重（dedup_key）、标签归一化、
分块（chunking）、审计留痕。绕过它写库会漏掉这些，后面检索会出问题。

用法（在项目根目录执行）：
    python backend/scripts/seed_finance_literature.py --dry-run
    python backend/scripts/seed_finance_literature.py --target 70
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

import httpx

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
sys.path.insert(0, str(_HERE.parent))

API = "http://127.0.0.1:8000/api/v1"
EMAIL = "member-a@imut.edu.cn"
PASSWORD = "Scia-A-2026"
TAG = "金融经济"
PDF = _ROOT / "个人材料" / "金融市场一体化对企业合规发展的影响研究_沈伟鹏.pdf"

# Crossref 检索式。每个查询取若干条，合并去重。
# 选词原则：围绕演示主线（金融市场一体化 → 企业合规/违规 → 信息透明度/代理成本），
# 覆盖需求方点名的「财务分析」方向，保证后续选题与 IDR 有素材。
QUERIES = [
    "financial market integration corporate compliance",
    "corporate fraud listed firms China",
    "information transparency corporate disclosure",
    "trade credit commercial paper market",
    "agency cost corporate governance",
    "difference-in-differences corporate finance policy",
    "capital market integration firm behavior",
    "supply chain finance small firms",
    "financial regulation corporate misconduct",
    "earnings management Chinese listed companies",
    "corporate violations enforcement",
    "financial development firm financing constraints",
    "shadow banking credit allocation",
    "digital finance corporate investment",
    "stock market liberalization firm innovation",
    "bond market integration credit spread",
    "corporate social responsibility compliance",
    "audit quality financial reporting",
    "ownership structure firm performance China",
    "monetary policy firm leverage",
]


def load_dotenv() -> None:
    env = _ROOT / "backend" / ".env"
    if not env.is_file():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        import os

        os.environ.setdefault(k.strip(), v.strip())


def login() -> str:
    with httpx.Client(timeout=60) as c:
        r = c.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD})
        r.raise_for_status()
        return r.json()["access_token"]


def clean_title(raw: str) -> str:
    """Crossref 标题常带换行与多余空白，还有 HTML 实体残留。"""
    t = re.sub(r"<[^>]+>", "", raw or "")
    t = unicodedata.normalize("NFKC", t)
    return " ".join(t.split())


def clean_abstract(raw: str | None) -> str | None:
    if not raw:
        return None
    a = re.sub(r"<[^>]+>", " ", raw)
    a = unicodedata.normalize("NFKC", a)
    a = " ".join(a.split())
    return a or None


def crossref_search(client: httpx.Client, query: str, rows: int = 12) -> list[dict]:
    """按关键词取一批文献。只保留有标题的条目。"""
    try:
        r = client.get(
            "https://api.crossref.org/works",
            params={
                "query.bibliographic": query,
                "rows": rows,
                "select": "title,author,issued,container-title,DOI,abstract,type,subject",
                "mailto": "scia-demo@example.com",
            },
            timeout=45,
        )
    except Exception as exc:  # 网络抖动就跳过这一批，不整单失败
        print(f"    ! 查询失败 {query[:36]}…: {type(exc).__name__}")
        return []
    if r.status_code != 200:
        print(f"    ! HTTP {r.status_code} {query[:36]}…")
        return []
    items = r.json().get("message", {}).get("items", [])
    out = []
    for it in items:
        titles = it.get("title") or []
        if not titles:
            continue
        title = clean_title(titles[0])
        if len(title) < 15:
            continue
        # 只要期刊论文/会议论文，排除 dataset、component 这类
        if it.get("type") not in (None, "journal-article", "proceedings-article", "posted-content"):
            continue
        authors = []
        for a in it.get("author") or []:
            name = " ".join(filter(None, [a.get("given"), a.get("family")])).strip()
            if name:
                authors.append(name)
        year = None
        parts = (it.get("issued") or {}).get("date-parts") or [[None]]
        if parts and parts[0]:
            y = parts[0][0]
            if isinstance(y, int) and 1980 <= y <= 2026:
                year = y
        venue = None
        ct = it.get("container-title") or []
        if ct:
            venue = clean_title(ct[0])
        out.append(
            {
                "title": title,
                "authors": authors[:8],
                "year": year,
                "venue": venue,
                "doi": it.get("DOI"),
                "abstract": clean_abstract(it.get("abstract")),
                "keywords": [],
                "url": f"https://doi.org/{it['DOI']}" if it.get("DOI") else None,
                "_src": "crossref",
            }
        )
    return out


def parse_chinese_refs() -> list[dict]:
    """从参考论文的参考文献段解析中文条目。

    格式：「［N］作者．标题［J］．期刊，年，卷(期)：页码．」
    只解析得出来的，解析不了的跳过 —— 宁缺勿造。
    """
    try:
        import pymupdf
    except ImportError:
        print("  ! 未安装 pymupdf，跳过中文文献")
        return []

    doc = pymupdf.open(str(PDF))
    full = "".join(doc[i].get_text() for i in range(doc.page_count))
    idx = full.rfind("参考文献］")
    if idx < 0:
        return []
    refs = full[idx : idx + 8000]

    # 先把跨行拼接：中文参考文献一条常常断成两三行
    refs = re.sub(r"\n(?=[^\［])", "", refs)
    items = re.findall(r"［(\d+)］(.+?)(?=［\d+］|$)", refs, re.S)

    out: list[dict] = []
    for num, body in items:
        body = body.strip()
        m = re.match(r"^(.+?)[．.]\s*(.+?)［J］[．.]\s*(.+?)[，,]\s*(\d{4})", body)
        if not m:
            continue
        authors_raw, title, venue, year = m.group(1), m.group(2), m.group(3), m.group(4)
        title = title.strip().rstrip("．. ")
        if len(title) < 6:
            continue
        authors = [
            a.strip()
            for a in re.split(r"[，,、]", authors_raw)
            if a.strip() and "等" not in a
        ]
        out.append(
            {
                "title": title,
                "authors": authors[:6],
                "year": int(year),
                "venue": venue.strip(),
                "doi": None,
                "abstract": None,  # 参考文献里没有摘要，如实留空
                "keywords": [],
                "url": None,
                "_src": "cnki-ref",
            }
        )
    return out


def dedup_key(title: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", title.lower())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--target", type=int, default=68, help="英文文献目标数量")
    args = ap.parse_args()

    load_dotenv()
    print("=== 1) 抓取英文金融文献（Crossref）===")
    en: list[dict] = []
    seen: set[str] = set()
    with httpx.Client() as client:
        for q in QUERIES:
            if len(en) >= args.target:
                break
            batch = crossref_search(client, q)
            added = 0
            for it in batch:
                k = dedup_key(it["title"])
                if not k or k in seen:
                    continue
                seen.add(k)
                en.append(it)
                added += 1
                if len(en) >= args.target:
                    break
            print(f"  {q[:44]:<46} +{added:<3} 累计 {len(en)}")
            time.sleep(0.45)
    print(f"  → 英文 {len(en)} 篇")

    print("\n=== 2) 解析参考论文的中文参考文献 ===")
    cn = parse_chinese_refs()
    for it in cn:
        k = dedup_key(it["title"])
        if k and k not in seen:
            seen.add(k)
            # 中文条目也打同一个学科标签
            pass
    print(f"  → 中文 {len(cn)} 条")
    for it in cn[:5]:
        print(f"    · {it['title'][:34]} | {it['venue'][:14]} | {it['year']}")

    all_items = en + cn
    print(f"\n合计待入库 {len(all_items)} 篇（英文 {len(en)} + 中文 {len(cn)}）")

    if args.dry_run:
        print("\n[dry-run] 不入库。")
        return 0

    print("\n=== 3) 入库 ===")
    token = login()
    headers = {"Authorization": f"Bearer {token}"}
    total_new = 0
    total_dup = 0
    with httpx.Client(timeout=180) as c:
        for i in range(0, len(all_items), 40):
            batch = [
                {k: v for k, v in it.items() if not k.startswith("_")}
                for it in all_items[i : i + 40]
            ]
            r = c.post(
                f"{API}/library/documents/import",
                headers=headers,
                json={
                    "source_type": "manual",
                    "items": batch,
                    "visibility": "private",
                    "tags": [TAG],
                },
            )
            if r.status_code != 201:
                print(f"  ! 批次 {i//40+1} 失败 HTTP {r.status_code}: {r.text[:200]}")
                continue
            d = r.json()
            created = d.get("created", [])
            dups = d.get("duplicates", [])
            total_new += len(created)
            total_dup += len(dups)
            print(f"  批次 {i//40+1}: 新增 {len(created)} / 重复 {len(dups)}")
    print(f"\n完成：新增 {total_new} 篇，跳过重复 {total_dup} 篇")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
