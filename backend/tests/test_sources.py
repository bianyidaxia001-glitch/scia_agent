"""检索源适配器的单元测试（FR1.2）。

全部使用 httpx.MockTransport 注入响应，**不发起真实网络请求**；真实连通性由
接口层的「连接测试」在运行环境验证（Sprint 4 的验证记录；原 acceptance-matrix 台账已于 2026-12-02 删除）。
"""

import httpx
import pytest

from app.services.sources import arxiv, connection_test, crossref, pubmed, semantic_scholar
from app.services.sources.base import SourceError, SourceQuery
from app.services.sources.registry import (
    all_metas,
    enabled_sources,
    get_adapter,
)

QUERY = SourceQuery(term_groups=[["激光"], ["LPBF", "PBF"]], logic="AND", limit=5)


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


# --------------------------------------------------------------------------------------
# Crossref
# --------------------------------------------------------------------------------------

_CROSSREF_ITEM_OK = {
    "DOI": "10.1016/J.Addma.2024.104000",
    "title": ["Laser powder bed fusion of Ti-6Al-4V"],
    "author": [{"given": "San", "family": "Zhang"}, {"name": "IMUT Group"}],
    "issued": {"date-parts": [[2024, 3, 1]]},
    "container-title": ["Additive Manufacturing"],
    "abstract": "<jats:p>Melt pool <jats:italic>monitoring</jats:italic> study.</jats:p>",
    "URL": "https://doi.org/10.1016/j.addma.2024.104000",
}
_CROSSREF_ITEM_NO_TITLE = {"DOI": "10.1/no-title", "title": [], "URL": "https://example.org"}


def test_crossref_search_maps_items_and_skips_titles_less() -> None:
    """Crossref 结果映射：作者、年份、刊名、摘要清洗；无标题记录被丢弃。"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/works")
        assert request.url.params["query.bibliographic"] == "激光 LPBF PBF"
        assert request.url.params["rows"] == "5"
        return httpx.Response(
            200, json={"message": {"items": [_CROSSREF_ITEM_OK, _CROSSREF_ITEM_NO_TITLE]}}
        )

    records = crossref.search(QUERY, client=_client(handler))

    assert len(records) == 1
    record = records[0]
    assert record.title == "Laser powder bed fusion of Ti-6Al-4V"
    assert record.authors == ["San Zhang", "IMUT Group"]
    assert record.year == 2024
    assert record.venue == "Additive Manufacturing"
    assert record.doi == "10.1016/j.addma.2024.104000"
    assert record.abstract == "Melt pool monitoring study."


def test_crossref_search_sends_year_and_author_filters() -> None:
    """作者与年份过滤应以参数形式下发（可核对的检索日志）。"""

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(dict(request.url.params))
        return httpx.Response(200, json={"message": {"items": []}})

    query = SourceQuery(
        term_groups=[["laser"]],
        logic="AND",
        authors=["Zhang San"],
        venues=["Additive Manufacturing"],
        year_from=2020,
        year_to=2024,
        limit=3,
    )
    crossref.search(query, client=_client(handler))

    assert captured["query.author"] == "Zhang San"
    assert captured["query.container-title"] == "Additive Manufacturing"
    assert captured["filter"] == "from-pub-date:2020-01-01,until-pub-date:2024-12-31"


# --------------------------------------------------------------------------------------
# Semantic Scholar
# --------------------------------------------------------------------------------------


def test_semantic_scholar_maps_data_and_year_param() -> None:
    """Semantic Scholar：DOI 取自 externalIds，年份以 year 参数下发。"""
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(dict(request.url.params))
        return httpx.Response(
            200,
            json={
                "total": 1,
                "data": [
                    {
                        "paperId": "abc123",
                        "title": "Porosity in LPBF",
                        "abstract": "A study",
                        "year": 2023,
                        "venue": "Journal of Laser Applications",
                        "externalIds": {"DOI": "10.2351/7.0001"},
                        "url": "https://www.semanticscholar.org/paper/abc123",
                        "authors": [{"name": "Wei Chen"}],
                    }
                ],
            },
        )

    query = SourceQuery(term_groups=[["激光"]], logic="AND", year_from=2020, year_to=2024, limit=5)
    records = semantic_scholar.search(query, client=_client(handler))

    assert captured["year"] == "2020-2024"
    assert len(records) == 1
    assert records[0].external_id == "abc123"
    assert records[0].doi == "10.2351/7.0001"
    assert records[0].venue == "Journal of Laser Applications"
    assert records[0].year == 2023


# --------------------------------------------------------------------------------------
# arXiv
# --------------------------------------------------------------------------------------

_ARXIV_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2401.01234v2</id>
    <published>2024-01-03T00:00:00Z</published>
    <title>Melt pool
      monitoring in LPBF</title>
    <summary>  A study of melt pool behaviour.  </summary>
    <author><name>San Zhang</name></author>
    <author><name>Si Li</name></author>
    <arxiv:journal_ref>Addit. Manuf. 2024</arxiv:journal_ref>
    <arxiv:doi>10.1016/J.Addma.2024.999</arxiv:doi>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2305.09999v1</id>
    <published>2023-05-16T00:00:00Z</published>
    <title>Another paper</title>
    <summary>text</summary>
    <author><name>Wei Chen</name></author>
  </entry>
</feed>
"""


