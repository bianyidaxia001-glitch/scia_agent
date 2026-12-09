"""检索源注册表（FR1.2）。

- 已启用：Crossref、Semantic Scholar、arXiv、PubMed（均为官方开放接口）；
- 需授权源（Web of Science、Scopus、CNKI、万方、微信公众号）**不提供任何抓取实现**，
  仅登记为「需授权」，调用时返回明确错误，符合「不非法爬取、仅使用授权源」的合规约束。
"""

import logging
from types import ModuleType

import httpx

from app.services.sources import arxiv, crossref, pubmed, semantic_scholar
from app.services.sources.base import (
    SourceCapabilities,
    SourceError,
    SourceMeta,
    SourceQuery,
)

logger = logging.getLogger(__name__)

_ADAPTERS: dict[str, ModuleType] = {
    crossref.META.name: crossref,
    semantic_scholar.META.name: semantic_scholar,
    arxiv.META.name: arxiv,
    pubmed.META.name: pubmed,
}

# 需机构授权或平台许可的源：仅登记元信息，不实现采集
UNAVAILABLE_SOURCES: tuple[SourceMeta, ...] = (
    SourceMeta(
        name="web_of_science",
        label="Web of Science",
        capabilities=SourceCapabilities(),
        requires_auth=True,
        enabled=False,
        notes="需机构订阅与 Clarivate API 授权；未获授权前不提供采集",
    ),
    SourceMeta(
        name="scopus",
        label="Scopus",
        capabilities=SourceCapabilities(),
        requires_auth=True,
        enabled=False,
        notes="需 Elsevier API Key 授权；未获授权前不提供采集",
    ),
    SourceMeta(
        name="cnki",
        label="CNKI 知网",
        capabilities=SourceCapabilities(),
        requires_auth=True,
        enabled=False,
        notes="需机构订阅与官方授权接口；未获授权前不提供采集",
    ),
    SourceMeta(
        name="wanfang",
        label="万方",
        capabilities=SourceCapabilities(),
        requires_auth=True,
        enabled=False,
        notes="需机构订阅与官方授权接口；未获授权前不提供采集",
    ),
    SourceMeta(
        name="wechat",
        label="微信公众号",
        capabilities=SourceCapabilities(),
        requires_auth=True,
        enabled=False,
        notes="仅支持用户转发、授权 RSS 或官方接口；不提供任何绕过平台协议的方式（FR1.3）",
    ),
)


def all_metas() -> list[SourceMeta]:
    """全部源（含未启用的需授权源），用于前端展示与合规说明。"""
    return [adapter.META for adapter in _ADAPTERS.values()] + list(UNAVAILABLE_SOURCES)


def enabled_sources() -> list[str]:
    """已启用且无需授权的源名称。"""
    return list(_ADAPTERS)


def get_adapter(name: str) -> ModuleType:
    """取适配器模块；需授权源与未知源分别给出明确错误。

    **读**：检索源适配器只读，无写路径。
    """
    adapter = _ADAPTERS.get(name)
    if adapter is not None:
        return adapter

    unavailable = next((meta for meta in UNAVAILABLE_SOURCES if meta.name == name), None)
    if unavailable is not None:
        raise SourceError(
            f"{unavailable.label} 需要授权后才能使用：{unavailable.notes}", kind="auth_required"
        )
    raise SourceError(f"未知的检索源：{name}", kind="invalid_response")


def connection_test(name: str, *, client: httpx.Client | None = None) -> tuple[bool, str]:
    """对指定源做一次最小查询探活，返回 (是否成功, 说明)。"""
    adapter = get_adapter(name)
    probe = SourceQuery(term_groups=[["electron"]], logic="AND", limit=1)
    try:
        records = adapter.search(probe, client=client)
    except SourceError as exc:
        return False, f"连接失败（{exc.kind}）：{exc}"
    except Exception as exc:  # noqa: BLE001 - 探活需返回可读结论而非抛错
        logger.warning("检索源探活异常 source=%s error=%s", name, exc)
        return False, f"连接失败：{exc}"
    return True, f"连接正常，测试查询返回 {len(records)} 条记录"
