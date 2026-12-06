"""文献列表排序（B3-2）。

## 三条判据（计划表原话）

「4 列各双向排序正确；分页顺序稳定」

- **4 列**：`year` / `title` / `venue` / `created_at`，各 asc + desc；
- **双向正确**：不只是「不报错」，要真的按值有序；
- **分页稳定**：同值行在两次查询里顺序一致，且翻页不重不漏 ——
  没有 `id` 次级键时，SQLite 可以给任意顺序，而 `LIMIT/OFFSET` 按那次顺序切。

另外两条这里也守住：
- **NULL 一律排最后**（SQLite 当最小、PG 当最大，不统一则两个库首屏不同）；
- **非法字段不报错，退回默认顺序**（排序是展示偏好，不该让整个列表打不开）。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.document import Document
from app.services import document_sort
from app.services.document_sort import SortField, SortOrder, order_clauses, parse_sort

LIB = "/api/v1/library/documents"
IMPORT = f"{LIB}/import"


# ---------------------------------------------------------------------------
# 纯逻辑
# ---------------------------------------------------------------------------


class TestParseSort:
    def test_valid_fields(self):
        for field in ("created_at", "year", "title", "venue"):
            assert parse_sort(field, "desc") == (SortField(field), SortOrder.desc)

    def test_default_order_is_asc(self):
        assert parse_sort("year", None) == (SortField.year, SortOrder.asc)

    def test_case_insensitive(self):
        assert parse_sort("YEAR", "DESC") == (SortField.year, SortOrder.desc)

    @pytest.mark.parametrize(
        "sort,order",
        [
            (None, None),
            ("", None),
            # 不在白名单里：不能拼进 SQL，也不能让列表打不开
            ("doi; drop table documents", None),
            ("abstract", None),
            ("year", "sideways"),
            ("year' OR 1=1 --", "asc"),
        ],
    )
    def test_invalid_falls_back_to_default(self, sort, order):
        assert parse_sort(sort, order) is None

    def test_order_clauses_default_matches_old_behaviour(self):
        """不传 sort 时必须是**原来那套**（星标优先 + 时间倒序），旧链接行为不变。"""
        clauses = order_clauses(None)
        assert len(clauses) == 2
        rendered = " ".join(str(clause) for clause in clauses)
        assert "is_starred" in rendered
        assert "created_at DESC" in rendered


class TestOrderClauses:
    def test_always_has_id_tiebreaker(self):
        """没有 `id` 兜底时，同值行的顺序由数据库定 —— 翻页会漏行。"""
        for field in SortField:
            for order in SortOrder:
                clauses = order_clauses((field, order))
                assert "documents.id" in str(clauses[-1]), (field, order)

    def test_nulls_last(self):
        for order in SortOrder:
            rendered = str(order_clauses((SortField.year, order))[0])
            assert "NULLS LAST" in rendered.upper(), rendered

    def test_direction(self):
        assert "DESC" in str(order_clauses((SortField.year, SortOrder.desc))[0]).upper()
        assert "ASC" in str(order_clauses((SortField.year, SortOrder.asc))[0]).upper()

    def test_no_star_pinning_when_explicit_sort(self):
        """显式排序时星标不再置顶 —— 否则「按年份降序」里会插着几篇 2015 年的星标文献。"""
        rendered = " ".join(str(c) for c in order_clauses((SortField.year, SortOrder.desc)))
        assert "is_starred" not in rendered


# ---------------------------------------------------------------------------
# 接口行为
# ---------------------------------------------------------------------------


def _payload(title: str, *, year: int | None, venue: str | None) -> dict:
    return {
        "source_type": "manual",
        "items": [{"title": title, "year": year, "venue": venue}],
        "visibility": "private",
    }


def _seed(client, headers, rows: list[dict]) -> list[str]:
    ids: list[str] = []
    for row in rows:
        resp = client.post(IMPORT, headers=headers, json=_payload(**row))
        assert resp.status_code == 201, resp.text
        ids.append(resp.json()["created"][0]["id"])
    return ids


class TestListSort:
    def test_year_asc_and_desc(self, client, make_user, bearer):
        user = make_user(email="b32-year@imut.edu.cn")
        headers = bearer(user)
        _seed(
            client,
            headers,
            [
                {"title": "B32 中间年", "year": 2020, "venue": "A"},
                {"title": "B32 最早", "year": 2010, "venue": "B"},
                {"title": "B32 最晚", "year": 2024, "venue": "C"},
            ],
        )

        asc = client.get(f"{LIB}?sort=year&order=asc", headers=headers).json()
        years_asc = [item["year"] for item in asc["items"]]
        assert years_asc == sorted(years_asc), years_asc
        assert years_asc[0] == 2010

        desc = client.get(f"{LIB}?sort=year&order=desc", headers=headers).json()
        years_desc = [item["year"] for item in desc["items"]]
        assert years_desc == sorted(years_desc, reverse=True), years_desc
        assert years_desc[0] == 2024

    def test_title_asc_is_locale_independent_stable(self, client, make_user, bearer):
        """标题排序：只要求「两次请求顺序一致」+「按值有序」，
        不假设中文的排序规则（SQLite 是字节序，PG 看 collation）。"""
        user = make_user(email="b32-title@imut.edu.cn")
        headers = bearer(user)
        _seed(
            client,
            headers,
            [
                {"title": "B32 Alpha", "year": None, "venue": None},
                {"title": "B32 Bravo", "year": None, "venue": None},
                {"title": "B32 Charlie", "year": None, "venue": None},
            ],
        )
        first = client.get(f"{LIB}?sort=title&order=asc", headers=headers).json()
        second = client.get(f"{LIB}?sort=title&order=asc", headers=headers).json()
        assert [i["id"] for i in first["items"]] == [i["id"] for i in second["items"]]
        titles = [item["title"] for item in first["items"]]
        assert titles == sorted(titles)

    def test_null_year_goes_last_both_directions(self, client, make_user, bearer):
        """没有年份的文献**两个方向都排最后**。

        SQLite 把 NULL 当最小值 —— 升序时它本该排最前；这里要求它排最后，
        因为「按年份 ↑」的用户期待是「最早的在上面」，而不是一堆空值在更上面。
        """
        user = make_user(email="b32-null@imut.edu.cn")
        headers = bearer(user)
        _seed(
            client,
            headers,
            [
                {"title": "B32 有年 2015", "year": 2015, "venue": "A"},
                {"title": "B32 无年", "year": None, "venue": "B"},
                {"title": "B32 有年 2022", "year": 2022, "venue": "C"},
            ],
        )

        for order in ("asc", "desc"):
            body = client.get(f"{LIB}?sort=year&order={order}", headers=headers).json()
            years = [item["year"] for item in body["items"]]
            assert years[-1] is None, f"{order}: {years}"
            assert years[:-1] == [y for y in years[:-1] if y is not None]

    def test_pagination_is_stable_with_duplicate_years(self, client, make_user, bearer):
        """**同值行**翻页不重不漏 —— 这是 `id` 次级键存在的全部理由。"""
        user = make_user(email="b32-page@imut.edu.cn")
        headers = bearer(user)
        # 5 篇同年：没有次级键时，第 1 页与第 2 页可能拿到同一篇
        _seed(
            client,
            headers,
            [{"title": f"B32 同年 {i}", "year": 2021, "venue": "X"} for i in range(5)],
        )

        page1 = client.get(f"{LIB}?sort=year&order=desc&page=1&page_size=2", headers=headers).json()
        page2 = client.get(f"{LIB}?sort=year&order=desc&page=2&page_size=2", headers=headers).json()
        page3 = client.get(f"{LIB}?sort=year&order=desc&page=3&page_size=2", headers=headers).json()

        ids = [i["id"] for i in page1["items"] + page2["items"] + page3["items"]]
        assert len(ids) == 5
        assert len(set(ids)) == 5, f"翻页出现重复：{ids}"

    def test_venue_sort(self, client, make_user, bearer):
        user = make_user(email="b32-venue@imut.edu.cn")
        headers = bearer(user)
        _seed(
            client,
            headers,
            [
                {"title": "B32 v1", "year": 2020, "venue": "Zeta"},
                {"title": "B32 v2", "year": 2020, "venue": "Alpha"},
                {"title": "B32 v3", "year": 2020, "venue": "Mike"},
            ],
        )
        body = client.get(f"{LIB}?sort=venue&order=asc", headers=headers).json()
        venues = [item["venue"] for item in body["items"]]
        assert venues == sorted(venues), venues

    def test_created_at_sort(self, client, make_user, bearer):
        user = make_user(email="b32-created@imut.edu.cn")
        headers = bearer(user)
        ids = _seed(
            client,
            headers,
            [{"title": f"B32 入库 {i}", "year": 2020, "venue": "A"} for i in range(3)],
        )
        body = client.get(f"{LIB}?sort=created_at&order=asc", headers=headers).json()
        got = [item["id"] for item in body["items"]]
        assert got == ids, f"入库顺序应与插入顺序一致：{got} vs {ids}"

    def test_invalid_sort_returns_default_not_error(self, client, make_user, bearer):
        """非法排序字段**不报错**：排序是展示偏好，不该让列表打不开。"""
        user = make_user(email="b32-bad@imut.edu.cn")
        headers = bearer(user)
        _seed(client, headers, [{"title": "B32 随便", "year": 2020, "venue": "A"}])

        resp = client.get(f"{LIB}?sort=doi%3B+drop+table+documents", headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["total"] == 1

    def test_star_pinning_only_in_default_order(self, client, db, make_user, bearer):
        """星标只在**默认顺序**里置顶。显式排序必须让位。"""
        user = make_user(email="b32-star@imut.edu.cn")
        headers = bearer(user)
        _seed(
            client,
            headers,
            [
                {"title": "B32 老星标", "year": 2010, "venue": "A"},
                {"title": "B32 新年份", "year": 2024, "venue": "B"},
            ],
        )
        db.expire_all()
        doc = db.scalar(select(Document).where(Document.title == "B32 老星标"))
        assert doc is not None
        doc.is_starred = True
        db.commit()

        # 默认顺序：星标那条第一
        default = client.get(LIB, headers=headers).json()
        assert default["items"][0]["title"] == "B32 老星标"

        # 显式按年份降序：2024 那条第一，星标不再置顶
        by_year = client.get(f"{LIB}?sort=year&order=desc", headers=headers).json()
        assert by_year["items"][0]["year"] == 2024
