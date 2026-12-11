"""文献笔记（B-4）的用例。

关键断言：
- 笔记是私有的，同组其他人（甚至能看到文献的人）也看不到；
- 从问答沉淀时，引用会被拍成快照落库，而不是只存外键；
- 不可见文献 / 他人消息都按 404 处理。
"""

from __future__ import annotations

import uuid

import pytest

from app.core.errors import ApiError
from app.models.qa import QAMessage, QASession
from app.services import notes


def test_create_note_default_title_contains_document(db, make_document, make_user):
    user = make_user(email="note-create@example.com")
    document = make_document(owner=user, title="激光熔覆文献")

    note = notes.create_note(
        db, user=user, document_id=document.id, content="扫描速度超过 800 mm/s 时出现球化。"
    )

    assert note.owner_id == user.id
    assert "激光熔覆文献" in (note.title or "")
    assert note.citations == []


def test_empty_content_rejected(db, make_document, make_user):
    user = make_user(email="note-empty@example.com")
    document = make_document(owner=user, title="空内容")

    with pytest.raises(ApiError) as exc:
        notes.create_note(db, user=user, document_id=document.id, content="   ")
    assert exc.value.status_code == 422


def test_notes_are_private_to_author(db, make_document, make_user):
    """同组可见的文献，别人的笔记仍然不可见。"""
    author = make_user(email="note-author@example.com")
    reader = make_user(email="note-reader@example.com")
    document = make_document(owner=author, title="团队文献", visibility="public")

    notes.create_note(db, user=author, document_id=document.id, content="我的理解")

    assert len(notes.list_notes(db, user=author, document_id=document.id)) == 1
    # reader 能看到文献，但看不到 author 的笔记
    assert notes.list_notes(db, user=reader, document_id=document.id) == []


def test_invisible_document_is_404(db, make_document, make_user):
    owner = make_user(email="note-owner@example.com")
    other = make_user(email="note-other@example.com")
    document = make_document(owner=owner, title="私有文献", visibility="private")

    with pytest.raises(ApiError) as exc:
        notes.create_note(db, user=other, document_id=document.id, content="越权")
    assert exc.value.status_code == 404


def test_delete_only_by_author(db, make_document, make_user):
    author = make_user(email="note-del-a@example.com")
    other = make_user(email="note-del-b@example.com")
    document = make_document(owner=author, title="删除测试", visibility="public")
    note = notes.create_note(
        db, user=author, document_id=document.id, content="待删除"
    )

    with pytest.raises(ApiError) as exc:
        notes.delete_note(db, user=other, note_id=note.id)
    assert exc.value.status_code == 404

    notes.delete_note(db, user=author, note_id=note.id)
    assert notes.list_notes(db, user=author, document_id=document.id) == []


def _make_answer(db, *, owner, citations):
    session = QASession(owner_id=owner.id, title="测试会话", message_count=2)
    db.add(session)
    db.commit()
    db.refresh(session)

    message = QAMessage(
        session_id=session.id,
        role="assistant",
        content="扫描速度提高会使致密度下降。",
        citations=citations,
    )
    db.add(message)
    db.commit()
    db.refresh(message)
    return session, message


def test_from_message_snapshots_citations(db, make_document, make_user):
    """引用必须被拍成快照：原始分块重建后笔记仍能自证出处。"""
    user = make_user(email="note-snap@example.com")
    document = make_document(owner=user, title="快照文献")
    _session, message = _make_answer(
        db,
        owner=user,
        citations=[
            {
                "key": "K1",
                "origin": "library",
                "document_title": "快照文献",
                "chunk_id": str(uuid.uuid4()),
                "chunk_index": 2,
                "snippet": "扫描速度提高时致密度下降",
                "year": 2024,
            }
        ],
    )

    note = notes.create_from_message(
        db, user=user, message_id=message.id, document_id=document.id
    )

    assert len(note.citations) == 1
    snapshot = note.citations[0]
    assert snapshot["key"] == "K1"
    assert snapshot["chunk_index"] == 2
    assert "致密度" in snapshot["snippet"]
    assert note.qa_message_id == message.id


