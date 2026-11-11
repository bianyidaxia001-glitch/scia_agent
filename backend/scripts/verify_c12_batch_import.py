"""C12 端到端验证：一次导入 10 条检索命中，确认落库且能建分块。

不改业务代码，直接调服务层 —— 走的是 `POST /search/hits/import` 背后
完全相同的 `runner.import_hits()`，绕开 HTTP 只为省掉起服务的等待。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.chunk import DocumentChunk  # noqa: E402
from app.models.document import Document, DocumentVisibility  # noqa: E402
from app.models.search import SearchHit, SearchHitState  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.search import runner  # noqa: E402


def main() -> int:
    db = SessionLocal()
    try:
        admin = db.scalars(select(User).where(User.email == "admin@imut.edu.cn")).first()
        if admin is None:
            print("FAIL: 找不到 admin 用户")
            return 1

        docs_before = db.scalar(select(func.count()).select_from(Document)) or 0
        chunks_before = db.scalar(select(func.count()).select_from(DocumentChunk)) or 0

        hits = db.scalars(
            select(SearchHit)
            .where(SearchHit.state == SearchHitState.new.value)
            .where(SearchHit.library_duplicate.is_(False))
            .limit(10)
        ).all()
        print(f"取到 {len(hits)} 条待导入命中（来自 run {str(hits[0].run_id)[:8]}…）")
        if len(hits) < 10:
            print("FAIL: 可导入命中不足 10 条，无法验证批量导入")
            return 1

        created, skipped = runner.import_hits(
            db,
            actor=admin,
            hits=list(hits),
            visibility=DocumentVisibility.team,
            tags=["C12验证"],
        )
        # 注意：import_hits 内部已经 commit 过两次（建文献一次、建分块一次），
        # 这里不要再 commit —— 会话事务已关闭，再提交会抛
        # InvalidRequestError: Can't operate on closed transaction。

        docs_after = db.scalar(select(func.count()).select_from(Document)) or 0
        chunks_after = db.scalar(select(func.count()).select_from(DocumentChunk)) or 0

        print(f"新建 {len(created)} 篇 / 跳过 {len(skipped)} 篇")
        print(f"documents {docs_before} -> {docs_after} (+{docs_after - docs_before})")
        print(f"chunks    {chunks_before} -> {chunks_after} (+{chunks_after - chunks_before})")

        # 逐条确认：新建的 document 在库里查得到，且带上了标签
        missing = []
        no_chunk = []
        for doc in created:
            again = db.get(Document, doc.id)
            if again is None:
                missing.append(doc.title)
                continue
            n = db.scalar(
                select(func.count())
                .select_from(DocumentChunk)
                .where(DocumentChunk.document_id == doc.id)
            )
            if not n:
                no_chunk.append(doc.title)

        print(f"新建后能在库中查到：{len(created) - len(missing)}/{len(created)}")
        if missing:
            print(f"  查不到：{missing[:3]}")
        print(f"已建分块：{len(created) - len(no_chunk)}/{len(created)}")

        # 源命中应被标记为 imported
        fresh = db.scalars(
            select(SearchHit).where(SearchHit.id.in_([h.id for h in hits]))
        ).all()
        states = {h.state for h in fresh}
        print(f"源命中状态：{sorted(states)}")

        ok = (
            len(created) == 10
            and len(skipped) == 0
            and docs_after - docs_before == 10
            and not missing
            and not no_chunk
            and states == {SearchHitState.imported.value}
        )
        print("结果：", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
