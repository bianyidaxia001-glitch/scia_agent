"""从官方学术 API 批量入库真实文献（演示数据脚本）。

## 为什么需要这个脚本

演示库里 3 篇文献中有 2 篇 abstract 为空（Elsevier 系期刊在 Crossref 都不提供摘要，
`backfill_abstracts.py` 实测命中率 0%）。空摘要文献只能靠标题被检索，是 RAG 问答
效果的主要瓶颈。本脚本从**摘要开放的官方接口**拉取语料，构建可复现、可追溯的演示库。

## 数据源（实测对比，2026-11-07）

| 源 | 摘要可得性 | 实测状态 | 本脚本角色 |
|---|---|---|---|
| arXiv Atom API | 100% | **HTTP 429/503**，整机 IP 被限流，单次耗时 15—62s | 备用（`--source arxiv`） |
| OpenAlex Works API | 用 `has_abstract:true` 过滤后 10/10 有摘要（122—289 词） | HTTP 200 / 1.8s，20500+ 命中 | **默认（`--source openalex`）** |
| Semantic Scholar | — | HTTP 429 | 不使用 |

因此默认走 OpenAlex：它是开放学术图谱官方接口，摘要以 `abstract_inverted_index`
（词 → 位置数组）给出，脚本按位置还原成正文；覆盖 Elsevier / Springer / MDPI 等，
比 arXiv 更接近真实文献库的构成。

## 与业务代码的关系

**不绕过业务逻辑**：全部经 `library.build_document` + `library.find_owned_duplicate`
落库，与用户从前端导入 DOI 走完全相同的去重/归一化路径；入库后**立即**
`chunking.build_chunks` 重建分块——这一步是本项目实测的关键坑：
`build_document` / `_persist_candidates` 都不会建分块，只有 `ensure_chunks`
（检索时懒建）或显式 reindex 才会，不重建则新文献检索不到。

## 合规与限速

- 只调官方 API，不做页面抓取；带上 `mailto` 进入 polite pool；
- 默认 `--delay 1`（OpenAlex 官方上限 10 请求/秒，1 秒 1 次非常保守）；
- 幂等：以 `dedup_key`（doi: / title:<title_key>|<year>）判重，重复执行只跳过不覆盖。

## 用法

    cd backend
    $env:DATABASE_URL="sqlite+pysqlite:///../data/scia_demo.sqlite3"

    # 1) 先探路：单组 10 篇，不写库，确认字段与检索词是否合适
    python scripts/seed_papers.py --queries "laser powder bed fusion porosity" --limit 10 --dry-run --verbose

    # 2) 再真跑：默认 8 组主题 × 每组 12 篇，落库并建分块，同时导出清单
    python scripts/seed_papers.py --limit 80 --dump-json seed_dump.json

    # 3) 只看某一组
    python scripts/seed_papers.py --queries "additive manufacturing defect detection" --limit 20

`--dump-json` 导出入库清单（标题/摘要全文/DOI），供后续人工挑 18 篇写中文摘要用。
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.user import User
from app.services import chunking, library
from app.services.metadata.dedup import build_dedup_key, normalize_doi
from app.services.metadata.types import PaperMetadata
from app.services.sources.base import user_agent

logger = logging.getLogger("seed_papers")

ARXIV_API = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"
OPENALEX_API = "https://api.openalex.org/works"

# 演示主题：围绕「激光增材制造 / 材料表征」这条主线，与现有 3 篇 AlSi10Mg 文献同域，
# 保证 RAG 问答时能形成有意义的证据对比（工艺参数 → 孔隙率/缺陷/力学性能）。
DEFAULT_QUERIES: tuple[str, ...] = (
    "laser powder bed fusion porosity",
    "selective laser melting microstructure mechanical properties",
    "additive manufacturing defect detection in-situ monitoring",
    "AlSi10Mg additive manufacturing",
    "directed energy deposition titanium alloy",
    "residual stress additive manufacturing",
    "process parameters melt pool additive manufacturing",
    "machine learning additive manufacturing quality prediction",
)

MAX_AUTHORS = 50
MAX_KEYWORDS = 30
ABSTRACT_PREFIX_RE = re.compile(r"^abstract[:\s]+", re.IGNORECASE)
WHITESPACE_RE = re.compile(r"\s+")


@dataclass(slots=True)
class Stats:
    """逐类如实计数：新增/跳过/失败分开，绝不把失败算作成功。"""

    fetched: int = 0
    created: int = 0
    skipped_duplicate: int = 0
    skipped_no_title: int = 0
    skipped_no_abstract: int = 0
    chunks_built: int = 0
    no_chunks: int = 0
    failed: int = 0
    errors: dict[str, int] = field(default_factory=dict)
    created_titles: list[tuple[str, int, int]] = field(default_factory=list)
    records: list[dict] = field(default_factory=list)

    def fail(self, reason: str) -> None:
        self.failed += 1
        self.errors[reason] = self.errors.get(reason, 0) + 1

    def report(self) -> None:
        print("=" * 100)
        print(
            f"抓取={self.fetched} | 新增={self.created} | 重复跳过={self.skipped_duplicate} | "
            f"无摘要跳过={self.skipped_no_abstract} | 标题缺失={self.skipped_no_title} | "
            f"失败={self.failed}"
        )
        print(f"分块：新建 {self.chunks_built} 块，{self.no_chunks} 篇无可用分块")
        if self.errors:
            print("失败原因明细：")
            for reason, count in sorted(self.errors.items(), key=lambda item: -item[1]):
                print(f"  - {reason}：{count}")
        if self.created_titles:
            print("新增清单（[年份] 标题  (摘要字符数)）：")
            for title, year, size in self.created_titles:
                print(f"  · [{year}] {title[:78]}  ({size})")


def _clean_text(raw: str | None) -> str:
    """压缩空白、去 'Abstract:' 前缀。"""
    if not raw:
        return ""
    plain = WHITESPACE_RE.sub(" ", raw).strip()
    return ABSTRACT_PREFIX_RE.sub("", plain).strip()


def _restore_inverted_index(inverted: dict | None) -> str:
    """把 OpenAlex 的 `abstract_inverted_index`（词 → 位置数组）还原为正文。"""
    if not isinstance(inverted, dict) or not inverted:
        return ""
    positions: dict[int, str] = {}
    for word, indexes in inverted.items():
        for index in indexes or []:
            try:
                positions[int(index)] = str(word)
            except (TypeError, ValueError):
                continue
    if not positions:
        return ""
    return _clean_text(" ".join(positions[i] for i in sorted(positions)))


# ---------------------------------------------------------------- OpenAlex


def _openalex_to_metadata(work: dict) -> PaperMetadata:
    """把一条 OpenAlex work 转成项目统一的 PaperMetadata。"""
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    best_oa = work.get("best_oa_location") or {}

    authors = []
    for authorship in work.get("authorships") or []:
        name = ((authorship.get("author") or {}).get("display_name") or "").strip()
        if name:
            authors.append(name)

    keywords = [
        (item.get("display_name") or "").strip()
        for item in (work.get("keywords") or [])
    ]
    if not [k for k in keywords if k]:
        # keywords 字段较新，旧记录退化到 topics / concepts
        keywords = [
            (item.get("display_name") or "").strip()
            for item in ((work.get("topics") or [])[:5] + (work.get("concepts") or [])[:5])
        ]

    doi_raw = work.get("doi") or ""
    doi = doi_raw.replace("https://doi.org/", "").strip() or None

    return PaperMetadata(
        title=_clean_text(work.get("title") or work.get("display_name")) or None,
        authors=authors[:MAX_AUTHORS],
        year=work.get("publication_year"),
        venue=(source.get("display_name") or "").strip() or None,
        doi=doi,
        abstract=_restore_inverted_index(work.get("abstract_inverted_index")) or None,
        keywords=[k for k in keywords if k][:MAX_KEYWORDS],
        url=(location.get("landing_page_url") or best_oa.get("landing_page_url") or None),
        confidence=0.95,  # OpenAlex 官方结构化接口
    ).cleaned()


def fetch_openalex(
    query: str, *, per_query: int, client: httpx.Client
) -> tuple[list[PaperMetadata], str]:
    """按检索词取一批文献（只取有摘要的），返回 (元数据列表, 错误原因)。"""
    settings = get_settings()
    params = {
        "search": query,
        "filter": "has_abstract:true,type:article",
        "per-page": str(min(per_query, 200)),
        "sort": "relevance_score:desc",
    }
    if settings.CROSSREF_MAILTO:
        params["mailto"] = settings.CROSSREF_MAILTO

    try:
        response = client.get(OPENALEX_API, params=params)
    except httpx.HTTPError as exc:
        return [], f"openalex 请求异常：{type(exc).__name__}"
    if response.status_code == 429:
        return [], "openalex 限流（HTTP 429）"
    if response.status_code >= 400:
        return [], f"openalex HTTP {response.status_code}"
    try:
        payload = response.json()
    except ValueError:
        return [], "openalex 响应不是 JSON"

    results = payload.get("results") or []
    return [_openalex_to_metadata(work) for work in results if isinstance(work, dict)], ""


# ---------------------------------------------------------------- arXiv


def _entry_to_metadata(entry: ET.Element) -> PaperMetadata:
    """把一条 Atom entry 转成项目统一的 PaperMetadata。"""
    published = entry.findtext(f"{ATOM}published") or ""
    year = int(published[:4]) if published[:4].isdigit() else None

    abs_url = ""
    pdf_url = ""
    for link in entry.findall(f"{ATOM}link"):
        if link.get("title") == "pdf":
            pdf_url = link.get("href") or ""
        elif link.get("rel") == "alternate":
            abs_url = link.get("href") or ""

    primary = entry.find(f"{ARXIV_NS}primary_category")
    category = primary.get("term") if primary is not None else ""
    keywords = [item.get("term", "") for item in entry.findall(f"{ATOM}category")]

    return PaperMetadata(
        title=_clean_text(entry.findtext(f"{ATOM}title")) or None,
        authors=[
            _clean_text(node.findtext(f"{ATOM}name"))
            for node in entry.findall(f"{ATOM}author")
        ][:MAX_AUTHORS],
        year=year,
        venue=_clean_text(entry.findtext(f"{ARXIV_NS}journal_ref")) or "arXiv preprint",
        doi=_clean_text(entry.findtext(f"{ARXIV_NS}doi")) or None,
        abstract=_clean_text(entry.findtext(f"{ATOM}summary")) or None,
        keywords=[k for k in [category, *keywords] if k][:MAX_KEYWORDS],
        url=abs_url or pdf_url or None,
        confidence=0.95,
    ).cleaned()


def fetch_arxiv(
    query: str, *, per_query: int, client: httpx.Client
) -> tuple[list[PaperMetadata], str]:
    """按检索词取一批文献，返回 (元数据列表, 错误原因)。"""
    params = {
        "search_query": f'all:"{query}"',
        "start": "0",
        "max_results": str(per_query),
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    try:
        response = client.get(ARXIV_API, params=params, headers={"User-Agent": user_agent()})
    except httpx.HTTPError as exc:
        return [], f"arxiv 请求异常：{type(exc).__name__}"
    if response.status_code == 429:
        return [], "arxiv 限流（HTTP 429）"
    if response.status_code >= 400:
        return [], f"arxiv HTTP {response.status_code}"
    try:
        root = ET.fromstring(response.text)
    except ET.ParseError:
        return [], "arxiv 响应无法解析"
    entries = root.findall(f"{ATOM}entry")
    return [_entry_to_metadata(item) for item in entries], ""


# ---------------------------------------------------------------- 入库


def _resolve_owner(db, email: str | None) -> User:
    """选出演示数据的归属用户：指定邮箱 > admin > 最早创建的用户。"""
    if email:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            raise SystemExit(f"找不到用户 {email}，请用 --owner 指定已存在的邮箱")
        return user

    user = db.scalar(select(User).where(User.role == "admin").order_by(User.created_at))
    if user is None:
        user = db.scalar(select(User).order_by(User.created_at))
    if user is None:
        raise SystemExit("数据库里没有任何用户，请先创建管理员账号")
    return user


def seed_one(
    db,
    *,
    owner: User,
    metadata: PaperMetadata,
    visibility: str,
    tags: list[str],
    stats: Stats,
    dry_run: bool,
    require_abstract: bool,
) -> None:
    """单篇入库：判重 → 建实体 → 落库 → 建分块。"""
    if not metadata.title:
        stats.skipped_no_title += 1
        return
    if require_abstract and not (metadata.abstract and len(metadata.abstract) >= 80):
        stats.skipped_no_abstract += 1
        return

    dedup_key = build_dedup_key(
        doi=normalize_doi(metadata.doi), title=metadata.title, year=metadata.year
    )
    if library.find_owned_duplicate(db, owner_id=owner.id, dedup_key=dedup_key):
        stats.skipped_duplicate += 1
        logger.debug("重复跳过：%s", metadata.title[:60])
        return

    if dry_run:
        stats.created += 1
        stats.created_titles.append(
            (metadata.title, metadata.year or 0, len(metadata.abstract or ""))
        )
        return

    try:
        document = library.build_document(
            owner=owner,
            metadata=metadata,
            source_type="link",
            visibility=visibility,
            tags=tags,
        )
        db.add(document)
        db.commit()
        db.refresh(document)
    except Exception as exc:
        db.rollback()
        stats.fail(f"入库失败：{type(exc).__name__}")
        logger.debug("入库失败：%s", metadata.title[:60], exc_info=True)
        return

    stats.created += 1
    stats.created_titles.append(
        (metadata.title, metadata.year or 0, len(metadata.abstract or ""))
    )
    stats.records.append(
        {
            "id": str(document.id),
            "title": metadata.title,
            "year": metadata.year,
            "venue": metadata.venue,
            "doi": metadata.doi,
            "url": metadata.url,
            "abstract": metadata.abstract or "",
            "authors": metadata.authors,
        }
    )

    try:
        built = chunking.build_chunks(db, document)
        if built:
            stats.chunks_built += built
        else:
            stats.no_chunks += 1
            logger.warning("未生成分块：%s", metadata.title[:60])
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        stats.fail(f"分块失败：{type(exc).__name__}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="从官方学术 API（默认 OpenAlex）批量入库演示文献，幂等且自动建分块"
    )
    parser.add_argument(
        "--source",
        default="openalex",
        choices=["openalex", "arxiv"],
        help="数据源，默认 openalex（arXiv 在本机被限流，仅作备用）",
    )
    parser.add_argument(
        "--queries",
        nargs="*",
        default=None,
        help="自定义检索词（空格分隔多组）；默认使用内置 8 组增材制造主题",
    )
    parser.add_argument("--per-query", type=int, default=12, help="每组抓取篇数，默认 12")
    parser.add_argument("--limit", type=int, default=0, help="总入库上限（0 表示不限制）")
    parser.add_argument("--delay", type=float, default=1.0, help="请求间隔秒，默认 1")
    parser.add_argument("--owner", default=None, help="归属用户邮箱；默认取 admin")
    parser.add_argument(
        "--visibility",
        default="team",
        choices=["private", "team", "public"],
        help="文献可见范围，默认 team（所有已审核会员可检索）",
    )
    parser.add_argument(
        "--tag", action="append", default=None, help="附加标签，可重复；默认 demo-seed"
    )
    parser.add_argument(
        "--allow-no-abstract",
        action="store_true",
        help="允许入库无摘要文献（默认拒绝：无摘要文献检索价值极低）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只探测不写库")
    parser.add_argument("--dump-json", default=None, help="把入库清单导出为 JSON")
    parser.add_argument("--verbose", action="store_true", help="打印每篇处理过程")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(message)s"
    )
    if args.source == "arxiv" and args.delay < 3:
        logger.warning("arXiv 要求请求间隔 ≥3s，当前 %.1fs 可能被限流", args.delay)

    queries = args.queries or list(DEFAULT_QUERIES)
    tags = args.tag or ["demo-seed"]
    stats = Stats()
    fetch = fetch_openalex if args.source == "openalex" else fetch_arxiv

    get_settings()  # 触发配置校验，尽早暴露 DATABASE_URL 问题
    db = SessionLocal()
    try:
        owner = _resolve_owner(db, args.owner)
        print(f"数据源：{args.source} | 归属用户：{owner.email}（{owner.role}）| 可见范围：{args.visibility}")
        print(f"检索词 {len(queries)} 组 | 每组 {args.per_query} 篇 | 上限 {args.limit or '不限'}")
        print(f"写库：{'否（dry-run）' if args.dry_run else '是'}")

        with httpx.Client(timeout=60.0, follow_redirects=True) as client:
            for index, query in enumerate(queries, start=1):
                if args.limit and stats.created >= args.limit:
                    print(f"已达上限 {args.limit}，停止抓取")
                    break

                print(f"\n[{index}/{len(queries)}] 检索：{query}")
                items, error = fetch(query, per_query=args.per_query, client=client)
                if error:
                    stats.fail(error)
                    print(f"  × {error}")
                    continue

                stats.fetched += len(items)
                print(f"  取回 {len(items)} 篇")
                for metadata in items:
                    if args.limit and stats.created >= args.limit:
                        break
                    seed_one(
                        db,
                        owner=owner,
                        metadata=metadata,
                        visibility=args.visibility,
                        tags=tags,
                        stats=stats,
                        dry_run=args.dry_run,
                        require_abstract=not args.allow_no_abstract,
                    )
                    if args.verbose:
                        print(f"    · [{metadata.year}] {metadata.title[:72]}")

                if index < len(queries):
                    time.sleep(args.delay)
    finally:
        db.close()

    stats.report()
    if args.dump_json and stats.records:
        target = Path(args.dump_json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(stats.records, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"已导出 {len(stats.records)} 条到 {target}")

    # 全部失败才算脚本失败；部分跳过是正常幂等行为
    if stats.failed and not stats.created:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
