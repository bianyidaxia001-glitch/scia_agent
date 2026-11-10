"""更深的语义级探测：合并后的检索覆盖、综述导出容错、笔记写入边界。"""

from __future__ import annotations

import pytest

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.chunk import DocumentChunk
from app.models.review import Review
from app.services import rag


def _chunks_of(db: Session, document_id) -> int:
    return db.query(DocumentChunk).filter(DocumentChunk.document_id == document_id).count()


def test_merge_keeps_source_content_searchable(
    client: TestClient, make_user, bearer, make_document, db: Session
):
    """合并后，被合并文献的正文是否还能被检索到。

    合并的语义是「两篇其实是同一篇，合并信息」。如果只并元数据不并分块，
    被合并文献的正文会从检索里消失——对用户是静默的知识丢失。
    """
    user = make_user()
    target = make_document(owner=user, title="目标文献：激光熔覆致密度")
    source = make_document(
        owner=user,
        title="被合并文献：超声振动辅助",
        abstract="超声振动辅助可以显著细化晶粒并提升致密度。\n\n振幅过大时会引入气孔。",
        paragraphs=2,
    )
    rag.ensure_chunks(db, [target, source])
    print("合并前：target 分块", _chunks_of(db, target.id), "source 分块", _chunks_of(db, source.id))

    resp = client.post(
        f"/api/v1/library/documents/{target.id}/merge",
        json={"source_ids": [str(source.id)]},
        headers=bearer(user),
    )
    assert resp.status_code == 200, resp.text[:200]

    print("合并后：target 分块", _chunks_of(db, target.id))
    hits = rag.search_chunks(db, user=user, query="超声振动辅助细化晶粒", limit=8)
    print("检索『超声振动辅助』命中:", len(hits))
    titles = {h.document_title if hasattr(h, "document_title") else "" for h in hits}
    print("命中文献:", titles)

    assert hits, "被合并文献的正文在合并后完全检索不到（知识丢失）"


def test_review_export_handles_empty_content(
    client: TestClient, make_user, bearer, db: Session
):
    """综述 content 为空（生成失败/草稿）时，导出不应 500。"""
    user = make_user()
    review = Review(
        id=uuid.uuid4(),
        title="空综述",
        topic="空内容测试",
        status="draft",
        owner_id=user.id,
        doc_ids=[],
        document_count=0,
        chunk_count=0,
        content=None,
        citation_total=0,
    )
    db.add(review)
    db.commit()

    for fmt in ("docx", "latex"):
        resp = client.get(
            f"/api/v1/reviews/{review.id}/export?format={fmt}", headers=bearer(user)
        )
        print(f"空综述导出 {fmt} ->", resp.status_code, resp.text[:120])
        assert resp.status_code < 500, f"空综述导出 {fmt} 返回 {resp.status_code}"


def test_note_citations_is_bounded(
    client: TestClient, make_user, bearer, make_document
):
    """笔记的 citations 是自由 JSON，是否有条数上限。"""
    user = make_user()
    document = make_document(owner=user)
    huge = [{"chunk_id": str(uuid.uuid4()), "snippet": "x" * 200} for _ in range(2000)]

    resp = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        json={"content": "正常内容", "citations": huge},
        headers=bearer(user),
    )
    print("2000 条引用的笔记 ->", resp.status_code)
    assert resp.status_code == 422, (
        f"citations 无上限：接受了 {len(huge)} 条（{resp.status_code}），"
        "单条笔记可写入任意体积 JSON"
    )
