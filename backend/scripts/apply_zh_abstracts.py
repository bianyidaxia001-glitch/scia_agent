"""把中文摘要追加到文献 abstract 末尾（演示增强脚本）。

## 为什么是「追加」而不是「替换」

`app/services/query_expansion.py` 做的是**单向**跨语言扩展：只把中文术语映射成英文检索词，
没有英→中映射。因此：
- 若**替换**英文摘要为中文，英文查询（如 "porosity"）将无法命中正文，检索退化；
- 若**追加**中文摘要，中英文查询都能命中，且英文原文完整保留，引用溯源不受影响。

故本脚本固定采用追加模式：`abstract = 英文原文 + "\n\n" + 【中文摘要】…`。

## 幂等

以「已含中文摘要标记」判重，重复执行只跳过不覆盖。若中文摘要需要修订，
用 `--force` 重写（先剥离旧的中文段再写入新内容，不会叠加）。

## 入库后必须重建分块

分块是检索的最小单位，摘要变更后必须 `chunking.build_chunks` 重建，
否则新内容检索不到（重建幂等，只影响该篇）。

## 用法

    cd backend
    $env:DATABASE_URL="sqlite+pysqlite:///../data/scia_demo.sqlite3"

    # 1) 先看会改哪些（不写库）
    python scripts/apply_zh_abstracts.py --file zh_abstracts.json --dry-run

    # 2) 真写 + 重建分块
    python scripts/apply_zh_abstracts.py --file zh_abstracts.json

    # 3) 修订中文摘要后强制重写
    python scripts/apply_zh_abstracts.py --file zh_abstracts.json --force
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.document import Document
from app.services import chunking
from app.services.metadata.dedup import normalize_doi

logger = logging.getLogger("apply_zh_abstracts")

MARKER = "【中文摘要】"
SEPARATOR = "\n\n"


@dataclass(slots=True)
class Stats:
    """逐类如实计数。"""

    total_items: int = 0
    applied: int = 0
    skipped_has_marker: int = 0
    not_found: int = 0
    failed: int = 0
    chunks_built: int = 0
    errors: dict[str, int] = field(default_factory=dict)
    applied_titles: list[tuple[str, int]] = field(default_factory=list)

    def fail(self, reason: str) -> None:
        self.failed += 1
        self.errors[reason] = self.errors.get(reason, 0) + 1

    def report(self) -> None:
        print("=" * 96)
        print(
            f"清单条目={self.total_items} | 写入={self.applied} | "
            f"已有中文摘要跳过={self.skipped_has_marker} | 库中找不到={self.not_found} | 失败={self.failed}"
        )
        print(f"重建分块：{self.chunks_built} 块")
        if self.errors:
            print("失败原因明细：")
            for reason, count in sorted(self.errors.items(), key=lambda item: -item[1]):
                print(f"  - {reason}：{count}")
        if self.applied_titles:
            print("已写入清单（标题 | 写入后摘要总长）：")
            for title, size in self.applied_titles:
                print(f"  · {title[:74]}  ({size})")


def _strip_old_zh(abstract: str) -> str:
    """剥离此前写入的中文摘要段，避免 --force 反复叠加。"""
    index = abstract.find(SEPARATOR + MARKER)
    if index >= 0:
        return abstract[:index]
    return abstract


def _find_document(db, *, doi: str | None, title_key: str | None) -> Document | None:
    """按 DOI 优先、标题片段兜底定位文献。"""
    if doi:
        normalized = normalize_doi(doi)
        if normalized:
            found = db.scalar(select(Document).where(Document.doi == normalized))
            if found is not None:
                return found
    if title_key:
        found = db.scalar(
            select(Document).where(Document.title.like(f"{title_key}%")).order_by(Document.year)
        )
        if found is not None:
            return found
    return None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="把中文摘要追加到文献 abstract 末尾并重建分块（幂等）"
    )
    parser.add_argument("--file", required=True, help="中文摘要 JSON 文件路径")
    parser.add_argument("--dry-run", action="store_true", help="只匹配与预览，不写库")
    parser.add_argument(
        "--force", action="store_true", help="覆盖已有中文摘要（会先剥离旧中文段）"
    )
    parser.add_argument("--verbose", action="store_true", help="打印逐篇明细")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    source = Path(args.file)
    if not source.exists():
        raise SystemExit(f"找不到文件：{source}")
    payload = json.loads(source.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, dict) else payload
    if not items:
        raise SystemExit("JSON 里没有 items 数组")

    get_settings()
    stats = Stats(total_items=len(items))
    db = SessionLocal()
    try:
        for item in items:
            doi = (item.get("doi") or "").strip() or None
            title_key = (item.get("title_key") or "").strip() or None
            zh = (item.get("zh") or "").strip()
            if not zh:
                stats.fail("中文摘要为空")
                continue

            document = _find_document(db, doi=doi, title_key=title_key)
            if document is None:
                stats.not_found += 1
                print(f"  × 库中找不到：doi={doi} title_key={title_key}")
                continue

            original = document.abstract or ""
            if MARKER in original and not args.force:
                stats.skipped_has_marker += 1
                logger.debug("已有中文摘要，跳过：%s", document.title[:60])
                continue

            base = _strip_old_zh(original) if args.force else original
            merged = f"{base}{SEPARATOR}{zh}" if base.strip() else zh

            if args.dry_run:
                stats.applied += 1
                stats.applied_titles.append((document.title, len(merged)))
                if args.verbose:
                    print(f"    · [预览] {document.title[:66]} → {len(original)} → {len(merged)} 字符")
                continue

            try:
                document.abstract = merged
                db.commit()
                db.refresh(document)
            except Exception as exc:  # noqa: BLE001 - 单条失败不中断
                db.rollback()
                stats.fail(f"写库失败：{type(exc).__name__}")
                continue

            stats.applied += 1
            stats.applied_titles.append((document.title, len(merged)))

            try:
                built = chunking.build_chunks(db, document)
                stats.chunks_built += built or 0
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                stats.fail(f"重建分块失败：{type(exc).__name__}")

            if args.verbose:
                print(f"    · [写入] {document.title[:66]}（分块重建完成）")
    finally:
        db.close()

    stats.report()
    if args.dry_run:
        print("\n（dry-run：未写库、未重建分块）")
    if stats.failed and not stats.applied:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
