"""检索源适配器子包（FR1.2）。"""

from app.services.sources.base import (
    SourceCapabilities,
    SourceError,
    SourceMeta,
    SourceQuery,
    SourceRecord,
)
from app.services.sources.registry import (
    UNAVAILABLE_SOURCES,
    all_metas,
    connection_test,
    enabled_sources,
    get_adapter,
)

__all__ = [
    "UNAVAILABLE_SOURCES",
    "SourceCapabilities",
    "SourceError",
    "SourceMeta",
    "SourceQuery",
    "SourceRecord",
    "all_metas",
    "connection_test",
    "enabled_sources",
    "get_adapter",
]
