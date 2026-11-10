"""引文滚雪球（A-2）的用例。

分两类：
- HTTP 解析层：用 httpx.MockTransport 注入响应，验证字段归一化与错误映射，不发真实请求；
- 编排层：monkeypatch 掉抓取函数，只验证去重、库内标记、失败收集这些纯逻辑。
"""

from __future__ import annotations

import httpx
import pytest

from app.services import citation_graph
from app.services.sources import citations
from app.services.sources.base import SourceError, SourceRecord


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---------------- HTTP 解析层 ----------------


def test_crossref_references_normalized() -> None:
    """Crossref reference 里作者是字符串、字段常缺，需要容错。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "reference": [
                        {
                            "DOI": "10.1000/a",
                            "article-title": "Laser powder bed fusion of Ti-6Al-4V",
                            "author": "Zhang, S.; Li, Y.",
                            "year": "2021",
                            "journal-title": "Additive Manufacturing",
                        },
                        # 只有标题没有 DOI，仍应保留
                        {"unstructured": "A study on porosity"},
                        # 完全空条目应被丢弃
                        {},
                        # 重复 DOI 应被去重
                        {"DOI": "10.1000/a", "article-title": "dup"},
                    ]
                }
            },
        )

    records = citations.fetch_references(
        "10.1000/seed", source="crossref", limit=20, client=_client(handler)
    )
    assert len(records) == 2
    first = records[0]
    assert first.doi == "10.1000/a"
    assert first.title.startswith("Laser powder")
    assert first.year == 2021
    assert first.url == "https://doi.org/10.1000/a"
    assert records[1].doi is None
    assert records[1].title == "A study on porosity"


def test_crossref_not_found_maps_to_not_found_kind() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    with pytest.raises(SourceError) as exc:
        citations.fetch_references(
            "10.1000/missing", source="crossref", client=_client(handler)
        )
    assert exc.value.kind == "not_found"


def test_s2_rate_limited_kind() -> None:
    """无 Key 时 S2 常见 429，必须映射为 rate_limited 而不是笼统的网络错误。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={})

    with pytest.raises(SourceError) as exc:
        citations.fetch_citations(
            "10.1000/x", source="semantic_scholar", client=_client(handler)
        )
    assert exc.value.kind == "rate_limited"


def test_s2_citations_parsed_from_citing_paper() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "title": "A later work",
                            "authors": [{"name": "A. Author"}, {"name": "B. Author"}],
                            "year": 2023,
                            "venue": "Materials & Design",
                            "externalIds": {"DOI": "10.1000/later"},
                            "abstract": "摘要",
                            "url": "https://example.org/later",
                        }
                    }
                ]
            },
        )

    records = citations.fetch_citations(
        "10.1000/seed", source="semantic_scholar", client=_client(handler)
    )
    assert len(records) == 1
    assert records[0].doi == "10.1000/later"
    assert records[0].authors == ["A. Author", "B. Author"]
    assert records[0].year == 2023


@pytest.mark.parametrize(
    "source,direction",
    [("arxiv", "references"), ("pubmed", "citations"), ("crossref", "citations")],
)
def test_unsupported_combinations_raise(source: str, direction: str) -> None:
    """不支持时抛 unsupported，而不是返回空列表冒充"没有引文"。"""
    with pytest.raises(SourceError) as exc:
        if direction == "references":
            citations.fetch_references("x", source=source)
        else:
            citations.fetch_citations("x", source=source)
    assert exc.value.kind == "unsupported"


# ---------------- 编排层 ----------------


def _doc(db, make_document, *, owner, title: str, doi: str | None):
    """conftest 的 make_document 不带 doi 参数，这里补上并落库。"""
    document = make_document(owner=owner, title=title)
    document.doi = doi
    db.commit()
    db.refresh(document)
    return document


def _records(*items: tuple[str, str]) -> list[SourceRecord]:
    """(doi, title) → SourceRecord 列表。"""
    return [
        SourceRecord(external_id=doi, title=title, doi=doi, year=2020, authors=["X"])
        for doi, title in items
    ]


def test_expand_dedupes_and_counts_seeds(db, make_document, make_user, monkeypatch):
    """两篇种子指向同一候选时，该候选应只出现一次且 seed_titles 有两条。"""
    user = make_user(email="cite-expand@example.com")
    seed_a = _doc(db, make_document, owner=user, title="种子A", doi="10.1000/a")
    seed_b = _doc(db, make_document, owner=user, title="种子B", doi="10.1000/b")

    def fake_fetch(identifier, *, source, limit, client=None):
        # 两篇种子都指向同一个候选 10.1000/shared
        return _records(("10.1000/shared", "共有文献"))

    monkeypatch.setattr(citations, "fetch_references", fake_fetch)

    result = citation_graph.expand_citations(
        db, actor=user, seeds=[seed_a, seed_b], direction="references", depth=1
    )

    assert len(result["candidates"]) == 1
    candidate = result["candidates"][0]
    assert candidate["doi"] == "10.1000/shared"
    assert len(candidate["seed_titles"]) == 2
    assert result["seeds"] == 2


def test_expand_marks_library_duplicates(db, make_document, make_user, monkeypatch):
    """库内已有的文献仍作为候选返回，但标记 in_library=True。"""
    user = make_user(email="cite-dup@example.com")
    seed = _doc(db, make_document, owner=user, title="种子", doi="10.1000/seed")
    _doc(db, make_document, owner=user, title="已存在", doi="10.1000/exists")

    monkeypatch.setattr(
        citations,
        "fetch_references",
        lambda identifier, *, source, limit, client=None: _records(
            ("10.1000/exists", "已存在"), ("10.1000/new", "新文献")
        ),
    )

    result = citation_graph.expand_citations(
        db, actor=user, seeds=[seed], direction="references", depth=1
    )
    by_doi = {c["doi"]: c for c in result["candidates"]}
    assert by_doi["10.1000/exists"]["in_library"] is True
    assert by_doi["10.1000/new"]["in_library"] is False


def test_expand_reports_failures(db, make_document, make_user, monkeypatch):
    """缺 DOI 的种子、被限流的源，都要进 failed 列表并带原因。"""
    user = make_user(email="cite-fail@example.com")
    no_doi = _doc(db, make_document, owner=user, title="没有DOI的文献", doi=None)
    with_doi = _doc(db, make_document, owner=user, title="有DOI的文献", doi="10.1000/w")

    def fake_fetch(identifier, *, source, limit, client=None):
        raise SourceError("触发限流", kind="rate_limited")

    monkeypatch.setattr(citations, "fetch_references", fake_fetch)

    result = citation_graph.expand_citations(
        db, actor=user, seeds=[no_doi, with_doi], direction="references", depth=1
    )

    kinds = {item["kind"] for item in result["failed"]}
    assert "no_doi" in kinds
    assert "rate_limited" in kinds
    assert result["candidates"] == []


def test_expand_depth_is_capped(db, make_document, make_user, monkeypatch):
    """深度上限 2：传 99 也要按 2 处理，避免引文网络指数膨胀。"""
    user = make_user(email="cite-depth@example.com")
    seed = _doc(db, make_document, owner=user, title="种子", doi="10.1000/s")

    monkeypatch.setattr(
        citations,
        "fetch_references",
        lambda identifier, *, source, limit, client=None: [],
    )

    result = citation_graph.expand_citations(
        db, actor=user, seeds=[seed], direction="references", depth=99
    )
    assert result["depth"] == 2
