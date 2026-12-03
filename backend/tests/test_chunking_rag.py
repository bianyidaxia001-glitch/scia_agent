"""分块与片段检索的单元测试（FR2.3 全文检索基础 / FR2.5 引用锚点）。"""

from sqlalchemy import select

from app.models.chunk import DocumentChunk
from app.models.user import UserRole
from app.services import chunking, rag

LONG_TEXT = "\n\n".join(
    f"第{i}段：这是用于分块测试的段落，讨论激光选区熔化中的扫描速度、激光功率与熔池形貌关系，"
    f"并给出该条件下致密度与孔隙率的实测结果与初步解释。"
    for i in range(1, 21)
)


# --------------------------------------------------------------------------------------
# 文本归一化与切分
# --------------------------------------------------------------------------------------


def test_normalize_text_collapses_whitespace_but_keeps_paragraphs() -> None:
    """归一化：压缩空格与多余空行，保留段落分隔。"""
    assert chunking.normalize_text("A   B\r\n\r\n\r\nC\u3000D") == "A B\n\nC D"


def test_split_text_offsets_point_back_to_source() -> None:
    """每个块的字符区间必须能在原文中精确取回对应文本（引用可溯源的前提）。"""
    drafts = chunking.split_text(LONG_TEXT, size=120, overlap=20)

    assert len(drafts) > 1
    for expected_index, draft in enumerate(drafts):
        assert draft.index == expected_index
        assert LONG_TEXT[draft.char_start : draft.char_end] == draft.text
        assert draft.char_end > draft.char_start


def test_split_text_respects_size_with_overlap() -> None:
    """块长度不超过上限，且相邻块存在重叠（避免跨块语义被截断）。"""
    size, overlap = 150, 30
    drafts = chunking.split_text(LONG_TEXT, size=size, overlap=overlap)

    for draft in drafts:
        assert len(draft.text) <= size

    for previous, current in zip(drafts, drafts[1:], strict=False):
        overlap_text = LONG_TEXT[current.char_start : previous.char_end]
        assert len(overlap_text) > 0
        assert len(overlap_text) <= overlap + 1


def test_split_text_handles_long_paragraph_without_punctuation() -> None:
    """没有标点的超长串也能被硬切，不会产出超限块。"""
    drafts = chunking.split_text("A" * 500, size=100, overlap=10)

    assert drafts
    assert all(len(draft.text) <= 100 for draft in drafts)


def test_split_text_drops_tiny_noise_chunks() -> None:
    """过短的噪声块（如页眉数字）被丢弃。"""
    assert chunking.split_text("123\n\n45\n\n6789") == []


def test_split_text_empty_input() -> None:
    """空文本不产出任何块。"""
    assert chunking.split_text("   \n\n  ") == []


# --------------------------------------------------------------------------------------
# 分块落库
# --------------------------------------------------------------------------------------


def test_build_chunks_from_metadata_when_no_file(db, make_user, make_document) -> None:
    """无原文时退化为「元数据 + 摘要」分块，并如实标注来源为 metadata。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)

    count = chunking.build_chunks(db, document)

    assert count >= 1
    chunks = chunking.list_chunks(db, document.id)
    assert len(chunks) == count
    assert all(chunk.source == "metadata" for chunk in chunks)
    assert all(chunk.owner_id == user.id for chunk in chunks)
    assert all(chunk.text_search == chunk.text.lower() for chunk in chunks)
    # 标题与摘要都在分块文本中，保证检索能命中
    assert "激光选区熔化" in chunks[0].text


def test_build_chunks_is_idempotent(db, make_user, make_document) -> None:
    """重复建块是「重建」语义：先删后建，不会产生重复块（唯一索引保障）。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)

    first = chunking.build_chunks(db, document)
    second = chunking.build_chunks(db, document)

    assert first == second == chunking.chunk_count(db, document.id)
    assert len(db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == document.id)).all()) == second


