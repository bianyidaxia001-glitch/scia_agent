"""检索框自动补全（B3-11）。

## 判据（计划表原文）

「只搜 `title` + `authors_text`；返回 `{id,title,year}`；输入 2 字返回 ≤8 条，P95 < 200ms」

## 这里真正在防的四件事

1. **补全把别人的私有文献列出来** —— 下拉是最容易被忽略的越权面：
   用户根本没点进去，数据已经出现在他屏幕上了；
2. **同一篇在候选里出现两次** —— 前缀段与子串段是两条查询，
   不排除已命中的 id 就会出现「同一篇占两个位置」，等于候选从 8 条降到 7 条；
3. **删除的文献还在候选里** —— 点进去 404；
4. **`%` / `_` 当通配符** —— 搜 `100%` 时前缀段变成「以任意内容开头」。
"""

import uuid

from app.models.document import Document, DocumentSource, DocumentVisibility

SUGGEST = "/api/v1/library/suggest"


def _doc(
    db,
    user,
    *,
    title: str,
    authors: list[str] | None = None,
    year: int | None = 2024,
    visibility: str = DocumentVisibility.private.value,
    deleted: bool = False,
) -> Document:
    from app.services.metadata.dedup import list_to_search_text

    authors = authors or []
    doc = Document(
        title=title,
        authors=authors,
        authors_text=list_to_search_text(authors),
        keywords=[],
        keywords_text="",
        year=year,
        owner_id=user.id,
        source_type=DocumentSource.manual.value,
        visibility=visibility,
        dedup_key=f"k-{uuid.uuid4()}",
        title_key=f"t-{uuid.uuid4()}",
        tags=[],
    )
    if deleted:
        # `utcnow` 只有 `models/user.py` 里有（全项目的模型共用它）
        from app.models.user import utcnow

        doc.deleted_at = utcnow()
    db.add(doc)
    db.commit()
    return doc