def test_arxiv_search_parses_atom_entries() -> None:
    """arXiv：Atom 解析、版本号剥离、空白折叠、journal_ref/DOI 映射。"""
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(dict(request.url.params))
        return httpx.Response(200, text=_ARXIV_FEED, headers={"content-type": "application/atom+xml"})

    records = arxiv.search(QUERY, client=_client(handler))

    assert 'all:"激光"' in captured["search_query"]
    assert captured["max_results"] == "5"
    assert len(records) == 2

    first = records[0]
    assert first.external_id == "2401.01234"
    assert first.title == "Melt pool monitoring in LPBF"
    assert first.authors == ["San Zhang", "Si Li"]
    assert first.year == 2024
    assert first.venue == "Addit. Manuf. 2024"
    assert first.doi == "10.1016/j.addma.2024.999"
    assert first.url == "http://arxiv.org/abs/2401.01234v2"

    # 无 journal_ref 时以 arXiv 作为来源刊名
    assert records[1].venue == "arXiv"
    assert records[1].year == 2023


def test_arxiv_search_reports_invalid_xml() -> None:
    """XML 解析失败应给出可读错误而非 500。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<not-valid-xml")

    with pytest.raises(SourceError) as excinfo:
        arxiv.search(QUERY, client=_client(handler))

    assert excinfo.value.kind == "invalid_response"


# --------------------------------------------------------------------------------------
# PubMed
# --------------------------------------------------------------------------------------

_PUBMED_SUMMARY = {
    "result": {
        "uids": ["11111", "22222"],
        "11111": {
            "title": "Laser powder bed fusion porosity study.",
            "pubdate": "2023 Mar 12",
            "source": "Addit Manuf",
            "fulljournalname": "Additive Manufacturing",
            "authors": [{"name": "Zhang S"}, {"name": "Li S"}],
            "articleids": [{"idtype": "pubmed", "value": "11111"}, {"idtype": "doi", "value": "10.1/PM11111"}],
        },
        "22222": {
            "title": "",
            "pubdate": "2022",
            "authors": [],
            "articleids": [],
        },
    }
}


def test_pubmed_search_two_step_flow() -> None:
    """PubMed：esearch 取 PMID → esummary 取元数据；空标题记录被丢弃。"""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("esearch.fcgi"):
            assert "[Title/Abstract]" in request.url.params["term"]
            return httpx.Response(200, json={"esearchresult": {"idlist": ["11111", "22222"]}})
        assert request.url.params["id"] == "11111,22222"
        return httpx.Response(200, json=_PUBMED_SUMMARY)

    records = pubmed.search(QUERY, client=_client(handler))

    assert len(calls) == 2
    assert len(records) == 1
    record = records[0]
    assert record.external_id == "11111"
    assert record.title == "Laser powder bed fusion porosity study"
    assert record.authors == ["Zhang S", "Li S"]
    assert record.year == 2023
    assert record.venue == "Additive Manufacturing"
    assert record.doi == "10.1/pm11111"
    assert record.url == "https://doi.org/10.1/pm11111"


def test_pubmed_search_without_results() -> None:
    """无结果时不应继续调用 esummary。"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("esearch.fcgi")
        return httpx.Response(200, json={"esearchresult": {"idlist": []}})

    assert pubmed.search(QUERY, client=_client(handler)) == []


# --------------------------------------------------------------------------------------
# 错误映射与注册表
# --------------------------------------------------------------------------------------


