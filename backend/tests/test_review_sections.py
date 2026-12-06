"""分节撰写正文（B4-4）的单测。

守四件事：

1. **每节只吃相关那几行**：维度匹配 + 行挑选要可解释（不是随便取前 8 行）；
2. **只给它那几篇的编号**：`[K#]` 白名单来自选中行所属文献；
3. **依据取并集**：模型声明 ∪ 正文实际引用的编号所属文献 —— 少一边就不完整；
4. **越界引用要记下来**：模型引用了没给它的编号，不能静默当没看见。

这些都是纯函数，不碰数据库：分节生成的质量问题往往出在「给了什么上下文」，
而它一旦错，后面无论模型多好都写不对。
"""

from __future__ import annotations

import pytest

from app.services import review_sections as rs
from app.services.review_sections import SECTION_PLAN, SectionSpec


def _cell(text: str, status: str = "ok", keys: list[str] | None = None) -> dict:
    return {
        "text": text,
        "keys": keys if keys is not None else (["K1"] if text else []),
        "invalid_keys": [],
        "status": status,
    }


def _table(dimensions=None, rows=None) -> dict:
    return {
        "status": "ok",
        "dimensions": dimensions or ["方法", "样本", "结论", "局限"],
        "rows": rows
        if rows is not None
        else [
            {
                "document_id": "d1",
                "document_title": "只写方法的那篇",
                "year": 2024,
                "cells": {
                    "方法": _cell("激光粉末床熔融"),
                    "样本": _cell("", "not_reported"),
                    "结论": _cell("", "not_reported"),
                    "局限": _cell("", "not_reported"),
                },
            },
            {
                "document_id": "d2",
                "document_title": "结论最全的那篇",
                "year": 2023,
                "cells": {
                    "方法": _cell("同轴送粉"),
                    "样本": _cell("30 组试样"),
                    "结论": _cell("致密度 99.5%"),
                    "局限": _cell("未讨论批量一致性"),
                },
            },
            {
                "document_id": "d3",
                "document_title": "整行都空的那篇",
                "year": 2022,
                "cells": {
                    "方法": _cell("", "not_reported"),
                    "样本": _cell("", "cleared"),
                    "结论": _cell("", "not_reported"),
                    "局限": _cell("", "not_reported"),
                },
            },
        ],
    }


class TestSectionPlan:
    def test_five_sections_in_argument_order(self):
        headings = [spec.heading for spec in SECTION_PLAN]
        assert headings == [
            "研究背景与问题",
            "主要方法路线",
            "数据、样本与指标口径",
            "主要发现与争议",
            "研究空白与建议",
        ]

    def test_only_last_section_wants_gaps(self):
        assert [spec.key for spec in SECTION_PLAN if spec.wants_gaps] == ["gaps"]

    def test_keys_unique(self):
        assert len({spec.key for spec in SECTION_PLAN}) == len(SECTION_PLAN)


class TestMatchDimensions:
    def test_matches_by_substring(self):
        dims = ["研究方法", "样本规模", "主要结论", "局限性"]
        assert rs.match_dimensions(dims, SECTION_PLAN[1]) == ["研究方法"]
        # 顺序跟**表格列序**走，不跟偏好词序 —— 表头怎么排，提示词就怎么排
        assert rs.match_dimensions(dims, SECTION_PLAN[4]) == ["主要结论", "局限性"]

    def test_no_match_falls_back_to_all(self):
        """用户把维度全改名字时，宁可多看两列，也不要让某节拿到空表。"""
        dims = ["识别策略", "数据口径", "发现", "作者自评"]
        assert rs.match_dimensions(dims, SECTION_PLAN[1]) == dims

    def test_case_insensitive_english(self):
        dims = ["Method", "Sample", "Result"]
        assert rs.match_dimensions(dims, SectionSpec("x", "x", "x", ("method",))) == ["Method"]