def _suggest(client, headers, q: str, limit: int | None = None) -> list[dict]:
    params = {"q": q}
    if limit is not None:
        params["limit"] = limit
    resp = client.get(SUGGEST, headers=headers, params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


class TestShape:
    def test_returns_only_three_fields(self, client, db, make_user, bearer):
        """`{id, title, year}` —— 多带字段会让下拉里塞摘要、少显示候选。"""
        user = make_user(email="b311-a@imut.edu.cn")
        _doc(db, user, title="激光选区熔化工艺", year=2024)

        items = _suggest(client, bearer(user), "激光")

        assert items and set(items[0]) == {"id", "title", "year"}

    def test_short_query_returns_empty_without_error(self, client, db, make_user, bearer):
        """1 个字回空表、不是 422：前端敲第一个字就会问一次，报错只会刷满控制台。"""
        user = make_user(email="b311-b@imut.edu.cn")
        _doc(db, user, title="激光选区熔化工艺")

        assert _suggest(client, bearer(user), "激") == []
        assert _suggest(client, bearer(user), "  ") == []

    def test_limit_honoured_and_capped(self, client, db, make_user, bearer):
        user = make_user(email="b311-c@imut.edu.cn")
        for index in range(12):
            _doc(db, user, title=f"激光选区熔化研究 {index}")

        assert len(_suggest(client, bearer(user), "激光")) == 8
        assert len(_suggest(client, bearer(user), "激光", limit=3)) == 3

    def test_limit_out_of_range_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b311-d@imut.edu.cn")

        assert client.get(SUGGEST, headers=bearer(user), params={"q": "激光", "limit": 0}).status_code == 422


class TestRanking:
    def test_prefix_ranks_before_substring(self, client, db, make_user, bearer):
        """打「激光」时，「激光选区熔化」要排在「某某…激光…」前面。

        这两条命中形态不同：前者能用索引、后者不能。顺序错了用户会以为
        「最像的那篇排到后面去了」。
        """
        user = make_user(email="b311-e@imut.edu.cn")
        _doc(db, user, title="增材制造中的激光熔池监测", year=2025)
        _doc(db, user, title="激光选区熔化工艺参数", year=2020)

        items = _suggest(client, bearer(user), "激光")

        assert [item["title"] for item in items] == [
            "激光选区熔化工艺参数",
            "增材制造中的激光熔池监测",
        ]

    def test_substring_still_matches(self, client, db, make_user, bearer):
        """关键词在标题中段也要补出来（中文标题里这很常见）。"""
        user = make_user(email="b311-f@imut.edu.cn")
        _doc(db, user, title="激光选区熔化致密度研究")

        items = _suggest(client, bearer(user), "选区熔化")

        assert len(items) == 1
        assert items[0]["title"] == "激光选区熔化致密度研究"

    def test_matches_author(self, client, db, make_user, bearer):
        user = make_user(email="b311-g@imut.edu.cn")
        _doc(db, user, title="某篇论文", authors=["张三", "李四"])

        items = _suggest(client, bearer(user), "张三")

        assert len(items) == 1
        assert items[0]["title"] == "某篇论文"

    def test_matches_author_surname_middle(self, client, db, make_user, bearer):
        """`authors_text` 是 `|John Smith|`，搜 `Smith` 要能落到中间。"""
        user = make_user(email="b311-h@imut.edu.cn")
        _doc(db, user, title="LPBF process windows", authors=["John Smith"])

        assert len(_suggest(client, bearer(user), "Smith")) == 1

    def test_no_duplicate_when_title_and_author_both_match(self, client, db, make_user, bearer):
        """标题与作者都含关键词时，只能出现一次。

        前缀段用排除表那一招：不排除的话两条查询各返回同一篇，
        候选从 8 条掉到 7 条 —— 用户只会觉得「补全漏了一篇」。
        """
        user = make_user(email="b311-i@imut.edu.cn")
        _doc(db, user, title="王五的激光研究", authors=["王五"])

        items = _suggest(client, bearer(user), "王五")

        assert len(items) == 1
        assert items[0]["title"] == "王五的激光研究"

    def test_newer_year_first(self, client, db, make_user, bearer):
        user = make_user(email="b311-j@imut.edu.cn")
        _doc(db, user, title="激光研究 2019", year=2019)
        _doc(db, user, title="激光研究 2025", year=2025)

        items = _suggest(client, bearer(user), "激光")

        assert [item["year"] for item in items] == [2025, 2019]

    def test_null_year_sorted_last(self, client, db, make_user, bearer):
        """没有年份的排最后：补全列表里第一屏要放最可能有用的。"""
        user = make_user(email="b311-k@imut.edu.cn")
        _doc(db, user, title="激光研究（无年份）", year=None)
        _doc(db, user, title="激光研究 2021", year=2021)

        items = _suggest(client, bearer(user), "激光")

        assert items[0]["year"] == 2021
        assert items[-1]["year"] is None


class TestVisibility:
    def test_other_private_not_suggested(self, client, db, make_user, bearer):
        """下拉框也是越权面：用户没点进去，标题已经出现在他屏幕上了。"""
        owner = make_user(email="b311-owner@imut.edu.cn")
        other = make_user(email="b311-other@imut.edu.cn")
        _doc(db, owner, title="别人的私有激光研究")

        assert _suggest(client, bearer(other), "激光") == []

    def test_team_visible_is_suggested(self, client, db, make_user, bearer):
        owner = make_user(email="b311-team-owner@imut.edu.cn")
        other = make_user(email="b311-team-other@imut.edu.cn")
        _doc(db, owner, title="团队可见的激光研究", visibility=DocumentVisibility.team.value)

        assert len(_suggest(client, bearer(other), "激光")) == 1

    def test_deleted_not_suggested(self, client, db, make_user, bearer):
        """已删除的文献不能出现在候选里 —— 点进去就是 404。"""
        user = make_user(email="b311-l@imut.edu.cn")
        _doc(db, user, title="已删除的激光研究", deleted=True)
        _doc(db, user, title="还在的激光研究")

        items = _suggest(client, bearer(user), "激光")

        assert [item["title"] for item in items] == ["还在的激光研究"]


class TestEscaping:
    def test_percent_is_literal_in_prefix(self, client, db, make_user, bearer):
        """前缀段最危险：不转义时 `100%` 变成「以任意内容开头」= 全库。"""
        user = make_user(email="b311-m@imut.edu.cn")
        hit = _doc(db, user, title="致密度 100% 的工艺")
        _doc(db, user, title="100 小时的老化试验")

        items = _suggest(client, bearer(user), "100%")

        assert [item["id"] for item in items] == [str(hit.id)]

    def test_underscore_is_literal(self, client, db, make_user, bearer):
        user = make_user(email="b311-n@imut.edu.cn")
        hit = _doc(db, user, title="变量 a_b 的含义")
        _doc(db, user, title="变量 axb 的含义")

        items = _suggest(client, bearer(user), "a_b")

        assert [item["id"] for item in items] == [str(hit.id)]
