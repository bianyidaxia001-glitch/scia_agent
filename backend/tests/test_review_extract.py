"""「文献 × 维度」抽取表（B4-1）的测试。

这一组守三件事：

1. **维度可配**：列由请求决定，不是写死的；超长/重复要报错而不是静默改；
2. **每格带来源角标，且角标必须属于这一行的文献** —— 这是抽取表与「让模型自由
   发挥」的分界线。引用了别的文献的编号，必须被丢掉并标 `unsourced`，
   因为那意味着这一格的内容很可能来自另一篇；
3. **抽取失败不拖垮整份综述**：模型报错 / 返回结构不对时返回 `unavailable`，
   不抛异常 —— 正文还是可用的。
"""

import json
import re

import pytest

from app.core.errors import ApiError
from app.models.audit import AuditLog
from app.services import llm, review_extract
from app.services.review_extract import (
    CELL_NOT_REPORTED,
    CELL_OK,
    CELL_UNSOURCED,
    normalize_dimensions,
)

REVIEWS = "/api/v1/reviews"


# ---------------------------------------------------------------- 维度规整


class TestNormalizeDimensions:
    def test_empty_falls_back_to_default(self):
        assert normalize_dimensions([]) == ["方法", "样本", "结论", "局限"]
        assert normalize_dimensions(None) == ["方法", "样本", "结论", "局限"]

    def test_strips_and_dedupes(self):
        assert normalize_dimensions([" 方法 ", "方法", "样本"]) == ["方法", "样本"]

    def test_caps_at_six(self):
        """超过 6 列时只取前 6 —— schema 会先挡，这里是第二道。"""
        raw = [f"维度{index}" for index in range(9)]
        assert len(normalize_dimensions(raw)) == 6

    def test_blank_entries_dropped(self):
        assert normalize_dimensions(["", "   ", "样本"]) == ["样本"]


class TestNotReported:
    @pytest.mark.parametrize(
        "text",
        ["", "   ", "资料不足", "资料不足，待补充", "未提及", "无", "—", "不详"],
    )
    def test_empty_markers_recognised(self, text):
        assert review_extract._is_not_reported(text) is True

    def test_long_sentence_with_marker_is_real_content(self):
        """长句里带「未提及」不是空缺 —— 那是一句有内容的结论。"""
        text = "该文未提及温度场，但给出了熔池形貌与气孔率的关系 [K2]"
        assert review_extract._is_not_reported(text) is False


# ---------------------------------------------------------------- 单元格解析


class TestParseCell:
    def test_valid_key_kept_and_marker_stripped(self):
        cell = review_extract._parse_cell(
            "激光功率 200–300 W 时致密度最高 [K3]", allowed_keys={"K3", "K4"}
        )
        assert cell["status"] == CELL_OK
        assert cell["keys"] == ["K3"]
        assert "[K3]" not in cell["text"], "正文里不该留标记，角标由前端单独渲染"
        assert cell["text"].startswith("激光功率")

    def test_key_of_another_document_dropped(self):
        """引用了不属于本文献的编号 → 丢弃并标 unsourced，不静默当成有效。"""
        cell = review_extract._parse_cell("结论与另一篇一致 [K9]", allowed_keys={"K3"})
        assert cell["status"] == CELL_UNSOURCED
        assert cell["keys"] == []
        assert cell["invalid_keys"] == ["K9"]

    def test_text_without_any_key_is_unsourced(self):
        cell = review_extract._parse_cell("样本为 30 组拉伸试样", allowed_keys={"K3"})
        assert cell["status"] == CELL_UNSOURCED
        assert cell["keys"] == []

    def test_not_reported_cell_has_no_text(self):
        cell = review_extract._parse_cell("资料不足", allowed_keys={"K3"})
        assert cell["status"] == CELL_NOT_REPORTED
        assert cell["text"] == ""

    def test_none_value_treated_as_not_reported(self):
        assert review_extract._parse_cell(None, allowed_keys={"K1"})["status"] == CELL_NOT_REPORTED

    def test_long_cell_truncated(self):
        cell = review_extract._parse_cell("长" * 600 + " [K1]", allowed_keys={"K1"})
        assert len(cell["text"]) == review_extract.MAX_CELL_CHARS + 1
        assert cell["text"].endswith("…")


