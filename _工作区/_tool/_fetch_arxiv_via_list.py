"""从 arXiv 列表页抓 ID + 直链下载（B0-8 素材的替代获取方式，2026-12-08）。

## 为什么要换路子

原 `_fetch_arxiv_samples.py` 走 `export.arxiv.org/api/query`（官方 API）。
2026-12-08 重跑时**该接口对我们的 IP 限流**（HTTP 429 / 读超时），
而 `arxiv.org/pdf/<id>`（PDF 直链）与 `arxiv.org/list/...`（列表页）
是**两个不同的限流域**，都正常。

所以改成：列表页取 ID + 直链下载，不碰 API。

## 主题筛选为什么保留

B0-8 的原口径是「增材制造/金属材料主题」。素材主题不纯不影响
「导入流程能否把 PDF 关联上」这个验收点，但**会改变演示库的学科构成**，
所以仍按关键词筛，尽量贴近原样。

## 用法

```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_fetch_arxiv_via_list.py
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_fetch_arxiv_via_list.py --target 47
```

已存在的文件跳过，可重跑续传。
"""

from __future__ import annotations

import argparse
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote_plus

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
OUT_DIR = ROOT / "data" / "samples" / "text"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

#: 要爬的分类。`cond-mat.mtrl-sci` 是材料，`physics.app-ph` 里有大量增材制造，
#: `cond-mat.soft` 兜一点。多扫几个分类，凑够 47 篇不靠运气。
CATEGORIES = (
    "cond-mat.mtrl-sci",
    "physics.app-ph",
    "cond-mat.soft",
)

#: 搜索页（`arxiv.org/search/`）的查询词。
#:
#: ## 为什么用搜索页而不是列表页
#:
#: 列表页是「最近提交的全部论文」，增材制造只占 1–5%，扫 300 条只能捞到 10 篇。
#: 搜索页直接给命中的论文，一次 100 条**几乎全是相关主题**。
#: 两个页面与 API 是同一个限流域（`arxiv.org`），而 `export.arxiv.org` 是另一个
#: —— 后者 2026-12-08 已被限流（429）。
SEARCH_QUERIES = (
    "additive manufacturing",
    "laser powder bed fusion",
    "selective laser melting",
    "directed energy deposition",
    "laser cladding",
    "residual stress additive",
    "porosity additive manufacturing",
    "Ti-6Al-4V additive",
    "AlSi10Mg",
    "metal 3D printing",
)

#: 关键词。命中任一即算「材料/增材制造相关」。
#: 用小写比较：列表页标题大小写不统一（`Laser Powder Bed` / `laser powder bed`）。
KEYWORDS = (
    "additive manufacturing",
    "additive manufactured",
    "laser powder",
    "powder bed",
    "selective laser",
    "laser melting",
    "directed energy",
    "laser cladding",
    "laser deposition",
    "residual stress",
    "microstructure",
    "porosity",
    "titanium alloy",
    "ti-6al-4v",
    "alsi10mg",
    "stainless steel 316",
    "metal powder",
    "sintering",
    "rapid prototyping",
    "3d print",
)

#: 列表页里一条记录的形状。`list-title` 与 `abs/<id>` 是 arxiv 的稳定结构。
#: 注意 `href` 与 `=` 之间**可能有空格**（arxiv 实际输出是 `href ="/abs/..."`）。
#: 写成 `href="` 会一条都匹配不到，而且不报错 —— 表现为「候选 0 篇」。
_ITEM_RE = re.compile(
    r'href\s*=\s*"/abs/(?P<id>\d{4}\.\d{4,5})"[\s\S]{0,6000}?'
    r"<div class='list-title mathjax'>\s*<span class='descriptor'>Title:</span>\s*"
    r"(?P<title>[\s\S]{0,300}?)</div>",
    re.M,
)


#: 搜索页结果卡片：`/abs/<id>` 之后是 `<p class="title is-5 mathjax">标题</p>`。
#: 注意搜索页的链接是**完整 URL**（`https://arxiv.org/abs/...`），
#: 列表页是相对路径（`/abs/...`）。所以这里要允许可选域名前缀。
_SEARCH_ITEM_RE = re.compile(
    r'href\s*=\s*"(?:https://arxiv\.org)?/abs/(?P<id>\d{4}\.\d{4,5})"'
    r'[\s\S]{0,4000}?<p class="title is-5 mathjax">\s*(?P<title>[\s\S]{0,300}?)</p>',
    re.M,
)


