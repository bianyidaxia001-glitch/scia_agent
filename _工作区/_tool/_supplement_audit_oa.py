"""给「审计」方向补开放获取论文（现库 45 篇审计，**0 篇有全文**）。

## 为什么单独做这一步

审计是财大会计学院最重的方向（官方 2020 选题参考 123–174 条几乎全是审计），
但现有的 45 篇审计文献全部来自付费墙期刊（AAA / Wiley / Emerald），一篇全文都下不到。
演示时点「审计」→ 点任何一篇 → 「这篇文献还没挂原文」，这是硬伤。

## 数据来源与限制（都是实测，别再重试这些路）

| 源 | 状态 |
|---|---|
| SSRN（`doi.org/10.2139/*`、`papers.ssrn.com`） | **完全不可达**（URLError），而这批审计 OA 候选里 21/23 都是 SSRN |
| 机构库（unsworks / aut） | 返回 HTML 落地页或 503 |
| OpenAlex | 持续 429 |
| Semantic Scholar | 429，但**退让后可恢复** —— 本脚本靠它 |
| ncpssd（国家哲社文献中心） | 站点可达，但需登录才能下载 → 与知网同类的授权问题，**不碰** |

## 用法

    cd backend
    D:/WEIA/venvs/scia-backend/Scripts/python.exe ../_工作区/_tool/_supplement_audit_oa.py --probe
    # 只看找到什么，不写库
    ... --execute   # 下载并作为新文献导入（带全文）

## 质量把关

S2 的 `openAccessPdf` 里混着大量非期刊来源（会议、学位论文、机构报告）。
本脚本要求：**标题 + 摘要 + 年份 + 期刊名齐全**，且期刊名不含 thesis/conference/proceedings。
宁少不滥 —— 财大老师看一眼刊名就知道是不是正经文献。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
UA = "Mozilla/5.0 (compatible; SCIA-corpus/1.0)"

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
OUT = ROOT / "_工作区" / "_corpus" / "audit_oa.json"
TMP = ROOT / "_工作区" / "_corpus" / "_pdf_tmp"
BASE = "http://127.0.0.1:8000/api/v1"
ADMIN = ("admin@imut.edu.cn", "Scia2026demo")

QUERIES = [
    "audit quality",
    "internal audit effectiveness",
    "audit report going concern",
    "auditor independence",
    "audit committee effectiveness",
    "external audit fees",
]

#: 期刊名里出现这些词 → 不是正式期刊论文，丢掉
BAD_VENUE = re.compile(r"thesis|dissertation|conference|proceedings|workshop|preprint|ssrn", re.I)


def s2_search(query: str, limit: int = 20, retry: int = 4) -> list[dict]:
    url = (
        "https://api.semanticscholar.org/graph/v1/paper/search?"
        + urllib.parse.urlencode(
            {"query": query, "limit": str(limit),
             "fields": "title,abstract,year,venue,externalIds,openAccessPdf,authors"}
        )
    )
    for attempt in range(retry):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with _OPENER.open(req, timeout=45) as r:
                return json.loads(r.read().decode()).get("data") or []
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                wait = 30 * (attempt + 1)  # 30/60/90/120s 递增退让
                print(f"    429，等 {wait}s 后重试（{attempt + 1}/{retry}）")
                time.sleep(wait)
                continue
            raise
        except Exception:  # noqa: BLE001
            time.sleep(10)
    return []


def keep(p: dict) -> bool:
    """质量把关：宁可少，不要滥。"""
    if not (p.get("openAccessPdf") or {}).get("url"):
        return False
    if not (p.get("abstract") or "").strip():
        return False
    if not p.get("year") or not p.get("title"):
        return False
    venue = (p.get("venue") or "").strip()
    if not venue or BAD_VENUE.search(venue):
        return False
    url = p["openAccessPdf"]["url"]
    if "ssrn" in url.lower() or "10.2139" in url:
        return False   # 实测完全不可达
    return True


def download(url: str, dest: Path) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/pdf,*/*"})
        with _OPENER.open(req, timeout=60) as r:
            head = r.read(5)
            if head != b"%PDF-":
                return False
            dest.write_bytes(head + r.read())
        return dest.stat().st_size > 20_000
    except Exception:  # noqa: BLE001
        return False


def has_text(path: Path) -> tuple[bool, int]:
    try:
        import fitz
    except ImportError:
        return True, -1
    try:
        with fitz.open(path) as doc:
            n = sum(len(pg.get_text().strip()) for pg in doc)
        return n >= 200, n
    except Exception:  # noqa: BLE001
        return False, 0


def api(method: str, path: str, token: str | None = None, body: dict | None = None):
    safe = urllib.parse.quote(path, safe="/?=&%")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + safe, data=data, method=method,
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    with _OPENER.open(req, timeout=180) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw else {}


def upload_pdf(token: str, doc_id: str, path: Path, name: str) -> tuple[bool, str]:
    boundary = "----SCIA" + uuid.uuid4().hex
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'
        f"Content-Type: application/pdf\r\n\r\n"
    ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{BASE}/library/documents/{doc_id}/fulltext", data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                 "Authorization": f"Bearer {token}"},
    )
    try:
        with _OPENER.open(req, timeout=300) as r:
            d = json.loads(r.read().decode())
            return True, f"chunks={d.get('chunks')}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code} {exc.read().decode()[:140]}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {str(exc)[:110]}"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--probe", action="store_true", help="只搜索，不下载不写库")
    ap.add_argument("--target", type=int, default=12)
    args = ap.parse_args(argv)

    print(f"搜索 {len(QUERIES)} 个审计主题...")
    seen: set[str] = set()
    picked: list[dict] = []
    for q in QUERIES:
        print(f"  q='{q}'")
        for p in s2_search(q, limit=20):
            if not keep(p):
                continue
            key = (p.get("title") or "").strip().lower()
            if key in seen:
                continue
            seen.add(key)
            picked.append(p)
        time.sleep(5)  # 不给退让就会一直 429
        print(f"    累计合格 {len(picked)} 条")

    print(f"\n合格候选 {len(picked)} 条：")
    for p in picked[:20]:
        print(f"  [{p['year']}] {(p['title'] or '')[:56]}")
        print(f"      {(p['venue'] or '?')[:36]:38} {p['openAccessPdf']['url'][:44]}")

    OUT.write_text(json.dumps(picked, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已存 {OUT.relative_to(ROOT)}")

    if args.probe or not args.execute:
        print("（dry-run，未下载未写库）")
        return 0

    token = api("POST", "/auth/login",
                body={"email": ADMIN[0], "password": ADMIN[1]})["access_token"]
    proj = next(p for p in api("GET", "/library/projects", token)["items"] if p["name"] == "审计")
    TMP.mkdir(parents=True, exist_ok=True)

    ok = 0
    fails: list[str] = []
    for i, p in enumerate(picked, 1):
        if ok >= args.target:
            break
        dest = TMP / f"audit_{i}.pdf"
        if not download(p["openAccessPdf"]["url"], dest):
            fails.append("下载失败")
            continue
        good, chars = has_text(dest)
        if not good:
            fails.append("无文本层")
            dest.unlink(missing_ok=True)
            continue

        # 先导入元数据（拿 document id），再挂全文
        item = {
            "title": (p["title"] or "")[:512],
            "authors": [a.get("name", "")[:80] for a in (p.get("authors") or [])][:50],
            "year": p["year"],
            "venue": (p["venue"] or "")[:512],
            "doi": ((p.get("externalIds") or {}).get("DOI") or None),
            "abstract": p.get("abstract"),
            "keywords": [],
            "url": p["openAccessPdf"]["url"][:1024],
        }
        try:
            res = api("POST", "/library/documents/import", token, {
                "source_type": "manual", "items": [item],
                "visibility": "team", "tags": ["审计"], "project_id": proj["id"],
            })
        except Exception as exc:  # noqa: BLE001
            fails.append(f"导入失败 {str(exc)[:60]}")
            dest.unlink(missing_ok=True)
            continue

        created = res.get("created") or []
        if not created:
            fails.append("判重跳过")
            dest.unlink(missing_ok=True)
            continue

        doc_id = created[0]["id"]
        good, msg = upload_pdf(token, doc_id, dest, f"{item['title'][:80]}.pdf")
        dest.unlink(missing_ok=True)
        if good:
            ok += 1
            print(f"  [{i}] ✓ {item['title'][:50]}（{chars} 字符，{msg}）")
        else:
            fails.append(msg)

    print(f"\n补上 {ok} 篇 / 失败 {len(fails)}")
    if fails:
        from collections import Counter
        for r, n in Counter(fails).most_common(5):
            print(f"  {n:>3}× {r[:70]}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
