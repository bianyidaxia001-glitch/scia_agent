"""删除 / 合并后的数据完整性探测（审查用）。

针对一个具体怀疑：`Document` 未定义 relationship，且 SQLite 默认不启用外键，
因此 `db.delete(document)` 可能不会清理 `document_chunks` 等从表，
留下孤儿数据。这里用真实调用链验证影响面。
"""

from __future__ import annotations

import pytest

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.chunk import DocumentChunk
from app.services import library, rag


def _chunk_count(db: Session, document_id) -> int:
    return (
        db.query(DocumentChunk)
        .filter(DocumentChunk.document_id == document_id)
        .count()
    )


def test_delete_document_leaves_orphan_chunks(
    client: TestClient, make_user, bearer, make_document, db: Session
):
    """删除文献后，它的分块是否被清理。"""
    user = make_user()
    document = make_document(owner=user, title="待删除文献", paragraphs=3)
    rag.ensure_chunks(db, [document])
    before = _chunk_count(db, document.id)
    assert before > 0, "前置条件：应有分块"

    resp = client.delete(f"/api/v1/library/documents/{document.id}", headers=bearer(user))
    print("删除文献 ->", resp.status_code)

    after = _chunk_count(db, document.id)
    print(f"删除前分块 {before}，删除后残留 {after}")

    orphans = db.execute(
        text(
            "SELECT COUNT(*) FROM document_chunks c "
            "WHERE NOT EXISTS (SELECT 1 FROM documents d WHERE d.id = c.document_id)"
        )
    ).scalar_one()
    print("全库孤儿分块:", orphans)
    assert orphans == 0, "删除文献后留下了孤儿分块（未被清理）"


def test_orphan_chunk_is_not_retrievable(
    client: TestClient, make_user, bearer, make_document, db: Session
):
    """即使存在孤儿分块，RAG 也不应检索到已删除文献的内容。

    这条决定「孤儿数据」是纯存储泄漏，还是会造成越权/错误引用。
    """
    user = make_user()
    document = make_document(
        owner=user, title="稀土掺杂对发光效率的影响", paragraphs=3
    )
    rag.ensure_chunks(db, [document])
    client.delete(f"/api/v1/library/documents/{document.id}", headers=bearer(user))

    hits = rag.search_chunks(db, user=user, query="稀土掺杂发光效率", limit=10)
    print("检索命中数:", len(hits))
    leaked = [h for h in hits if h.document_id == document.id]
    assert leaked == [], f"已删除文献的内容仍被检索到：{len(leaked)} 条"


def test_merge_documents_preserves_notes(
    client: TestClient, make_user, bearer, make_document, db: Session
):
    """合并后，被合并文献上的笔记是否还在（是丢数据还是变成孤儿）。"""
    from app.models.note import DocumentNote

    user = make_user()
    target = make_document(owner=user, title="目标文献")
    source = make_document(owner=user, title="被合并文献")

    note_resp = client.post(
        f"/api/v1/library/documents/{source.id}/notes",
        json={"content": "这条笔记写在被合并文献上"},
        headers=bearer(user),
    )
    assert note_resp.status_code == 201
    note_id = note_resp.json()["id"]

    merge_resp = client.post(
        f"/api/v1/library/documents/{target.id}/merge",
        json={"source_ids": [str(source.id)]},
        headers=bearer(user),
    )
    print("合并 ->", merge_resp.status_code, merge_resp.text[:160])

    import uuid as _uuid
    still = db.get(DocumentNote, _uuid.UUID(note_id))
    print("笔记是否仍可读到:", still is not None)
    target_notes = client.get(
        f"/api/v1/library/documents/{target.id}/notes", headers=bearer(user)
    ).json()
    print("合并后目标文献笔记数:", len(target_notes))
    assert len(target_notes) == 1, "合并后笔记丢失：用户数据不可恢复"


def test_merge_document_with_itself_is_rejected(
    client: TestClient, make_user, bearer, make_document
):
    user = make_user()
    document = make_document(owner=user)
    resp = client.post(
        f"/api/v1/library/documents/{document.id}/merge",
        json={"source_ids": [str(document.id)]},
        headers=bearer(user),
    )
    print("与自己合并 ->", resp.status_code, resp.text[:160])
    assert resp.status_code in (400, 422), "把文献与自己合并应被拒绝"


