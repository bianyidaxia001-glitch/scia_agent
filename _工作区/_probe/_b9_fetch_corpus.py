"""B9-1a：抓取学科基线语料（固定下来，后续每项验收都跑同一批）。

## 为什么必须固定语料

B9 的验收判据是「材料/金融零回归 + 第三学科有图」。没有同一批语料，
就无法判断改动是变好还是变坏 —— 换一批论文，实体数本来就会不同。

所以本脚本抓一次、存进 `data/samples/b9/*.json`，**之后所有验收都读这个文件**，
不再联网。语料变了要单独说明。

## 学科怎么选的（依据 2026-12-09 查到的财大研究生学科）

财大 6 个一级学科硕士点：理论经济学 / 应用经济学 / 工商管理学 / 统计学 /
公共管理学 / 马克思主义理论；另有 15 个专硕（含电子信息、资源与环境）。
统计学是自治区「一流建设学科」。

对应本批 6 个学科：

| 本批学科 | 对应财大 | arXiv 抓法 |
|---|---|---|
| 材料 | 对照组（现有词典应能抽） | `cat:cond-mat.mtrl-sci` |
| 经济学 | 理论+应用经济学（最大群体） | `cat:econ.GN` |
| 管理学 | 工商管理学 + 公共管理学 | `all:"corporate governance"` 等 |
| 统计学 | 自治区一流建设学科 | `cat:stat.ME` |
| 计算机 | 电子信息专硕 | `cat:cs.CV` |
| 资源与环境 | 资源与环境专硕 | `all:"carbon emission"` 等 |

> 马克思主义理论、法学在 arXiv 上没有可用语料（arXiv 不收人文社科），
> 本批不覆盖。它们走 generic 兜底，与第三学科同一条路径。

## 为什么用 arXiv

- 全部开放获取，合法；
- 有 `abstract` 字段，不需要下载 PDF；
- API 稳定、无 key、速率限制宽松（每秒 1 次）。

## 已知限制（写进报告，不要当成"真实语料"）

arXiv 是**预印本**，且以理工科为主。经济/管理类论文的风格与财大研究生
读的中文期刊（《管理世界》《经济研究》）差异较大。本批只能验证
「抽取路径通不通、能不能抽出结构」，**验证不了「财大觉得这些类型对不对」**。
后者必须等真实语料（B9-14）。

用法：
```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_b9_fetch_corpus.py
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_b9_fetch_corpus.py --per 5 --dry-run
```
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "samples" / "b9"
API = "https://export.arxiv.org/api/query"
NS = {"a": "http://www.w3.org/2005/Atom"}

#: 学科 → 检索式。用 arXiv 的 `search_query` 语法。
#: `cat:` 是分类限定；`all:` 是全文（含摘要）匹配 —— 管理学/资源环境只能走后者。
SUBJECTS: dict[str, str] = {
    "材料": 'cat:cond-mat.mtrl-sci',
    "经济学": 'cat:econ.GN',
    "管理学": 'abs:"corporate governance" OR abs:"supply chain" OR abs:"firm performance"',
    "统计学": 'cat:stat.ME',
    "计算机": 'cat:cs.CV',
    "资源与环境": 'abs:"carbon emission" OR abs:"environmental policy" OR abs:"energy transition"',
}

#: 中文名 → 存盘用的英文 slug（文件名不能有中文，避免 Windows 编码坑）
SLUG = {
    "材料": "materials",
    "经济学": "economics",
    "管理学": "management",
    "统计学": "statistics",
    "计算机": "computervision",
    "资源与环境": "environment",
}


def fetch(query: str, want: int, *, dry: bool = False) -> list[dict]:
    """抓一批摘要。返回 `[{title, abstract, year, id, subject_query}]`。"""
    params = {
        "search_query": query,
        # 多抓一些：arXiv 有少量条目 abstract 为空，要留冗余
        "start": 0,
        "max_results": str(want * 3),
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    url = f"{API}?{urllib.parse.urlencode(params)}"
    if dry:
        print(f"    [dry] {url[:150]}")
        return []

    # 不走系统代理：本机 7890 已配置但无进程监听，走代理必然失败
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"User-Agent": "scia-b9-corpus/1.0"})
    with opener.open(req, timeout=45) as resp:
        raw = resp.read()

    root = ET.fromstring(raw)
    out: list[dict] = []
    for entry in root.findall("a:entry", NS):
        title = " ".join((entry.findtext("a:title", "", NS) or "").split())
        abstract = " ".join((entry.findtext("a:summary", "", NS) or "").split())
        if not abstract or len(abstract) < 200:      # 太短的摘要喂不出结构
            continue
        out.append(
            {
                "title": title,
                "abstract": abstract,
                "year": (entry.findtext("a:published", "", NS) or "")[:4],
                "arxiv_id": (entry.findtext("a:id", "", NS) or "").rsplit("/", 1)[-1],
            }
        )
        if len(out) >= want:
            break
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per", type=int, default=6, help="每个学科抓几篇（默认 6）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    # 清掉探测残留
    for junk in OUT.glob("_*probe*.json"):
        junk.unlink()

    total = 0
    for subject, query in SUBJECTS.items():
        slug = SLUG[subject]
        dest = OUT / f"{slug}.json"
        print(f"[{subject}] {query[:70]}")
        items = fetch(query, args.per, dry=args.dry_run)
        if args.dry_run:
            continue
        if not items:
            print(f"    ✗ 0 篇（该学科在本批无可用语料）")
            continue
        payload = {
            "subject": subject,
            "subject_slug": slug,
            "query": query,
            "note": "arXiv 预印本摘要，用于 B9 抽取基线对比；不是财大真实语料",
            "items": items,
        }
        dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        total += len(items)
        print(f"    ✓ {len(items)} 篇 → {dest.relative_to(ROOT)}")
        time.sleep(1.2)      # arXiv 要求每秒不超过 1 次

    if not args.dry_run:
        print(f"\n合计 {total} 篇，存于 {OUT.relative_to(ROOT)}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
