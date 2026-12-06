"""文献库列表的关键词检索（B3-10：作者 + 正文）。

## 这个文件为什么单独建

B3-10 之前的检索只覆盖四个元数据字段（标题/摘要/期刊/DOI），而用户记得的
往往是**谁写的**或者**原文里的某句话**。扩了范围之后，真正的风险不是「搜不到」，
而是这四种「搜到了但不对」：

1. **正文命中让同一篇文献出现多行** —— 正文里出现 3 次就 3 行，`total` 也翻倍；
2. **正文命中把别人的私有文献搜出来** —— 分块表有自己的 `owner_id`，
   一旦按块过滤而不是按文献可见性过滤，就会越权；
3. **正文命中不受可见性约束地影响 `total`** —— 分页数与列表长度对不上；
4. **用户输入 `%` / `_` 变成通配符** —— 搜 `100%` 返回全库。

所以这里的断言方向是「结果集恰好是哪些」，不是「至少包含」。
"""

import uuid

from app.models.chunk import DocumentChunk
from app.models.document import Document, DocumentSource, DocumentVisibility

LIB = "/api/v1/library/documents"


def _make_doc(
    db,
    user,
    *,
    title: str,
    authors: list[str] | None = None,
    abstract: str | None = None,
    keywords: list[str] | None = None,
    visibility: str = DocumentVisibility.private.value,
) -> Document:
    """直接建一条文献（不走上传接口：这里要的是「检索」而不是「录入」）。"""
    from app.services.metadata.dedup import list_to_search_text

    authors = authors or []
    keywords = keywords or []
    doc = Document(
        title=title,
        authors=authors,
        authors_text=list_to_search_text(authors),
        keywords=keywords,
        keywords_text=list_to_search_text(keywords),
        abstract=abstract,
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


def _add_chunks(db, user, doc: Document, texts: list[str]) -> None:
    """给文献加正文分块。

    `text_search` 必须是小写副本（见 `models/chunk.py`）—— 这里照做，
    免得测试自己造出不真实的数据、掩盖「查询侧忘了转小写」的问题。
    """
    for index, text in enumerate(texts):
        db.add(
            DocumentChunk(
                document_id=doc.id,
                owner_id=user.id,
                chunk_index=index,
                text=text,
                text_search=text.lower(),
                char_start=index * 100,
                char_end=index * 100 + len(text),
                char_count=len(text),
                source="pdf",
            )
        )
    db.commit()


def _search(client, headers, q: str) -> dict:
    resp = client.get(LIB, headers=headers, params={"q": q})
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestAuthorSearch:
    """作者名（B3-10）。"""

    def test_hits_chinese_author(self, client, db, make_user, bearer):
        user = make_user(email="b310-a@imut.edu.cn")
        headers = bearer(user)
        _make_doc(db, user, title="激光选区熔化孔隙率", authors=["张三", "李四"])
        _make_doc(db, user, title="电弧增材成形", authors=["王五"])

        body = _search(client, headers, "张三")

        assert body["total"] == 1
        assert body["items"][0]["title"] == "激光选区熔化孔隙率"

    def test_hits_english_author_by_surname(self, client, db, make_user, bearer):
        """只给姓也能命中：`authors_text` 是 `|John Smith|`，搜 `Smith` 要能落到中间。"""
        user = make_user(email="b310-b@imut.edu.cn")
        headers = bearer(user)
        _make_doc(db, user, title="LPBF process windows", authors=["John Smith"])

        body = _search(client, headers, "Smith")

        assert body["total"] == 1

    def test_author_search_is_case_insensitive(self, client, db, make_user, bearer):
        user = make_user(email="b310-c@imut.edu.cn")
        headers = bearer(user)
        _make_doc(db, user, title="Melt pool monitoring", authors=["John Smith"])

        assert _search(client, headers, "smith")["total"] == 1
        assert _search(client, headers, "SMITH")["total"] == 1

    def test_author_match_does_not_need_body_chunk(self, client, db, make_user, bearer):
        """只有题录、没有原文的文献，作者也要搜得到。

        这条看着显然，但它是「正文检索接进来之后才会坏」的那一类：
        一旦把作者条件写成「必须 JOIN 到分块」，无原文的文献就全部消失了。
        """
        user = make_user(email="b310-d@imut.edu.cn")
        headers = bearer(user)
        doc = _make_doc(db, user, title="只有题录的一篇", authors=["赵六"])
        assert doc.file_key is None

        assert _search(client, headers, "赵六")["total"] == 1


class TestBodySearch:
    """正文片段（B3-10）。"""

    def test_hits_body_only_match(self, client, db, make_user, bearer):
        """关键词只出现在正文里（标题/摘要/作者都没有）也要命中。"""
        user = make_user(email="b310-e@imut.edu.cn")
        headers = bearer(user)
        doc = _make_doc(db, user, title="增材制造工艺研究")
        _add_chunks(db, user, doc, ["本试验观察到 balling 缺陷在扫描速度 1200 mm/s 时显著增加。"])

        body = _search(client, headers, "balling")

        assert body["total"] == 1
        assert body["items"][0]["id"] == str(doc.id)

    def test_body_hit_returns_one_row_per_document(self, client, db, make_user, bearer):
        """同一短语在多块里出现 → 仍然只有一行、`total` 也只算 1。

        这正是不能用 JOIN 的原因：3 块命中会让列表出现 3 行同样的标题，
        而 `total` 变 3 之后分页也会多出一页。
        """
        user = make_user(email="b310-f@imut.edu.cn")
        headers = bearer(user)
        doc = _make_doc(db, user, title="孔隙率与扫描速度")
        _add_chunks(
            db,
            user,
            doc,
            [
                "孔隙率随扫描速度升高而下降。",
                "孔隙率的测量采用阿基米德法。",
                "孔隙率控制在 0.8% 以下。",
            ],
        )

        body = _search(client, headers, "孔隙率")

        assert body["total"] == 1
        assert len(body["items"]) == 1

    def test_body_search_case_insensitive(self, client, db, make_user, bearer):
        """正文以 LPBF 存、以小写 lpbf 搜（`text_search` 是小写副本）。"""
        user = make_user(email="b310-g@imut.edu.cn")
        headers = bearer(user)
        doc = _make_doc(db, user, title="工艺窗口")
        _add_chunks(db, user, doc, ["LPBF samples were polished before imaging."])

        assert _search(client, headers, "lpbf")["total"] == 1
        assert _search(client, headers, "LPBF")["total"] == 1

    def test_other_users_private_body_not_searchable(self, client, db, make_user, bearer):
        """别人私有文献的正文不能被我搜出来。

        分块表有自己的 `owner_id`，但过滤口径必须是**文献可见性**
        （`visible_condition`）—— 只按块归属过滤会在「文献转公开、
        块还是原 owner」时漏掉。
        """
        owner = make_user(email="b310-owner@imut.edu.cn")
        other = make_user(email="b310-other@imut.edu.cn")

        secret = _make_doc(
            db, owner, title="别人的未公开稿", visibility=DocumentVisibility.private.value
        )
        _add_chunks(db, owner, secret, ["这里写着 confidential 的实验条件。"])

        mine = _make_doc(db, other, title="我自己的稿")
        _add_chunks(db, other, mine, ["这里也有 confidential 的字样。"])

        body = _search(client, bearer(other), "confidential")

        assert body["total"] == 1
        assert body["items"][0]["id"] == str(mine.id)

    def test_team_visible_body_is_searchable(self, client, db, make_user, bearer):
        """团队可见的他人文献：正文命中应能看到（可见性口径与列表一致）。"""
        owner = make_user(email="b310-team-owner@imut.edu.cn")
        other = make_user(email="b310-team-other@imut.edu.cn")

        shared = _make_doc(
            db, owner, title="组内共享的实验记录", visibility=DocumentVisibility.team.value
        )
        _add_chunks(db, owner, shared, ["冷却速率对枝晶间距的影响。"])

        body = _search(client, bearer(other), "枝晶间距")

        assert body["total"] == 1
        assert body["items"][0]["id"] == str(shared.id)


class TestKeywordAndEscaping:
    """原作者关键词 + 通配符转义。"""

    def test_hits_author_keyword(self, client, db, make_user, bearer):
        """文献自带的关键词（不是用户标签）也要能搜到。"""
        user = make_user(email="b310-h@imut.edu.cn")
        headers = bearer(user)
        _make_doc(db, user, title="某篇论文", keywords=["选区激光熔化", "缺陷控制"])

        assert _search(client, headers, "缺陷控制")["total"] == 1

    def test_percent_sign_is_literal(self, client, db, make_user, bearer):
        """搜 `100%` 只命中真的含 `100%` 的那篇，不能变成「包含 100 的任意串」。

        干扰项是**含 `100` 但不含 `%`** 的那篇：不转义时 `%100%%` 会把它一起捞回来。
        （只放一篇「完全无关」的文献是测不出来的 —— 那种文档没有 `100`，
        通配符再宽也匹配不到，断言会假通过。）
        """
        user = make_user(email="b310-i@imut.edu.cn")
        headers = bearer(user)
        hit = _make_doc(db, user, title="致密度达到 100% 的工艺")
        _make_doc(db, user, title="100 小时的老化试验")
        _add_chunks(db, user, hit, ["致密度达到 100% 。"])

        body = _search(client, headers, "100%")

        assert body["total"] == 1
        assert body["items"][0]["id"] == str(hit.id)

    def test_percent_alone_does_not_return_everything(self, client, db, make_user, bearer):
        """只输入一个 `%`：要么命中真的含百分号的文献，要么 0 条 —— 不能是全库。"""
        user = make_user(email="b310-i2@imut.edu.cn")
        headers = bearer(user)
        hit = _make_doc(db, user, title="致密度达到 100% 的工艺")
        _make_doc(db, user, title="没有百分号的一篇")
        _make_doc(db, user, title="也没有百分号的一篇")

        body = _search(client, headers, "%")

        assert body["total"] == 1
        assert body["items"][0]["id"] == str(hit.id)

    def test_underscore_is_literal(self, client, db, make_user, bearer):
        """`_` 在 LIKE 里是「任意单字符」，转义后必须按字面匹配。"""
        user = make_user(email="b310-j@imut.edu.cn")
        headers = bearer(user)
        hit = _make_doc(db, user, title="变量 a_b 的含义")
        _make_doc(db, user, title="变量 axb 的含义")

        body = _search(client, headers, "a_b")

        assert body["total"] == 1
        assert body["items"][0]["id"] == str(hit.id)

    def test_blank_keyword_does_not_filter(self, client, db, make_user, bearer):
        """`q="  "` 等于没搜 —— 返回全部，而不是「搜一个空格」。"""
        user = make_user(email="b310-k@imut.edu.cn")
        headers = bearer(user)
        _make_doc(db, user, title="第一篇")
        _make_doc(db, user, title="第二篇")

        assert _search(client, headers, "   ")["total"] == 2

    def test_no_match_returns_empty(self, client, db, make_user, bearer):
        user = make_user(email="b310-l@imut.edu.cn")
        headers = bearer(user)
        _make_doc(db, user, title="第一篇")

        body = _search(client, headers, "完全不存在的词")

        assert body["total"] == 0
        assert body["items"] == []


class TestPaginationWithBodyHits:
    """正文命中与分页/排序的配合。"""

    def test_total_matches_rows_across_pages(self, client, db, make_user, bearer):
        """3 篇各含 2 块命中 → `total=3`，两页加起来正好 3 条。"""
        user = make_user(email="b310-m@imut.edu.cn")
        headers = bearer(user)
        for index in range(3):
            doc = _make_doc(db, user, title=f"第 {index} 篇")
            _add_chunks(db, user, doc, [f"第 {index} 篇提到 dendrite。", f"再次提到 dendrite。"])
        _make_doc(db, user, title="无关的一篇")

        first = client.get(LIB, headers=headers, params={"q": "dendrite", "page_size": 2}).json()
        second = client.get(
            LIB, headers=headers, params={"q": "dendrite", "page": 2, "page_size": 2}
        ).json()

        assert first["total"] == second["total"] == 3
        assert len(first["items"]) == 2
        assert len(second["items"]) == 1
        ids = [item["id"] for item in first["items"] + second["items"]]
        assert len(set(ids)) == 3

    def test_body_hits_respect_sort(self, client, db, make_user, bearer):
        """正文命中的结果也要按 `sort` 排（顺序由 SQL 决定，不能因为 EXISTS 而乱）。"""
        user = make_user(email="b310-n@imut.edu.cn")
        headers = bearer(user)
        for year, title in [(2021, "较早的一篇"), (2024, "较新的一篇")]:
            doc = _make_doc(db, user, title=title)
            doc.year = year
            db.commit()
            _add_chunks(db, user, doc, ["都提到了 porosity。"])

        body = client.get(
            LIB, headers=headers, params={"q": "porosity", "sort": "year", "order": "desc"}
        ).json()

        assert [item["year"] for item in body["items"]] == [2024, 2021]
