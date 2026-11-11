"""多智能体与检索、写作串起来（C13）测试。

验收标准是「同一会话能调检索再调写作、**上下文能传递**」。这句话的难点在最后
半句 —— 改动前 `context["previous"]` 虽然一路传下去，但 `tools.py` 里没有任何
handler 真的读它（grep 不到一处 `previous`），所以「链式协作」形同虚设：
检索跑完，后面的写作 Agent 完全不知道检索到了什么。

`agents/` 目录本周末冻结（`tools.py` 不能动），所以桥接做在编排层：
`orchestrator._bridge_params` 在排下一步之前，把前一步的检索结果翻译成
下一步的参数（`doc_ids`）。这里就测这个翻译 + 执行时真的用上了。

大模型全部 monkeypatch，不出网。
"""

from __future__ import annotations

import pytest

from app.services.agents import orchestrator


DOC_A = "11111111-1111-1111-1111-111111111111"
DOC_B = "22222222-2222-2222-2222-222222222222"
DOC_C = "33333333-3333-3333-3333-333333333333"


def search_result(hits: list[dict], mode: str = "library") -> dict:
    return {"mode": mode, "query": "激光", "hit_count": len(hits), "hits": hits}


def hit(doc_id: str | None, score: float, title: str = "标题") -> dict:
    return {
        "document_id": doc_id,
        "title": title,
        "year": 2024,
        "score": score,
        "snippet": "片段",
        "char_start": 0,
    }


class TestDocumentsFromPrevious:
    """只认内容里真实带了 document_id 的命中。"""

    def test_collects_document_ids(self):
        results = {"search": search_result([hit(DOC_A, 0.9), hit(DOC_B, 0.8)])}
        assert orchestrator._documents_from_previous(results) == [DOC_A, DOC_B]

    def test_sorts_by_score_desc(self):
        results = {
            "search": search_result(
                [hit(DOC_C, 0.3), hit(DOC_A, 0.95), hit(DOC_B, 0.6)]
            )
        }
        assert orchestrator._documents_from_previous(results) == [DOC_A, DOC_B, DOC_C]

    def test_dedupes_same_document(self):
        """同一篇文献可能有多个片段命中，doc_ids 不能重复。"""
        results = {
            "search": search_result([hit(DOC_A, 0.9), hit(DOC_A, 0.7), hit(DOC_B, 0.5)])
        }
        assert orchestrator._documents_from_previous(results) == [DOC_A, DOC_B]

    def test_respects_limit(self):
        hits = [hit(f"doc-{i}", 1.0 - i / 100) for i in range(50)]
        results = {"search": search_result(hits)}
        assert len(orchestrator._documents_from_previous(results, limit=5)) == 5

    def test_multi_source_mode_yields_nothing(self):
        """在线检索的命中的是「检索池候选」，还没入库，没有 document_id。

        这种情况必须返回空 —— 若硬凑一批 id 去生成综述，会得到一篇没有素材的
        文章，而用户以为它读过了那 50 条命中。
        """
        results = {"search": {"mode": "multi_source", "group": "激光", "hit_count": 50}}
        assert orchestrator._documents_from_previous(results) == []

    def test_no_search_result(self):
        assert orchestrator._documents_from_previous({}) == []
        assert orchestrator._documents_from_previous({"review": {"title": "综述"}}) == []

    def test_hits_without_document_id_skipped(self):
        results = {"search": search_result([hit(None, 0.9), hit(DOC_A, 0.8)])}
        assert orchestrator._documents_from_previous(results) == [DOC_A]

    def test_non_dict_hits_do_not_crash(self):
        results = {"search": {"mode": "library", "hits": [None, "x", hit(DOC_A, 0.5)]}}
        assert orchestrator._documents_from_previous(results) == [DOC_A]

    def test_missing_score_treated_as_zero(self):
        results = {"search": {"mode": "library", "hits": [{"document_id": DOC_A}]}}
        assert orchestrator._documents_from_previous(results) == [DOC_A]