class TestSelectRows:
    def test_picks_rows_with_content_in_section_dimensions(self):
        rows, dims = rs.select_rows(_table(), SECTION_PLAN[1])  # 主要方法路线 → 方法
        assert dims == ["方法"]
        assert [row.document_id for row in rows] == ["d1", "d2"]

    def test_skips_empty_and_cleared_rows(self):
        rows, _ = rs.select_rows(_table(), SECTION_PLAN[2])  # 数据 → 样本
        assert [row.document_id for row in rows] == ["d2"], "d3 的样本是人工清空，不该进提示词"

    def test_sorted_by_usable_cell_count(self):
        """内容更全的排前面：提示词有长度上限，先给信息量大的。"""
        table = _table(
            rows=[
                {
                    "document_id": "thin",
                    "document_title": "只有结论",
                    "year": 2024,
                    "cells": {"结论": _cell("一个结论"), "局限": _cell("", "not_reported")},
                },
                {
                    "document_id": "rich",
                    "document_title": "结论与局限都有",
                    "year": 2023,
                    "cells": {"结论": _cell("结论 A"), "局限": _cell("局限 B")},
                },
            ]
        )
        rows, _ = rs.select_rows(table, SECTION_PLAN[4])  # 空白 → 局限/结论
        assert [row.document_id for row in rows] == ["rich", "thin"]

    def test_caps_at_limit(self):
        rows = [
            {
                "document_id": f"d{index}",
                "document_title": f"第 {index} 篇",
                "year": 2024,
                "cells": {"方法": _cell("做法")},
            }
            for index in range(12)
        ]
        picked, _ = rs.select_rows(_table(rows=rows), SECTION_PLAN[1])
        assert len(picked) == rs.MAX_ROWS_PER_SECTION
        assert [row.number for row in picked] == list(range(1, rs.MAX_ROWS_PER_SECTION + 1))

    def test_global_number_keeps_table_position(self):
        """本地序号 1..n 是给模型的；全局序号要指回表格真实行。"""
        rows, _ = rs.select_rows(_table(), SECTION_PLAN[1])
        assert [row.global_number for row in rows] == [1, 2]
        assert [row.number for row in rows] == [1, 2]

    def test_empty_table_returns_empty(self):
        rows, dims = rs.select_rows({"dimensions": ["方法"], "rows": []}, SECTION_PLAN[1])
        assert rows == []
        assert dims == ["方法"]


class TestExcerpt:
    def test_numbers_and_cells_present(self):
        rows, _ = rs.select_rows(_table(), SECTION_PLAN[1])
        text = rs.build_excerpt(rows)
        assert "1. 只写方法的那篇（2024）" in text
        assert "- 方法：激光粉末床熔融" in text
        # 「原文未写」的列不进提示词：不占 token，也不诱导模型写「资料不足」
        assert "样本" not in text

    def test_empty_has_explicit_note(self):
        assert "没有可用的表格内容" in rs.build_excerpt([])


class TestChunksBlock:
    def test_only_keys_of_selected_documents(self):
        registry = {
            "K1": {"document_id": "d1", "snippet": "片段一"},
            "K2": {"document_id": "d2", "snippet": "片段二"},
            "K3": {"document_id": "d9", "snippet": "别篇的片段"},
        }
        rows, _ = rs.select_rows(_table(), SECTION_PLAN[1])
        text, usable = rs.build_chunks_block(rows, registry)
        assert usable == {"K1", "K2"}
        assert "别篇的片段" not in text

    def test_no_chunks_has_explicit_note(self):
        text, usable = rs.build_chunks_block([], {})
        assert usable == set()
        assert "没有可引用的原文片段" in text


class TestParseSectionPayload:
    def setup_method(self):
        self.rows, _ = rs.select_rows(_table(), SECTION_PLAN[1])

    def test_content_and_used_rows(self):
        content, declared, gaps = rs.parse_section_payload(
            {"content": "正文 [K1]", "used_rows": [1, 2], "research_gaps": ["空白 A"]},
            self.rows,
        )
        assert content == "正文 [K1]"
        assert declared == [1, 2]
        assert gaps == ["空白 A"]

    def test_out_of_range_row_dropped(self):
        _content, declared, _gaps = rs.parse_section_payload(
            {"content": "x", "used_rows": [1, 99, -1, "abc"]}, self.rows
        )
        assert declared == [1]

    def test_duplicate_rows_deduped(self):
        _content, declared, _gaps = rs.parse_section_payload(
            {"content": "x", "used_rows": [2, 2, 1]}, self.rows
        )
        assert declared == [2, 1]

    def test_title_string_accepted(self):
        """模型有时回标题而不是序号 —— 能对上就接受，不整节判失败。"""
        _content, declared, _gaps = rs.parse_section_payload(
            {"content": "x", "used_rows": ["结论最全的那篇"]}, self.rows
        )
        assert declared == [2]

    def test_legacy_sections_shape_tolerated(self):
        content, _declared, _gaps = rs.parse_section_payload(
            {"sections": [{"heading": "旧格式", "content": "旧正文"}]}, self.rows
        )
        assert content == "旧正文"

    def test_empty_content_is_empty_string(self):
        content, declared, _gaps = rs.parse_section_payload({}, self.rows)
        assert content == ""
        assert declared == []


