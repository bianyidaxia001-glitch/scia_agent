"""引用片段原文回溯（B-1）的用例。

核心断言：拿到的是**完整片段文本**，且高亮位置只在真能定位时给出，
不能"找不到就随便高亮开头"——那会让核对变成误导。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.errors import ApiError
from app.models.chunk import DocumentChunk
from app.services import citation_context, rag


def _chunk_of(db, document) -> DocumentChunk:
    """给文献补建分块并取第一块。"""
    rag.ensure_chunks(db, [document])
    chunk = db.scalars(
        select(DocumentChunk).where(DocumentChunk.document_id == document.id)
    ).first()
    assert chunk is not None, "测试前置条件失败：文献未生成分块"
    return chunk


def test_returns_full_chunk_text_with_highlight(db, make_document, make_user):
    """snippet 能在片段里找到时，给出相对偏移。"""
    user = make_user(email="ctx-hit@example.com")
    document = make_document(owner=user, title="回溯测试文献")
    chunk = _chunk_of(db, document)

    # 取片段中间一段真实存在的文字作为引用展示文本
    snippet = chunk.text[10:40]
    result = citation_context.resolve(
        db, user=user, chunk_id=chunk.id, origin="library", snippet=snippet
    )

    assert result["text"] == chunk.text
    assert result["highlight"] is not None
    assert result["highlight"]["start"] == 10
    assert result["chunk_index"] == chunk.chunk_index
    assert "定位" in result["note"]


def test_returns_full_text_even_when_snippet_not_found(
    db, make_document, make_user
):
    """定位失败时仍返回完整片段，但 highlight 必须为 None 并说明原因。"""
    user = make_user(email="ctx-miss@example.com")
    document = make_document(owner=user, title="定位失败文献")
    chunk = _chunk_of(db, document)

    result = citation_context.resolve(
        db,
        user=user,
        chunk_id=chunk.id,
        origin="library",
        snippet="这段文字根本不在片段里面出现过",
    )

    assert result["text"] == chunk.text
    assert result["highlight"] is None
    assert "未能" in result["note"] or "未能在" in result["note"]


def test_short_snippet_is_not_used_as_anchor(db, make_document, make_user):
    """过短的 snippet 不做定位，避免在长文本里误命中。"""
    user = make_user(email="ctx-short@example.com")
    document = make_document(owner=user, title="短片段文献")
    chunk = _chunk_of(db, document)

    result = citation_context.resolve(
        db, user=user, chunk_id=chunk.id, origin="library", snippet="激光"
    )
    assert result["highlight"] is None


def test_metadata_source_is_flagged(db, make_document, make_user):
    """片段来自元数据而非 PDF 时，note 必须讲清楚。"""
    user = make_user(email="ctx-meta@example.com")
    document = make_document(owner=user, title="元数据来源文献")
    chunk = _chunk_of(db, document)
    chunk.source = "metadata"
    db.commit()

    result = citation_context.resolve(
        db, user=user, chunk_id=chunk.id, origin="library", snippet=None
    )
    assert result["text_source"] == "metadata"
    assert "元数据" in result["note"]


def test_other_users_chunk_is_404(db, make_document, make_user):
    """他人私有文献的片段按 404 处理，不泄露存在性。"""
    owner = make_user(email="ctx-owner@example.com")
    intruder = make_user(email="ctx-intruder@example.com")
    document = make_document(owner=owner, title="私有文献", visibility="private")
    chunk = _chunk_of(db, document)

    with pytest.raises(ApiError) as exc:
        citation_context.resolve(
            db, user=intruder, chunk_id=chunk.id, origin="library", snippet=None
        )
    assert exc.value.status_code == 404


def test_missing_chunk_is_404(db, make_user):
    user = make_user(email="ctx-missing@example.com")
    with pytest.raises(ApiError) as exc:
        citation_context.resolve(
            db, user=user, chunk_id=uuid.uuid4(), origin="library", snippet=None
        )
    assert exc.value.status_code == 404


def test_invalid_uuid_is_400(db, make_user):
    user = make_user(email="ctx-bad-uuid@example.com")
    with pytest.raises(ApiError) as exc:
        citation_context.resolve(
            db, user=user, chunk_id="not-a-uuid", origin="library", snippet=None
        )
    assert exc.value.status_code == 400
