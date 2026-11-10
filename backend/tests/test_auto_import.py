"""检索命中自动入库（A-1）的用例。

覆盖四类边界：
- 开关关闭时绝不写库（默认行为的护栏）；
- 分数阈值与条数上限两个筛选条件；
- 重复命中不重复建文献；
- 入库后必须建分块，否则该文献对 RAG 永远不可见。
"""

from __future__ import annotations

from sqlalchemy import select

from app.models.audit import AuditAction, AuditLog
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.models.search import SearchHit
from app.models.user import User
from app.services.search import auto_import


def _owner(db, group) -> User:
    user = db.get(User, group.owner_id)
    assert user is not None
    return user


def test_disabled_by_default_does_not_write(db, seed_search_hits, make_user):
    """开关关闭时：候选数照常统计，但不产生任何文献。"""
    user = make_user(email="auto-off@example.com")
    group, run, _hits = seed_search_hits(owner=user, count=3)

    summary = auto_import.auto_import_run(
        db, run=run, actor=_owner(db, group), enabled=False
    )

    assert summary["enabled"] is False
    assert summary["imported"] == 0
    assert "disabled" in summary
    assert db.scalars(select(Document)).all() == []


def test_imports_only_hits_at_or_above_threshold(db, seed_search_hits, make_user):
    """阈值筛选：0.9 / 0.8 / 0.7 三条命中，阈值 0.75 只应入库前两条。"""
    user = make_user(email="auto-threshold@example.com")
    group, run, _hits = seed_search_hits(owner=user, count=3, top_score=0.9)

    summary = auto_import.auto_import_run(
        db,
        run=run,
        actor=_owner(db, group),
        enabled=True,
        min_score=0.75,
        max_hits=50,
    )

    assert summary["candidates"] == 3
    assert summary["imported"] == 2
    assert summary["skipped_low_score"] == 1
    assert len(db.scalars(select(Document)).all()) == 2


def test_respects_max_hits_cap(db, seed_search_hits, make_user):
    """条数上限：5 条命中、上限 2 条时，只入前 2 条（按分数降序）。"""
    user = make_user(email="auto-cap@example.com")
    group, run, _hits = seed_search_hits(owner=user, count=5, top_score=0.95)

    summary = auto_import.auto_import_run(
        db, run=run, actor=_owner(db, group), enabled=True, min_score=0.0, max_hits=2
    )

    assert summary["imported"] == 2
    assert summary["skipped_over_limit"] == 3
    assert len(db.scalars(select(Document)).all()) == 2


def test_second_pass_skips_already_imported(db, seed_search_hits, make_user):
    """幂等：同一批命中再跑一次，不应再建新文献。"""
    user = make_user(email="auto-idem@example.com")
    group, run, _hits = seed_search_hits(owner=user, count=3, top_score=0.9)
    owner = _owner(db, group)

    first = auto_import.auto_import_run(
        db, run=run, actor=owner, enabled=True, min_score=0.0, max_hits=50
    )
    assert first["imported"] == 3

    second = auto_import.auto_import_run(
        db, run=run, actor=owner, enabled=True, min_score=0.0, max_hits=50
    )
    assert second["imported"] == 0
    # 已经 imported 的命中不再计入候选
    assert second["candidates"] == 3
    assert len(db.scalars(select(Document)).all()) == 3


def test_imported_documents_get_chunks(db, seed_search_hits, make_user):
    """入库即建分块：否则新文献对 RAG 检索永远不可见。"""
    user = make_user(email="auto-chunk@example.com")
    group, run, hits = seed_search_hits(owner=user, count=2, top_score=0.9)
    # 摘要足够长，确保分块器有内容可切
    long_abstract = (
        "激光选区熔化工艺中，扫描速度与激光功率共同决定熔池形貌，进而影响成形件的致密度与力学性能。"
        "当扫描速度提高时，熔池体积减小、冷却速率上升，容易出现球化与未熔合缺陷，使致密度显著下降。"
        "已有研究通过高速摄像监测熔池辐射强度，将辐射信号与孔隙率关联，从而实现原位质量预测。"
        "综上，扫描速度与激光功率的协同优化仍是提升致密度的关键，需要更多面向不同粉末材料的系统实验。"
    )
    for hit in hits:
        hit.abstract = long_abstract
    db.commit()

    auto_import.auto_import_run(
        db, run=run, actor=_owner(db, group), enabled=True, min_score=0.0, max_hits=50
    )

    documents = db.scalars(select(Document)).all()
    assert len(documents) == 2
    for document in documents:
        chunks = db.scalars(
            select(DocumentChunk).where(DocumentChunk.document_id == document.id)
        ).all()
        assert chunks, f"文献 {document.title} 未生成任何分块"


def test_writes_audit_with_counts(db, seed_search_hits, make_user):
    """审计留痕：自动入库要能事后解释"这批文献是怎么进来的"。"""
    user = make_user(email="auto-audit@example.com")
    group, run, _hits = seed_search_hits(owner=user, count=2, top_score=0.9)

    auto_import.auto_import_run(
        db, run=run, actor=_owner(db, group), enabled=True, min_score=0.0, max_hits=50
    )

    logs = db.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.search_auto_import.value)
    ).all()
    assert logs, "自动入库未写审计"
    detail = logs[0].detail or {}
    assert detail.get("imported") == 2


def test_summarize_for_group_counts_pending(db, seed_search_hits, make_user):
    """前端预览用：统计待入库与够格条数，不写库。"""
    user = make_user(email="auto-summary@example.com")
    group, _run, _hits = seed_search_hits(owner=user, count=4, top_score=0.95)

    stats = auto_import.summarize_for_group(db, group=group, actor=_owner(db, group))

    assert stats["pending"] == 4
    assert stats["eligible"] >= 1
    assert db.scalars(select(Document)).all() == []