def test_rate_limit_maps_to_rate_limited() -> None:
    """HTTP 429 应映射为 rate_limited，便于提示稍后重试。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="too many requests")

    with pytest.raises(SourceError) as excinfo:
        crossref.search(QUERY, client=_client(handler))

    assert excinfo.value.kind == "rate_limited"


def test_forbidden_maps_to_auth_required() -> None:
    """HTTP 403 应映射为 auth_required，提示可能需要授权。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="forbidden")

    with pytest.raises(SourceError) as excinfo:
        semantic_scholar.search(QUERY, client=_client(handler))

    assert excinfo.value.kind == "auth_required"


def test_registry_exposes_enabled_and_unavailable_sources() -> None:
    """注册表：4 个开放源可用；需授权源被登记但明确不可用。"""
    assert set(enabled_sources()) == {"crossref", "semantic_scholar", "arxiv", "pubmed"}

    metas = {meta.name: meta for meta in all_metas()}
    assert metas["web_of_science"].requires_auth is True
    assert metas["web_of_science"].enabled is False
    assert metas["cnki"].requires_auth is True
    assert metas["wechat"].enabled is False
    assert "不提供任何绕过平台协议" in metas["wechat"].notes


@pytest.mark.parametrize("name", ["web_of_science", "scopus", "cnki", "wanfang", "wechat"])
def test_get_adapter_rejects_unauthorized_sources(name: str) -> None:
    """需授权源必须给出 auth_required 错误，绝不提供抓取实现。"""
    with pytest.raises(SourceError) as excinfo:
        get_adapter(name)

    assert excinfo.value.kind == "auth_required"
    assert "需要授权" in str(excinfo.value)


def test_get_adapter_rejects_unknown_source() -> None:
    """未知源给出 invalid_response 错误。"""
    with pytest.raises(SourceError) as excinfo:
        get_adapter("not-a-source")

    assert excinfo.value.kind == "invalid_response"


def test_connection_test_reports_success(monkeypatch) -> None:
    """连接测试成功时返回可读结论。"""

    class _FakeAdapter:
        META = crossref.META

        @staticmethod
        def search(_query, *, client=None):  # noqa: ANN001, ANN202
            return [object()]

    monkeypatch.setattr("app.services.sources.registry.get_adapter", lambda _name: _FakeAdapter)

    ok, message = connection_test("crossref")

    assert ok is True
    assert "连接正常" in message
    assert "1 条" in message


def test_connection_test_reports_failure(monkeypatch) -> None:
    """连接测试失败时返回 false 与原因，不抛异常。"""

    class _FakeAdapter:
        META = crossref.META

        @staticmethod
        def search(_query, *, client=None):  # noqa: ANN001, ANN202
            raise SourceError("站点不可达", kind="network")

    monkeypatch.setattr("app.services.sources.registry.get_adapter", lambda _name: _FakeAdapter)

    ok, message = connection_test("crossref")

    assert ok is False
    assert "network" in message


@pytest.mark.parametrize(
    ("item", "doi", "expected"),
    [
        # 正常结构化日期
        ({"issued": {"date-parts": [[2021]]}}, None, 2021),
        # 线上优先于 preprint：published-online 比 issued 更准
        (
            {
                "issued": {"date-parts": [[None]]},
                "published-online": {"date-parts": [[2024, 5]]},
            },
            None,
            2024,
        ),
        # 核心回归：Crossref 大量记录的 issued.date-parts 为 [[null]]，
        # 旧实现 int(None) 抛 TypeError 后整条记录年份被静默丢弃（实测 150/150 全丢）。
        ({"issued": {"date-parts": [[None]]}}, "10.1016/j.addma.2023.103500", 2023),
        ({"issued": {"date-parts": [[None]]}}, "10.1089/3dp.2022.0207", 2022),
        # 脏值 / 空结构不应猜出年份
        ({"issued": {"date-parts": [[None]]}}, None, None),
        ({"issued": {"date-parts": [[]]}}, None, None),
        ({}, None, None),
        ({"issued": {"date-parts": [["不是年份"]]}}, None, None),
        # 明显不合理的历史/未来年份被拒绝
        ({"issued": {"date-parts": [[1800]]}}, None, None),
        ({"issued": {"date-parts": [[2999]]}}, None, None),
    ],
)
def test_crossref_extract_year_falls_back_from_null_date_parts(
    item: dict, doi: str | None, expected: int | None
) -> None:
    """年份提取必须对 Crossref 的 null date-parts 稳健回退，而不是静默丢弃。

    这是真实缺陷的回归测试：修复前 issued=[[null]] 时年份一律为 None，
    导致「按年份筛选」「时间线视图」在不报错的情况下全部失效。
    """
    assert crossref._extract_year({"URL": "", **item}, doi=doi) == expected