def test_from_message_rejects_other_users_session(db, make_document, make_user):
    owner = make_user(email="note-msg-owner@example.com")
    intruder = make_user(email="note-msg-intruder@example.com")
    document = make_document(owner=intruder, title="越权消息")
    _session, message = _make_answer(db, owner=owner, citations=[])

    with pytest.raises(ApiError) as exc:
        notes.create_from_message(
            db, user=intruder, message_id=message.id, document_id=document.id
        )
    assert exc.value.status_code == 404


def test_from_message_rejects_user_message(db, make_document, make_user):
    """只能沉淀助手回答，用户提问不行。"""
    user = make_user(email="note-msg-role@example.com")
    document = make_document(owner=user, title="角色校验")

    session = QASession(owner_id=user.id, title="会话", message_count=1)
    db.add(session)
    db.commit()
    db.refresh(session)

    question = QAMessage(
        session_id=session.id, role="user", content="问题？", citations=[]
    )
    db.add(question)
    db.commit()
    db.refresh(question)

    with pytest.raises(ApiError) as exc:
        notes.create_from_message(
            db, user=user, message_id=question.id, document_id=document.id
        )
    assert exc.value.status_code == 422


# ---------------- 阅读摘录（2026-12-02 加）----------------
#
# 这一组守的是「摘录能落库、能带锚点、能改批注」。
# 背景：这条链路原先只存在浏览器 localStorage，换浏览器/清缓存就全丢，
# 而后端表结构同步存在却没有写入路径（生产库 0 行）。


def test_create_excerpt_keeps_anchor(db, make_document, make_user):
    """摘录的四个字段要原样落库，不能只存 content。"""
    user = make_user(email="excerpt-anchor@example.com")
    document = make_document(owner=user, title="增材制造综述")

    note = notes.create_note(
        db,
        user=user,
        document_id=document.id,
        content="扫描速度超过 800 mm/s 时出现球化。",
        paragraph_index=42,
        anchor_before="在激光熔覆过程中，",
        anchor_after="这与其他研究一致。",
        comment="和第三章的实验对不上，要复核",
    )

    assert note.paragraph_index == 42
    assert note.anchor_before == "在激光熔覆过程中，"
    assert note.anchor_after == "这与其他研究一致。"
    assert note.comment == "和第三章的实验对不上，要复核"


def test_excerpt_and_qa_note_are_distinguishable(db, make_document, make_user):
    """两种笔记靠 paragraph_index 区分：None = 问答沉淀，有值 = 阅读摘录。"""
    user = make_user(email="excerpt-kind@example.com")
    document = make_document(owner=user, title="混合")

    qa_note = notes.create_note(
        db, user=user, document_id=document.id, content="助手回答的一段结论"
    )
    excerpt = notes.create_note(
        db,
        user=user,
        document_id=document.id,
        content="原文里的一句话",
        paragraph_index=7,
    )

    assert qa_note.paragraph_index is None
    assert excerpt.paragraph_index == 7
    # 两种都要出现在同一个列表里（"我的痕迹"按时间浏览全部）
    assert {n.id for n in notes.list_notes(db, user=user, document_id=document.id)} == {
        qa_note.id,
        excerpt.id,
    }


def test_anchor_is_clipped_to_16_chars(db, make_document, make_user):
    """锚点只留前 16 字：防绕过前端直接调接口传整段。"""
    user = make_user(email="excerpt-clip@example.com")
    document = make_document(owner=user, title="长锚点")

    long_text = "一二三四五六七八九十" * 10  # 100 字
    note = notes.create_note(
        db,
        user=user,
        document_id=document.id,
        content="摘录正文",
        paragraph_index=1,
        anchor_before=long_text,
        anchor_after=long_text,
    )

    assert note.anchor_before is not None
    assert len(note.anchor_before) == 16
    assert note.anchor_after is not None
    assert len(note.anchor_after) == 16


