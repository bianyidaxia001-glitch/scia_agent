"""检索式（B3-20）。

## 判据（计划表原文）

「能构造『title 含 X AND year > 2020』并正确执行」；注意项两条：
「后端表达式解析要防注入」「空条件不发送」。

## 「正确执行」在这两层各测什么

- **翻译层**（`to_source_query`）：条件要变成带字段限定的 `scoped_groups` 与年份区间；
- **兜底层**（`filter_records`）：源不支持字段语法时，结果仍要满足「标题含 X」。

只测前者会漏掉真问题：Crossref 没有 `ti:` 语法，翻译过去是「书目检索」，
返回的文献标题里可能根本没有 X —— 而界面上写的是「标题含 X」。
所以两组断言方向不同，都要有。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.errors import ApiError
from app.models.audit import AuditLog
from app.models.document import Document, DocumentSource, DocumentVisibility
from app.models.search import KeywordGroup, SearchHit, SearchRun
from app.services.search import expression
from app.services.sources.arxiv import format_query as arxiv_format
from app.services.sources.base import SourceRecord

LIB = "/api/v1/search"


def _conditions(*pairs) -> list[dict]:
    return [{"field": f, "op": o, "value": v} for f, o, v in pairs]


def _record(title="选区激光熔化致密度研究", year=2024, abstract=None, authors=None, venue=None):
    return SourceRecord(
        external_id=str(uuid.uuid4()),
        title=title,
        authors=authors or ["张三"],
        year=year,
        venue=venue,
        abstract=abstract,
        doi=None,
        url=None,
    )


class TestParse:
    def test_title_and_year(self):
        """计划表点名的例子：title 含 X AND year > 2020。"""
        cs = expression.parse(
            _conditions(("title", "contains", "选区熔化"), ("year", "gt", "2020"))
        )
        assert cs.joiner == "AND"
        assert cs.describe() == '标题 含 "选区熔化" AND 年份 > 2020'

    def test_default_joiner_is_and(self):
        cs = expression.parse(_conditions(("title", "contains", "a")))
        assert cs.joiner == "AND"

    def test_or_joiner(self):
        cs = expression.parse(_conditions(("title", "contains", "a")), "or")
        assert cs.joiner == "OR"

    def test_bad_joiner(self):
        with pytest.raises(ApiError) as exc:
            expression.parse(_conditions(("title", "contains", "a")), "XOR")
        assert exc.value.code == "EXPRESSION_INVALID"

    def test_empty_list_is_422(self):
        """空条件不发送：发给源等于「不过滤」，返回一堆无关结果且日志看不出原因。"""
        with pytest.raises(ApiError) as exc:
            expression.parse([])
        assert exc.value.code == "EMPTY_EXPRESSION"
        assert exc.value.status_code == 422

    def test_all_blank_values_is_422(self):
        with pytest.raises(ApiError) as exc:
            expression.parse(_conditions(("title", "contains", "   ")))
        assert exc.value.code in {"EMPTY_EXPRESSION", "EXPRESSION_INVALID"}

    def test_unknown_field_rejected(self):
        with pytest.raises(ApiError) as exc:
            expression.parse(_conditions(("doi", "contains", "10.1")))
        assert exc.value.code == "EXPRESSION_INVALID"

    def test_text_field_with_gt_rejected(self):
        """「标题 > 2020」没有意义，不该被当成「也许多少能算」放过去。"""
        with pytest.raises(ApiError) as exc:
            expression.parse(_conditions(("title", "gt", "2020")))
        assert exc.value.code == "EXPRESSION_INVALID"

    def test_year_field_with_contains_rejected(self):
        with pytest.raises(ApiError) as exc:
            expression.parse(_conditions(("year", "contains", "2020")))
        assert exc.value.code == "EXPRESSION_INVALID"

    def test_year_out_of_range_rejected(self):
        with pytest.raises(ApiError) as exc:
            expression.parse(_conditions(("year", "gt", "1800")))
        assert exc.value.code == "EXPRESSION_INVALID"

    def test_year_not_integer_rejected(self):
        with pytest.raises(ApiError):
            expression.parse(_conditions(("year", "gt", "最近五年")))

    def test_too_many_conditions(self):
        with pytest.raises(ApiError) as exc:
            expression.parse(_conditions(*[("title", "contains", f"w{i}") for i in range(7)]))
        assert exc.value.code == "TOO_MANY_CONDITIONS"

    def test_all_problems_reported_together(self):
        """一次列全部问题：界面上可能同时填错两三行，只报第一条会来回好几次。"""
        with pytest.raises(ApiError) as exc:
            expression.parse(
                _conditions(("doi", "contains", "x"), ("title", "gt", "2020"))
            )
        assert len(exc.value.detail["fields"]) == 2

    def test_duplicate_conditions_collapsed(self):
        """「+ 条件」很容易多按一下，重复的条件不该让结果变少。"""
        cs = expression.parse(
            _conditions(("title", "contains", "选区"), ("title", "contains", "选区"))
        )
        assert len(cs.conditions) == 1

    def test_control_chars_rejected(self):
        """换行在 arXiv 语法里等于新的条件，而界面上看不见它。"""
        with pytest.raises(ApiError) as exc:
            expression.parse(_conditions(("title", "contains", "a\x00b")))
        assert exc.value.code == "EXPRESSION_INVALID"

    def test_synonyms_become_or_group(self):
        cs = expression.parse(
            [
                {
                    "field": "title",
                    "op": "contains",
                    "value": "选区激光熔化",
                    "synonyms": ["选区熔化", "SLM"],
                }
            ]
        )
        assert len(cs.conditions) == 1
        assert cs.conditions[0].terms == ("选区激光熔化", "选区熔化", "SLM")

    def test_too_long_value_rejected(self):
        with pytest.raises(ApiError):
            expression.parse(_conditions(("title", "contains", "字" * 201)))


class TestTranslate:
    def test_scoped_groups_keep_field(self):
        cs = expression.parse(_conditions(("title", "contains", "选区熔化")))
        query = expression.to_source_query(cs, limit=20)
        assert query.scoped_groups == [("title", ["选区熔化"])]
        assert query.term_groups == [["选区熔化"]]

    def test_year_ops_to_range(self):
        cases = [
            (("gt", "2020"), (2021, None)),
            (("gte", "2020"), (2020, None)),
            (("lt", "2020"), (None, 2019)),
            (("lte", "2020"), (None, 2020)),
            (("eq", "2020"), (2020, 2020)),
        ]
        for (op, value), expected in cases:
            cs = expression.parse(_conditions(("year", op, value)))
            query = expression.to_source_query(cs, limit=20)
            assert (query.year_from, query.year_to) == expected, op

    def test_two_year_conditions_intersect(self):
        """`>2020 AND <2024` 取交集，而不是「后一个覆盖前一个」。"""
        cs = expression.parse(_conditions(("year", "gt", "2020"), ("year", "lt", "2024")))
        assert expression.year_bounds(cs) == (2021, 2023)

    def test_contradictory_years_yield_empty_range(self):
        """交集为空时返回 0 条（由后置过滤清空），而不是 422 —— 用户更容易看懂。"""
        cs = expression.parse(_conditions(("year", "gt", "2024"), ("year", "lt", "2010")))
        low, high = expression.year_bounds(cs)
        assert low is not None and high is not None and low > high
        kept, dropped = expression.filter_records(
            [_record(year=2020)], cs
        )
        assert kept == [] and dropped == 1

    def test_or_joiner_preserved(self):
        cs = expression.parse(
            _conditions(("title", "contains", "a"), ("author", "contains", "b")), "OR"
        )
        assert expression.to_source_query(cs, limit=10).logic == "OR"

    def test_relax_clears_year_and_switches_to_or(self):
        cs = expression.parse(
            _conditions(("title", "contains", "a"), ("author", "contains", "b"), ("year", "gt", "2020"))
        )
        relaxed = expression.to_source_query(cs, limit=10, relax=True)
        assert relaxed.year_from is None and relaxed.year_to is None
        assert relaxed.logic == "OR"

    def test_equal_op_maps_to_exact_match(self):
        cs = expression.parse(_conditions(("venue", "equals", "Additive Manufacturing")))
        kept, _ = expression.filter_records(
            [_record(venue="Additive Manufacturing"), _record(venue="Additive Manufacturing Letters")],
            cs,
        )
        assert len(kept) == 1
        assert kept[0].venue == "Additive Manufacturing"


class TestFilterRecords:
    def test_title_scope_is_enforced_locally(self):
        """源没有字段语法时，这条兜底就是承诺本身。"""
        cs = expression.parse(_conditions(("title", "contains", "激光")))
        kept, dropped = expression.filter_records(
            [
                _record(title="激光熔化研究", abstract="与激光无关的摘要"),
                _record(title="电弧增材研究", abstract="摘要里提到激光"),
            ],
            cs,
        )
        assert [item.title for item in kept] == ["激光熔化研究"]
        assert dropped == 1

    def test_abstract_scope_only_looks_at_abstract(self):
        cs = expression.parse(_conditions(("abstract", "contains", "孔隙率")))
        kept, _ = expression.filter_records(
            [_record(title="孔隙率研究", abstract="几乎没有相关内容"), _record(title="别的", abstract="孔隙率 3%")],
            cs,
        )
        assert [item.title for item in kept] == ["别的"]

    def test_author_scope_searches_all_authors(self):
        cs = expression.parse(_conditions(("author", "contains", "李")))
        kept, _ = expression.filter_records(
            [_record(authors=["王五", "李四"]), _record(authors=["赵六"])], cs
        )
        assert len(kept) == 1

    def test_all_scope_covers_title_and_abstract(self):
        cs = expression.parse(_conditions(("all", "contains", "熔池")))
        kept, _ = expression.filter_records(
            [_record(title="熔池监测"), _record(title="x", abstract="关于熔池"), _record(title="无关")],
            cs,
        )
        assert len(kept) == 2

    def test_case_insensitive(self):
        cs = expression.parse(_conditions(("title", "contains", "lpbf")))
        kept, _ = expression.filter_records([_record(title="LPBF Process")], cs)
        assert len(kept) == 1

    def test_and_requires_every_condition(self):
        cs = expression.parse(
            _conditions(("title", "contains", "激光"), ("year", "gt", "2020"))
        )
        kept, _ = expression.filter_records(
            [_record(title="激光研究", year=2021), _record(title="激光研究", year=2019), _record(title="别的", year=2024)],
            cs,
        )
        assert [item.year for item in kept] == [2021]

    def test_or_requires_any_condition(self):
        cs = expression.parse(
            _conditions(("title", "contains", "激光"), ("author", "contains", "张三")), "OR"
        )
        kept, _ = expression.filter_records(
            [_record(title="激光研究", authors=["李四"]), _record(title="别的", authors=["张三"]), _record(title="别的", authors=["李四"])],
            cs,
        )
        assert len(kept) == 2

    def test_missing_year_does_not_satisfy_year_condition(self):
        """源没给年份时不能算「满足 > 2020」—— 否则年份筛选形同虚设。"""
        cs = expression.parse(_conditions(("year", "gt", "2020")))
        kept, dropped = expression.filter_records([_record(year=None)], cs)
        assert kept == [] and dropped == 1

    def test_synonyms_match_any(self):
        cs = expression.parse(
            [{"field": "title", "op": "contains", "value": "选区激光熔化", "synonyms": ["SLM"]}]
        )
        kept, _ = expression.filter_records(
            [_record(title="SLM 工艺"), _record(title="选区激光熔化工艺"), _record(title="电弧")], cs
        )
        assert len(kept) == 2


class TestArxivSyntax:
    def test_title_uses_ti_prefix(self):
        cs = expression.parse(_conditions(("title", "contains", "melt pool")))
        text = arxiv_format(expression.to_source_query(cs, limit=10))
        assert 'ti:"melt pool"' in text
        assert "all:" not in text

    def test_author_and_abstract_prefixes(self):
        cs = expression.parse(
            _conditions(("abstract", "contains", "porosity"), ("author", "contains", "Zhang"))
        )
        text = arxiv_format(expression.to_source_query(cs, limit=10))
        assert 'abs:"porosity"' in text
        assert 'au:"Zhang"' in text

    def test_year_becomes_submitted_date(self):
        cs = expression.parse(_conditions(("title", "contains", "x"), ("year", "gt", "2020")))
        text = arxiv_format(expression.to_source_query(cs, limit=10))
        assert "submittedDate:[202101010000 TO 210012312359]" in text

    def test_quote_in_value_is_escaped(self):
        """不转义时 `"` 会提前闭合短语，把后面的内容变成新语法。"""
        cs = expression.parse(_conditions(("title", "contains", 'a" OR all:"b')))
        text = arxiv_format(expression.to_source_query(cs, limit=10))
        assert '\\"' in text
        # 只看**未转义**的引号：应当正好两个，包住整段。
        # 用 `text.count('"')` 会连转义过的也数进去（得到 4），
        # 那是断言写错、不是转义失效 —— 实测踩过。
        unescaped = 0
        for index, ch in enumerate(text):
            if ch == '"' and (index == 0 or text[index - 1] != "\\"):
                unescaped += 1
        assert unescaped == 2

    def test_venue_scope_skipped_not_faked(self):
        """arXiv 没有刊名概念：跳过并由后置过滤兜住，不假装做到了。"""
        cs = expression.parse(_conditions(("venue", "contains", "Nature")))
        text = arxiv_format(expression.to_source_query(cs, limit=10))
        assert "Nature" not in text


class TestRunApi:
    def _group(self, db, user) -> KeywordGroup:
        group = KeywordGroup(
            owner_id=user.id,
            name=f"检索式-{uuid.uuid4().hex[:6]}",
            keywords=["旧词"],
            synonyms=[],
            boolean_logic="AND",
            authors=[],
            venues=[],
            year_from=2000,
            year_to=2001,
            sources=["arxiv"],
            schedule="manual",
            enabled=True,
        )
        db.add(group)
        db.commit()
        return group

    def test_empty_conditions_rejected_before_running(self, client, db, make_user, bearer):
        user = make_user(email="b320-a@imut.edu.cn")
        group = self._group(db, user)
        resp = client.post(
            f"{LIB}/keyword-groups/{group.id}/run",
            headers=bearer(user),
            json={"conditions": []},
        )
        assert resp.status_code == 422
        assert resp.json()["code"] in {"EMPTY_EXPRESSION", "VALIDATION_ERROR"}
        # 没有落任何检索日志：条件错时不该先去打源
        assert db.scalars(select(SearchRun)).all() == []

    def test_invalid_field_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b320-b@imut.edu.cn")
        group = self._group(db, user)
        resp = client.post(
            f"{LIB}/keyword-groups/{group.id}/run",
            headers=bearer(user),
            json={"conditions": [{"field": "doi", "op": "contains", "value": "10.1"}]},
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "EXPRESSION_INVALID"

    def test_expression_overrides_group_without_writing_back(
        self, client, db, make_user, bearer, monkeypatch
    ):
        """检索式只对这一批生效：跑完关键词组还是原来那些词与年份。"""
        user = make_user(email="b320-c@imut.edu.cn")
        group = self._group(db, user)

        captured: dict = {}

        class FakeAdapter:
            META = type("M", (), {"capabilities": type("C", (), {
                "keywords": True, "booleans": True, "authors": False,
                "venues": False, "year_range": True, "field_scopes": True,
            })()})()

            def format_query(self, query):
                captured["query"] = query
                return "fake-query"

            def search(self, query, *, client=None):
                return []

        monkeypatch.setattr("app.services.search.runner.get_adapter", lambda name: FakeAdapter())

        resp = client.post(
            f"{LIB}/keyword-groups/{group.id}/run",
            headers=bearer(user),
            json={
                "conditions": [
                    {"field": "title", "op": "contains", "value": "选区熔化"},
                    {"field": "year", "op": "gt", "value": "2020"},
                ]
            },
        )
        assert resp.status_code in (200, 201), resp.text

        query = captured["query"]
        assert query.scoped_groups == [("title", ["选区熔化"])]
        assert query.year_from == 2021
        assert query.term_groups == [["选区熔化"]]

        db.refresh(group)
        assert group.keywords == ["旧词"]
        assert (group.year_from, group.year_to) == (2000, 2001)

        body = resp.json()
        assert body["query_preview"] == '标题 含 "选区熔化" AND 年份 > 2020'

    def test_post_filter_applied_for_sources_without_field_support(
        self, client, db, make_user, bearer, monkeypatch
    ):
        """Crossref 这类源拿不到字段语法，靠后置过滤兑现「标题含 X」。"""
        user = make_user(email="b320-d@imut.edu.cn")
        group = self._group(db, user)

        class FakeAdapter:
            META = type("M", (), {"capabilities": type("C", (), {
                "keywords": True, "booleans": True, "authors": False,
                "venues": False, "year_range": True, "field_scopes": False,
            })()})()

            def format_query(self, query):
                return "fake"

            def search(self, query, *, client=None):
                return [
                    _record(title="选区熔化致密度", year=2024),
                    _record(title="电弧增材制造", year=2024),  # 标题里没有「选区熔化」
                ]

        monkeypatch.setattr("app.services.search.runner.get_adapter", lambda name: FakeAdapter())

        resp = client.post(
            f"{LIB}/keyword-groups/{group.id}/run",
            headers=bearer(user),
            json={"conditions": [{"field": "title", "op": "contains", "value": "选区熔化"}]},
        )
        assert resp.status_code in (200, 201), resp.text
        run = resp.json()["runs"][0]
        assert run["result_count"] == 1
        assert run["applied_filters"]["field_scopes"] is False
        assert run["applied_filters"]["post_filtered"] == 1
        # 落库的命中也只有那一条
        assert len(db.scalars(select(SearchHit)).all()) == 1

    def test_expression_audited(self, client, db, make_user, bearer, monkeypatch):
        user = make_user(email="b320-e@imut.edu.cn")
        group = self._group(db, user)

        class FakeAdapter:
            META = type("M", (), {"capabilities": type("C", (), {
                "keywords": True, "booleans": True, "authors": False,
                "venues": False, "year_range": True, "field_scopes": True,
            })()})()

            def format_query(self, query):
                return "fake"

            def search(self, query, *, client=None):
                return []

        monkeypatch.setattr("app.services.search.runner.get_adapter", lambda name: FakeAdapter())
        client.post(
            f"{LIB}/keyword-groups/{group.id}/run",
            headers=bearer(user),
            json={"conditions": [{"field": "title", "op": "contains", "value": "x"}]},
        )

        row = db.scalars(
            select(AuditLog).where(AuditLog.action == "search.run")
        ).all()[-1]
        assert row.detail["by_expression"] is True
        assert "标题" in row.detail["query"]

    def test_group_run_without_expression_unchanged(self, client, db, make_user, bearer, monkeypatch):
        """不传 conditions 时行为与 B3-20 之前完全一致（旧链接/旧前端不受影响）。"""
        user = make_user(email="b320-f@imut.edu.cn")
        group = self._group(db, user)
        captured: dict = {}

        class FakeAdapter:
            META = type("M", (), {"capabilities": type("C", (), {
                "keywords": True, "booleans": True, "authors": False,
                "venues": False, "year_range": True, "field_scopes": True,
            })()})()

            def format_query(self, query):
                captured["query"] = query
                return "fake"

            def search(self, query, *, client=None):
                return []

        monkeypatch.setattr("app.services.search.runner.get_adapter", lambda name: FakeAdapter())
        resp = client.post(f"{LIB}/keyword-groups/{group.id}/run", headers=bearer(user), json={})
        assert resp.status_code in (200, 201), resp.text
        assert captured["query"].scoped_groups == []
        assert captured["query"].term_groups == [["旧词"]]
        assert resp.json()["query_preview"] == "(旧词)"