class TestBridgeParams:
    """桥接的三条守则：只给该给的、用户参数优先、取不到就明说。"""

    def test_review_gets_doc_ids_from_search(self):
        results = {"search": search_result([hit(DOC_A, 0.9), hit(DOC_B, 0.8)])}
        params, note = orchestrator._bridge_params("review", {}, results)
        assert params["doc_ids"] == [DOC_A, DOC_B]
        assert note is not None and "2 篇文献" in note

    def test_user_params_win(self):
        """用户显式填了 doc_ids 就按用户的来，自动补参不能替用户做决定。"""
        results = {"search": search_result([hit(DOC_A, 0.9)])}
        params, note = orchestrator._bridge_params("review", {"doc_ids": [DOC_C]}, results)
        assert params["doc_ids"] == [DOC_C]
        assert note is None

    def test_other_params_preserved(self):
        results = {"search": search_result([hit(DOC_A, 0.9)])}
        params, _ = orchestrator._bridge_params(
            "review", {"max_documents": 5, "tag": "激光"}, results
        )
        assert params["doc_ids"] == [DOC_A]
        assert params["max_documents"] == 5
        assert params["tag"] == "激光"

    def test_no_preceding_search_says_so(self):
        params, note = orchestrator._bridge_params("review", {}, {})
        assert "doc_ids" not in params
        assert note is None

    def test_search_to_search_is_not_bridged(self):
        """检索后面再接检索没有意义，不应该偷偷塞参数。"""
        results = {"search": search_result([hit(DOC_A, 0.9)])}
        params, note = orchestrator._bridge_params("search", {}, results)
        assert params == {}
        assert note is None

    def test_qa_also_accepts_doc_ids(self):
        results = {"search": search_result([hit(DOC_A, 0.9)])}
        params, note = orchestrator._bridge_params("qa", {}, results)
        assert params["doc_ids"] == [DOC_A]
        assert note is not None

    def test_multi_source_note_explains_why_empty(self):
        """在线检索后面接综述时，要说明「没传上是为什么」，不能静默。"""
        results = {"search": {"mode": "multi_source", "hit_count": 50}}
        params, note = orchestrator._bridge_params("review", {}, results)
        assert "doc_ids" not in params
        assert note is not None and "未产出可复用" in note


class TestChainExecution:
    """端到端：检索 → 综述，确认第二步真的收到了第一步的文献。"""

    @pytest.fixture
    def captured(self, monkeypatch):
        """拦掉 registry.execute，记录每步收到的 params，返回假结果。"""
        calls: list[dict] = []

        def _fake_execute(spec, db, *, actor, task, params, context):
            calls.append(
                {"agent": spec.key, "params": dict(params), "context_keys": sorted(context.keys())}
            )
            if spec.key == "search":
                return search_result(
                    [hit(DOC_A, 0.91, "激光参数研究"), hit(DOC_B, 0.72, "孔隙缺陷分析")]
                )
            if spec.key == "review":
                return {"review_id": "r-1", "citation_total": 20, "citation_traceable": 20}
            return {"ok": True}

        monkeypatch.setattr(orchestrator.registry, "execute", _fake_execute)
        # 汇总走大模型，这里禁掉让它回落到结构化摘要
        monkeypatch.setattr(orchestrator, "_summarize", lambda *a, **kw: ("摘要", None))
        return calls

    def test_chain_search_then_review(self, db, make_user, captured):
        user = make_user()
        run = orchestrator.run_task(
            db, actor=user, task="激光增材制造孔隙缺陷", chain=["search", "review"]
        )

        assert run.status == "succeeded"
        assert len(captured) == 2
        assert captured[0]["agent"] == "search"
        assert captured[1]["agent"] == "review"

        # 核心断言：综述那一步真的拿到了检索出的文献
        assert captured[1]["params"]["doc_ids"] == [DOC_A, DOC_B]

        # 轨迹里要留下「承接了什么」，答辩时能讲清楚
        bridges = [s.get("context_bridge") for s in run.steps]
        assert bridges[0] is None, "第一步没有前序可承接"
        assert bridges[1] and "2 篇文献" in bridges[1]

    def test_context_previous_reaches_handler(self, db, make_user, monkeypatch):
        """`context["previous"]` 本身也要照旧传下去（外部编排依赖它）。"""
        seen: list[dict] = []

        def _fake_execute(spec, db, *, actor, task, params, context):
            seen.append(context)
            if spec.key == "search":
                return search_result([hit(DOC_A, 0.9)])
            return {"ok": True}

        monkeypatch.setattr(orchestrator.registry, "execute", _fake_execute)
        monkeypatch.setattr(orchestrator, "_summarize", lambda *a, **kw: ("摘要", None))

        user = make_user()
        orchestrator.run_task(
            db, actor=user, task="激光", chain=["search", "review"]
        )

        assert seen[0] == {"task": "激光"}
        assert "previous" in seen[1]
        assert "search" in seen[1]["previous"]
        assert seen[1]["last_agent"] == "search"

    def test_user_doc_ids_not_overwritten_in_chain(self, db, make_user, captured):
        user = make_user()
        orchestrator.run_task(
            db,
            actor=user,
            task="激光",
            chain=["search", "review"],
            params={"doc_ids": [DOC_C]},
        )
        assert captured[1]["params"]["doc_ids"] == [DOC_C]

    def test_single_agent_has_no_bridge(self, db, make_user, captured):
        """单 Agent 没有前序，不该出现任何桥接说明。"""
        user = make_user()
        run = orchestrator.run_task(db, actor=user, task="激光", agent="search")
        assert all(s.get("context_bridge") is None for s in run.steps)

    def test_chain_of_three(self, db, make_user, captured):
        """三步链：检索 → 综述 → 问答，后两步都应拿到同一批文献。"""
        user = make_user()
        run = orchestrator.run_task(
            db, actor=user, task="激光", chain=["search", "review", "qa"]
        )
        assert len(captured) == 3
        assert captured[1]["params"]["doc_ids"] == [DOC_A, DOC_B]
        assert captured[2]["params"]["doc_ids"] == [DOC_A, DOC_B]
        assert run.status == "succeeded"
