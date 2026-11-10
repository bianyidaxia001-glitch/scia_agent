"""PDF 元数据启发式抽取（FR2.1）。

说明：本模块从 PDF 首页文本中**推断**标题、年份与 DOI，属于启发式方法，
置信度刻意给低（0.35—0.5），前端据此提示用户人工复核，绝不伪装成高准确率结果。
题目/作者/摘要在 PDF 中往往缺少稳定的机器可读标记，最终准确率以人工确认后的数据为准。
"""

import re
from pathlib import Path

from app.services.metadata.types import PaperMetadata

_DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")
# 命中这些关键词的行通常是页眉、版权、收稿信息，不应作为标题
_NOISE_RE = re.compile(
    r"(?i)(doi|https?://|www\.|arxiv|issn|isbn|copyright|©|received|accepted|"
    r"available online|all rights reserved|vol\.|no\.\s*\d)"
)
# 期刊页眉常见形式「Additive Manufacturing 88 (2024) 104000」：括号年份后紧跟文章编号
_CITATION_LINE_RE = re.compile(r"\(\s*(?:19|20)\d{2}\s*\)\s*\d")
_HAS_LETTER_RE = re.compile(r"[A-Za-z\u4e00-\u9fff]")


class MetadataExtractionError(RuntimeError):
    """文件无法解析（损坏、加密、格式不符）。"""


def extract_pdf_metadata(path: Path, *, max_pages: int = 2) -> PaperMetadata:
    """从 PDF 前若干页文本推断元数据。"""
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise MetadataExtractionError("PDF 已加密，无法自动解析元数据")
        chunks = [(page.extract_text() or "") for page in reader.pages[:max_pages]]
    except MetadataExtractionError:
        raise
    except Exception as exc:
        raise MetadataExtractionError(f"PDF 解析失败：{exc}") from exc

    return analyse_pdf_text("\n".join(chunks))


def extract_pdf_text(path: Path, *, max_pages: int | None = None) -> str:
    """抽取 PDF 全文（用于分块与引用溯源）。max_pages 为空表示全部页。"""
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise MetadataExtractionError("PDF 已加密，无法抽取正文")
        pages = reader.pages if max_pages is None else reader.pages[:max_pages]
        chunks = [(page.extract_text() or "") for page in pages]
    except MetadataExtractionError:
        raise
    except Exception as exc:
        raise MetadataExtractionError(f"PDF 正文抽取失败：{exc}") from exc

    return "\n".join(chunks)


def analyse_pdf_text(text: str) -> PaperMetadata:
    """从前若干页纯文本推断元数据（与 PDF 读取解耦，便于直接单测）。"""
    text = (text or "").strip()
    if not text:
        return PaperMetadata(confidence=0.0)

    doi_match = _DOI_RE.search(text)
    doi = doi_match.group(0).rstrip(".,;)]}") if doi_match else None

    lines = [line.strip() for line in text.splitlines() if line.strip()]

    title: str | None = None
    for line in lines[:25]:
        if not (12 <= len(line) <= 300):
            continue
        if _NOISE_RE.search(line) or _CITATION_LINE_RE.search(line):
            continue
        if not _HAS_LETTER_RE.search(line):
            continue
        title = line
        break

    year: int | None = None
    for line in lines[:40]:
        year_match = _YEAR_RE.search(line)
        if year_match:
            year = int(year_match.group(0))
            break

    if title and doi:
        confidence = 0.5
    elif title:
        confidence = 0.35
    else:
        confidence = 0.1

    return PaperMetadata(
        title=title,
        year=year,
        doi=doi,
        confidence=confidence,
    ).cleaned()