def test_rebuild_survives_foreign_key_from_extracted_rows(db, make_user, make_document) -> None:
    """有工艺参数/缺陷标注挂在这些块上时，重建分块不能撞外键约束。

    ## 复现的真实故障

    `process_parameters.chunk_id` 与 `defect_annotations.chunk_id` 都有外键指向
    `document_chunks.id`。重建分块要先删旧块，于是撞
    `IntegrityError: FOREIGN KEY constraint failed` —— 症状是「材料方向那 10 篇
    有抽取结果的文献点重建分块永远失败，其它文献正常」。
    `scripts/rebuild_pdf_chunks.py` 就是这样被打断的。

    ## 断言什么

    1. 重建不抛异常，块数正常；
    2. 抽取结果**不被删**（它的定位锚点是 document_id + char_start/char_end）；
    3. 失效的 chunk_id 被置空，不留悬空外键。
    """
    from app.models.domain import DefectAnnotation, ProcessParameter

    user = make_user(email="rebuild@imut.edu.cn")
    document = make_document(owner=user)
    chunking.build_chunks(db, document, text=LONG_TEXT)

    first_chunk = chunking.list_chunks(db, document.id)[0]
    parameter = ProcessParameter(
        document_id=document.id,
        chunk_id=first_chunk.id,
        owner_id=user.id,
        canonical="激光功率",
        raw_term="激光功率",
        unit="W",
        value_min=200.0,
        value_max=300.0,
        is_range=True,
        confidence=0.9,
        char_start=0,
        char_end=10,
        sentence="激光功率为 200~300 W。",
    )
    defect = DefectAnnotation(
        document_id=document.id,
        chunk_id=first_chunk.id,
        canonical="气孔",
        raw_term="气孔",
        confidence=0.8,
        char_start=0,
        char_end=10,
    )
    db.add_all([parameter, defect])
    db.commit()
    parameter_id, defect_id = parameter.id, defect.id

    count = chunking.build_chunks(db, document, text=LONG_TEXT + "\n\n补充一段用于重建的文本。")

    assert count >= 1
    db.expire_all()
    assert db.get(ProcessParameter, parameter_id) is not None, "抽取结果不能因重建被删"
    assert db.get(DefectAnnotation, defect_id) is not None
    assert db.get(ProcessParameter, parameter_id).chunk_id is None, "失效的 chunk_id 必须置空"
    assert db.get(DefectAnnotation, defect_id).chunk_id is None


def test_build_chunks_with_explicit_text(db, make_user, make_document) -> None:
    """允许显式传入文本（例如从 PDF 抽取的全文），来源记为 manual。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)

    count = chunking.build_chunks(db, document, text=LONG_TEXT)

    assert count > 1
    drafts = chunking.split_text(LONG_TEXT)
    assert count == len(drafts)
    assert chunking.list_chunks(db, document.id)[0].source == "manual"


# --------------------------------------------------------------------------------------
# 分词与片段检索
# --------------------------------------------------------------------------------------


def test_tokenize_mixes_latin_words_and_cjk_bigrams() -> None:
    """分词：英文单词 + 中文双字组合；去重；丢弃过短词。"""
    terms = rag.tokenize("LPBF 激光选区熔化 laser")

    assert "lpbf" in terms
    assert "laser" in terms
    assert "激光" in terms
    assert "光选" in terms
    assert len(terms) == len(set(terms))


def test_search_chunks_returns_traceable_hits(db, make_user, make_document) -> None:
    """检索命中必须带字符区间与稳定的引用键（引用可定位回原文）。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)
    chunking.build_chunks(db, document)

    hits = rag.search_chunks(db, user=user, query="扫描速度 致密度", limit=5)

    assert hits
    top = hits[0]
    assert top.document.id == document.id
    assert top.score > 0
    assert top.matched_terms
    assert top.citation_key == f"{document.id}#{top.chunk.chunk_index}"
    assert top.chunk.char_start >= 0 and top.chunk.char_end > top.chunk.char_start
    assert any(term in top.snippet for term in top.matched_terms)


def test_search_chunks_ranks_title_match_higher(db, make_user, make_document) -> None:
    """标题命中的片段应排在仅正文命中的片段之前。"""
    user = make_user(email="member@imut.edu.cn")
    primary = make_document(owner=user, title="激光选区熔化致密度研究")
    secondary = make_document(owner=user, title="无关标题", abstract="本文讨论激光选区熔化相关工艺。")
    chunking.build_chunks(db, primary)
    chunking.build_chunks(db, secondary)

    hits = rag.search_chunks(db, user=user, query="激光选区熔化", limit=5)

    assert hits[0].document.id == primary.id


