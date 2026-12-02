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