def test_sqlite_foreign_keys_are_enabled(db: Session):
    """外键约束必须真的开着。

    SQLite 默认 `PRAGMA foreign_keys=OFF`，且该开关是连接级的。
    不显式开启时，迁移里写的 `ON DELETE CASCADE` 只是装饰——
    这正是「删文献留孤儿分块」长期没被发现的原因。
    """
    value = db.execute(text("PRAGMA foreign_keys")).scalar()
    print("PRAGMA foreign_keys =", value)
    assert value == 1, "SQLite 外键未启用：级联删除与引用完整性都不会生效"


def _make_parameter(db: Session, *, document_id, canonical: str, char_start: int):
    from app.models.domain import ProcessParameter

    row = ProcessParameter(
        document_id=document_id,
        canonical=canonical,
        raw_term=canonical,
        char_start=char_start,
        char_end=char_start + 10,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_merge_migrates_process_parameters(
    client: TestClient, make_user, bearer, make_document, db: Session
):
    """合并后，被合并文献的参数记录应改挂到目标文献，而不是变成孤儿。"""
    from app.models.domain import ProcessParameter

    user = make_user()
    target = make_document(owner=user, title="目标文献")
    source = make_document(owner=user, title="被合并文献")
    param = _make_parameter(db, document_id=source.id, canonical="扫描速度", char_start=100)

    resp = client.post(
        f"/api/v1/library/documents/{target.id}/merge",
        json={"source_ids": [str(source.id)]},
        headers=bearer(user),
    )
    assert resp.status_code == 200, resp.text[:200]

    db.expire_all()
    moved = db.get(ProcessParameter, param.id)
    print("参数归属:", moved.document_id if moved else None)
    assert moved is not None, "参数记录被误删"
    assert moved.document_id == target.id, "参数仍挂在已删除的文献上"

    orphans = db.execute(
        text(
            "SELECT COUNT(*) FROM process_parameters p "
            "WHERE NOT EXISTS (SELECT 1 FROM documents d WHERE d.id = p.document_id)"
        )
    ).scalar_one()
    assert orphans == 0


def test_merge_drops_duplicate_parameter(
    client: TestClient, make_user, bearer, make_document, db: Session
):
    """两侧存在同锚点同参数时，合并只保留一条，不能撞唯一索引。"""
    from app.models.domain import ProcessParameter

    user = make_user()
    target = make_document(owner=user, title="目标文献")
    source = make_document(owner=user, title="被合并文献")
    _make_parameter(db, document_id=target.id, canonical="扫描速度", char_start=100)
    _make_parameter(db, document_id=source.id, canonical="扫描速度", char_start=100)

    resp = client.post(
        f"/api/v1/library/documents/{target.id}/merge",
        json={"source_ids": [str(source.id)]},
        headers=bearer(user),
    )
    print("合并（含重复参数）->", resp.status_code)
    assert resp.status_code == 200, resp.text[:200]

    remaining = (
        db.query(ProcessParameter)
        .filter(ProcessParameter.document_id == target.id)
        .count()
    )
    assert remaining == 1, f"重复参数未被去重，剩余 {remaining} 条"


def test_delete_document_purges_all_children(
    client: TestClient, make_user, bearer, make_document, db: Session
):
    """删除文献必须连同分块、参数、笔记一起清掉，一条不留。"""
    from app.models.note import DocumentNote

    user = make_user()
    document = make_document(owner=user, title="待删除的完整文献", paragraphs=3)
    rag.ensure_chunks(db, [document])
    _make_parameter(db, document_id=document.id, canonical="功率", char_start=10)
    note = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        json={"content": "删除前写的笔记"},
        headers=bearer(user),
    )
    assert note.status_code == 201

    assert (
        client.delete(
            f"/api/v1/library/documents/{document.id}", headers=bearer(user)
        ).status_code
        == 204
    )

    db.expire_all()
    for table in ("document_chunks", "process_parameters", "defect_annotations", "document_notes"):
        left = db.execute(
            text(
                f'SELECT COUNT(*) FROM "{table}" t '
                "WHERE NOT EXISTS (SELECT 1 FROM documents d WHERE d.id = t.document_id)"
            )
        ).scalar_one()
        assert left == 0, f"{table} 残留 {left} 条孤儿"
    assert db.query(DocumentNote).count() == 0
