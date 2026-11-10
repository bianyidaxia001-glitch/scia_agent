"""批量给库内文献补挂原文 PDF（数据侧增强）。

背景（RAG 体检实测）：开发库 2539 篇里 **0 篇有原文全文**——通过 DOI / 链接 / BibTeX 导入的
文献只有「题录 + 摘要」分块（source=metadata）。而用户手里即使有原文 PDF，重新上传也会被判为
「重复」并丢弃文件，全文永远进不了检索。本脚本把**你已经合法持有的 PDF 目录**批量挂到对应
文献上：抽取全文 → 重建分块 → 全文当场可检索（分块 source=pdf，`resolve_document_text` 优先用原文）。

匹配规则（**只认高置信匹配，匹配不到就如实报出，绝不猜测、绝不新建文献**）：
1. **DOI 精确匹配**：PDF 首页文本里识别出的 DOI → 库内 `documents.doi`（归一化后比较）；
2. **归一化标题精确匹配**：`title_key` 与库内一致（与去重模块同一口径）。

安全与可复现约束：
- 默认**跳过已有原文**的文献（`--overwrite` 才替换，替换会清理旧文件）；
- `--dry-run` 只做匹配不落盘，用于先看匹配率；
- 幂等可重跑；失败逐条如实记录（不改动文献状态、不留残留文件）；
- 只处理 PDF；扫描版（无文本层）会失败并明确报出，需另找文本版原文。

用法：
    cd backend
    $env:DATABASE_URL="sqlite+pysqlite:///./scia-dev.sqlite3"      # PowerShell
    python scripts/attach_fulltext.py --dir "D:\\papers" --dry-run      # 先看能匹配多少
    python scripts/attach_fulltext.py --dir "D:\\papers" --limit 200    # 分批真挂（可续跑）
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.document import Document
from app.models.user import User
from app.services import library
from app.services.metadata import (
    MetadataExtractionError,
    extract_pdf_metadata,
    normalize_doi,
    title_key,
)

logger = logging.getLogger("attach_fulltext")

MAX_PDF_BYTES = 50 * 1024 * 1024


@dataclass(slots=True)
class Stats:
    """逐类如实计数（匹配不到与失败分开统计，不把失败算作成功）。"""

    attached: int = 0
    skipped_has_fulltext: int = 0
    unmatched: int = 0
    failed: int = 0
    errors: dict[str, int] = field(default_factory=dict)

    def fail(self, reason: str) -> None:
        self.failed += 1
        self.errors[reason] = self.errors.get(reason, 0) + 1

    def report(self, *, dry_run: bool) -> None:
        print("=" * 92)
        print(
            f"补挂成功={self.attached} | 已有原文跳过={self.skipped_has_fulltext} | "
            f"未匹配到文献={self.unmatched} | 失败={self.failed}"
        )
        if self.errors:
            print("失败原因明细：")
            for reason, count in sorted(self.errors.items(), key=lambda item: -item[1]):
                print(f"  - {reason}：{count}")
        if dry_run:
            print("\n（dry-run：未写入数据库与文件存储；确认匹配情况后去掉 --dry-run 再跑）")


def match_document(db, *, doi: str | None, title: str | None) -> tuple[Document | None, str]:
    """按 DOI → 归一化标题匹配库内文献，返回 (文献, 匹配方式)。

    只做高置信匹配：DOI 归一化后相等，或标题归一化后相等（与去重同一口径）。
    匹配不到返回 (None, "none")，由调用方如实报告，**不做模糊猜测**。
    """
    normalized_doi = normalize_doi(doi)
    if normalized_doi:
        found = db.scalars(select(Document).where(Document.doi == normalized_doi).limit(1)).first()
        if found is not None:
            return found, "doi"

    key = title_key(title)
    if key:
        found = db.scalars(select(Document).where(Document.title_key == key).limit(1)).first()
        if found is not None:
            return found, "title"
    return None, "none"


def main() -> int:
    parser = argparse.ArgumentParser(description="批量给库内文献补挂原文 PDF（幂等）")
    parser.add_argument("--dir", required=True, help="存放原文 PDF 的目录（递归扫描）")
    parser.add_argument("--limit", type=int, default=0, help="本次最多处理多少个 PDF（0=不限）")
    parser.add_argument("--dry-run", action="store_true", help="只匹配不落盘")
    parser.add_argument("--overwrite", action="store_true", help="已有原文时也替换（默认跳过）")
    parser.add_argument("--verbose", action="store_true", help="打印逐条日志")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")
    settings = get_settings()
    root = Path(args.dir)
    if not root.is_dir():
        print(f"目录不存在：{root}")
        return 2

    pdfs = sorted(path for path in root.rglob("*.pdf") if path.is_file())
    if args.limit > 0:
        pdfs = pdfs[: args.limit]
    print(
        f"目标库={settings.database_url.split('///')[-1]} | 待处理 PDF={len(pdfs)} 个 | "
        f"dry-run={args.dry_run} | 覆盖已有原文={args.overwrite}"
    )

    stats = Stats()
    db = SessionLocal()
    try:
        for pdf_path in pdfs:
            try:
                metadata = extract_pdf_metadata(pdf_path)
            except MetadataExtractionError as exc:
                stats.fail(f"PDF 元数据抽取失败：{exc}")
                continue

            document, matched_by = match_document(db, doi=metadata.doi, title=metadata.title)
            if document is None:
                stats.unmatched += 1
                print(f"  未匹配：{pdf_path.name}（标题：{(metadata.title or '未识别')[:60]}）")
                continue

            if document.file_key and not args.overwrite:
                stats.skipped_has_fulltext += 1
                logger.info("已有原文，跳过：%s", document.title[:60])
                continue

            if args.dry_run:
                stats.attached += 1
                print(
                    f"  可补挂（{matched_by}）：{pdf_path.name} → "
                    f"{document.title[:60]}{'（将替换旧原文）' if document.file_key else ''}"
                )
                continue

            actor = db.get(User, document.owner_id)
            if actor is None:
                stats.fail("文献上传者已不存在，无法确定操作者")
                continue

            try:
                with pdf_path.open("rb") as handle:
                    _updated, chunks, replaced = library.attach_fulltext(
                        db,
                        actor=actor,
                        document=document,
                        stream=handle,
                        filename=pdf_path.name,
                        max_bytes=MAX_PDF_BYTES,
                    )
            except Exception as exc:  # noqa: BLE001 - 逐条记录，不中断整批
                db.rollback()
                stats.fail(f"补挂失败：{getattr(exc, 'code', type(exc).__name__)}")
                logger.warning("补挂失败：%s → %s", pdf_path.name, exc)
                continue

            stats.attached += 1
            logger.info(
                "补挂完成（%s）：%s → %s（%s 块，替换=%s）",
                matched_by,
                pdf_path.name,
                document.title[:50],
                chunks,
                replaced,
            )

        stats.report(dry_run=args.dry_run)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