def test_search_chunks_respects_visibility(db, make_user, make_document) -> None:
    """他人私有文献的片段不可见。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    private_doc = make_document(owner=owner, visibility="private")
    public_doc = make_document(owner=owner, visibility="public")
    chunking.build_chunks(db, private_doc)
    chunking.build_chunks(db, public_doc)

    hits = rag.search_chunks(db, user=other, query="激光选区熔化", limit=10)

    document_ids = {hit.document.id for hit in hits}
    assert private_doc.id not in document_ids
    assert public_doc.id in document_ids
    assert rag.search_chunks(db, user=owner, query="激光选区熔化", limit=10)


def test_search_chunks_supports_filters(db, make_user, make_document) -> None:
    """支持按文献集、标签与年份过滤。"""
    user = make_user(email="member@imut.edu.cn")
    tagged = make_document(owner=user, tags=["激光"], year=2024)
    older = make_document(owner=user, title="另一篇", year=2018)
    chunking.build_chunks(db, tagged)
    chunking.build_chunks(db, older)

    by_tag = rag.search_chunks(db, user=user, query="激光选区熔化", tag="激光", limit=10)
    assert {hit.document.id for hit in by_tag} == {tagged.id}

    by_year = rag.search_chunks(db, user=user, query="激光选区熔化", year=2018, limit=10)
    assert {hit.document.id for hit in by_year} == {older.id}

    by_ids = rag.search_chunks(
        db, user=user, query="激光选区熔化", document_ids=[tagged.id], limit=10
    )
    assert {hit.document.id for hit in by_ids} == {tagged.id}


def test_search_chunks_requires_terms(db, make_user, make_document) -> None:
    """查询为空或无有效词项时不返回结果（不做无意义的全量返回）。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    assert rag.search_chunks(db, user=user, query="", limit=5) == []
    assert rag.search_chunks(db, user=user, query="a", limit=5) == []


def test_search_chunks_without_chunks_returns_empty(db, make_user, make_document) -> None:
    """未建立分块时检索返回空（而不是回退到整篇文献）。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    assert rag.search_chunks(db, user=user, query="激光选区熔化", limit=5) == []


def test_search_chunks_finds_long_tail_document_among_common_terms(
    db, make_user, make_document
) -> None:
    """常见词占满候选集时，仍要能捞出长尾相关文献（D23 回归）。

    构造：200 篇只含高频词「laser」的文献（候选远多于历史窗口 limit×20=160），
    外加 1 篇同时含「laser」与低频词「zirconium」的目标文献（最后入库）。
    历史实现在 SQL 侧按任意顺序取前 160 行，目标文献连打分机会都没有 → 检索不到；
    现在的实现会丢弃区分度过低的「laser」、只按「zirconium」粗筛，因此必然命中。
    """
    user = make_user(email="member@imut.edu.cn")
    for index in range(260):
        filler = make_document(
            owner=user,
            title=f"Filler paper {index}",
            abstract=f"laser processing study number {index} on additive manufacturing.",
        )
        chunking.build_chunks(db, filler)
    target = make_document(
        owner=user,
        title="Zirconium alloy study",
        abstract="laser assisted deposition of zirconium alloy coatings.",
    )
    chunking.build_chunks(db, target)

    hits = rag.search_chunks(db, user=user, query="laser zirconium", limit=8)

    assert hits, "常见词占满候选集时不应丢失全部结果"
    assert target.id in {hit.document.id for hit in hits}
    assert hits[0].document.id == target.id, "长尾词命中的文献应排在纯高频词匹配之前"


def test_search_chunks_keeps_results_when_every_term_is_common(db, make_user, make_document) -> None:
    """查询词全部是库内高频词时仍需返回结果（至少保留 1 个最低频词项）。"""
    user = make_user(email="member@imut.edu.cn")
    for index in range(20):
        document = make_document(
            owner=user,
            title=f"laser paper {index}",
            abstract="laser powder bed fusion processing of alloys.",
        )
        chunking.build_chunks(db, document)

    hits = rag.search_chunks(db, user=user, query="laser", limit=5)

    assert hits, "全部词项都判为高频时也必须保留最低频词项，不能返回空"


def test_search_chunks_keeps_recall_in_small_scope(db, make_user, make_document) -> None:
    """小范围检索（片段数低于门槛）不做区分度过滤：两个词项各自命中的文献都要返回。

    若在只有 2 个片段的小范围里也按「占比」判高频，就会把其中一个词项丢掉，
    进而漏掉只被该词项命中的文献（综述只选 1—3 篇文献时正是这种场景）。
    """
    user = make_user(email="member@imut.edu.cn")
    alpha_doc = make_document(owner=user, title="Alpha study", abstract="alpha alloy study of metals")
    beta_doc = make_document(owner=user, title="Beta study", abstract="beta alloy study of metals")
    chunking.build_chunks(db, alpha_doc)
    chunking.build_chunks(db, beta_doc)

    hits = rag.search_chunks(db, user=user, query="alpha beta", limit=5)

    assert {hit.document.id for hit in hits} == {alpha_doc.id, beta_doc.id}


def test_search_chunks_terms_absent_from_library_return_empty(db, make_user, make_document) -> None:
    """查询词在库内完全不存在时返回空（不做无意义的全量返回）。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)
    chunking.build_chunks(db, document)

    assert rag.search_chunks(db, user=user, query="zirconium hafnium", limit=5) == []


