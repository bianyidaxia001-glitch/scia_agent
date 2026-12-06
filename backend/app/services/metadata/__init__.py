"""元数据抽取子包（FR2.1）。"""

from app.services.metadata.bibtex import parse_bibtex
from app.services.metadata.crossref import MetadataFetchError, fetch_doi_metadata
from app.services.metadata.dedup import (
    MAX_EXTENSION_GAP,
    MAX_LENGTH_RATIO,
    MIN_EXTENSION_LEN,
    TITLE_BUCKET_PREFIX,
    TITLE_OVERLAP_THRESHOLD,
    build_dedup_key,
    normalize_doi,
    normalize_tags,
    plausible_extension,
    tags_to_text,
    title_bucket_range,
    title_key,
    title_overlap,
)
from app.services.metadata.link import parse_link_metadata
from app.services.metadata.ris import decode_import_bytes, looks_like_ris, parse_ris
from app.services.metadata.pdf import MetadataExtractionError, extract_pdf_metadata
from app.services.metadata.types import PaperMetadata

__all__ = [
    "MAX_EXTENSION_GAP",
    "MAX_LENGTH_RATIO",
    "MIN_EXTENSION_LEN",
    "TITLE_BUCKET_PREFIX",
    "TITLE_OVERLAP_THRESHOLD",
    "MetadataExtractionError",
    "MetadataFetchError",
    "PaperMetadata",
    "build_dedup_key",
    "decode_import_bytes",
    "extract_pdf_metadata",
    "fetch_doi_metadata",
    "normalize_doi",
    "normalize_tags",
    "parse_bibtex",
    "looks_like_ris",
    "parse_link_metadata",
    "parse_ris",
    "plausible_extension",
    "tags_to_text",
    "title_bucket_range",
    "title_key",
    "title_overlap",
]
