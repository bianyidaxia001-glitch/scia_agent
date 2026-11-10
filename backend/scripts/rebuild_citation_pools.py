"""重建所有论文草稿的引用池快照并重渲染参考文献章（一次性数据修复）。

背景：引用池里的 `formatted` 是**入池那一刻**的快照（`paper.add_citation`
只算一次，渲染时直接用池里的缓存，避免每次都回查文献表）。这个设计本身
合理，但 `_format_authors_gbt` 的双句号 bug 修复后，修复前入池的条目
仍是旧的 `et al..`，不会自动更新。

本脚本按**当前规则**重算每篇草稿引用池里每条 `formatted` 与 `cite_key`，
再整体写回（JSON 列必须整体赋值）并重渲染参考文献章。引用的
`document_id` 与池顺序不动 —— 正文里的 `[n]` 编号因此不受影响。

安全约束：
- **幂等**：重算结果与快照一致时不写库（revision 不涨）；
- 文献被物理删除的条目（document_id 查不到）**跳过并保留原快照**，
  不擅自移除 —— 那是引用池业务该走的「移除引用」流程；
- `--dry-run` 只统计不改库。

用法：
    cd backend
    python scripts/rebuild_citation_pools.py --dry-run   # 先看会影响多少
    python scripts/rebuild_citation_pools.py             # 真跑
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import SessionLocal  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.paper import PaperDraft  # noqa: E402
from app.services import paper as paper_service  # noqa: E402
from app.services import citation_format  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只统计不写库")
    args = parser.parse_args()

    drafts = 0
    entries_checked = 0
    entries_updated = 0
    entries_missing_doc = 0
    sections_rerendered = 0

    db = SessionLocal()
    try:
        draft_list = list(db.scalars(select(PaperDraft)))
        for draft in draft_list:
            pool = paper_service._pool_of(draft)  # noqa: SLF001 - 运维脚本复用内部约定
            if not pool:
                continue
            drafts += 1
            changed = False
            for item in pool:
                entries_checked += 1
                raw_id = item.get("document_id")
                try:
                    doc = db.get(Document, uuid.UUID(str(raw_id)))
                except ValueError:
                    doc = None
                if doc is None:
                    # 文献已被删除：保留原快照，只如实计数
                    entries_missing_doc += 1
                    continue
                year = str(doc.year) if doc.year else "nd"
                new_formatted = paper_service._format_entry(doc)  # noqa: SLF001
                new_key = citation_format._bibtex_key(doc, year) + str(  # noqa: SLF001
                    pool.index(item) + 1
                )
                if new_formatted != item.get("formatted") or new_key != item.get("cite_key"):
                    item["formatted"] = new_formatted
                    item["cite_key"] = new_key
                    entries_updated += 1
                    changed = True

            if not changed:
                continue

            if not args.dry_run:
                paper_service._set_pool(draft, pool)  # noqa: SLF001
                section = paper_service.refresh_references_section(db, draft, pool)
                if section is not None:
                    sections_rerendered += 1

        if args.dry_run:
            db.rollback()
        else:
            db.commit()
    finally:
        db.close()

    action = "（dry-run，未写库）" if args.dry_run else "（已提交）"
    print(f"扫描草稿 {drafts} 篇 {action}")
    print(f"  引用条目检查 {entries_checked} 条：待更新 {entries_updated}，文献已删除保留原样 {entries_missing_doc}")
    if not args.dry_run:
        print(f"  重渲染参考文献章 {sections_rerendered} 章")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
