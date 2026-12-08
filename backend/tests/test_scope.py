"""范围过滤的公共层（B3-27，2026-12-08）。

## 这个文件守的是什么

B3-27 之前，「一篇文献在不在范围内」有 5 份独立实现（qa 1 份 + rag 3 份 +
历史遗留的 `_resolve_scope_documents`），可见性 / 标签 / 年份三条是**逐字重复**的。

重复本身不会报错，危险在改的时候：改「范围等于什么」要同时改 4 个地方，
漏一处就静默错 —— 删掉的文献又出现在检索结果里，而症状不在出错的函数里。
所以这里的用例不只是测「过滤对不对」，更测 **「三处还是不是同一份」**。

## 怎么测「同一份」

比对 `qa._scope_conditions` 与 `scope.scope_conditions` 编译出的 WHERE 子句
（`str(select(...).where(*conds).compile(dialect=sqlite))`）。

为什么不用「查出来的 id 集合相同」：那样只能证明**这批数据上**结果一致，
换个数据分布就可能是巧合。比 SQL 是结构等价 —— 一旦有人把某处改回手写，
SQL 立刻不同，用例失败，而且失败信息直接看得出哪一条条件多/少了。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import sqlite

from app.models.document import Document
from app.models.user import User, UserRole
from app.services import qa, rag, scope
from app.services.library import visible_condition


def _where_sql(conditions: list) -> str:
    """把条件列表编译成 SQL 的 WHERE 部分，值内联（人读用）。"""
    stmt = select(Document.id).where(*conditions)
    sql = str(stmt.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))
    return sql.split("WHERE", 1)[-1].strip()


def _where_sql_params(conditions: list) -> str:
    """同上，但**值用 `?` 占位**（与真正发到驱动的 SQL 同形）。

    ## 为什么需要两个版本

    事件监听捕获到的是**参数化**语句（`LIKE ?`），而 `literal_binds`
    编译出的是内联值（`LIKE '%|增材制造|%'`）。直接比较永远不等 ——
    我第一版就是这么失败的，看起来像「条件不一致」，实际只是编译方式不同。
    """
    stmt = select(Document.id).where(*conditions)
    # `render_postcompile=True` 让 `in_([...])` 展开成 `IN (?, ?)`。
    # 不加它编译成 `IN (__[POSTCOMPILE_visibility_1])`，而事件捕获到的是展开后的
    # `IN (?, ?)` —— 两边看起来「条件不同」，实际只是渲染阶段不同。
    sql = str(
        stmt.compile(
            dialect=sqlite.dialect(), compile_kwargs={"render_postcompile": True}
        )
    )
    return sql.split("WHERE", 1)[-1].strip()


def _where_of(full_sql: str) -> str:
    """从完整 SQL 里截出 WHERE 片段（到 ORDER BY / LIMIT / GROUP BY 为止）。"""
    import re

    match = re.search(
        r"\bWHERE\b(.*?)(?:\bORDER BY\b|\bLIMIT\b|\bGROUP BY\b|$)", full_sql, re.S
    )
    return match.group(1).strip() if match else ""


# ---------------------------------------------------------------------------
# 一、四个维度各自生效
# ---------------------------------------------------------------------------


def test_empty_scope_only_visibility(db, make_user):
    """不传任何参数时，只有可见性条件 —— 不多加 `year IS NULL` 之类的假过滤。"""
    user = make_user()
    conditions = scope.scope_conditions(user)
    assert len(conditions) == 1
    assert _where_sql(conditions) == _where_sql([visible_condition(user)])


def test_tag_filter_uses_shared_pattern(db, make_user):
    """标签走 `tag_search_pattern`，与文献库列表同一套归一化。

    不用 LIKE 裸拼：`tags_text` 用逗号分隔，裸 `LIKE '%a%'` 会命中 `ab`。
    """
    user = make_user()
    conditions = scope.scope_conditions(user, tag="增材制造")
    sql = _where_sql(conditions)
    assert "tags_text LIKE" in sql
    # `tag_search_pattern` 的关键作用是加两侧分隔符，防止子串误命中
    assert "增材制造" in sql


def test_year_filter(db, make_user):
    user = make_user()
    sql = _where_sql(scope.scope_conditions(user, year=2024))
    assert "documents.year = 2024" in sql


def test_year_zero_still_filters(db, make_user):
    """`year=0` 会真的加条件（用 `is not None` 而非真值判断）。

    这一条锁住一个容易「顺手简化」的点：把 `is not None` 改成 `if year`
    会让 `year=0` 静默退化成「不过滤」。虽然库里没有 year=0 的文献，
    但「传了参数却没生效」是比「查出空」更难发现的行为。
    """
    user = make_user()
    sql = _where_sql(scope.scope_conditions(user, year=0))
    assert "documents.year = 0" in sql


def test_project_filter(db, make_user):
    user = make_user()
    project_id = uuid.uuid4()
    sql = _where_sql(scope.scope_conditions(user, project_id=project_id))
    assert "documents.project_id" in sql


def test_all_dimensions_combine(db, make_user):
    """四维同时给时是 AND 叠加，不是互相覆盖。"""
    user = make_user()
    conditions = scope.scope_conditions(
        user, tag="标签", year=2024, project_id=uuid.uuid4()
    )
    # 可见性本身是一个 AND 组合，所以总数不是 4 —— 这里只断言「三个维度都在」
    sql = _where_sql(conditions)
    assert "tags_text LIKE" in sql
    assert "documents.year = 2024" in sql
    assert "documents.project_id" in sql


# ---------------------------------------------------------------------------
# 二、qa 与 scope 是同一份（结构等价）
# ---------------------------------------------------------------------------


def test_qa_delegates_to_shared_scope(db, make_user):
    """`qa._scope_conditions` 给 tag/year 时，SQL 与公共函数逐字相同。

    这是 B3-27 的核心断言：qa 侧不再是手写的一份。
    """
    user = make_user()
    qa_conds = qa._scope_conditions({"tag": "增材制造", "year": 2024}, actor=user)
    shared_conds = scope.scope_conditions(user, tag="增材制造", year=2024)
    assert _where_sql(qa_conds) == _where_sql(shared_conds)


def test_qa_empty_scope_matches_visibility(db, make_user):
    """空 scope（`{"doc_ids": []}`，即 `create_session` 的默认值）只加可见性。"""
    user = make_user()
    qa_conds = qa._scope_conditions({"doc_ids": []}, actor=user)
    assert _where_sql(qa_conds) == _where_sql(scope.scope_conditions(user))


@pytest.mark.parametrize("bad_year", ["", None, 0])
def test_qa_blank_year_is_ignored(db, make_user, bad_year):
    """`""` / `None` / `0` 都当「没设年份」。

    `scope` 是存进 JSON 的，`""` 是真实可能出现的手改值；
    直接 `int("")` 会抛 ValueError 兜成 500。qa 的真值判断挡住了它，
    且转换后的 `None` 不会让公共函数多一个 `year IS NULL` 条件。
    """
    user = make_user()
    qa_conds = qa._scope_conditions({"year": bad_year}, actor=user)
    assert _where_sql(qa_conds) == _where_sql(scope.scope_conditions(user))


def test_qa_invalid_doc_id_is_400(db, make_user):
    """非法 doc_id 必须是 400，不能是 500（既有契约）。"""
    user = make_user()
    from app.core.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        qa._scope_conditions({"doc_ids": ["not-a-uuid"]}, actor=user)
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "INVALID_DOC_ID"


def test_qa_invalid_project_id_is_400(db, make_user):
    user = make_user()
    from app.core.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        qa._scope_conditions({"project_id": "not-a-uuid"}, actor=user)
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "INVALID_PROJECT_ID"


# ---------------------------------------------------------------------------
# 三、rag 的两条选文路径也是同一份
# ---------------------------------------------------------------------------


def _make_doc(db, owner: User, *, title: str, tags: str = "", year: int | None = None,
              visibility: str = "private", abstract: str = "") -> Document:
    """最小可用的 Document。

    `dedup_key` / `title_key` 是 NOT NULL，必须给。
    `abstract` 只在走「按主题选文」的用例里需要 —— 那条路径靠摘要分词建块，
    没有正文就等于不存在（`rag.ensure_chunks` 只切有内容的字段）。

    `tags_text` **必须走 `tags_to_text`** 而不是手写字符串：
    它的格式是 `|tag1|tag2|`（管道分隔 + 全小写），
    而 `tag_search_pattern(tag)` 返回 `%|tag|%` —— 手写成 `"增材制造"`
    永远匹配不上，表现为「按标签筛出 0 篇」而看不出哪里错（我第一版就踩了）。
    """
    from app.services.metadata.dedup import tags_to_text

    doc = Document(
        title=title,
        authors=[],
        authors_text="",
        keywords=[],
        keywords_text="",
        owner_id=owner.id,
        visibility=visibility,
        tags_text=tags_to_text(tags.split(",") if tags else []),
        tags=tags.split(",") if tags else [],
        year=year,
        abstract=abstract,
        source_type="manual",
        dedup_key=f"k-{uuid.uuid4()}",
        title_key=f"t-{uuid.uuid4()}",
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def _capture_sql(db, fn) -> list[str]:
    """执行 fn，返回期间真正发到数据库的 SQL 列表。

    用事件监听而不是 mock `db.execute`：后者只能拿到 SQLAlchemy 的语句对象，
    还要自己编译；而「有没有 LIMIT」在**编译后的字符串**上最直观。
    """
    from sqlalchemy import event

    engine = db.get_bind()
    seen: list[str] = []

    def _before(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", _before)
    return seen


def test_rag_topic_candidate_query_uses_same_conditions(db, make_user):
    """`_select_documents_by_topic` 的候选查询，WHERE 与公共函数逐字相同。

    这条替代了「返回的文献集合相同」——后者只能证明**这批数据上**一致，
    换个数据分布就可能是巧合。比 SQL 是结构等价：一旦有人把某处改回手写，
    这条立刻失败，且失败信息直接看得出哪一条条件多/少了。
    """
    user = make_user()
    project = uuid.uuid4()
    expected = _where_sql_params(scope.scope_conditions(user, tag="增材制造", year=2024))

    captured: list[str] = []

    def _run():
        captured.extend(
            _capture_sql(
                db,
                lambda: rag._select_documents_by_topic(
                    db, user=user, topic="增材制造", tag="增材制造", year=2024, limit=2
                ),
            )
        )

    _run()
    # 候选查询的特征：查 documents 表 + 带 tags_text 条件
    candidates = [q for q in captured if "FROM documents" in q and "tags_text LIKE" in q]
    assert candidates, f"没抓到候选查询，实际执行了：{captured}"
    actual = _where_of(candidates[0])
    assert actual == expected, f"候选查询的 WHERE 与公共函数不一致\n期望: {expected}\n实际: {actual}"


def test_rag_topic_candidates_are_not_truncated(db, make_user):
    """候选集**不截断** —— 这是 D0 的实测结论，不是风格偏好。

    方案表附录 D0：任意上限会让 Hit@8 从 88% 掉到 0%
    （时间倒序截断会把好文献挡在候选之外，之后怎么检索都找不到）。
    所以 `_select_documents_by_topic` 的 `select(Document)` 不带 `LIMIT`，
    只在最后 `[:limit]` 截返回。

    断言方式：抓真实 SQL，确认候选查询里没有 `LIMIT`。
    （`limit=2` 仍会出现在后面的分块检索里 —— 那是另一条语句，不算违规。）
    """
    user = make_user()
    body = "激光选区熔化增材制造过程中的孔隙缺陷在线监测方法研究"
    for i in range(8):
        _make_doc(db, user, title=f"增材-{i}", tags="增材制造", year=2024, abstract=body)

    captured: list[str] = []
    captured.extend(
        _capture_sql(
            db,
            lambda: rag._select_documents_by_topic(
                db, user=user, topic="增材制造", tag="增材制造", year=None, limit=2
            ),
        )
    )
    candidates = [q for q in captured if "FROM documents" in q and "tags_text LIKE" in q]
    assert candidates, f"没抓到候选查询：{captured}"
    assert "LIMIT" not in candidates[0].upper()


def test_rag_select_documents_respects_limit(db, make_user):
    """`select_documents` 的「无主题」回退路径**有** limit（与上面相反，别搞混）。

    两条路径的差别是刻意的：
      · `_select_documents_by_topic` 的候选要全量（否则召回崩）
      · `select_documents` 的时间倒序回退只取前 N 篇（它本来就是「挑 N 篇来生成」）
    """
    user = make_user()
    for i in range(8):
        _make_doc(db, user, title=f"增材-{i}", tags="增材制造", year=2024)

    docs = rag.select_documents(db, user=user, tag="增材制造", limit=3)
    assert len(docs) == 3


# ---------------------------------------------------------------------------
# 四、可见性仍然生效（防止抽公共层时把它丢了）
# ---------------------------------------------------------------------------


def test_private_documents_hidden_from_others(db, make_user):
    """别人的私有文献不可见 —— 抽公共层最容易丢的就是这一条。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn")
    _make_doc(db, owner, title="私有", visibility="private")
    _make_doc(db, owner, title="团队", visibility="team")

    other_docs = rag.select_documents(db, user=other, limit=50)
    titles = {d.title for d in other_docs}
    assert "私有" not in titles
    assert "团队" in titles  # team 对已审核会员可见


def test_guest_sees_only_public(db, make_user):
    guest = make_user(email="guest@imut.edu.cn", role=UserRole.guest)
    member = make_user(email="member2@imut.edu.cn")
    _make_doc(db, member, title="团队", visibility="team")
    _make_doc(db, member, title="公开", visibility="public")

    titles = {d.title for d in rag.select_documents(db, user=guest, limit=50)}
    assert titles == {"公开"}
