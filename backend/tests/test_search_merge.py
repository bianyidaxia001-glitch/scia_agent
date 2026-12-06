"""多源合并与「0 条」诊断（B3-19 / B3-21）。

## 两个真问题，各一组用例

**B3-19**：命中按源分行存，界面只展示 `runs[0]`。4 个源都在跑，
用户只看到第 1 个源 —— 另 3 个源的数据在库里、在接口里，就是不在屏幕上。

**B3-21**：0 条时提示「共 4 个源执行完成，全部成功」。这句描述的是
「没有源报错」，而结果数是 0。用户读到的是「成功了但什么都没有」，
无从判断该改查询还是源坏了。

## 合并测试为什么要单独造「同篇多源」

`merge_hits` 的核心是「同一篇被 2 个源检到时只出一条，且保留两个名次」。
如果用 4 个源各 5 条互不重复的假数据，**合并与不合并的结果一样** ——
测试会绿，但功能没验。所以主力用例造的是「Crossref 与 arXiv 各有同一篇」。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.models.search import SearchHit, SearchHitState, SearchRun
from app.services.search import merge, query_builder

SEARCH = "/api/v1/search"


def _group(client, headers, **overrides) -> dict:
    payload = {
        "name": f"组-{uuid.uuid4().hex[:6]}",
        "keywords": ["激光"],
        "sources": ["crossref"],
        **overrides,
    }
    resp = client.post(f"{SEARCH}/keyword-groups", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _run(db, group_id, *, batch_id, source: str, status: str = "success") -> SearchRun:
    run = SearchRun(
        batch_id=batch_id,
        group_id=uuid.UUID(group_id) if isinstance(group_id, str) else group_id,
        triggered_by=None,
        source=source,
        query_text="laser",
        applied_filters={},
        status=status,
        result_count=0,
        new_count=0,
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    # triggered_by 非空约束可能在别处，这里直接从模型字段允许的范围内给一个
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _hit(
    db,
    *,
    run: SearchRun,
    title: str,
    dedup_key: str,
    score: float,
    source: str | None = None,
    year: int = 2024,
) -> SearchHit:
    hit = SearchHit(
        run_id=run.id,
        group_id=run.group_id,
        source=source or run.source,
        external_id=f"ext-{uuid.uuid4().hex[:8]}",
        title=title,
        authors=["张三"],
        year=year,
        venue="Additive Manufacturing",
        relevance_score=score,
        score_reason="标题命中「激光」",
        dedup_key=dedup_key,
        library_duplicate=False,
        state=SearchHitState.new.value,
    )
    db.add(hit)
    db.commit()
    db.refresh(hit)
    return hit


class TestMergeHitsPure:
    """纯函数（不经过 HTTP）—— 合并与排序的全部口径在这里钉。"""

    def test_same_paper_from_two_sources_becomes_one(self):
        """同一篇被 2 个源检到 → 1 条，sources 有 2 项，且各自带名次。"""

        class Row:
            def __init__(self, **kw):
                self.__dict__.update(kw)

        rows = [
            Row(
                id=uuid.uuid4(), run_id=uuid.UUID(int=1), source="crossref",
                dedup_key="doi:10.1/x", title="同篇", authors=["张三"], year=2024,
                venue="AM", doi="10.1/x", url=None, abstract=None,
                relevance_score=0.9, score_reason="r", library_duplicate=False,
                state="new", document_id=None, created_at=datetime.now(UTC),
            ),
            Row(
                id=uuid.uuid4(), run_id=uuid.UUID(int=2), source="arxiv",
                dedup_key="doi:10.1/x", title="同篇（预印本）", authors=["张三"],
                year=2024, venue="arXiv", doi="10.1/x", url=None, abstract="abs",
                relevance_score=0.7, score_reason="r2", library_duplicate=False,
                state="new", document_id=None, created_at=datetime.now(UTC),
            ),
        ]

        merged = merge.merge_hits(rows)

        assert len(merged) == 1
        item = merged[0]
        assert item["source_count"] == 2
        assert {s["source"] for s in item["sources"]} == {"crossref", "arxiv"}
        # 代表行是高分那条
        assert item["relevance_score"] == 0.9
        assert item["title"] == "同篇"
        # 名次按每源内部排：两个源各只有 1 条，所以都是第 1
        assert {s["rank"] for s in item["sources"]} == {1}

    def test_rank_is_per_source_not_global(self):
        """名次必须按源内部算。

        直接按全局分数排，arXiv 的第 1 名会变成全局第 3 —— 界面说
        「arXiv 第 3」就错了。这条钉的就是这个。
        """

        class Row:
            def __init__(self, **kw):
                self.__dict__.update(kw)

        def row(source, run_id, key, score):
            return Row(
                id=uuid.uuid4(), run_id=uuid.UUID(int=run_id), source=source,
                dedup_key=key, title=key, authors=[], year=2024, venue=None,
                doi=None, url=None, abstract=None, relevance_score=score,
                score_reason=None, library_duplicate=False, state="new",
                document_id=None, created_at=datetime.now(UTC),
            )

        rows = [
            row("crossref", 1, "doi:a", 0.95),
            row("crossref", 1, "doi:b", 0.90),
            row("arxiv", 2, "doi:c", 0.80),
            row("arxiv", 2, "doi:d", 0.10),
        ]

        merged = {item["dedup_key"]: item for item in merge.merge_hits(rows)}

        assert merged["doi:a"]["sources"][0]["rank"] == 1
        assert merged["doi:b"]["sources"][0]["rank"] == 2
        # arXiv 的第一条：在全局排第 3，但在 arXiv 内部是第 1
        assert merged["doi:c"]["sources"][0]["rank"] == 1
        assert merged["doi:d"]["sources"][0]["rank"] == 2

    def test_multi_source_ranks_first(self):
        """排序：多源同现优先于单源高分。

        「3 个源都检到」比「1 个源给了 0.99」更可信 —— 这是合并的唯一额外信息，
        不用它就等于白合并。
        """

        class Row:
            def __init__(self, **kw):
                self.__dict__.update(kw)

        def row(source, run_id, key, score):
            return Row(
                id=uuid.uuid4(), run_id=uuid.UUID(int=run_id), source=source,
                dedup_key=key, title=key, authors=[], year=2024, venue=None,
                doi=None, url=None, abstract=None, relevance_score=score,
                score_reason=None, library_duplicate=False, state="new",
                document_id=None, created_at=datetime.now(UTC),
            )

        rows = [
            row("crossref", 1, "doi:single", 0.99),
            row("crossref", 1, "doi:multi", 0.60),
            row("arxiv", 2, "doi:multi", 0.55),
        ]

        merged = merge.merge_hits(rows)
        assert merged[0]["dedup_key"] == "doi:multi"
        assert merged[0]["source_count"] == 2

    def test_library_duplicate_is_any(self):
        """任一源判定已入库 → 合并项算已入库。

        否则会出现「合并视图说未入库、单源视图说已入库」的自相矛盾，
        用户会重复导入。
        """

        class Row:
            def __init__(self, **kw):
                self.__dict__.update(kw)

        def row(source, run_id, dup):
            return Row(
                id=uuid.uuid4(), run_id=uuid.UUID(int=run_id), source=source,
                dedup_key="doi:x", title="t", authors=[], year=2024, venue=None,
                doi=None, url=None, abstract=None, relevance_score=0.5,
                score_reason=None, library_duplicate=dup, state="new",
                document_id=None, created_at=datetime.now(UTC),
            )

        merged = merge.merge_hits([row("crossref", 1, False), row("arxiv", 2, True)])
        assert merged[0]["library_duplicate"] is True


class TestMergedEndpoint:
    def test_merges_across_sources_in_batch(
        self, client, db, make_user, bearer
    ):
        """接口层：同一批次 2 个源、其中 1 篇重复 → 返回 2 条，dup 的那条 source_count=2。"""
        user = make_user(email="merge-api@imut.edu.cn")
        headers = bearer(user)
        group = _group(client, headers)
        batch = uuid.uuid4()

        run_a = _run(db, group["id"], batch_id=batch, source="crossref")
        run_b = _run(db, group["id"], batch_id=batch, source="arxiv")
        _hit(db, run=run_a, title="激光致密度（Crossref）", dedup_key="doi:10.1/x", score=0.9)
        _hit(db, run=run_a, title="激光缺陷", dedup_key="doi:10.1/y", score=0.7)
        _hit(db, run=run_b, title="激光致密度（arXiv）", dedup_key="doi:10.1/x", score=0.8)

        resp = client.get(f"{SEARCH}/batches/{batch}/hits", headers=headers)

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == 2, "同一篇被两个源检到，合并后只算一条"
        assert body["raw_total"] == 3
        assert body["source_counts"] == {"crossref": 2, "arxiv": 1}

        dup = next(item for item in body["items"] if item["dedup_key"] == "doi:10.1/x")
        assert dup["source_count"] == 2
        # 名次相同时按源名字典序（确定性排序，不随查询顺序变）
        assert sorted(s["source"] for s in dup["sources"]) == ["arxiv", "crossref"]

    def test_unknown_batch_404(self, client, make_user, bearer):
        user = make_user(email="merge-404@imut.edu.cn")
        resp = client.get(
            f"{SEARCH}/batches/{uuid.uuid4()}/hits", headers=bearer(user)
        )
        assert resp.status_code == 404, resp.text

    def test_other_users_batch_404(self, client, db, make_user, bearer):
        """别人的批次一律 404（与单源接口同一口径，不做存在性探针）。"""
        owner = make_user(email="merge-owner@imut.edu.cn")
        other = make_user(email="merge-other@imut.edu.cn")
        group = _group(client, bearer(owner))
        batch = uuid.uuid4()
        run = _run(db, group["id"], batch_id=batch, source="crossref")
        _hit(db, run=run, title="t", dedup_key="doi:1", score=0.5)

        resp = client.get(f"{SEARCH}/batches/{batch}/hits", headers=bearer(other))
        assert resp.status_code == 404, resp.text

    def test_min_score_and_paging(self, client, db, make_user, bearer):
        user = make_user(email="merge-page@imut.edu.cn")
        headers = bearer(user)
        group = _group(client, headers)
        batch = uuid.uuid4()
        run = _run(db, group["id"], batch_id=batch, source="crossref")
        for index in range(5):
            _hit(
                db,
                run=run,
                title=f"论文 {index}",
                dedup_key=f"doi:{index}",
                score=0.9 - index * 0.1,
            )

        filtered = client.get(
            f"{SEARCH}/batches/{batch}/hits",
            params={"min_score": 0.75},
            headers=headers,
        ).json()
        assert filtered["total"] == 2, "0.9 / 0.8 两条"

        paged = client.get(
            f"{SEARCH}/batches/{batch}/hits",
            params={"page": 2, "page_size": 2},
            headers=headers,
        ).json()
        assert paged["total"] == 5
        assert len(paged["items"]) == 2


class TestZeroHitDiagnosis:
    """B3-21：把「跑成了」与「找到了」分开说。"""

    def test_message_contains_count(self, client, db, make_user, bearer, monkeypatch):
        """提示里必须带条数 —— 否则 0 条与 200 条的文案一模一样。"""
        user = make_user(email="zero-count@imut.edu.cn")
        headers = bearer(user)
        group = _group(client, headers)

        # 桩掉 runner：只验「接口怎么把结果翻译成人话」
        def _fake(*_a, **_kw):
            run = _run(db, group["id"], batch_id=uuid.uuid4(), source="crossref")
            run.result_count = 0
            db.commit()
            return [run]

        monkeypatch.setattr("app.api.v1.search.runner.run_group", _fake)

        resp = client.post(
            f"{SEARCH}/keyword-groups/{group['id']}/run", json={}, headers=headers
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["total_hits"] == 0
        assert body["zero_hits"] is True
        assert "一条都没搜到" in body["message"]
        assert body["suggestions"], "0 条时必须给可执行建议"

    def test_has_hits_no_suggestions(self, client, db, make_user, bearer, monkeypatch):
        user = make_user(email="zero-none@imut.edu.cn")
        headers = bearer(user)
        group = _group(client, headers)

        def _fake(*_a, **_kw):
            run = _run(db, group["id"], batch_id=uuid.uuid4(), source="crossref")
            run.result_count = 7
            db.commit()
            return [run]

        monkeypatch.setattr("app.api.v1.search.runner.run_group", _fake)

        body = client.post(
            f"{SEARCH}/keyword-groups/{group['id']}/run", json={}, headers=headers
        ).json()
        assert body["zero_hits"] is False
        assert body["suggestions"] == []
        assert "命中 7 条" in body["message"]

    def test_all_sources_failed_says_failure_not_empty(self):
        """全部源报错 ≠ 没搜到。这时不该让用户去改查询条件。"""
        zero, tips = merge.zero_hit_suggestions(
            total_hits=0,
            failed_sources=["crossref", "arxiv"],
            all_sources=["crossref", "arxiv"],
            year_from=2020,
            year_to=2026,
            keyword_count=2,
            boolean_logic="AND",
            author_count=0,
            venue_count=0,
            relaxed=False,
        )
        assert zero is True
        assert len(tips) == 1
        assert "全部报错" in tips[0]
        # 不该出现「去掉年份」这种调参建议 —— 源都坏了，调参没用
        assert not any("年份" in tip for tip in tips)

    def test_year_limit_suggests_dropping_year(self):
        zero, tips = merge.zero_hit_suggestions(
            total_hits=0,
            failed_sources=[],
            all_sources=["crossref"],
            year_from=2023,
            year_to=2026,
            keyword_count=1,
            boolean_logic="AND",
            author_count=0,
            venue_count=0,
            relaxed=False,
        )
        assert zero is True
        assert any("年份" in tip and "2023" in tip for tip in tips)

    def test_and_logic_suggests_or(self):
        zero, tips = merge.zero_hit_suggestions(
            total_hits=0,
            failed_sources=[],
            all_sources=["crossref"],
            year_from=None,
            year_to=None,
            keyword_count=3,
            boolean_logic="AND",
            author_count=0,
            venue_count=0,
            relaxed=False,
        )
        assert any("全部命中" in tip for tip in tips)
        # 3 个词同时出现的提示里要带数字，用户才知道放宽什么
        assert any("3 个词" in tip for tip in tips)

    def test_or_logic_does_not_suggest_or(self):
        """已经是 OR 就别再建议改 OR —— 那是废话。"""
        _zero, tips = merge.zero_hit_suggestions(
            total_hits=0,
            failed_sources=[],
            all_sources=["crossref"],
            year_from=None,
            year_to=None,
            keyword_count=3,
            boolean_logic="OR",
            author_count=0,
            venue_count=0,
            relaxed=False,
        )
        assert not any("全部命中" in tip for tip in tips)

    def test_chinese_source_note_always_present(self):
        """中文源说明必须常在 —— 4 个开放源搜中文方向几乎必然 0 条。"""
        _zero, tips = merge.zero_hit_suggestions(
            total_hits=0,
            failed_sources=[],
            all_sources=["crossref"],
            year_from=None,
            year_to=None,
            keyword_count=1,
            boolean_logic="AND",
            author_count=0,
            venue_count=0,
            relaxed=False,
        )
        assert any("知网" in tip or "中文文献" in tip for tip in tips)

    def test_relaxed_still_zero_says_stop_tuning(self):
        """放宽后仍为 0：说明不是松紧问题，别再让用户调参。"""
        _zero, tips = merge.zero_hit_suggestions(
            total_hits=0,
            failed_sources=[],
            all_sources=["crossref"],
            year_from=2020,
            year_to=2026,
            keyword_count=2,
            boolean_logic="AND",
            author_count=1,
            venue_count=0,
            relaxed=True,
        )
        assert "最宽松" in tips[0]
        # 放宽后不该再出现「去掉年份」—— 已经去掉了
        assert not any("去掉年份" in tip for tip in tips)


class TestRelaxQuery:
    """「一键放宽」的查询构造口径。"""

    def test_relax_drops_year_and_switches_and_to_or(self):
        from types import SimpleNamespace

        group = SimpleNamespace(
            keywords=["激光", "缺陷"],
            synonyms=[["LPBF", "PBF"]],
            boolean_logic="AND",
            authors=["张三"],
            venues=["AM"],
            year_from=2020,
            year_to=2024,
        )

        strict = query_builder.build_source_query(group, limit=10)
        relaxed = query_builder.build_source_query(group, limit=10, relax=True)

        assert strict.logic == "AND"
        assert (strict.year_from, strict.year_to) == (2020, 2024)
        assert relaxed.logic == "OR"
        assert (relaxed.year_from, relaxed.year_to) == (None, None)
        # 关键词本身不动：放宽不等于替用户改课题
        assert relaxed.term_groups == strict.term_groups

    def test_relax_keeps_or_as_or(self):
        """本来就是 OR 时放宽不该「改成 AND」—— 那会让结果更少。"""
        from types import SimpleNamespace

        group = SimpleNamespace(
            keywords=["激光", "缺陷"],
            synonyms=[],
            boolean_logic="OR",
            authors=[],
            venues=[],
            year_from=None,
            year_to=None,
        )
        relaxed = query_builder.build_source_query(group, limit=5, relax=True)
        assert relaxed.logic == "OR"

    def test_relax_single_keyword_keeps_logic(self):
        """只有一个词项组时 AND/OR 无差别，不必改（改了也没意义）。"""
        from types import SimpleNamespace

        group = SimpleNamespace(
            keywords=["激光"],
            synonyms=[],
            boolean_logic="AND",
            authors=[],
            venues=[],
            year_from=2020,
            year_to=2024,
        )
        relaxed = query_builder.build_source_query(group, limit=5, relax=True)
        assert relaxed.logic == "AND"
        assert relaxed.year_from is None

    def test_describe_query_matches_relaxed_logic(self):
        """界面预览必须与实际查询一致，否则用户以为放宽没生效。"""
        from types import SimpleNamespace

        group = SimpleNamespace(
            keywords=["激光", "缺陷"],
            synonyms=[],
            boolean_logic="AND",
            authors=[],
            venues=[],
            year_from=None,
            year_to=None,
        )
        assert " AND " in query_builder.describe_query(group)
        assert " OR " in query_builder.describe_query(group, relax=True)


class TestRelaxEndpoint:
    def test_relax_flag_passed_and_audited(
        self, client, db, make_user, bearer, monkeypatch
    ):
        """`relax=true` 要传到 runner，且返回里标明「已放宽」。"""
        user = make_user(email="relax-api@imut.edu.cn")
        headers = bearer(user)
        group = _group(client, headers, keywords=["激光", "缺陷"], year_from=2023, year_to=2026)

        seen: dict = {}

        def _fake(db_, **kwargs):
            seen.update(kwargs)
            run = _run(db, group["id"], batch_id=uuid.uuid4(), source="crossref")
            run.result_count = 3
            db.commit()
            return [run]

        monkeypatch.setattr("app.api.v1.search.runner.run_group", _fake)

        body = client.post(
            f"{SEARCH}/keyword-groups/{group['id']}/run",
            json={"relax": True},
            headers=headers,
        ).json()

        assert seen.get("relax") is True
        assert body["relaxed"] is True
        assert "放宽" in body["message"]
        # 预览串跟着变（AND→OR），否则用户会以为没生效
        assert " OR " in body["query_preview"]

    def test_relax_does_not_modify_group(
        self, client, db, make_user, bearer, monkeypatch
    ):
        """放宽**不能写回**关键词组 —— 用户点「放宽再试」不等于愿意改配置。"""
        user = make_user(email="relax-keep@imut.edu.cn")
        headers = bearer(user)
        group = _group(
            client, headers, keywords=["激光", "缺陷"], year_from=2023, year_to=2026
        )

        def _fake(*_a, **_kw):
            run = _run(db, group["id"], batch_id=uuid.uuid4(), source="crossref")
            run.result_count = 0
            db.commit()
            return [run]

        monkeypatch.setattr("app.api.v1.search.runner.run_group", _fake)
        # runner 被桩掉，接口不该因此改库；直接验 group 行未变
        client.post(
            f"{SEARCH}/keyword-groups/{group['id']}/run",
            json={"relax": True},
            headers=headers,
        )

        fresh = client.get(
            f"{SEARCH}/keyword-groups/{group['id']}", headers=headers
        ).json()
        assert fresh["keywords"] == ["激光", "缺陷"]
        assert (fresh["year_from"], fresh["year_to"]) == (2023, 2026)
        assert fresh["boolean_logic"] == "AND"