def test_empty_comment_stored_as_null(db, make_document, make_user):
    """只摘不评时 comment 存 NULL 而不是空串 —— 便于查询「有批注的摘录」。"""
    user = make_user(email="excerpt-nocomment@example.com")
    document = make_document(owner=user, title="只摘不评")

    note = notes.create_note(
        db,
        user=user,
        document_id=document.id,
        content="一句原文",
        paragraph_index=3,
        comment="   ",
    )

    assert note.comment is None


def test_update_comment_keeps_content_and_anchor(db, make_document, make_user):
    """改批注不能动正文与锚点。"""
    user = make_user(email="excerpt-update@example.com")
    document = make_document(owner=user, title="改批注")

    note = notes.create_note(
        db,
        user=user,
        document_id=document.id,
        content="原始摘录",
        paragraph_index=12,
        anchor_before="前文",
        anchor_after="后文",
    )
    original_content = note.content

    updated = notes.update_note(
        db, user=user, note_id=note.id, comment="新的批注"
    )

    assert updated.comment == "新的批注"
    assert updated.content == original_content
    assert updated.paragraph_index == 12
    assert updated.anchor_before == "前文"
    assert updated.anchor_after == "后文"


def test_update_comment_to_empty_clears_it(db, make_document, make_user):
    """传空串表示清空批注，但条目本身保留。"""
    user = make_user(email="excerpt-clear@example.com")
    document = make_document(owner=user, title="清空批注")

    note = notes.create_note(
        db,
        user=user,
        document_id=document.id,
        content="摘录",
        paragraph_index=2,
        comment="先写点什么",
    )
    assert note.comment == "先写点什么"

    cleared = notes.update_note(db, user=user, note_id=note.id, comment="")
    assert cleared.comment is None
    # 条目还在
    assert len(notes.list_notes(db, user=user, document_id=document.id)) == 1


def test_update_only_by_author(db, make_document, make_user):
    """别人的摘录改不了，按 404 处理（不泄露存在性）。"""
    author = make_user(email="excerpt-owner@example.com")
    other = make_user(email="excerpt-other@example.com")
    document = make_document(owner=author, title="私有", visibility="public")

    note = notes.create_note(
        db, user=author, document_id=document.id, content="我的摘录", paragraph_index=1
    )

    with pytest.raises(ApiError) as exc:
        notes.update_note(db, user=other, note_id=note.id, comment="偷改")
    assert exc.value.status_code == 404


def test_update_missing_note_is_404(db, make_user):
    user = make_user(email="excerpt-missing@example.com")
    with pytest.raises(ApiError) as exc:
        notes.update_note(db, user=user, note_id=uuid.uuid4(), comment="x")
    assert exc.value.status_code == 404


# ---------------- PDF 摘录（B3-18）----------------
#
# 这一组守的是「PDF 原文模式下选中文字也能存摘录，刷新还在」。
# 背景：`document_notes` 与 CRUD 一直存在，但只有「逐段对照」这一个写入入口；
# 而 PDF 是主要阅读方式之一 —— 那条路上的摘录等于没有。


def test_pdf_excerpt_keeps_page_instead_of_paragraph(db, make_document, make_user):
    """PDF 摘录用页码定位，`paragraph_index` 保持为空。

    填页码进段落号会让「我的痕迹」显示「第 7 段」并跳到第 7 段正文 ——
    而用户划的那句在第 7 **页**，两者毫不相干且不报错。
    """
    user = make_user(email="pdf-excerpt-anchor@example.com")
    document = make_document(owner=user, title="PDF 摘录")

    note = notes.create_note(
        db,
        user=user,
        document_id=document.id,
        content="The melt pool depth increases with laser power.",
        page=7,
        anchor_before="Previous studies",
        anchor_after="which is consist",  # 16 字上限，再长会被裁
        comment="和我的实验结果一致",
    )

    assert note.page == 7
    assert note.paragraph_index is None
    assert note.anchor_before == "Previous studies"
    assert note.anchor_after == "which is consist"


