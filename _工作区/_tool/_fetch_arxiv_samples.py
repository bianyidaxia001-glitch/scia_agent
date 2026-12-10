"""从 arXiv 下载开放获取 PDF 作为 B0-8 素材（47 篇文字版）。

## 为什么走 arXiv

- **合法**：arXiv 全部是作者自存的开放获取预印本，允许下载；
- **主题可控**：`cond-mat.mtrl-sci` 分类下增材制造/材料相关论文足够多（实测 315 篇）；
- **有真实文字层**：LaTeX 生成的 PDF，`pypdf` 能抽出全文。

## 它做不到什么（重要）

arXiv 上**没有真正的扫描件** —— 全是数字排版。所以：

- 47 篇文字版：本脚本下载；
- 3 篇「扫描版」：由 `_make_synthetic_scans.py` 把文字版渲染成图片再打包，
  **文件名带 `synthetic` 标记，不是真扫描件**。

用合成件测 OCR，只能验「OCR 路径能不能跑通」，不能验「真实扫描件上的准确率」。
这一点必须记住，验收时不要声称「在真实扫描件上验证过」。

## 用法

```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_fetch_arxiv_samples.py
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_fetch_arxiv_samples.py --target 47 --dry-run
```

已存在的文件会跳过，可以重跑续传。
"""

from __future__ import annotations

import argparse
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
OUT_DIR = ROOT / "data" / "samples" / "text"

API = "https://export.arxiv.org/api/query"
NS = {"a": "http://www.w3.org/2005/Atom"}

# 覆盖演示库的主题（材料 / 工艺 / 性能）。
# 每条都必须与「增材制造 / 金属材料」同时命中，否则会混进薄膜太阳电池、
# 锌电池、组织生长这类不相干的论文（实测 `abs:"residual stress"` 单独用会这样）。
QUERIES = [
    'cat:cond-mat.mtrl-sci AND abs:"additive manufacturing"',
    'cat:cond-mat.mtrl-sci AND abs:"laser powder bed fusion"',
    'cat:cond-mat.mtrl-sci AND abs:"additive manufacturing" AND abs:"residual stress"',
    'cat:cond-mat.mtrl-sci AND abs:"additive manufacturing" AND abs:porosity',
    'cat:cond-mat.mtrl-sci AND abs:"additive manufacturing" AND abs:microstructure',
    'cat:cond-mat.mtrl-sci AND abs:"selective laser melting"',
]

UA = "scia-demo-sample-fetcher/1.0 (research demo; contact: local)"

# 标题白名单：arXiv 的 relevance 排序不可靠，会混进编织工艺、超导体、
# 污水污泥这类论文（实测）。标题必须命中其中之一才算增材制造/金属材料相关。
TITLE_KEYWORDS = (
    "additive manufactur", "3d print", "3-d print", "powder bed",
    "selective laser melt", "laser melt", "directed energy deposit",
    "laser powder", "slm", "sls", "lpbf", "ded ", "sintering", "sintered",
    "alloy", "metal", "steel", "titanium", "aluminium", "aluminum",
    "nickel", "inconel", "copper", "microstructure", "porosity", "pore",
    "residual stress", "mechanical propert", "fatigue", "grain",
    "solidification", "melting", "deposition",
)


def title_relevant(title: str) -> bool:
    low = title.lower()
    return any(k in low for k in TITLE_KEYWORDS)


def http_get(url: str, *, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


def search(query: str, want: int) -> list[dict]:
    params = {
        "search_query": query,
        "start": "0",
        "max_results": str(want),
        "sortBy": "relevance",
    }
    url = f"{API}?{urllib.parse.urlencode(params)}"
    raw = http_get(url)
    root = ET.fromstring(raw)
    out = []
    for entry in root.findall("a:entry", NS):
        eid = (entry.findtext("a:id", default="", namespaces=NS) or "").strip()
        title = (entry.findtext("a:title", default="", namespaces=NS) or "").strip()
        m = re.search(r"abs/([0-9]+\.[0-9]+)(v\d+)?$", eid)
        if not m:
            continue
        arxiv_id = m.group(1)
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
        title = re.sub(r"\s+", " ", title)
        out.append({"id": arxiv_id, "title": title, "pdf": pdf_url})
    return out


def safe_name(arxiv_id: str, title: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "_", title)[:60].strip("_")
    return f"{arxiv_id}_{slug}.pdf" if slug else f"{arxiv_id}.pdf"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=int, default=47, help="目标篇数")
    parser.add_argument("--dry-run", action="store_true", help="只列出，不下载")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    existing = {p.name for p in OUT_DIR.glob("*.pdf")}
    print(f"输出目录：{OUT_DIR}")
    print(f"已存在：{len(existing)} 篇，目标：{args.target} 篇\n")

    # ---- 1. 搜索去重 ----
    seen: dict[str, dict] = {}
    per_query = 20
    for q in QUERIES:
        print(f"搜索：{q[:64]}…")
        try:
            found = search(q, per_query)
        except Exception as exc:  # noqa: BLE001
            print(f"  ✗ 失败：{exc}")
            time.sleep(3)
            continue
        added = 0
        skipped_irrelevant = 0
        for item in found:
            if item["id"] in seen:
                continue
            if safe_name(item["id"], item["title"]) in existing:
                continue
            if not title_relevant(item["title"]):
                skipped_irrelevant += 1
                continue
            seen[item["id"]] = item
            added += 1
        print(f"  新增候选 {added} 篇（累计 {len(seen)}；滤掉不相关 {skipped_irrelevant}）")
        time.sleep(3)  # arXiv 建议 API 调用间隔 ≥3s

    candidates = list(seen.values())[: args.target]
    print(f"\n待下载 {len(candidates)} 篇\n")

    if args.dry_run:
        for i, c in enumerate(candidates, 1):
            print(f"  {i:>2}. {c['id']}  {c['title'][:64]}")
        return 0

    # ---- 2. 下载 ----
    ok = fail = 0
    for i, c in enumerate(candidates, 1):
        name = safe_name(c["id"], c["title"])
        dest = OUT_DIR / name
        if dest.exists():
            print(f"  [{i:>2}/{len(candidates)}] 已存在，跳过 {name[:50]}")
            ok += 1
            continue
        try:
            data = http_get(c["pdf"], timeout=60)
            if not data.startswith(b"%PDF"):
                raise ValueError(f"不是 PDF（前 8 字节 {data[:8]!r}）")
            dest.write_bytes(data)
            ok += 1
            print(f"  [{i:>2}/{len(candidates)}] ✓ {len(data) // 1024:>5} KB  {name[:52]}")
        except Exception as exc:  # noqa: BLE001
            fail += 1
            print(f"  [{i:>2}/{len(candidates)}] ✗ {c['id']}  {exc}")
        time.sleep(1.2)  # 别把 arXiv 打急

    print(f"\n完成：成功 {ok} / 失败 {fail} / 目标 {args.target}")
    print(f"目录：{OUT_DIR}")
    if ok < args.target:
        print(f"⚠️ 不足目标数，重跑一次可续传（已存在的会跳过）")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
