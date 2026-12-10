"""零回归 A/B：跑一次建图，把结果 dump 成 JSON（B9-16 用）。

## 为什么要独立脚本 + subprocess

B9-16 要证明「改造后材料/金融的图与改造前逐项相同」。最硬的证法是
**真的用改造前的代码跑一遍**，而不是「我记得原来是 186」那种口述数字。

做法：编排脚本 `_b9_zero_regression.py` 先 `git show <改造前commit>:...graph.py`
**覆盖**当前文件，跑本脚本，再恢复。用文件替换而不是 `sys.path` hack ——
后者会让整个 `app` 包被当成命名空间包，`app.models` 都加载不到（试过）。

## 为什么每个版本用一个独立的库副本

`build_graph` 是**整体重建**（进来就删光未锁定的实体/关系），会写库。
用同一个副本跑两遍的话，第二遍是在第一遍的结果上重建 ——
虽然理论上幂等，但一旦真有差异就分不清是代码差异还是脏数据。

所以：旧代码跑 A 副本，新代码跑 B 副本，两边初始状态完全相同。

## dump 什么

不只总数，还要**类型分布**和**Top10 实体**。原因：
- 总数相同但类型分布不同 = 有实体被归到别的类型，是静默错误
- 总数相同但 Top10 不同 = 有实体合并/拆分了，同样是静默错误
计划表里 B9-16 的判据就是「实体数、关系数、类型分布、Top10 实体逐项相同」。

用法：
    python _b9_zr_dump.py --db <sqlite> --out <json> --label <名字>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default="")
    args = ap.parse_args()

    db_path = Path(args.db).resolve()
    os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{db_path.as_posix()}"
    os.environ.setdefault("ENV", "dev")
    os.environ.setdefault("SECRET_KEY", "b9-zr-only-secret-key-0123456789abcdefghij")
    sys.path.insert(0, str(ROOT / "backend"))

    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.document import Document
    from app.models.domain import GraphEntity, GraphRelation
    from app.models.user import User
    from app.services.domain import graph as graph_service

    # 校验真的加载到了期望的模块（防止 sys.path 顺序没生效、A/B 跑成同一个版本）
    used = Path(graph_service.__file__).resolve()
    print(f"[{args.label}] graph.py = {used}")

    db = SessionLocal()
    try:
        user = db.scalars(select(User).where(User.role == "admin")).first()
        docs = list(db.scalars(select(Document)).all())
        stats = graph_service.build_graph(db, actor=user, documents=docs)

        ents = list(db.scalars(select(GraphEntity)).all())
        rels = list(db.scalars(select(GraphRelation)).all())
        name_of = {e.id: e.display_name for e in ents}

        # **代码指纹**：证明 A/B 两边跑的确实是不同版本的 graph.py。
        # 没有它的话，「186→186 零回归」可能只是同一个代码跑了两遍（A/A），
        # 那样的比对什么也没证明。报告里要把这两个数摊开给读者看。
        import hashlib

        graph_bytes = used.read_bytes()
        payload = {
            "label": args.label,
            "graph_file": str(used),
            "graph_sha256": hashlib.sha256(graph_bytes).hexdigest(),
            "graph_size": len(graph_bytes),
            "documents": len(docs),
            "build_stats": {
                k: stats.get(k)
                for k in (
                    "documents_processed",
                    "entities_created",
                    "relations_created",
                    "entity_total",
                    "relation_total",
                    "locked_entities_preserved",
                    "locked_relations_restored",
                )
            },
            # 实体：按 (类型, 名称) 排序，附带提及/文献计数 —— 计数变了也是回归
            "entities": sorted(
                (
                    {
                        "type": e.entity_type,
                        "name": e.display_name,
                        "mentions": e.mention_count,
                        "documents": e.document_count,
                    }
                    for e in ents
                ),
                key=lambda x: (x["type"], x["name"]),
            ),
            # 关系：按 (主体名, 谓词, 客体名) 排序
            "relations": sorted(
                (
                    {
                        "subject": name_of.get(r.subject_id, "?"),
                        "subject_type": next(
                            (e.entity_type for e in ents if e.id == r.subject_id), "?"
                        ),
                        "predicate": r.predicate,
                        "object": name_of.get(r.object_id, "?"),
                        "object_type": next(
                            (e.entity_type for e in ents if e.id == r.object_id), "?"
                        ),
                        "support": r.support_count,
                        "confidence": round(r.confidence, 4),
                    }
                    for r in rels
                ),
                key=lambda x: (x["subject"], x["predicate"], x["object"]),
            ),
            "type_distribution": dict(
                sorted(Counter(e.entity_type for e in ents).items())
            ),
            "predicate_distribution": dict(
                sorted(Counter(r.predicate for r in rels).items())
            ),
            "top10_entities": [
                {"name": e.display_name, "type": e.entity_type, "mentions": e.mention_count}
                for e in sorted(ents, key=lambda x: (-x.mention_count, x.display_name))[:10]
            ],
        }

        Path(args.out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        print(f"[{args.label}] graph.py {len(graph_bytes)} 字节 sha={payload['graph_sha256'][:12]}…")
        print(
            f"[{args.label}] 实体 {len(ents)} / 关系 {len(rels)} → {args.out}"
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