# ---------------------------------------------------------------- 抽取主流程


def _registry(*, docs: list[tuple[str, str, list[str]]]) -> dict:
    """构造 registry：`(document_id, title, [keys])`。"""
    registry: dict[str, dict] = {}
    for document_id, title, keys in docs:
        for key in keys:
            registry[key] = {
                "chunk_id": f"chunk-{key}",
                "document_id": document_id,
                "document_title": title,
                "authors": [],
                "year": 2024,
                "venue": "Additive Manufacturing",
                "chunk_index": int(key[1:]),
                "char_start": 0,
                "char_end": 10,
                "snippet": f"{title} 的片段 {key}",
            }
    return registry


class _Doc:
    """`extract_table` 只用到 id/title/year/venue 四个属性。"""

    def __init__(self, ident: str, title: str) -> None:
        self.id = ident
        self.title = title
        self.year = 2024
        self.venue = "Additive Manufacturing"


@pytest.fixture
def extract_stub(monkeypatch):
    """替换 chat_json，返回给定的抽取结果。"""

    def _install(payload: dict | None = None, *, error: Exception | None = None):
        captured: dict = {}

        def _stub(*, system, user, client=None, temperature=0.2, max_tokens=3000):  # noqa: ANN001
            captured["system"] = system
            captured["user"] = user
            if error is not None:
                raise error
            return payload, "stub-model"

        monkeypatch.setattr("app.services.review_extract.chat_json", _stub)
        return captured

    return _install


