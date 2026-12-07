"""通过 Crossref 官方 API 获取 DOI 元数据（FR2.1）。

合规说明：仅调用 Crossref 公开的 REST API（https://api.crossref.org），
不抓取任何第三方页面、不绕过任何访问限制；建议在 .env 中配置联系邮箱进入 polite pool。
"""

import html
import logging
import re
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import get_settings
from app.services.metadata.dedup import normalize_doi
from app.services.metadata.types import PaperMetadata

logger = logging.getLogger(__name__)

# Crossref 摘要为 JATS XML 片段，去标签后保留纯文本
_JATS_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_USER_AGENT_TEMPLATE = "SCIA-ResearchAgent/0.1 (mailto:{mailto})"


class MetadataFetchError(RuntimeError):
    """在线元数据获取失败。

    kind 取值：invalid（DOI 非法）、not_found（Crossref 无此记录）、network（网络/上游异常）。
    接口层据此区分 4xx（用户可修正）与 5xx（上游/网络问题，可重试）。
    """

    def __init__(self, message: str, kind: str = "network") -> None:
        super().__init__(message)
        self.kind = kind


def clean_abstract(raw: str | None) -> str | None:
    """清理 Crossref 摘要：剥离 JATS XML 标签并压缩空白。

    ## 为什么必须先 `html.unescape` 再剥标签（2026-12-07 实测）

    Crossref 的 `abstract` 有两种形态，取决于期刊上传方式：

    | 形态 | 例子 |
    |---|---|
    | 真 JATS XML | `<jats:p>Success in metal AM.</jats:p>` |
    | **转义过的 HTML 字符串** | `&lt;div class="section abstract"&gt;...` |

    第二类来自 MDPI / Springer 等把整段 HTML 存成字符串再交给 Crossref。
    只跑 `_JATS_TAG_RE`（`<[^>]+>`）对它是无效的 —— 里面根本没有 `<`，
    只有 `&lt;`。于是整串实体被原样入库，最终在 `/briefs` 的「摘要」列
    显示成 `&lt;div class="section abstract"&gt;…`。

    ## 顺序为什么与 `rich_text.html_to_plain` 相反

    那边是「先剥标签、后 unescape」，因为它的输入是**真 HTML**，
    如果先 unescape，正文里的 `&lt;p&gt;`（本来就该显示成字面 `<p>`）
    会变成真标签然后被删掉，吃掉正文。

    这边的输入是**已被转义的 HTML 字符串** —— 整串只有一个"真"层级，
    要先还原成 HTML 才剥得掉。判断依据用 `&lt;` / `&gt;` 是否存在，
    不是无条件 unescape：纯文本摘要里出现 `&amp;`（如 "A &amp; B"）
    也该还原成 `&`，这本来就是一个 `&amp;` 该有的显示。

    代价要说清：如果**纯文本**摘要里恰好写了字面 `&lt;`（极少，通常是作者
    在描述 XML 语法），会被还原成 `<` 并在下一步被当成标签删掉。
    这种概率远低于「整段被转义」，且丢的是一两个符号而不是整段正文。
    """
    text = str(raw or "")
    # 只有出现转义尖括号时才 unescape：纯文本摘要不做无谓改动
    if "&lt;" in text or "&gt;" in text:
        text = html.unescape(text)
    text = _JATS_TAG_RE.sub(" ", text)
    # 剥完标签可能又露出新的实体（嵌套一层的情况）
    text = html.unescape(text)
    return _WHITESPACE_RE.sub(" ", text).strip() or None


def _client_or_default(client: httpx.Client | None) -> tuple[httpx.Client, bool]:
    """返回 (client, 是否由本函数创建)。"""
    if client is not None:
        return client, False
    settings = get_settings()
    return httpx.Client(timeout=settings.HTTP_TIMEOUT_SECONDS), True


def fetch_doi_metadata(doi: str, *, client: httpx.Client | None = None) -> PaperMetadata:
    """按 DOI 从 Crossref 拉取元数据。client 可注入（便于测试与复用连接池）。"""
    settings = get_settings()
    normalized = normalize_doi(doi)
    if not normalized:
        raise MetadataFetchError("DOI 为空或格式不正确", kind="invalid")

    # DOI 中的 "/" 保持原样（Crossref 官方示例即为 /works/{doi}），其余字符转义
    url = f"{settings.CROSSREF_API_URL.rstrip('/')}/works/{quote(normalized, safe='/')}"
    params: dict[str, str] = {}
    if settings.CROSSREF_MAILTO:
        params["mailto"] = settings.CROSSREF_MAILTO
    headers = {
        "User-Agent": _USER_AGENT_TEMPLATE.format(mailto=settings.CROSSREF_MAILTO or "n/a"),
        "Accept": "application/json",
    }

    http, owns_client = _client_or_default(client)
    try:
        response = http.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise MetadataFetchError(f"调用 Crossref 失败：{exc}") from exc
    finally:
        if owns_client:
            http.close()

    if response.status_code == 404:
        raise MetadataFetchError("Crossref 中未找到该 DOI，请核对后重试", kind="not_found")
    if response.status_code >= 400:
        raise MetadataFetchError(
            f"Crossref 返回错误状态 {response.status_code}", kind="network"
        )

    try:
        message: dict[str, Any] = response.json()["message"]
    except (ValueError, KeyError, TypeError) as exc:
        raise MetadataFetchError("Crossref 返回内容无法解析", kind="network") from exc

    return _to_metadata(message, normalized)


def _to_metadata(message: dict[str, Any], doi: str) -> PaperMetadata:
    """把 Crossref 的 message 结构映射为统一元数据。"""
    titles = message.get("title") or []
    title = titles[0] if titles else None

    authors: list[str] = []
    for author in message.get("author") or []:
        if author.get("name"):
            authors.append(str(author["name"]))
            continue
        given = str(author.get("given") or "").strip()
        family = str(author.get("family") or "").strip()
        full_name = f"{given} {family}".strip()
        if full_name:
            authors.append(full_name)

    year: int | None = None
    for key in ("published-print", "published-online", "issued", "created"):
        date_parts = (message.get(key) or {}).get("date-parts") or []
        if date_parts and date_parts[0] and date_parts[0][0]:
            year = int(date_parts[0][0])
            break

    container = message.get("container-title") or []
    venue = container[0] if container else message.get("publisher")

    # 摘要为 JATS XML 片段：先去标签，再压缩多余空白
    abstract = clean_abstract(message.get("abstract"))
    keywords = [str(item) for item in (message.get("subject") or []) if item]

    # 卷 / 期 / 页（B3-8）：Crossref 都在 message 顶层，以前没取。
    # pages 原样保留字符串（"12-18" / "S1" / "e1234" 都见过）。
    return PaperMetadata(
        title=title,
        authors=authors,
        year=year,
        venue=venue,
        doi=doi,
        abstract=abstract,
        keywords=keywords,
        url=str(message.get("URL") or f"https://doi.org/{doi}"),
        volume=_first_str(message.get("volume")),
        issue=_first_str(message.get("issue")),
        pages=_first_str(message.get("page")),
        publisher=_first_str(message.get("publisher")),
        confidence=0.95 if title else 0.6,
    ).cleaned()


def _first_str(value: Any) -> str | None:
    """Crossref 的卷期页偶尔是列表（多卷合刊），取第一个即可。

    不 join：GB/T 7714 只写一个卷号，把「3,4」拼进去反而不合规。
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    text = str(value or "").strip()
    return text or None