def test_two_locators_rejected(db, make_document, make_user):
    """段落号 + 页码同时给 → 422，不是「随便挑一个用」。

    两个值都存下去，前端只能猜；猜错就是「点摘录跳到不相干的正文」。
    """
    user = make_user(email="pdf-excerpt-both@example.com")
    document = make_document(owner=user, title="两个定位")

    with pytest.raises(ApiError) as exc:
        notes.create_note(
            db,
            user=user,
            document_id=document.id,
            content="一句话",
            paragraph_index=3,
            page=7,
        )
    assert exc.value.status_code == 422
    assert exc.value.code == "NOTE_TWO_LOCATORS"


def test_page_excerpt_listed_together_with_paragraph_excerpt(db, make_document, make_user):
    """两种摘录共用一个列表：按时间浏览「我读过什么」不该分成两页。"""
    user = make_user(email="pdf-excerpt-mix@example.com")
    document = make_document(owner=user, title="混合来源")

    by_paragraph = notes.create_note(
        db, user=user, document_id=document.id, content="逐段那句", paragraph_index=2
    )
    by_page = notes.create_note(
        db, user=user, document_id=document.id, content="PDF 那句", page=5
    )

    listed = notes.list_notes(db, user=user, document_id=document.id)
    assert {n.id for n in listed} == {by_paragraph.id, by_page.id}


def test_pdf_excerpt_audited_as_excerpt(client, db, make_document, make_user, bearer):
    """审计里 PDF 摘录要记成 excerpt，不能记成问答沉淀。

    统计口径错了不会报错，只会让「这周读了多少」这个数字少一批。
    """
    user = make_user(email="pdf-excerpt-audit@example.com")
    document = make_document(owner=user, title="审计口径")

    resp = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        headers=bearer(user),
        json={"content": "PDF 里的一句话", "page": 3},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["page"] == 3
    assert resp.json()["paragraph_index"] is None

    from sqlalchemy import select

    from app.models.audit import AuditLog

    row = db.scalars(
        select(AuditLog).where(AuditLog.action == "document.note.create")
    ).all()[-1]
    assert row.detail["kind"] == "excerpt"


def test_page_zero_rejected(db, make_document, make_user):
    """页码从 1 起：0 是「没填」与「第 0 页」的混淆点，挡在 schema。"""
    from pydantic import ValidationError

    from app.schemas.note import NoteCreate

    with pytest.raises(ValidationError):
        NoteCreate(content="一句话", page=0)


# ---------------------------------------------------------------------------
# 全局笔记列表（B4-18）
# ---------------------------------------------------------------------------


def test_list_my_notes_spans_documents(db, make_document, make_user):
    """跨文献列表：痕迹条在没有指定文献的页面上靠它。

    B4-18 之前只有「按文献查」，于是文献库页的「我的痕迹」永远显示 0 条 ——
    用户刚存完笔记去看，看到「还没有笔记」，而**没有任何报错**。
    """
    user = make_user()
    doc_a = make_document(owner=user, title="文献甲")
    doc_b = make_document(owner=user, title="文献乙")
    notes.create_note(db, user=user, document_id=doc_a.id, content="甲下的一条")
    notes.create_note(db, user=user, document_id=doc_b.id, content="乙下的一条")

    rows, truncated = notes.list_my_notes(db, user=user)

    assert truncated is False
    assert len(rows) == 2
    assert {row.content for row in rows} == {"甲下的一条", "乙下的一条"}


def test_list_my_notes_only_mine(db, make_document, make_user):
    """别人的笔记不进我的列表（笔记只有作者可见，与按文献查同口径）。

    文献必须是 **team 可见**：两个人都在同一篇下写笔记，
    「只看自己的」才有东西可区分。私有文献下别人根本进不来
    （`create_note` 会 404），这条测试就退化成验权限了。
    """
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn")
    document = make_document(owner=owner, title="共享文献", visibility="team")
    notes.create_note(db, user=owner, document_id=document.id, content="我的")
    notes.create_note(db, user=other, document_id=document.id, content="他的")

    rows, _ = notes.list_my_notes(db, user=owner)
    assert [row.content for row in rows] == ["我的"]


