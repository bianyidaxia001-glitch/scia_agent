"""元数据抽取子包（FR2.1）。"""

from app.services.metadata.bibtex import parse_bibtex
from app.services.metadata.crossref import MetadataFetchError, fetch_doi_metadata
from app.services.metadata.dedup import (
    TITLE_OVERLAP_THRESHOLD,
    build_dedup_key,
    normalize_doi,
    normalize_tags,
    tags_to_text,
    title_key,
    title_overlap,
)
from app.services.metadata.link import parse_link_metadata
from app.services.metadata.pdf import MetadataExtractionError, extract_pdf_metadata
from app.services.metadata.types import PaperMetadata

__all__ = [
    "TITLE_OVERLAP_THRESHOLD",
    "MetadataExtractionError",
    "MetadataFetchError",
    "PaperMetadata",
    "build_dedup_key",
    "extract_pdf_metadata",
    "fetch_doi_metadata",
    "normalize_doi",
    "normalize_tags",
    "parse_bibtex",
    "parse_link_metadata",
    "tags_to_text",
    "title_key",
    "title_overlap",
]