class TestExtractTable:
    def test_rows_follow_documents_and_dimensions(self, extract_stub):
        captured = extract_stub(
            {
                "rows": [
                    {
                        "document": 1,
                        "cells": {
                            "方法": "激光粉末床熔融，扫描速度 200–800 mm/s [K1]",
                            "样本": "30 组拉伸试样 [K2]",
                            "结论": "资料不足",
                            "局限": "未讨论批量一致性 [K1]",
                        },
                    },
                    {
                        "document": 2,
                        "cells": {
                            "方法": "同轴送粉 [K3]",
                            "样本": "资料不足",
                            "结论": "致密度随能量密度上升 [K3]",
                            "局限": "资料不足",
                        },
                    },
                ]
            }
        )
        documents = [_Doc("d1", "第一篇"), _Doc("d2", "第二篇")]
        registry = _registry(
            docs=[("d1", "第一篇", ["K1", "K2"]), ("d2", "第二篇", ["K3"])]
        )

        table = review_extract.extract_table(
            topic="致密度", documents=documents, registry=registry, context="片段正文"
        )

        assert table["status"] == "ok"
        assert table["dimensions"] == ["方法", "样本", "结论", "局限"]
        assert [row["document_title"] for row in table["rows"]] == ["第一篇", "第二篇"]
        assert table["rows"][0]["cells"]["方法"]["keys"] == ["K1"]
        assert table["rows"][0]["cells"]["结论"]["status"] == CELL_NOT_REPORTED
        assert table["summary"] == {
            "documents": 2,
            "cells": 8,
            "ok": 5,
            "unsourced": 0,
            "not_reported": 3,
        }
        # 提示词里必须给出「每篇能引用哪些编号」，否则模型只能瞎猜
        assert "1. 第一篇" in captured["user"]
        assert "可用编号：K1、K2" in captured["user"]
        assert "方法、样本、结论、局限" in captured["user"]

    def test_custom_dimensions_are_used_verbatim(self, extract_stub):
        captured = extract_stub(
            {"rows": [{"document": 1, "cells": {"识别策略": "DID，双重差分 [K1]"}}]}
        )
        table = review_extract.extract_table(
            topic="政策评估",
            documents=[_Doc("d1", "第一篇")],
            registry=_registry(docs=[("d1", "第一篇", ["K1"])]),
            dimensions=["识别策略"],
            context="片段",
        )
        assert table["dimensions"] == ["识别策略"]
        assert table["rows"][0]["cells"]["识别策略"]["status"] == CELL_OK
        assert "识别策略" in captured["user"]
        assert "方法、样本" not in captured["user"], "默认维度不该同时出现在提示词里"

    def test_key_from_other_document_marks_cell_unsourced(self, extract_stub):
        """核心约束：每格只能引用本篇的编号。"""
        extract_stub(
            {"rows": [{"document": 1, "cells": {"方法": "另一篇的做法 [K2]"}}]}
        )
        table = review_extract.extract_table(
            topic="t",
            documents=[_Doc("d1", "第一篇")],
            registry=_registry(docs=[("d1", "第一篇", ["K1"]), ("d2", "第二篇", ["K2"])]),
            context="片段",
        )
        cell = table["rows"][0]["cells"]["方法"]
        assert cell["status"] == CELL_UNSOURCED
        assert cell["invalid_keys"] == ["K2"]
        assert table["summary"]["unsourced"] == 1

    def test_missing_row_gets_note(self, extract_stub):
        """模型漏了一篇：仍占一行并写明原因，不悄悄少一行。"""
        extract_stub({"rows": [{"document": 1, "cells": {"方法": "做法 [K1]"}}]})
        table = review_extract.extract_table(
            topic="t",
            documents=[_Doc("d1", "第一篇"), _Doc("d2", "第二篇")],
            registry=_registry(docs=[("d1", "第一篇", ["K1"]), ("d2", "第二篇", ["K2"])]),
            context="片段",
        )
        assert len(table["rows"]) == 2
        assert table["rows"][1]["note"].startswith("模型未返回")
        assert table["rows"][1]["cells"]["方法"]["status"] == CELL_NOT_REPORTED

    def test_document_without_chunks_still_appears(self, extract_stub):
        """没有检索到片段的文献也要有一行 —— 否则用户以为「选了 3 篇只出 2 行」。"""
        extract_stub({"rows": [{"document": 1, "cells": {"方法": "做法 [K1]"}}]})
        table = review_extract.extract_table(
            topic="t",
            documents=[_Doc("d1", "第一篇"), _Doc("d9", "没有片段的")],
            registry=_registry(docs=[("d1", "第一篇", ["K1"])]),
            context="片段",
        )
        titles = [row["document_title"] for row in table["rows"]]
        assert titles == ["第一篇", "没有片段的"]
        assert "没有检索到" in table["rows"][1]["note"]

    def test_llm_error_degrades_instead_of_raising(self, extract_stub):
        """模型报错 → unavailable，不抛。整份综述不该因为抽表失败而失败。"""
        extract_stub(error=llm.LLMError("boom", kind="call_failed"))
        table = review_extract.extract_table(
            topic="t",
            documents=[_Doc("d1", "第一篇")],
            registry=_registry(docs=[("d1", "第一篇", ["K1"])]),
            context="片段",
        )
        assert table["status"] == "unavailable"
        assert "模型调用失败" in table["reason"]
        assert table["rows"] == []

    def test_bad_shape_degrades(self, extract_stub):
        extract_stub({"sections": [{"heading": "x"}]})
        table = review_extract.extract_table(
            topic="t",
            documents=[_Doc("d1", "第一篇")],
            registry=_registry(docs=[("d1", "第一篇", ["K1"])]),
            context="片段",
        )
        assert table["status"] == "unavailable"
        assert "可解析" in table["reason"]

    def test_no_registry_degrades_with_clear_reason(self):
        table = review_extract.extract_table(
            topic="t", documents=[_Doc("d1", "第一篇")], registry={}, context=""
        )
        assert table["status"] == "unavailable"
        assert "没有检索到" in table["reason"]

    def test_unexpected_exception_degrades(self, extract_stub):
        extract_stub(error=ValueError("unexpected"))
        table = review_extract.extract_table(
            topic="t",
            documents=[_Doc("d1", "第一篇")],
            registry=_registry(docs=[("d1", "第一篇", ["K1"])]),
            context="片段",
        )
        assert table["status"] == "unavailable"
        assert "抽取过程出错" in table["reason"]


# ---------------------------------------------------------------- 接线（真接口）