def test_list_my_notes_newest_first(db, make_document, make_user):
    user = make_user()
    document = make_document(owner=user)
    first = notes.create_note(db, user=user, document_id=document.id, content="早")
    second = notes.create_note(db, user=user, document_id=document.id, content="晚")
    # 手动把时间错开：同秒创建时 created_at 可能完全相同，排序不稳定
    first.created_at = first.created_at.replace(year=2025)
    db.commit()

    rows, _ = notes.list_my_notes(db, user=user)
    assert [row.id for row in rows] == [second.id, first.id]


def test_list_my_notes_reports_truncation(db, make_document, make_user):
    """超过上限时截断并如实报 —— 静默截断会让用户以为笔记丢了。"""
    user = make_user()
    document = make_document(owner=user)
    for index in range(3):
        notes.create_note(db, user=user, document_id=document.id, content=f"第 {index} 条")

    rows, truncated = notes.list_my_notes(db, user=user, limit=2)
    assert len(rows) == 2
    assert truncated is True


def test_list_my_notes_api_includes_document_title(client, make_user, make_document, bearer):
    """接口要带文献标题：跨文献列表里每条都得说清「属于哪篇」。

    不带的话前端只能显示一串 UUID 或再发 N 个请求。
    """
    user = make_user()
    document = make_document(owner=user, title="熔池形貌研究")
    resp = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        json={"content": "一条"},
        headers=bearer(user),
    )
    assert resp.status_code == 201, resp.text

    listed = client.get("/api/v1/library/notes", headers=bearer(user))
    assert listed.status_code == 200, listed.text
    data = listed.json()
    assert len(data) == 1
    assert data[0]["document_title"] == "熔池形貌研究"
    assert data[0]["qa_session_id"] is None


# ---------------------------------------------------------------------------
# 单条详情（F1）
# ---------------------------------------------------------------------------


def test_get_note_api_returns_title_and_content(client, make_user, make_document, bearer):
    """按 id 取一条，带文献标题。

    ## 为什么要有这条

    详情页 `/notes/:id` 刷新时只能靠它。之前只有「拉 200 条再 find」一条路，
    超过 `MY_NOTES_LIMIT` 时**静默找不到**（链接点开是空白，不报错）。
    """
    user = make_user()
    document = make_document(owner=user, title="选区激光熔化")
    created = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        json={"content": "能量密度不足时出现未熔合孔。", "comment": "第 3 节的结论"},
        headers=bearer(user),
    ).json()

    resp = client.get(f"/api/v1/library/notes/{created['id']}", headers=bearer(user))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["id"] == created["id"]
    assert data["content"] == "能量密度不足时出现未熔合孔。"
    assert data["comment"] == "第 3 节的结论"
    # 详情页要显示「来自哪篇」，只给 UUID 用户无法判断
    assert data["document_title"] == "选区激光熔化"


def test_get_note_api_other_user_404(client, make_user, make_document, bearer):
    """别人的笔记按不存在处理，不暴露「这条存在」。"""
    author = make_user(email="fn-author@example.com")
    other = make_user(email="fn-other@example.com")
    document = make_document(owner=author, visibility="public")
    created = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        json={"content": "私有理解"},
        headers=bearer(author),
    ).json()

    resp = client.get(f"/api/v1/library/notes/{created['id']}", headers=bearer(other))
    assert resp.status_code == 404
    assert resp.json()["code"] == "NOTE_NOT_FOUND"


def test_get_note_api_missing_404(client, make_user, bearer):
    resp = client.get(f"/api/v1/library/notes/{uuid.uuid4()}", headers=bearer(make_user()))
    assert resp.status_code == 404
    assert resp.json()["code"] == "NOTE_NOT_FOUND"


def test_get_note_service_does_not_leak_after_delete(
    client, make_user, make_document, bearer
):
    """删掉之后按 id 取必须是 404，不能返回缓存里的一条。"""
    user = make_user()
    document = make_document(owner=user)
    created = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        json={"content": "会被删掉"},
        headers=bearer(user),
    ).json()

    assert client.delete(
        f"/api/v1/library/notes/{created['id']}", headers=bearer(user)
    ).status_code == 204
    assert client.get(
        f"/api/v1/library/notes/{created['id']}", headers=bearer(user)
    ).status_code == 404
