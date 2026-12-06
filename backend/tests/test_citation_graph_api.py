"""引用网络（B3-23）。

## 判据（计划表原文）

「点「相关文献」出图，节点 ≥5」；注意项：「已有后端无入口，属『做了但接不上』高发区」。

## 这一组守什么

`services/sources/citations.py` + `services/citation_graph.py` 早就在，
但只服务「勾选入库」一个动作 —— 没有任何地方能**看见**「这篇引了谁」。
所以这一组同时钉两件事：

1. **图结构与列表结构不同**（节点 / 边 / 种子分开，前端才好画）；
2. **失败要说清**：源不支持、种子没 DOI 都是真实状态，不能让用户误读成
   「这篇文献没有参考文献」。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.document import Document, DocumentSource, DocumentVisibility
from app.services.sources.base import SourceRecord

LIB = "/api/v1/library"


def _doc(db, user, *, title="选区激光熔化的缺陷研究", doi="10.1016/j.jmatprotec.2024.01.001",
         visibility=DocumentVisibility.private.value):
    doc = Document(
        title=title,
        authors=[],
        authors_text="",
        keywords=[],
        keywords_text="",
        doi=doi,
        owner_id=user.id,
        source_type=DocumentSource.manual.value,
        visibility=visibility,
        dedup_key=f"k-{uuid.uuid4()}",
        title_key=f"t-{uuid.uuid4()}",
        tags=[],
    )
    db.add(doc)
    db.commit()
    return doc


def _fake_expand(candidates, *, failed=None, truncated=False):
    """替换 `citation_graph.expand_citations`：不真的打外部 API。"""

    def _inner(db, *, actor, seeds, direction, depth, per_seed):
        return {
            "candidates": candidates,
            "seeds": len(seeds),
            "queries": 1,
            "failed": list(failed or []),
            "truncated": truncated,
            "direction": direction,
            "depth": depth,
        }

    return _inner


def _candidate(title, key, *, year=2020, venue=None, doi=None):
    return {
        "key": key,
        "title": title,
        "authors": [],
        "year": year,
        "venue": venue,
        "doi": doi,
        "url": None,
        "abstract": None,
        "sources": ["crossref"],
        "seed_titles": ["种子"],
        "in_library": False,
        "source": "crossref",
        "external_id": key,
    }


class TestGraphShape:
    def test_seed_plus_neighbors(self, client, db, make_user, bearer, monkeypatch):
        user = make_user(email="b323-a@imut.edu.cn")
        doc = _doc(db, user)
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand([_candidate(f"被引文献 {i}", f"doi:10.1/{i}") for i in range(6)]),
        )

        resp = client.get(f"{LIB}/documents/{doc.id}/citation-graph", headers=bearer(user))

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["seed"]["id"] == f"doc:{doc.id}"
        assert body["seed"]["kind"] == "seed"
        assert body["seed"]["document_id"] == str(doc.id)
        # 交付标准：节点 ≥5
        assert len(body["nodes"]) == 6
        assert len(body["links"]) == 6
        assert all(link["source"] == body["seed"]["id"] for link in body["links"])
        assert all(link["label"] == "引用了" for link in body["links"])

    def test_nodes_are_not_in_seed_field(self, client, db, make_user, bearer, monkeypatch):
        """种子不重复出现在 `nodes` 里：前端要单独给它一个中心样式。"""
        user = make_user(email="b323-b@imut.edu.cn")
        doc = _doc(db, user)
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand([_candidate("A", "doi:10.1/a")]),
        )
        body = client.get(f"{LIB}/documents/{doc.id}/citation-graph", headers=bearer(user)).json()
        assert all(node["id"] != body["seed"]["id"] for node in body["nodes"])

    def test_direction_label_switches(self, client, db, make_user, bearer, monkeypatch):
        """「被引用」方向边上的文案要跟着变 —— 说反了等于把关系读反。"""
        user = make_user(email="b323-c@imut.edu.cn")
        doc = _doc(db, user)
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand([_candidate("A", "doi:10.1/a")]),
        )
        body = client.get(
            f"{LIB}/documents/{doc.id}/citation-graph?direction=citations", headers=bearer(user)
        ).json()
        assert body["direction"] == "citations"
        assert body["links"][0]["label"] == "被引用"

    def test_invalid_direction_422(self, client, db, make_user, bearer):
        user = make_user(email="b323-d@imut.edu.cn")
        doc = _doc(db, user)
        resp = client.get(
            f"{LIB}/documents/{doc.id}/citation-graph?direction=both", headers=bearer(user)
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "DIRECTION_INVALID"

    def test_limit_bounds(self, client, db, make_user, bearer):
        user = make_user(email="b323-e@imut.edu.cn")
        doc = _doc(db, user)
        assert client.get(
            f"{LIB}/documents/{doc.id}/citation-graph?limit=0", headers=bearer(user)
        ).status_code == 422
        assert client.get(
            f"{LIB}/documents/{doc.id}/citation-graph?limit=41", headers=bearer(user)
        ).status_code == 422

    def test_limit_truncates_nodes(self, client, db, make_user, bearer, monkeypatch):
        """`limit` 是图上邻居的上限：引文网络稠密，全画出来是一团线。"""
        user = make_user(email="b323-f@imut.edu.cn")
        doc = _doc(db, user)
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand([_candidate(f"L{i}", f"doi:10.1/{i}") for i in range(30)]),
        )
        body = client.get(
            f"{LIB}/documents/{doc.id}/citation-graph?limit=5", headers=bearer(user)
        ).json()
        assert len(body["nodes"]) == 5
        assert len(body["links"]) == 5


class TestLibraryLink:
    def test_neighbor_in_library_gets_document_id(self, client, db, make_user, bearer, monkeypatch):
        """已在库里的邻居要能点进去（B3-24 要跳详情），所以带 `document_id`。"""
        user = make_user(email="b323-g@imut.edu.cn")
        seed = _doc(db, user, title="种子")
        already = _doc(db, user, title="库里已有的那篇", doi=None)
        # 候选的去重键与库里那篇的 dedup_key 一致才算「同一篇」
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand([_candidate("库里已有的那篇", already.dedup_key)]),
        )
        body = client.get(f"{LIB}/documents/{seed.id}/citation-graph", headers=bearer(user)).json()

        node = body["nodes"][0]
        assert node["in_library"] is True
        assert node["document_id"] == str(already.id)

    def test_other_users_private_document_not_expandable(self, client, db, make_user, bearer):
        """越权读按 404 处理（与文献详情同口径，不泄露存在性）。"""
        owner = make_user(email="b323-h1@imut.edu.cn")
        other = make_user(email="b323-h2@imut.edu.cn")
        doc = _doc(db, owner)
        resp = client.get(f"{LIB}/documents/{doc.id}/citation-graph", headers=bearer(other))
        assert resp.status_code == 404


class TestHonestFailures:
    def test_source_unsupported_surfaced(self, client, db, make_user, bearer, monkeypatch):
        """源不支持这个方向时要说出来，而不是回一张空图。"""
        user = make_user(email="b323-i@imut.edu.cn")
        doc = _doc(db, user)
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand(
                [],
                failed=[
                    {
                        "seed_title": "种子",
                        "source": "arxiv",
                        "reason": "arXiv 不提供被引文献",
                        "kind": "unsupported",
                    }
                ],
            ),
        )
        body = client.get(f"{LIB}/documents/{doc.id}/citation-graph", headers=bearer(user)).json()
        assert body["nodes"] == []
        assert body["failed"][0]["kind"] == "unsupported"

    def test_seed_without_doi_explained_first(self, client, db, make_user, bearer, monkeypatch):
        """种子没 DOI + 一个邻居都没有 → 把「补 DOI」顶到第一条。

        `expand_citations` 的原始失败文案是「种子名 / crossref / no_doi」，
        用户看不出「该补 DOI」。
        """
        user = make_user(email="b323-j@imut.edu.cn")
        doc = _doc(db, user, doi=None)
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand(
                [],
                failed=[{"seed_title": "种子", "source": "crossref", "reason": "no_doi", "kind": "no_doi"}],
            ),
        )
        body = client.get(f"{LIB}/documents/{doc.id}/citation-graph", headers=bearer(user)).json()
        assert body["failed"][0]["kind"] == "seed_without_doi"
        assert "DOI" in body["failed"][0]["reason"]
        # 同一件事只说一遍：原来的 no_doi 条目要去掉
        assert sum(1 for item in body["failed"] if item["kind"] in {"no_doi", "seed_without_doi"}) == 1

    def test_seed_with_doi_does_not_add_fake_hint(self, client, db, make_user, bearer, monkeypatch):
        """有 DOI 时说「去补 DOI」就是误导 —— 不能无脑加。"""
        user = make_user(email="b323-k@imut.edu.cn")
        doc = _doc(db, user, doi="10.1/x")
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand([], failed=[]),
        )
        body = client.get(f"{LIB}/documents/{doc.id}/citation-graph", headers=bearer(user)).json()
        assert not any(item["kind"] == "seed_without_doi" for item in body["failed"])

    def test_truncated_flag_passed_through(self, client, db, make_user, bearer, monkeypatch):
        user = make_user(email="b323-l@imut.edu.cn")
        doc = _doc(db, user)
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand([_candidate("A", "doi:10.1/a")], truncated=True),
        )
        body = client.get(f"{LIB}/documents/{doc.id}/citation-graph", headers=bearer(user)).json()
        assert body["truncated"] is True


class TestNoWrite:
    def test_graph_does_not_touch_library(self, client, db, make_user, bearer, monkeypatch):
        """「点一下看看它引了谁」不该改变库里的任何东西。"""
        user = make_user(email="b323-m@imut.edu.cn")
        doc = _doc(db, user)
        monkeypatch.setattr(
            "app.services.citation_graph.expand_citations",
            _fake_expand([_candidate(f"N{i}", f"doi:10.1/{i}") for i in range(3)]),
        )
        before = len(db.scalars(select(Document)).all())
        client.get(f"{LIB}/documents/{doc.id}/citation-graph", headers=bearer(user))
        after = len(db.scalars(select(Document)).all())
        assert before == after


class TestHitDocumentId:
    """命中行的 `document_id` 反查（B3-23 的连带修复）。

    ## 为什么这条必须补

    `search_hits.document_id` 只在「从这个命中导入」时写。检索时库里已有的那条
    `library_duplicate=True` 但 id 为空 —— 于是「相关文献」这类按篇的入口
    在命中的第一路径上拿不到 id，只能回「先在库里找到它」。这不是「没做入口」，
    而是入口做了点不动，症状更隐蔽。
    """

    def _seed_hit(self, db, user, *, title, library_duplicate, document=None):
        from app.models.search import KeywordGroup, SearchHit, SearchRun
        from app.services.metadata.dedup import build_dedup_key

        group = KeywordGroup(
            owner_id=user.id,
            name=f"命中-{uuid.uuid4().hex[:6]}",
            keywords=["x"],
            synonyms=[],
            boolean_logic="AND",
            authors=[],
            venues=[],
            sources=["crossref"],
            schedule="manual",
            enabled=True,
        )
        db.add(group)
        db.commit()

        run = SearchRun(
            batch_id=uuid.uuid4(),
            group_id=group.id,
            triggered_by=user.id,
            source="crossref",
            query_text="x",
            applied_filters={},
            status="success",
            result_count=1,
            new_count=0,
            started_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
        )
        db.add(run)
        db.commit()

        hit = SearchHit(
            run_id=run.id,
            group_id=group.id,
            source="crossref",
            external_id=f"e-{uuid.uuid4().hex[:6]}",
            title=title,
            authors=[],
            year=2024,
            relevance_score=0.9,
            library_duplicate=library_duplicate,
            state="new",
            dedup_key=document.dedup_key if document is not None else build_dedup_key(
                doi=None, title=title, year=2024
            ),
        )
        db.add(hit)
        db.commit()
        return group, run, hit

    def test_hit_in_library_gets_document_id(self, client, db, make_user, bearer):
        """库里已有的命中：读的时候按 dedup_key 反查出 id。"""
        user = make_user(email="b323-n@imut.edu.cn")
        doc = _doc(db, user, title="库里已有的那篇")
        group, run, _hit = self._seed_hit(
            db, user, title="库里已有的那篇", library_duplicate=True, document=doc
        )

        resp = client.get(
            f"/api/v1/search/runs/{run.id}/hits", headers=bearer(user)
        )
        assert resp.status_code == 200, resp.text
        item = resp.json()["items"][0]
        assert item["document_id"] == str(doc.id)

    def test_new_hit_keeps_null(self, client, db, make_user, bearer):
        """未入库的命中不该被硬塞一个 id —— 前端据此提示「先导入」。"""
        user = make_user(email="b323-o@imut.edu.cn")
        group, run, _hit = self._seed_hit(db, user, title="没入库的那篇", library_duplicate=False)

        resp = client.get(f"/api/v1/search/runs/{run.id}/hits", headers=bearer(user))
        assert resp.json()["items"][0]["document_id"] is None

    def test_merged_view_also_enriched(self, client, db, make_user, bearer):
        """合并视图同样要补：界面默认开的就是它（B3-19）。"""
        user = make_user(email="b323-p@imut.edu.cn")
        doc = _doc(db, user, title="合并视图里的那篇")
        group, run, _hit = self._seed_hit(
            db, user, title="合并视图里的那篇", library_duplicate=True, document=doc
        )

        resp = client.get(
            f"/api/v1/search/batches/{run.batch_id}/hits", headers=bearer(user)
        )
        assert resp.status_code == 200, resp.text
        item = resp.json()["items"][0]
        assert item["document_id"] == str(doc.id)


class TestLibraryIdsFilter:
    """「查这批文献」落到文献库的 ids 筛选（B3-25）。

    这一组测的是**跨页动作的落点**：图上带过来的 id 必须真的筛出那几篇，
    而不是「跳过去看到全库」—— 后者是这一项最坏的失败模式
    （用户以为在看在批，实际看到全部，且界面上没有任何迹象）。
    """

    def test_only_batch_returned(self, client, db, make_user, bearer):
        user = make_user(email="b325-g@imut.edu.cn")
        seed = _doc(db, user, title="种子")
        neighbor = _doc(db, user, title="邻居")
        _doc(db, user, title="不在批里的")

        resp = client.get(
            f"{LIB}/documents?ids={seed.id},{neighbor.id}", headers=bearer(user)
        )
        assert resp.status_code == 200, resp.text
        titles = {item["title"] for item in resp.json()["items"]}
        assert titles == {"种子", "邻居"}

    def test_single_id_works(self, client, db, make_user, bearer):
        """只有一个在库的节点时也成立（种子 + 未入库邻居 的常见情形）。"""
        user = make_user(email="b325-h@imut.edu.cn")
        only = _doc(db, user, title="唯一在库的")
        resp = client.get(f"{LIB}/documents?ids={only.id}", headers=bearer(user))
        assert resp.json()["total"] == 1

    def test_invalid_ids_do_not_break(self, client, db, make_user, bearer):
        user = make_user(email="b325-i@imut.edu.cn")
        doc = _doc(db, user, title="有效")
        resp = client.get(f"{LIB}/documents?ids={doc.id},xxx", headers=bearer(user))
        assert resp.status_code == 200
        assert resp.json()["total"] == 1

    def test_all_invalid_returns_empty(self, client, db, make_user, bearer):
        """全非法 → 空表，**不是全库**。"""
        user = make_user(email="b325-j@imut.edu.cn")
        _doc(db, user, title="不该出现在结果里")
        resp = client.get(f"{LIB}/documents?ids=xx,yy", headers=bearer(user))
        assert resp.json()["total"] == 0

    def test_no_ids_returns_all(self, client, db, make_user, bearer):
        """不传 ids 时行为不变（旧链接不受影响）。"""
        user = make_user(email="b325-k@imut.edu.cn")
        _doc(db, user, title="A")
        _doc(db, user, title="B")
        resp = client.get(f"{LIB}/documents", headers=bearer(user))
        assert resp.json()["total"] == 2
