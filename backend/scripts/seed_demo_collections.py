"""演示库的示例集合（M1-1，2026-12-19）：给 member-a 建 3 个根集合 + 1 个子集合。

## 为什么要有这个脚本

好用化改造批次 1 要演示「Zotero 式集合树」，交付库里得先有东西 ——
否则点开就是空树（同 R1 补 4 张空表的教训）。

## 建什么（按标题关键词认领，不写死 id）

| 集合 | 认领规则（标题包含） | 预期 |
|---|---|---:|
| 票据市场一体化 | `票据` 或 `金融市场一体化` | 7 篇 |
| └ 监管距离（子集合） | `监管距离` | 2 篇 |
| 企业违规与治理 | `fraud`（不分大小写）或 `违规` 或 `misconduct` | 25 篇 → 封顶 20 |
| ESG | `ESG` | 7 篇 |

## 幂等

集合按 (owner, parent, name) 找，已有就复用；文献用「已在集合里就跳过」（同
`collection_service.add_documents` 的幂等语义）。重复执行不会重复加。

## 用法

    python backend/scripts/seed_demo_collections.py            # 写入演示库
    python backend/scripts/seed_demo_collections.py --dry-run  # 只看会改什么
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.collection import Collection  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import collection as collection_service  # noqa: E402
from app.services import library as library_service  # noqa: E402

OWNER_EMAIL = "member-a@imut.edu.cn"

#: (父集合名 or None, 集合名, [关键词...]，任一命中即算；上限)
TREE: list[tuple[str | None, str, list[str], int]] = [
    (None, "票据市场一体化", ["票据", "金融市场一体化"], 30),
    ("票据市场一体化", "监管距离", ["监管距离"], 30),
    (None, "企业违规与治理", ["fraud", "违规", "misconduct"], 20),
    (None, "ESG", ["ESG"], 30),
]


def _find(db, owner_id, parent_id, name) -> Collection | None:
    stmt = select(Collection).where(Collection.owner_id == owner_id, Collection.name == name)
    stmt = stmt.where(
        Collection.parent_id.is_(None) if parent_id is None else Collection.parent_id == parent_id
    )
    return db.scalar(stmt.limit(1))


def main() -> int:
    ap = argparse.ArgumentParser(description="给演示库建示例集合")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        owner = db.scalar(select(User).where(User.email == OWNER_EMAIL))
        if owner is None:
            print(f"✗ 找不到账号 {OWNER_EMAIL}")
            return 2
        docs = list(
            db.scalars(
                select(Document)
                .where(library_service.visible_condition(owner))
                .order_by(Document.created_at.desc())
            )
        )
        print(f"候选文献（{OWNER_EMAIL} 可见）：{len(docs)} 篇")

        created: dict[str, Collection] = {}
        for parent_name, name, keywords, cap in TREE:
            parent = created.get(parent_name) if parent_name else None
            parent_id = parent.id if parent is not None else None
            existing = _find(db, owner.id, parent_id, name)
            matched = [
                doc
                for doc in docs
                if any(kw.lower() in (doc.title or "").lower() for kw in keywords)
            ][:cap]
            print(
                f"  {'[有]' if existing else '[新]'} {name}"
                f"（父={parent_name or '根'}）命中 {len(matched)} 篇"
            )
            if args.dry_run:
                created[name] = existing  # type: ignore[assignment]
                continue
            if existing is None:
                existing = collection_service.create_collection(
                    db, owner, name=name, parent_id=parent_id
                )
            created[name] = existing
            changed, skipped = collection_service.add_documents(
                db, owner, existing.id, [doc.id for doc in matched]
            )
            print(f"        +{changed} 新增 / {skipped} 跳过")
        print("✓ 完成" if not args.dry_run else "（dry-run，未写库）")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