class TestUsedDocuments:
    def setup_method(self):
        self.rows, _ = rs.select_rows(_table(), SECTION_PLAN[1])
        self.registry = {
            "K1": {"document_id": "d1"},
            "K2": {"document_id": "d2"},
        }

    def test_declared_only(self):
        used = rs.used_documents(
            content="没有引用标记", declared=[2], rows=self.rows, registry=self.registry
        )
        assert len(used) == 1
        assert used[0]["document_id"] == "d2"
        assert used[0]["via"] == "declared"
        assert used[0]["row_number"] == 2

    def test_cited_only(self):
        """模型忘了回 used_rows，但正文引了 [K1] —— 仍能追到那一行。"""
        used = rs.used_documents(
            content="依据片段 [K1]", declared=[], rows=self.rows, registry=self.registry
        )
        assert used[0]["document_id"] == "d1"
        assert used[0]["via"] == "cited"

    def test_both_marks_both(self):
        used = rs.used_documents(
            content="依据 [K1]", declared=[1], rows=self.rows, registry=self.registry
        )
        assert used[0]["via"] == "both"

    def test_citation_of_unselected_document_ignored(self):
        """引用了本节没选中的文献（比如别篇的 K9）：不算本节依据。"""
        registry = dict(self.registry)
        registry["K9"] = {"document_id": "d9"}
        used = rs.used_documents(
            content="[K9]", declared=[], rows=self.rows, registry=registry
        )
        assert used == []


class TestOutOfScope:
    def test_flags_keys_not_given(self):
        assert rs.out_of_scope_keys("见 [K1] 与 [K9]", {"K1"}) == ["K9"]

    def test_empty_when_all_scoped(self):
        assert rs.out_of_scope_keys("[K2][K1]", {"K1", "K2"}) == []


class TestWriteSection:
    def test_returns_traceability_fields(self, monkeypatch):
        rows, _ = rs.select_rows(_table(), SECTION_PLAN[1])
        registry = {"K1": {"document_id": "d1", "snippet": "片段一"}}

        def _stub(**_kwargs):
            return (
                {"content": "一段正文 [K1]", "used_rows": [1], "research_gaps": []},
                "stub-model",
            )

        monkeypatch.setattr("app.services.review_sections.chat_json", _stub)
        section = rs.write_section(
            spec=SECTION_PLAN[1],
            topic="致密度",
            rows=rows,
            registry=registry,
        )
        assert section["key"] == "methods"
        assert section["heading"] == "主要方法路线"
        assert section["citations"] == ["K1"]
        assert section["used_documents"][0]["document_id"] == "d1"
        assert section["declared_rows"] == [1]
        assert section["row_pool"] == [1, 2]
        assert section["out_of_scope_keys"] == []

    def test_empty_content_becomes_explicit_text(self, monkeypatch):
        """空正文也占一节：藏掉会让「5 节变 4 节」，用户不知道少了什么。"""
        rows, _ = rs.select_rows(_table(), SECTION_PLAN[1])

        monkeypatch.setattr(
            "app.services.review_sections.chat_json",
            lambda **_kwargs: ({"content": "   "}, "stub-model"),
        )
        section = rs.write_section(spec=SECTION_PLAN[1], topic="t", rows=rows, registry={})
        assert section["content"] == "资料不足，待补充。"

    def test_out_of_scope_recorded(self, monkeypatch):
        rows, _ = rs.select_rows(_table(), SECTION_PLAN[1])
        registry = {"K1": {"document_id": "d1", "snippet": "片段"}}
        monkeypatch.setattr(
            "app.services.review_sections.chat_json",
            lambda **_kwargs: (
                {"content": "用了别篇的编号 [K7]", "used_rows": []},
                "stub-model",
            ),
        )
        section = rs.write_section(
            spec=SECTION_PLAN[1], topic="t", rows=rows, registry=registry
        )
        assert section["out_of_scope_keys"] == ["K7"]

    def test_no_rows_still_writes(self, monkeypatch):
        """表格不可用时（抽取失败）仍要能写：只是没有依据行可追。"""
        monkeypatch.setattr(
            "app.services.review_sections.chat_json",
            lambda **kwargs: (
                {
                    "content": "资料不足，待补充。" if "没有可引用的原文片段" in kwargs["user"] else "x",
                    "used_rows": [],
                },
                "stub-model",
            ),
        )
        section = rs.write_section(
            spec=SECTION_PLAN[0], topic="t", rows=[], registry={}
        )
        assert section["used_documents"] == []
        assert section["row_pool"] == []


@pytest.mark.parametrize("spec", SECTION_PLAN)
def test_every_section_has_intent_and_dimensions(spec):
    """五节都要有明确的写作意图与关心维度 —— 空的话模型只能自由发挥。"""
    assert spec.intent.strip()
    assert spec.dimensions