def http_get(url: str, *, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read()


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&amp;", "&").replace("&#39;", "'").replace("&quot;", '"')
    return re.sub(r"\s+", " ", text).strip()


#: 列表页一页最多几条。实测 `show=200` 返 **400 Bad Request**，
#: `show=100` 正常 —— arXiv 上限就是 100。写死成常量，翻页步长必须与它一致。
PAGE_SIZE = 100


def scan_listing(category: str, *, skip: int = 0) -> list[dict[str, str]]:
    """抓一个分类的一页列表（跳过前 `skip` 条，用于翻页式续抓）。"""
    url = f"https://arxiv.org/list/{category}/recent?skip={skip}&show={PAGE_SIZE}"
    html = http_get(url).decode("utf-8", errors="replace")
    items: list[dict[str, str]] = []
    for match in _ITEM_RE.finditer(html):
        title = _clean(match.group("title"))
        if not title:
            continue
        items.append({"id": match.group("id"), "title": title})
    return items


def scan_search(query: str, *, start: int = 0, size: int = 100) -> list[dict[str, str]]:
    """抓 arxiv 搜索页的一页结果。

    ## 为什么标题从 `title is-5 mathjax` 里取

    搜索页的结构与列表页不同：结果卡片是 `<li class="arxiv-result">`，
    标题在 `<p class="title is-5 mathjax">`。用列表页那条正则一条都取不到。
    """
    url = f"https://arxiv.org/search/?query={quote_plus(query)}&searchtype=all&start={start}&size={size}"
    html = http_get(url).decode("utf-8", errors="replace")
    items: list[dict[str, str]] = []
    for match in _SEARCH_ITEM_RE.finditer(html):
        title = _clean(match.group("title"))
        if title:
            items.append({"id": match.group("id"), "title": title})
    return items


def wanted(title: str) -> bool:
    lowered = title.lower()
    return any(word in lowered for word in KEYWORDS)


def safe_name(arxiv_id: str, title: str) -> str:
    """文件名：`ID 短标题.pdf`。用标题便于人工判断主题是否合适。"""
    slug = re.sub(r"[^\w\u4e00-\u9fff]+", "_", title)[:48].strip("_")
    return f"{arxiv_id}_{slug}.pdf"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=47, help="目标篇数")
    parser.add_argument("--max-scan", type=int, default=8, help="每个分类最多扫几页")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    have = {p.name.split("_")[0] for p in OUT_DIR.glob("*.pdf")}
    print(f"已有 {len(have)} 篇，目标 {args.target} 篇")
    if len(have) >= args.target:
        print("已达标，不下载")
        return 0

    # 先收集候选，再统一下载 —— 避免边扫边下时被 PDF 限流打断。
    #
    # 主用**搜索页**（命中率高），列表页只作兜底：
    # 搜索页一页 100 条几乎全是相关主题，列表页 100 条只命中 1–5 条。
    need_count = args.target - len(have)
    candidates: list[dict[str, str]] = []

    for query in SEARCH_QUERIES:
        if len(candidates) >= need_count * 2:
            break
        try:
            items = scan_search(query, start=0, size=100)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"  ! 搜索「{query}」失败：{exc}")
            continue
        fresh = [
            item for item in items
            if item["id"] not in have
            and not Path(OUT_DIR, safe_name(item["id"], item["title"])).exists()
        ]
        candidates.extend(fresh)
        print(f"  搜索「{query}」：{len(items)} 条，新 {len(fresh)}")
        time.sleep(2)

    # 兜底：搜索页也不够时，再扫列表页
    if len(candidates) < need_count:
        print("\n  搜索页不够，改扫列表页补足…")
        for category in CATEGORIES:
            for page in range(args.max_scan):
                if len(candidates) >= need_count * 2:
                    break
                try:
                    items = scan_listing(category, skip=page * PAGE_SIZE)
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    print(f"  ! {category} 第 {page + 1} 页失败：{exc}")
                    break
                if not items:
                    break
                hits = [
                    item for item in items
                    if wanted(item["title"]) and item["id"] not in have
                ]
                candidates.extend(hits)
                print(f"  {category} 第 {page + 1} 页：{len(items)} 条，命中 {len(hits)}")
                time.sleep(2.5)
            if len(candidates) >= need_count * 2:
                break

    # 按 id 去重
    seen: set[str] = set()
    unique: list[dict[str, str]] = []
    for item in candidates:
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        unique.append(item)

    print(f"\n候选 {len(unique)} 篇，开始下载…")
    need = args.target - len(have)
    ok = fail = 0
    for index, item in enumerate(unique, start=1):
        if ok >= need:
            break
        target = OUT_DIR / safe_name(item["id"], item["title"])
        if target.exists():
            continue
        try:
            data = http_get(f"https://arxiv.org/pdf/{item['id']}", timeout=90)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            fail += 1
            print(f"  ✗ {item['id']} {exc}")
            time.sleep(3)
            continue
        if not data.startswith(b"%PDF"):
            fail += 1
            print(f"  ✗ {item['id']} 不是 PDF（{len(data)} 字节）")
            continue
        target.write_bytes(data)
        ok += 1
        print(f"  [{index}] ✓ {target.name[:70]}  {len(data) // 1024} KB")
        time.sleep(1.5)  # 直链也要克制，别把自己打成 429

    total = len(list(OUT_DIR.glob("*.pdf")))
    print(f"\n完成：本次成功 {ok} / 失败 {fail}；目录现有 {total} 篇")
    print(f"目录：{OUT_DIR}")
    return 0 if total >= args.target else 1


if __name__ == "__main__":
    sys.exit(main())
