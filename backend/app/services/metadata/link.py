"""链接解析（FR2.1）。

合规约束：本模块**不抓取**目标网页内容（避免违反平台条款），只做链接本身的结构解析：
- doi.org / dx.doi.org 链接 → 提取 DOI，再由 Crossref 官方 API 补全元数据；
- arXiv 链接 → 记录 arXiv 编号，标题等元数据需用户补充（不解析页面）；
- 其他链接 → 仅保存 URL，要求用户手动补全标题。
"""

import re

from app.services.metadata.dedup import normalize_doi
from app.services.metadata.pdf import MetadataExtractionError
from app.services.metadata.types import PaperMetadata

_ARXIV_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5})(v\d+)?", re.IGNORECASE)
_DOI_IN_URL_RE = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")


def parse_link_metadata(url: str) -> PaperMetadata:
    """解析链接结构，返回可确定的元数据（可能只有 DOI 或仅 URL）。"""
    raw = (url or "").strip()
    if not raw:
        raise MetadataExtractionError("链接不能为空")
    if not re.match(r"^https?://", raw, re.IGNORECASE):
        raise MetadataExtractionError("链接必须以 http:// 或 https:// 开头")

    doi_match = _DOI_IN_URL_RE.search(raw)
    if doi_match:
        doi = normalize_doi(doi_match.group(0).rstrip(".,;)]}"))
        return PaperMetadata(doi=doi, url=raw, confidence=0.4).cleaned()

    arxiv_match = _ARXIV_RE.search(raw)
    if arxiv_match:
        return PaperMetadata(
            url=raw,
            keywords=[f"arXiv:{arxiv_match.group(1)}"],
            confidence=0.3,
        ).cleaned()

    return PaperMetadata(url=raw, confidence=0.0).cleaned()
