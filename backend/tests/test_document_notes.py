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
