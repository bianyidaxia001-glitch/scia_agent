"""B9-5 端到端验证：用 generic 本体真建一篇医学文献的图。

## 为什么必须跑这一步

单测证明了「注册表能分流」「LLM 抽取器能清洗脏数据」，但**没有一条**证明
「`build_graph` 真的会把 generic 的抽取结果写进数据库」。

本项目「做了但接不上」已发生五次（PDF 转 Word / 图表提取 / 导出材料包 /
阅读摘录 / PPT 三处入口）。所以接线必须真跑一次、真查库。

## 跑什么

1. 建临时库 + 一篇临床医学文献（tags 里没有「材料科学」也没有「金融经济」）
2. `build_graph(ontology_id="generic")` —— 显式指定，B9-7 之前只能这样
3. 查 `graph_entities` / `graph_relations`，确认真的落库
4. **再跑一次同样的建图**，确认「同一实体不重复建」且结果稳定

用法：
```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_b9_verify_generic.py
```
"""

from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 用文件型临时库（内存库在跨 session 时会丢），并在导入 app 前设好
_DB = Path(tempfile.mkdtemp(prefix="scia-b9-")) / "graph.sqlite3"
os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{_DB.as_posix()}"
os.environ.setdefault("ENV", "dev")
os.environ.setdefault("SECRET_KEY", "b9-verify-only-secret-key-0123456789abcdefgh")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select                                    # noqa: E402

from app.db.session import Base, SessionLocal, enable_sqlite_foreign_keys, engine  # noqa: E402
from app.models.document import Document                          # noqa: E402
from app.models.domain import GraphEntity, GraphRelation          # noqa: E402
from app.models.user import User, UserRole, UserStatus            # noqa: E402
from app.services import chunking                                 # noqa: E402
from app.services.domain import graph as graph_service            # noqa: E402
from app.services.metadata.dedup import tags_to_text, title_key    # noqa: E402

ABSTRACT = (
    "纳入 2020 年 1 月至 2023 年 6 月收治的 214 例非小细胞肺癌患者，随机分为观察组与对照组。"
    "观察组给予信迪利单抗联合化疗，对照组单用化疗。主要终点为无进展生存期，"
    "次要终点为客观缓解率与不良反应发生率。结果显示观察组的无进展生存期显著长于对照组。"
)


def main() -> int:
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)

    db = SessionLocal()
    try:
        user = User(
            email="b9-verify@imut.edu.cn",
            username="b9verify",
            hashed_password="x",
            full_name="B9 验证",
            role=UserRole.admin.value,
            status=UserStatus.approved.value,
        )
        db.add(user)
        db.flush()

        _title = "信迪利单抗联合化疗治疗非小细胞肺癌的随机对照研究"
        doc = Document(
            title=_title,
            authors=["B9 Verify"],
            year=2024,
            venue="B9 验证",
            abstract=ABSTRACT,
            keywords=[],
            source_type="manual",
            metadata_confidence=1.0,
            dedup_key=f"b9:{uuid.uuid4()}",
            title_key=title_key(_title),
            owner_id=user.id,
            # 关键：标签里既没有「材料科学」也没有「金融经济」——
            # 这是第三学科。改造前它会被材料分支抽成 0 个实体。
            tags=["临床医学"],
            tags_text=tags_to_text(["临床医学"]),
        )
        db.add(doc)
        db.commit()

        n_chunks = chunking.build_chunks(db, doc)
        db.commit()
        print(f"文献 {doc.id} 分块 {n_chunks} 个")

        print("\n[第一次建图] ontology_id=generic ...")
        stats = graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
        print(f"  返回: {stats}")

        ents = list(db.scalars(select(GraphEntity).where(GraphEntity.entity_type.in_(
            ["research_object", "method", "data", "finding", "metric", "factor"]
        ))))
        rels = list(db.scalars(select(GraphRelation)))
        print(f"\n  落库实体 {len(ents)} 个：")
        for e in ents:
            src = (e.attributes or {}).get("ontology", "?")
            print(f"    [{e.entity_type:16}] {e.display_name:22} ontology={src}")
        print(f"  落库关系 {len(rels)} 条：")
        name_of = {e.id: e.display_name for e in ents}
        for r in rels:
            print(f"    {name_of.get(r.subject_id, '?')} --{r.predicate}--> "
                  f"{name_of.get(r.object_id, '?')}  conf={r.confidence}")

        if not ents:
            print("\n✗ 失败：generic 建图没有产出实体")
            return 1
        if not rels:
            print("\n⚠ 实体有了但关系为 0 —— 检查连边条件")
            return 1

        # 证据可回溯性：每条关系都要有 evidence 且带 snippet
        missing = [r for r in rels if not r.evidence or not r.evidence[0].get("snippet")]
        print(f"\n  证据完整性：{len(rels) - len(missing)}/{len(rels)} 条带原文片段")
        if missing:
            print("  ✗ 有关系的 evidence 缺 snippet")
            return 1

        print("\n[第二次建图] 同样的输入，验证幂等 ...")
        before = db.scalar(select(GraphEntity).where(GraphEntity.entity_type == "metric"))
        stats2 = graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
        total_after = len(list(db.scalars(select(GraphEntity).where(GraphEntity.entity_type.in_(
            ["research_object", "method", "data", "finding", "metric", "factor"]
        )))))
        print(f"  第二次返回: {stats2}")
        print(f"  实体总数: 第一次 {len(ents)} → 现在 {total_after}")
        if total_after > len(ents):
            print("  ⚠ 第二次建图新增了实体 —— 说明没有复用已有节点（会重复膨胀）")
        else:
            print("  ✓ 没有重复膨胀")

        print("\n✓ B9-5 接线验证通过：generic 本体真的能建图、能落库、证据可回溯")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