class TestReviewApiWiring:
    """走真接口：生成完成后详情里要有抽取表，且维度跟着请求走。"""

    def _stub_both(self, monkeypatch, *, cells: dict | None = None):
        """综述那一步返回固定正文章节；抽取那一步返回给定单元格。"""

        def _stub(*, system, user, client=None, temperature=0.2, max_tokens=3000):  # noqa: ANN001
            if "信息抽取" in system:
                rows = []
                for index, keys in _document_lines(user):
                    first = keys[0]
                    rows.append(
                        {
                            "document": index,
                            "cells": cells
                            or {
                                "方法": f"激光粉末床熔融 [{first}]",
                                "样本": "资料不足",
                                "结论": "致密度随能量密度上升 [K1]",
                                "局限": "资料不足",
                            },
                        }
                    )
                return {"rows": rows}, "stub-model"
            # 分节撰写（B4-4）：正文由五节拼成，这一组只关心「抽取表是否落地」
            if "只写一节" in system:
                keys = sorted(set(re.findall(r"\[(K\d+)\]", user)), key=lambda item: int(item[1:]))
                if not keys:
                    return (
                        {"content": "资料不足，待补充。", "used_rows": [], "research_gaps": []},
                        "stub-model",
                    )
                snippet = re.search(rf"(?m)^\[{keys[0]}\] (.+)$", user)
                text = (snippet.group(1) if snippet else "").strip()
                wants_gaps = "是否顺带产出 research_gaps：是" in user
                return (
                    {
                        "content": f"{text[:60]}（依据片段 [{keys[0]}]）",
                        "used_rows": [1],
                        "research_gaps": ["待补充"] if wants_gaps else [],
                    },
                    "stub-model",
                )
            key = "K1"
            return (
                {
                    "sections": [{"heading": "研究背景", "content": f"背景 [{key}]"}],
                    "comparison_table": None,
                    "timeline": [],
                    "research_gaps": [],
                },
                "stub-model",
            )

        # 三个模块都要换（抽表 / 分节 / 旧的一次生成）：漏掉分节那一步，
        # 「抽取失败不影响正文」这类用例会去调真模型，被兜成 422
        for module in ("review", "review_extract", "review_sections"):
            monkeypatch.setattr(f"app.services.{module}.chat_json", _stub)

    def test_detail_contains_extraction_table(
        self, client, db, make_user, bearer, make_document, monkeypatch
    ):
        from app.services.review_extract import _is_not_reported  # noqa: F401

        self._stub_both(monkeypatch)
        user = make_user(email="b41-a@imut.edu.cn")
        make_document(owner=user, title="激光粉末床熔融致密度研究")
        make_document(owner=user, title="扫描速度对孔隙率的影响")

        resp = client.post(
            f"{REVIEWS}",
            headers=bearer(user),
            json={"topic": "致密度", "max_documents": 2, "max_chunks": 6},
        )
        assert resp.status_code == 201, resp.text
        detail = resp.json()
        table = detail["extraction_table"]
        assert table is not None
        assert table["status"] == "ok"
        assert table["dimensions"] == ["方法", "样本", "结论", "局限"]
        assert len(table["rows"]) == 2
        assert all(row["cells"]["方法"]["keys"] for row in table["rows"])

    def test_custom_dimensions_flow_through(
        self, client, db, make_user, bearer, make_document, monkeypatch
    ):
        self._stub_both(monkeypatch, cells={"识别策略": "DID [K1]"})
        user = make_user(email="b41-b@imut.edu.cn")
        make_document(owner=user, title="政策评估")

        resp = client.post(
            f"{REVIEWS}",
            headers=bearer(user),
            json={"topic": "政策", "dimensions": ["识别策略"], "max_documents": 1},
        )
        assert resp.status_code == 201, resp.text
        table = resp.json()["extraction_table"]
        assert table["dimensions"] == ["识别策略"]
        assert table["rows"][0]["cells"]["识别策略"]["text"] == "DID"

    def test_duplicate_dimension_rejected(self, client, make_user, bearer):
        user = make_user(email="b41-c@imut.edu.cn")
        resp = client.post(
            f"{REVIEWS}",
            headers=bearer(user),
            json={"topic": "x", "dimensions": ["方法", "方法"]},
        )
        assert resp.status_code == 422, resp.text

    def test_extraction_failure_does_not_fail_review(
        self, client, db, make_user, bearer, make_document, monkeypatch
    ):
        """抽表那一步炸了，综述本身仍要生成成功 —— 但表里写明原因。"""

        def _stub(*, system, user, client=None, temperature=0.2, max_tokens=3000):  # noqa: ANN001
            if "信息抽取" in system:
                raise llm.LLMError("timeout", kind="call_failed")
            # 正文那一步照常成功 —— 本用例要证明的正是「抽表失败不拖垮正文」
            if "只写一节" in system:
                keys = sorted(set(re.findall(r"\[(K\d+)\]", user)), key=lambda item: int(item[1:]))
                if not keys:
                    return (
                        {"content": "资料不足，待补充。", "used_rows": [], "research_gaps": []},
                        "stub-model",
                    )
                return (
                    {"content": f"正文 [{keys[0]}]", "used_rows": [1], "research_gaps": []},
                    "stub-model",
                )
            return (
                {
                    "sections": [{"heading": "研究背景", "content": "背景 [K1]"}],
                    "timeline": [],
                    "research_gaps": [],
                },
                "stub-model",
            )

        for module in ("review", "review_extract", "review_sections"):
            monkeypatch.setattr(f"app.services.{module}.chat_json", _stub)
        user = make_user(email="b41-d@imut.edu.cn")
        make_document(owner=user, title="抽取会失败的那一篇")

        resp = client.post(f"{REVIEWS}", headers=bearer(user), json={"topic": "抽取"})
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["status"] == "completed"
        assert body["sections"], "正文必须还在"
        assert body["extraction_table"]["status"] == "unavailable"
        assert "模型调用失败" in body["extraction_table"]["reason"]

    def test_audit_records_extraction_summary(
        self, client, db, make_user, bearer, make_document, monkeypatch
    ):
        """审计里要有抽取概况：事后查「这份为什么没有表」需要它。"""
        self._stub_both(monkeypatch)
        user = make_user(email="b41-e@imut.edu.cn")
        make_document(owner=user, title="审计用的那篇")

        resp = client.post(f"{REVIEWS}", headers=bearer(user), json={"topic": "审计"})
        assert resp.status_code == 201, resp.text

        db.expire_all()
        rows = db.query(AuditLog).filter(AuditLog.action == "review.generate").all()
        detail = rows[-1].detail
        assert detail["extraction_status"] == "ok"
        assert detail["extraction_rows"] == 1