def test_ensure_chunks_builds_missing_only(db, make_user, make_document) -> None:
    """ensure_chunks 只为缺失分块的文献补建。"""
    user = make_user(email="member@imut.edu.cn")
    with_chunks = make_document(owner=user)
    without_chunks = make_document(owner=user, title="另一篇文献")
    chunking.build_chunks(db, with_chunks)
    existing = chunking.chunk_count(db, with_chunks.id)

    created = rag.ensure_chunks(db, [with_chunks, without_chunks])

    assert created > 0
    assert chunking.chunk_count(db, with_chunks.id) == existing
    assert chunking.chunk_count(db, without_chunks.id) == created


def test_chunk_visibility_filter_uses_document_rules(db, make_user, make_document) -> None:
    """分块检索按文档可见性规则过滤：团队文档对会员可见、对访客不可见。"""
    owner = make_user(email="owner@imut.edu.cn")
    member = make_user(email="member2@imut.edu.cn", username="member2")
    guest = make_user(email="guest@imut.edu.cn", username="guest", role=UserRole.guest)
    team_doc = make_document(owner=owner, visibility="team")
    chunking.build_chunks(db, team_doc)

    assert rag.search_chunks(db, user=member, query="激光选区熔化", limit=5)
    assert rag.search_chunks(db, user=guest, query="激光选区熔化", limit=5) == []


def test_ensure_chunks_query_count_independent_of_document_count(
    db, make_user, make_document
) -> None:
    """已全部有分块时，SQL 条数与文献数无关（不逐篇 chunk_count）。

    守的是性能回归而不是功能：旧实现逐篇 `chunk_count`，每篇一次查询，而综述/选题
    传给它的候选集是**全量可见文献**，真实库上就是几千次往返、并且每次把该文献的
    全部分块 id 搬进内存。

    断言方式选「1 篇 vs 5 篇的语句数相等」而不是「恰好 N 条」：前者只锁定我们要的
    性质（条数不随文献数增长），不会被 session 自动 flush 之类的固定开销搞成 flaky。
    """
    from sqlalchemy import event

    user = make_user(email="member@imut.edu.cn")
    one = make_document(owner=user, title="只有一篇")
    five = [make_document(owner=user, title=f"已分块文献{i}") for i in range(5)]
    for document in [one, *five]:
        chunking.build_chunks(db, document)

    counts: list[int] = []

    def _measure(documents) -> None:  # noqa: ANN001
        statements: list[str] = []

        def _record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
            statements.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", _record)
        try:
            assert rag.ensure_chunks(db, documents) == 0
        finally:
            event.remove(engine, "before_cursor_execute", _record)
        counts.append(len(statements))

    _measure([one])
    _measure(five)

    assert counts[0] == counts[1], f"语句数随文献数增长：{counts}（已退回逐篇实现？）"


def test_chunk_count_returns_zero_for_document_without_chunks(
    db, make_user, make_document
) -> None:
    """没有分块时返回 0 而不是 None（count(*) 无行时的 NULL 转换）。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user)

    assert chunking.chunk_count(db, document.id) == 0
    assert isinstance(chunking.chunk_count(db, document.id), int)
