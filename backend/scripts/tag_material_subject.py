"""判定并落库文献学科（B9-7）。

## 这个脚本以前干的事（以及为什么必须改）

原版叫 `tag_material_subject.py`，逻辑是「**非金融即材料**」，注释里写：

> 与其用关键词猜，不如「非金融即材料」—— 这个库里只有这两个学科，是事实。

2026-12 那句话**不再成立**了：系统要卖给财经院校和其他高校，库里有医学、教育、
计算机的文献。同一份逻辑现在会把一篇临床医学论文标成「材料科学」，后果是
建图时走增材制造词典、抽出 0 个实体、图谱静默空白 —— 而且**没有任何报错**。

新逻辑是**三级判定**（见 `services/domain/subject_detection.py`）：

| 级 | 依据 | 落库 `subject_source` |
|---|---|---|
| ① | `--declare` 显式指定（批量导入时用） | `declared` |
| ② | 已有学科标签（材料科学 / 金融经济 / …） | `tag` |
| ③ | LLM 按标题+摘要判 | `llm` 或 **`pending`**（置信度 < 0.7） |

判不出来就记 `pending`，**不硬打一个标签**。宁可说「不确定」，也不打错标。

## 为什么保留原文件名

`AGENTS.md`、`_决策_1115会议.md`、几份排查记录都引用了 `tag_material_subject.py`。
改名会让那些引用失效。所以文件名不动，只把行为与说明改对，并在脚本里
写清「它现在不只处理材料」。

## 三种用法

```bash
# 看会怎么判（不写库，也不调模型 —— 只跑前两级）
python backend/scripts/tag_material_subject.py --dry-run

# 真判（缺学科的走 LLM），写库
python backend/scripts/tag_material_subject.py

# 强制重判（换了模型、或之前判错了）
python backend/scripts/tag_material_subject.py --force

# 只处理某一批（先小规模试，确认判得对再全量）
python backend/scripts/tag_material_subject.py --limit 5
```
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
from app.services.domain import ontology_adapters  # noqa: E402
from app.services.domain import subject_detection as sd  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只看前两级判定，不调模型不写库")
    ap.add_argument("--force", action="store_true", help="已有可信判定也重判")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 篇（0 = 全部）")
    ap.add_argument("--declare", default=None, help="把这些文献的学科强制指定为 X")
    ap.add_argument("--tag-only", action="store_true", help="只跑标签级判定，不调模型")
    args = ap.parse_args()

    registry = ontology_adapters.registry()
    db = SessionLocal()
    try:
        docs = list(db.scalars(select(Document)).all())
        todo = []
        for d in docs:
            if args.force:
                todo.append(d)
            elif d.subject_source in (sd.SOURCE_DECLARED, sd.SOURCE_TAG, sd.SOURCE_LLM) and d.subject:
                continue
            else:
                todo.append(d)
        if args.limit:
            todo = todo[: args.limit]

        print(f"总文献 {len(docs)} 篇，待判定 {len(todo)} 篇")
        print(f"候选学科 {len(sd.candidates(registry))} 个："
              f"{'、'.join(sd.candidates(registry)[:8])} …")
        print()

        if args.dry_run:
            # dry-run 只跑前两级：不调模型，所以不会产生费用，也不写库
            counts: dict[str, int] = {}
            for d in todo:
                det = sd.detect_for_document(d, registry=registry, declared=args.declare)
                key = det.subject or "(判不出)"
                counts[key] = counts.get(key, 0) + 1
            print("[dry-run] 前两级判定分布（未调模型）：")
            for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
                print(f"  {k:16} {v:>4} 篇")
            unresolved = counts.get("(判不出)", 0)
            print(f"\n[dry-run] 其中 {unresolved} 篇需要 LLM 判定（真跑时会调模型）")
            return 0

        changed = 0
        pending = 0
        by_subject: dict[str, int] = {}
        for i, d in enumerate(todo, 1):
            if args.tag_only:
                det = sd.detect_for_document(d, registry=registry, declared=args.declare)
                if det.source == sd.SOURCE_LLM:
                    det = sd.Detection(None, 0.0, sd.SOURCE_PENDING, "tag-only 模式跳过模型")
            else:
                det = sd.resolve(
                    db, d, registry=registry, declared=args.declare, force=args.force
                )
            sd.apply_detection(db, d, det)
            changed += 1
            key = det.subject or "(判不出)"
            by_subject[key] = by_subject.get(key, 0) + 1
            if det.effective_source == sd.SOURCE_PENDING:
                pending += 1
            mark = "?" if det.effective_source == sd.SOURCE_PENDING else " "
            print(f"  [{i}/{len(todo)}] {mark} {d.title[:40]:42} → "
                  f"{det.subject or '未定':10} {det.confidence:.2f} {det.effective_source}")

        db.commit()
        print(f"\n✓ 已判定 {changed} 篇（其中 {pending} 篇待确认）")
        print("\n学科分布：")
        for k, v in sorted(by_subject.items(), key=lambda kv: -kv[1]):
            print(f"  {k:16} {v:>4} 篇")

        stats = sd.subject_stats(db)
        print(f"\n复核：subject_source 分布 {stats['by_source']}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
