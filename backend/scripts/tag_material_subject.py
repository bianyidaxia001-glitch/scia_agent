"""给非金融文献统一打「材料科学」学科标签（A2 配套）。

## 为什么需要

11.15 会议决策 D-02：91 篇材料文献**全部保留**，金融作为追加。
但实测标签分布是：金融经济 106 / demo-seed 80 / 增材制造 4 / 检索导入 3 ——
**88 篇材料文献没有学科级标签**，只有 demo-seed 这种内部标记。

结果：前端做「按学科筛选」时，材料那一侧几乎是空的，筛选器看起来像坏了。

## 做法

凡是不带「金融经济」标签的文献，补一个「材料科学」。
判定依据是**反向排除**而不是关键词匹配：
这批数据是 11-08 之前抓的 LPBF / 增材制造语料（残余应力、孔隙、致密度），
与其用关键词猜，不如「非金融即材料」—— 这个库里只有这两个学科，是事实。

幂等：已经有该标签的不重复加。

用法：
    python backend/scripts/tag_material_subject.py --dry-run
    python backend/scripts/tag_material_subject.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
sys.path.insert(0, str(_HERE.parent))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.services.metadata.dedup import normalize_tags  # noqa: E402

FINANCE = "金融经济"
MATERIAL = "材料科学"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        docs = list(db.scalars(select(Document)).all())
        to_fix = [
            d
            for d in docs
            if FINANCE not in (d.tags or []) and MATERIAL not in (d.tags or [])
        ]
        print(f"总文献 {len(docs)} 篇，需补「{MATERIAL}」标签 {len(to_fix)} 篇")
        for d in to_fix[:6]:
            print(f"  · {d.title[:56]}")

        if args.dry_run:
            print("\n[dry-run] 不写库。")
            return 0

        for d in to_fix:
            tags = normalize_tags(list(d.tags or []) + [MATERIAL])
            d.tags = tags
            d.tags_text = "|" + "|".join(tags) + "|"
        db.commit()
        print(f"\n✓ 已补标签 {len(to_fix)} 篇")

        # 复核
        after = list(db.scalars(select(Document)).all())
        fin = sum(1 for d in after if FINANCE in (d.tags or []))
        mat = sum(1 for d in after if MATERIAL in (d.tags or []))
        both = sum(
            1 for d in after if FINANCE in (d.tags or []) and MATERIAL in (d.tags or [])
        )
        print(f"复核：金融 {fin} / 材料 {mat} / 两者都有 {both} / 总数 {len(after)}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