def _document_lines(user_prompt: str) -> list[tuple[int, list[str]]]:
    """从抽取提示词里解析出「编号 → 可用 K 编号」。"""
    import re

    result: list[tuple[int, list[str]]] = []
    for line in user_prompt.splitlines():
        match = re.match(r"^(\d+)\. .*?可用编号：(.+)$", line)
        if match:
            result.append((int(match.group(1)), re.findall(r"K\d+", match.group(2))))
    return result


def test_document_lines_parser_works():
    prompt = "1. 第一篇（2024） —— 可用编号：K1、K2\n2. 第二篇 —— 可用编号：K3"
    assert _document_lines(prompt) == [(1, ["K1", "K2"]), (2, ["K3"])]
    json.dumps({})  # 保持 import 有用（其它用例用 json 断言的扩展位）


class TestRowNote:
    """一行四个「—」必须有个说法（真实生成时踩出来的）。

    实测：某篇文献只被切出一个「标题 + 作者 + 年份」的元数据块，
    模型如实给四格都写「资料不足」。界面上就是一行四个破折号 ——
    用户无法判断是「系统漏抽」还是「原文没有」，于是反复重新生成。
    """

    def test_all_empty_says_why(self, extract_stub):
        extract_stub(
            {
                "rows": [
                    {
                        "document": 1,
                        "cells": {dim: "资料不足" for dim in ["方法", "样本", "结论", "局限"]},
                    }
                ]
            }
        )
        table = review_extract.extract_table(
            topic="t",
            documents=[_Doc("d1", "只有元数据的那篇")],
            registry=_registry(docs=[("d1", "只有元数据的那篇", ["K1"])]),
            context="片段",
        )
        assert table["rows"][0]["note"].startswith("这篇的可用片段里没有")

    def test_partial_row_has_no_note(self, extract_stub):
        extract_stub({"rows": [{"document": 1, "cells": {"方法": "做法 [K1]", "样本": "资料不足"}}]})
        table = review_extract.extract_table(
            topic="t",
            documents=[_Doc("d1", "有一格内容")],
            registry=_registry(docs=[("d1", "有一格内容", ["K1"])]),
            context="片段",
        )
        assert table["rows"][0]["note"] == ""

    def test_missing_row_says_model_omitted(self, extract_stub):
        extract_stub({"rows": [{"document": 1, "cells": {"方法": "做法 [K1]"}}]})
        table = review_extract.extract_table(
            topic="t",
            documents=[_Doc("d1", "有"), _Doc("d2", "漏了")],
            registry=_registry(docs=[("d1", "有", ["K1"]), ("d2", "漏了", ["K2"])]),
            context="片段",
        )
        assert table["rows"][1]["note"].startswith("模型未返回这篇")


