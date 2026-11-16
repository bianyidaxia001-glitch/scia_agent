"""重建「有 PDF 全文」文献的分块（PDF 折行还原上线后的一次性补偿）。

## 为什么需要跑一次

`chunking.resolve_document_text` 现在会在切块前调用 `text_fold.unfold_pdf_lines`
还原排版折行。但分块是**建库时就落盘的产物**，改代码不会自动改已有数据 ——
已有分块里仍留着「一行一个换行」的旧文本（块均值虽接近 800 字，但内容里
每隔几十字就有换行，检索片段读不成句，喂给模型的上下文也被切碎）。

新上传的文献自动走新逻辑，存量要重建一次。

## 默认跳过「有抽取结果」的文献（重要）

`process_parameters`（576 条）与 `defect_annotations`（348 条）的定位锚点是
`document_id + char_start/char_end`，即**相对全文归一化文本的字符位置**。

折行还原会删掉换行符，文本变短 —— 旧的 char_start/char_end 全部偏后，
工艺参数/缺陷标注的高亮定位会错位。所以默认只重建**没有被抽取结果引用**的文献，
避免把已有数据搞乱。真要让全部文献都干净，得在重建之后重跑抽取
（`app/services/extract`），那是另一件事。

用法：
    cd backend
    python scripts/rebuild_pdf_chunks.py --dry-run     # 先看会重建哪些
    python scripts/rebuild_pdf_chunks.py               # 只重建安全的
    python scripts/rebuild_pdf_chunks.py --force       # 连有抽取结果的也重建（位置会错位）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))

from sqlalchemy import func, select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.domain import DefectAnnotation, ProcessParameter  # noqa: E402
from app.services import chunking  # noqa: E402


def _anchor_counts(db, document_id) -> tuple[int, int]:
    """该文献有多少条工艺参数 / 缺陷标注（决定能不能安全重建）。"""
    parameters = db.scalar(
        select(func.count())
        .select_from(ProcessParameter)
        .where(ProcessParameter.document_id == document_id)
    )
    defects = db.scalar(
        select(func.count())
        .select_from(DefectAnnotation)
        .where(DefectAnnotation.document_id == document_id)
    )
    return int(parameters or 0), int(defects or 0)


def main() -> int:
    parser = argparse.ArgumentParser(description="重建有 PDF 全文的文献分块")
    parser.add_argument("--dry-run", action="store_true", help="只列出会重建哪些，不写库")
    parser.add_argument(
        "--force",
        action="store_true",
        help="连有工艺参数/缺陷标注的文献也重建（其字符位置会与旧数据错位）",
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        documents = list(
            db.scalars(
                select(Document).where(Document.file_key.is_not(None)).order_by(Document.title)
            ).all()
        )
        print(f"有全文的文献：{len(documents)} 篇")

        rebuilt = 0
        skipped = 0
        total_before = total_after = 0
        for document in documents:
            parameters, defects = _anchor_counts(db, document.id)
            anchored = parameters + defects
            before = chunking.chunk_count(db, document.id)

            if anchored and not args.force:
                print(
                    f"  跳过（已有 {parameters} 条工艺参数 / {defects} 条缺陷标注，"
                    f"重建会让字符位置错位）：{document.title[:44]}"
                )
                skipped += 1
                continue

            if args.dry_run:
                print(f"  [dry-run] {before:3d} 块  {document.title[:50]}")
                continue

            after = chunking.build_chunks(db, document)
            total_before += before
            total_after += after
            rebuilt += 1
            print(f"  {before:3d} → {after:3d} 块  {document.title[:50]}")

        if args.dry_run:
            print(f"可重建 {len(documents) - skipped} 篇，跳过 {skipped} 篇")
        else:
            print(
                f"已重建 {rebuilt} 篇（{total_before} → {total_after} 块），跳过 {skipped} 篇"
            )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
