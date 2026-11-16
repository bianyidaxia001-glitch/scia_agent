"""补全文献摘要（数据侧增强，运维脚本）。

背景（RAG 体检实测）：开发库 2538 篇里有 **1712 篇（67%）无摘要或摘要过短**，
这些文献只能靠标题/作者等元数据被检索，是当前检索效果的主要瓶颈之一。

补齐来源（**只调官方 API，不做页面抓取**，与 FR1.3 合规口径一致）：
- URL 里含 arXiv 标识（`arxiv.org/abs/xxxx`）→ arXiv 官方 Atom 接口，按 id 取 `summary`；
- 有 DOI → Crossref 官方 `works/{doi}` 接口取 `abstract`（JATS XML，脚本会去标签）；
- Crossref 无摘要时再查 **OpenAlex**（官方开放学术图谱）的 `abstract_inverted_index`
  （词 → 位置数组，脚本按位置还原成摘要文本）。

实测背景（2026-10-17，开发库）：待补摘要的 1713 篇**全部是 DOI 记录、无 arXiv 标识**，
抽样 12 篇 Crossref 命中 0 篇（Elsevier/Wiley 的图书章节多不提供摘要）、OpenAlex 命中 4 篇；
因此脚本按 arXiv → Crossref → OpenAlex 依次尝试，逐条如实记录「上游确实没有摘要」与「请求失败」。

安全与可复现约束：
- **幂等且不覆盖**：只补「摘要为空或短于阈值」的文献，已有摘要的绝不改写；
- **质量门槛**：上游偶尔返回「25.030」这类非摘要内容，短于 `--min-chars` 的一律丢弃，不计入成功；
- **补完即重建分块**：分块是检索的最小单位，摘要更新后立即 `build_chunks` 重建，
  否则新内容不会被检索到（重建是幂等的，只影响该篇文献）；
- 有界限速：默认每次请求间隔 1 秒（可调），逐条如实记录「上游确实没有」与「请求失败」；
- `--dry-run` 只探测不写库，用于先评估覆盖率；`--random` 随机抽样以避免批次偏差；
- `--only-doi` 只处理带 DOI 的条目：中文期刊常无 DOI，上游按定义查不到，
  先跳过后能把这批请求额度全用在有戏的条目上（金融方向 107 篇里 69 篇缺摘要，
  其中 38 篇无 DOI，不开这个开关会白跑一半请求）；
- 不改动标题/作者等其它字段，只补 `abstract`，并在结束时打印统计与抽样预览。

用法：
    cd backend
    $env:DATABASE_URL="sqlite+pysqlite:///./scia-dev.sqlite3"      # PowerShell
    python scripts/backfill_abstracts.py --limit 30 --dry-run    # 先探测
    python scripts/backfill_abstracts.py --limit 500             # 分批真跑（可续跑）
    python scripts/backfill_abstracts.py --only-doi --limit 100  # 只补带 DOI 的

建议分批执行（如每次 300—500 篇）以便中断续跑：脚本每次都从未补全的文献里继续。
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from sqlalchemy import func, or_, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.document import Document
from app.services import chunking
from app.services.metadata.dedup import normalize_doi
from app.services.sources.base import user_agent

logger = logging.getLogger("backfill_abstracts")

MIN_ABSTRACT_CHARS = 40
# 按标题模糊检索时必须达到的相似度（归一化后比对）。
# 定 0.9 而不是 0.7：0.7 会把「CEO connectedness and corporate fraud」匹配到
# 「CEO connectedness and stock price crash risk」这类近亲标题，
# 等于把别的论文摘要抄进来。宁可漏，不可错。
_TITLE_MATCH_THRESHOLD = 0.9
ARXIV_ID_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([^v\s/]+)", re.IGNORECASE)
JATS_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")
ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass(slots=True)
class Stats:
    """逐类如实计数（成功/无摘要/失败原因分开统计，不把失败算作成功）。"""

    filled: int = 0
    skipped_has_abstract: int = 0
    no_identifier: int = 0
    empty_at_source: int = 0
    failed: int = 0
    errors: dict[str, int] = field(default_factory=dict)
    samples: list[tuple[str, str]] = field(default_factory=list)

    def fail(self, reason: str) -> None:
        self.failed += 1
        self.errors[reason] = self.errors.get(reason, 0) + 1

    def report(self) -> None:
        print("=" * 90)
        print(f"补全成功={self.filled} | 已有摘要跳过={self.skipped_has_abstract} | "
              f"无 DOI/arXiv 标识={self.no_identifier} | 上游无摘要={self.empty_at_source} | 失败={self.failed}")
        if self.errors:
            print("失败原因明细：")
            for reason, count in sorted(self.errors.items(), key=lambda item: -item[1]):
                print(f"  - {reason}：{count}")
        if self.samples:
            print("抽样预览（标题 → 摘要前 140 字）：")
            for title, abstract in self.samples:
                print(f"  · {title[:70]}\n    {abstract[:140]}")


def _classify(reason: str) -> str:
    """区分「上游确实没有摘要」（missing）与「请求失败」（failed）。

    多来源的原因用「；」拼接：只有当每一段都明确表示「没有该记录 / 没有摘要」时才算上游缺失，
    否则计入失败并保留完整原因——绝不把限流、超时、解析失败伪装成「上游没有」。
    """
    if not reason:
        return "missing"
    markers = ("无该 DOI 记录", "记录无 abstract", "记录无摘要", "无摘要")
    parts = [part for part in reason.split("；") if part]
    if all(any(marker in part for marker in markers) for part in parts):
        return "missing"
    return "failed"


def _clean_abstract(text: str | None) -> str:
    """清洗上游摘要：去 JATS/HTML 标签、压缩空白、去掉 arXiv 的 'Abstract:' 前缀。"""
    if not text:
        return ""
    plain = JATS_TAG_RE.sub(" ", text)
    plain = plain.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    plain = WHITESPACE_RE.sub(" ", plain).strip()
    return re.sub(r"^abstract[:\s]+", "", plain, flags=re.IGNORECASE).strip()


def _arxiv_id(document: Document) -> str | None:
    """从 URL 里取 arXiv 标识（这批文献的 venue 多为 arXiv）。"""
    if not document.url:
        return None
    match = ARXIV_ID_RE.search(document.url)
    return match.group(1) if match else None


def fetch_arxiv_abstract(arxiv_id: str, *, client: httpx.Client) -> tuple[str, str]:
    """按 arXiv id 取摘要，返回 (摘要, 失败原因)。"""
    response = client.get(
        "https://export.arxiv.org/api/query",
        params={"id_list": arxiv_id, "max_results": "1"},
        headers={"User-Agent": user_agent()},
    )
    if response.status_code == 429:
        return "", "arxiv 限流（HTTP 429）"
    if response.status_code >= 400:
        return "", f"arxiv HTTP {response.status_code}"
    try:
        root = ET.fromstring(response.text)
    except ET.ParseError:
        return "", "arxiv 响应无法解析"
    entry = root.find(f"{ATOM}entry")
    if entry is None:
        return "", "arxiv 未返回该 id 的记录"
    summary = " ".join((entry.findtext(f"{ATOM}summary") or "").split())
    return _clean_abstract(summary), "" if summary else "arxiv 记录无摘要"


def fetch_crossref_abstract(doi: str, *, client: httpx.Client) -> tuple[str, str]:
    """按 DOI 取摘要（Crossref 官方 works 接口），返回 (摘要, 失败原因)。"""
    settings = get_settings()
    params = {"mailto": settings.CROSSREF_MAILTO} if settings.CROSSREF_MAILTO else None
    response = client.get(
        f"{settings.CROSSREF_API_URL.rstrip('/')}/works/{doi}",
        params=params,
        headers={"User-Agent": user_agent()},
    )
    if response.status_code == 404:
        return "", "crossref 无该 DOI 记录"
    if response.status_code == 429:
        return "", "crossref 限流（HTTP 429）"
    if response.status_code >= 400:
        return "", f"crossref HTTP {response.status_code}"
    try:
        payload = response.json()
    except ValueError:
        return "", "crossref 响应不是 JSON"
    message = payload.get("message") or {}
    abstract = _clean_abstract(message.get("abstract"))
    return abstract, "" if abstract else "crossref 记录无 abstract 字段"


def _openalex_abstract(payload: dict) -> str:
    """把 OpenAlex 的 `abstract_inverted_index`（词 → 位置数组）还原为摘要文本。"""
    inverted = payload.get("abstract_inverted_index") or {}
    if not isinstance(inverted, dict) or not inverted:
        return ""
    positions: dict[int, str] = {}
    for word, indexes in inverted.items():
        for index in indexes or []:
            positions[int(index)] = str(word)
    if not positions:
        return ""
    return _clean_abstract(" ".join(positions[index] for index in sorted(positions)))


def fetch_openalex_abstract(doi: str, *, client: httpx.Client) -> tuple[str, str]:
    """按 DOI 取摘要（OpenAlex 官方接口），返回 (摘要, 失败原因)。"""
    settings = get_settings()
    params = {"mailto": settings.CROSSREF_MAILTO} if settings.CROSSREF_MAILTO else None
    response = client.get(
        f"{settings.OPENALEX_API_URL.rstrip('/')}/works/doi:{doi}",
        params=params,
        headers={"User-Agent": user_agent()},
    )
    if response.status_code == 404:
        return "", "openalex 无该 DOI 记录"
    if response.status_code == 429:
        return "", "openalex 限流（HTTP 429）"
    if response.status_code >= 400:
        return "", f"openalex HTTP {response.status_code}"
    try:
        payload = response.json()
    except ValueError:
        return "", "openalex 响应不是 JSON"
    abstract = _openalex_abstract(payload)
    return abstract, "" if abstract else "openalex 记录无摘要"


def fetch_openalex_by_title(
    title: str, *, client: httpx.Client
) -> tuple[str, str, str]:
    """按标题检索 OpenAlex（无 DOI 的条目用），返回 (DOI, 摘要, 失败原因)。

    ## 为什么需要这条兜底

    11.15 那份中文参考论文的参考文献，入库时只有题录（标题/作者/刊名/年），
    没有 DOI —— 金融方向 38 篇无摘要的条目里有 6 篇是英文经典文献
    （"CEO connectedness and corporate fraud" 之类），它们在 Crossref / OpenAlex
    里**有 DOI 也有摘要**，只是入库时没带上 DOI。按 DOI 查这条路对它们永远走不通。

    ## 必须校验标题相似度

    标题检索是模糊匹配，接口一定会返回「最像的几条」，哪怕完全不相关。
    直接取第一条会把别人的摘要写进我们的文献，等于凭空编造。
    所以要求归一化后相似度 ≥ `_TITLE_MATCH_THRESHOLD` 才收，
    并且**顺手把查到的 DOI 补回文献**（下次就能按 DOI 走了）。
    """
    settings = get_settings()
    params: dict[str, str] = {"filter": f"title.search:{title}", "per-page": "5"}
    if settings.CROSSREF_MAILTO:
        params["mailto"] = settings.CROSSREF_MAILTO
    response = client.get(
        f"{settings.OPENALEX_API_URL.rstrip('/')}/works",
        params=params,
        headers={"User-Agent": user_agent()},
    )
    if response.status_code == 429:
        return "", "", "openalex 按标题检索限流（HTTP 429）"
    if response.status_code >= 400:
        return "", "", f"openalex 按标题检索 HTTP {response.status_code}"
    try:
        payload = response.json()
    except ValueError:
        return "", "", "openalex 按标题检索响应不是 JSON"

    best: tuple[float, str, str] | None = None
    for work in payload.get("results") or []:
        candidate = (work.get("title") or "").strip()
        if not candidate:
            continue
        score = _title_similarity(title, candidate)
        if score < _TITLE_MATCH_THRESHOLD:
            continue
        doi = (work.get("doi") or "").replace("https://doi.org/", "").strip()
        abstract = _openalex_abstract(work)
        if best is None or score > best[0]:
            best = (score, doi, abstract)

    if best is None:
        return "", "", "openalex 按标题未找到足够相似记录"
    _, doi, abstract = best
    if not abstract:
        return doi, "", "openalex 记录无摘要"
    return doi, abstract, ""


def _normalize_title(title: str) -> str:
    """标题归一化：去标点、全角转半角近似、小写、压空白，只留字母数字与汉字。"""
    return WHITESPACE_RE.sub("", re.sub(r"[^\w\u4e00-\u9fff]+", "", title.lower()))


def _title_similarity(left: str, right: str) -> float:
    """两条标题的相似度（0~1）。用 difflib，不引入额外依赖。"""
    import difflib

    a, b = _normalize_title(left), _normalize_title(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def main() -> int:
    parser = argparse.ArgumentParser(description="补全文献摘要（官方 API，幂等）")
    parser.add_argument("--limit", type=int, default=50, help="本次最多处理多少篇（默认 50）")
    parser.add_argument("--dry-run", action="store_true", help="只探测不写库")
    parser.add_argument("--delay", type=float, default=1.0, help="每次请求间隔秒数（默认 1.0）")
    parser.add_argument("--min-chars", type=int, default=MIN_ABSTRACT_CHARS, help="摘要短于该长度视为缺失")
    parser.add_argument("--random", action="store_true", help="随机抽取（用于评估覆盖率，避免批次偏差）")
    parser.add_argument(
        "--only-doi",
        action="store_true",
        help="只处理带 DOI 的条目（无 DOI 的按定义查不到上游，跳过省请求）",
    )
    parser.add_argument(
        "--by-title",
        action="store_true",
        help="无 DOI 的条目按标题回查 OpenAlex（命中会顺手补上 DOI，相似度需 ≥0.9）",
    )
    parser.add_argument("--verbose", action="store_true", help="打印逐条处理日志")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")
    settings = get_settings()
    print(f"目标库={settings.database_url.split('///')[-1]} | 本次上限={args.limit} 篇 | "
          f"dry-run={args.dry_run} | 请求间隔={args.delay}s")

    stats = Stats()
    db = SessionLocal()
    try:
        pending_query = select(Document).where(
            or_(
                Document.abstract.is_(None),
                func.length(func.coalesce(Document.abstract, "")) < args.min_chars,
            )
        )
        total_query = select(func.count()).select_from(Document)
        if args.only_doi:
            pending_query = pending_query.where(Document.doi.is_not(None))
            total_query = total_query.where(Document.doi.is_not(None))
        pending_query = (
            pending_query.order_by(func.random()) if args.random else pending_query.order_by(Document.created_at.desc())
        )
        pending = list(db.scalars(pending_query.limit(args.limit)).all())
        total_missing = db.scalar(
            total_query.where(
                or_(
                    Document.abstract.is_(None),
                    func.length(func.coalesce(Document.abstract, "")) < args.min_chars,
                )
            )
        )
        print(f"库内待补摘要文献共 {total_missing} 篇；本次处理 {len(pending)} 篇")

        with httpx.Client(timeout=settings.HTTP_TIMEOUT_SECONDS) as client:
            for index, document in enumerate(pending, start=1):
                if document.abstract and len(document.abstract) >= args.min_chars:
                    stats.skipped_has_abstract += 1
                    continue

                arxiv_id = _arxiv_id(document)
                doi = normalize_doi(document.doi)
                abstract, reason = "", ""
                if arxiv_id:
                    abstract, reason = fetch_arxiv_abstract(arxiv_id, client=client)
                if not abstract and doi:
                    abstract, reason = fetch_crossref_abstract(doi, client=client)
                    if not abstract:
                        openalex_abstract, openalex_reason = fetch_openalex_abstract(doi, client=client)
                        if openalex_abstract:
                            abstract, reason = openalex_abstract, ""
                        else:
                            reason = f"{reason}；{openalex_reason}"
                if not abstract and not doi and args.by_title and not arxiv_id:
                    # 无 DOI 的题录：按标题回查，命中就顺手把 DOI 补回去
                    found_doi, title_abstract, title_reason = fetch_openalex_by_title(
                        document.title, client=client
                    )
                    if title_abstract:
                        abstract, reason = title_abstract, ""
                    else:
                        reason = title_reason
                    if found_doi and not args.dry_run:
                        document.doi = normalize_doi(found_doi)
                        db.commit()
                    elif found_doi:
                        logger.info("（dry-run）会补 DOI：%s → %s", document.title[:40], found_doi)
                if not arxiv_id and not doi and not args.by_title:
                    stats.no_identifier += 1
                    logger.info("跳过（无 DOI/arXiv 标识）：%s", document.title[:60])
                    continue

                if abstract:
                    # 质量门槛：上游偶尔返回「25.030」这类非摘要内容，过短/无实义的一律不收
                    if len(abstract) < args.min_chars:
                        stats.empty_at_source += 1
                        logger.info("丢弃过短内容（%s 字）：%s", len(abstract), document.title[:60])
                        continue
                    stats.filled += 1
                    if len(stats.samples) < 5:
                        stats.samples.append((document.title, abstract))
                    if not args.dry_run:
                        document.abstract = abstract
                        db.commit()
                        # 摘要变了必须重建分块，否则新内容不会被检索到（分块是检索的最小单位）
                        chunking.build_chunks(db, document)
                    logger.info("[%s/%s] 补全：%s", index, len(pending), document.title[:60])
                elif _classify(reason) == "missing":
                    stats.empty_at_source += 1
                else:
                    stats.fail(reason)

                if index < len(pending):
                    time.sleep(max(args.delay, 0.0))

        stats.report()
        if args.dry_run:
            print("\n（dry-run：未写入数据库；如需真跑请去掉 --dry-run）")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