class TestSupplement:
    """「一篇都没检索到」的文献要补一块（B4-1）。

    实测：10 篇文献、max_chunks=12 时只覆盖 5 篇，另外 5 篇在抽取表里是整行空白。
    用户选的是 10 篇，对比表只有 5 篇有内容 —— 界面上没有任何地方说这件事。
    """

    def test_uncovered_documents_get_first_chunk(self, db, make_user, make_document, monkeypatch):
        from app.core.config import get_settings
        from app.services import chunking, review as review_service, rag

        settings = get_settings()
        monkeypatch.setattr(settings, "CHUNK_SIZE", 120)
        monkeypatch.setattr(settings, "CHUNK_OVERLAP", 10)

        user = make_user(email="b41-supp-a@imut.edu.cn")
        first = make_document(owner=user, title="被检索到的那篇")
        second = make_document(owner=user, title="没被检索到的那篇")
        rag.ensure_chunks(db, [first, second])

        hit = rag.ChunkHit(
            chunk=db.query(chunking.DocumentChunk).filter_by(document_id=first.id).first(),
            document=first,
            score=1.0,
            snippet="x",
        )
        added = review_service._supplement_uncovered(db, documents=[first, second], hits=[hit])
        assert [item.document.id for item in added] == [second.id]
        assert added[0].score == 0.0
        assert added[0].matched_terms == []
        assert added[0].chunk.chunk_index == 0, "补的是第一块"

    def test_all_covered_returns_empty(self, db, make_user, make_document):
        from app.services import chunking, review as review_service, rag

        user = make_user(email="b41-supp-b@imut.edu.cn")
        document = make_document(owner=user, title="全都覆盖了")
        rag.ensure_chunks(db, [document])
        hit = rag.ChunkHit(
            chunk=db.query(chunking.DocumentChunk).filter_by(document_id=document.id).first(),
            document=document,
            score=1.0,
        )
        assert review_service._supplement_uncovered(db, documents=[document], hits=[hit]) == []

    def test_caps_at_limit(self, db, make_user, make_document):
        from app.services import chunking, review as review_service, rag

        user = make_user(email="b41-supp-c@imut.edu.cn")
        documents = [make_document(owner=user, title=f"第{index}篇") for index in range(3)]
        rag.ensure_chunks(db, documents)
        added = review_service._supplement_uncovered(db, documents=documents, hits=[])
        assert len(added) == 3


class TestGroupedContext:
    """抽取的上下文必须**按文献分组**（实测串号后的修法）。

    平铺 context 时模型会串号：给「过程监测」那行填了「缩孔工艺图」的内容，
    并引用另一篇的编号 —— 8 行里错 3 行，而模型不觉得有问题。
    分组后每段片段上方就有「文献 N｜可引用编号」。
    """

    def test_groups_by_document(self):
        registry = _registry(
            docs=[("d1", "第一篇", ["K1", "K2"]), ("d2", "第二篇", ["K3"])]
        )
        indexed = [(1, _Doc("d1", "第一篇"), ["K1", "K2"]), (2, _Doc("d2", "第二篇"), ["K3"])]
        text = review_extract._build_grouped_context(indexed, registry)

        assert "### 文献 1：第一篇" in text
        assert "可引用编号：K1、K2" in text
        assert text.index("### 文献 1") < text.index("### 文献 2")
        # 每段片段都在它所属文献的标题**之后**
        assert text.index("### 文献 1") < text.index("[K1] 第一篇 的片段 K1")
        assert text.index("[K1]") < text.index("### 文献 2")

    def test_uses_snippet_not_full_chunk(self):
        registry = {"K1": {"document_id": "d1", "snippet": "只有这一句"}}
        indexed = [(1, _Doc("d1", "标题"), ["K1"])]
        text = review_extract._build_grouped_context(indexed, registry)
        assert "只有这一句" in text
        assert "[K1] 只有这一句" in text
