"""B9-6 验证：「不重抽」是否真的生效。

## 验证什么

1. 第一次建图 → 调模型，写缓存
2. 第二次建图（同一文献）→ **一次模型都不该调**，结果必须与第一次**完全相同**
3. 换版本 → 应重新调模型
4. 关系数不能漂移 —— 这正是 B9-6 要解决的问题

## 怎么证明「没调模型」

`llm.chat_json` 打一个计数器 monkeypatch。如果第二次建图计数不涨，
就是真的没调，不是"调了但结果碰巧一样"。

用法：
```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_b9_verify_cache.py
```
"""

from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_DB = Path(tempfile.mkdtemp(prefix="scia-b9c-")) / "cache.sqlite3"
os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{_DB.as_posix()}"
os.environ.setdefault("ENV", "dev")
os.environ.setdefault("SECRET_KEY", "b9-cache-verify-secret-key-0123456789abcdef")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select                                       # noqa: E402

from app.db.session import Base, SessionLocal, enable_sqlite_foreign_keys, engine  # noqa: E402
from app.models.document import Document                            # noqa: E402
from app.models.domain import GraphEntity, GraphRelation            # noqa: E402
from app.models.user import User, UserRole, UserStatus              # noqa: E402
from app.services import chunking, llm                              # noqa: E402
from app.services.domain import extraction_cache                    # noqa: E402
from app.services.domain import graph as graph_service              # noqa: E402
from app.services.domain import llm_extraction                      # noqa: E402
from app.services.metadata.dedup import tags_to_text, title_key      # noqa: E402

ABSTRACT = (
    "纳入 2020 年 1 月至 2023 年 6 月收治的 214 例非小细胞肺癌患者，随机分为观察组与对照组。"
    "观察组给予信迪利单抗联合化疗，对照组单用化疗。主要终点为无进展生存期，"
    "次要终点为客观缓解率与不良反应发生率。结果显示观察组的无进展生存期显著长于对照组。"
)

# 计数器：证明「没调模型」
CALLS = {"n": 0}
_real_chat_json = llm.chat_json


def counting_chat_json(*args, **kwargs):
    CALLS["n"] += 1
    return _real_chat_json(*args, **kwargs)


llm.chat_json = counting_chat_json


def snapshot(db):
    """按**名字**快照，不按 UUID。

    每次建图都会重建实体行、UUID 全变 —— 用 UUID 比会误报「结果不一致」
    （第一版就这么错了，差点把正常行为判成 bug）。
    链路是否稳定要看「哪些概念、哪些关系」，那才是用户看到的东西。
    """
    by_id: dict = {
        e.id: e.display_name for e in db.scalars(select(GraphEntity)).all()
    }
    ents = sorted((e.entity_type, e.display_name) for e in db.scalars(select(GraphEntity)).all())
    rels = sorted(
        (by_id.get(r.subject_id, "?"), r.predicate, by_id.get(r.object_id, "?"))
        for r in db.scalars(select(GraphRelation)).all()
    )
    return ents, rels


def main() -> int:
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)

    db = SessionLocal()
    try:
        user = User(
            email="b9c@imut.edu.cn", username="b9cache", hashed_password="x",
            full_name="B9 缓存验证", role=UserRole.admin.value,
            status=UserStatus.approved.value,
        )
        db.add(user)
        db.flush()
        title = "信迪利单抗联合化疗治疗非小细胞肺癌的随机对照研究"
        doc = Document(
            title=title, authors=[], year=2024, venue="验证", abstract=ABSTRACT,
            keywords=[], source_type="manual", metadata_confidence=1.0,
            dedup_key=f"b9c:{uuid.uuid4()}", title_key=title_key(title),
            tags=["临床医学"], tags_text=tags_to_text(["临床医学"]),
            owner_id=user.id,
        )
        db.add(doc)
        db.commit()
        chunking.build_chunks(db, doc)
        db.commit()

        # ---- 第一次：应调模型
        CALLS["n"] = 0
        s1 = graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
        calls_1 = CALLS["n"]
        snap_1 = snapshot(db)
        print(f"[第 1 次] 模型调用 {calls_1} 次，实体 {len(snap_1[0])}，关系 {len(snap_1[1])}")

        # ---- 第二次：应完全不调模型，结果必须一致
        CALLS["n"] = 0
        s2 = graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
        calls_2 = CALLS["n"]
        snap_2 = snapshot(db)
        print(f"[第 2 次] 模型调用 {calls_2} 次，实体 {len(snap_2[0])}，关系 {len(snap_2[1])}")

        # ---- 第三次：再来一遍，确认稳定
        CALLS["n"] = 0
        graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
        calls_3 = CALLS["n"]
        snap_3 = snapshot(db)
        print(f"[第 3 次] 模型调用 {calls_3} 次，实体 {len(snap_3[0])}，关系 {len(snap_3[1])}")

        print()
        ok = True
        if calls_1 == 0:
            print("✗ 第一次就没调模型 —— 缓存表可能是空的")
            ok = False
        if calls_2 != 0 or calls_3 != 0:
            print(f"✗ 缓存未生效：第 2/3 次仍调了模型（{calls_2}/{calls_3} 次）")
            ok = False
        else:
            print("✓ 第 2、3 次零模型调用 —— 不重抽生效")
        if snap_1 != snap_2 or snap_2 != snap_3:
            print("✗ 三次建图结果不一致（这正是 B9-6 要消灭的问题）")
            for a, b in zip(snap_1[1], snap_2[1]):
                print("   ", a, "vs", b)
            ok = False
        else:
            print(f"✓ 三次结果完全一致（实体 {len(snap_1[0])} / 关系 {len(snap_1[1])}）")

        # ---- 版本变化 → 应重抽
        old_v = llm_extraction.EXTRACTOR_REVISION
        llm_extraction.EXTRACTOR_REVISION = old_v + "x"
        CALLS["n"] = 0
        graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
        calls_v = CALLS["n"]
        llm_extraction.EXTRACTOR_REVISION = old_v
        print(f"\n[版本变更] 模型调用 {calls_v} 次")
        if calls_v == 0:
            print("✗ 版本变了却没重抽 —— 缓存失效逻辑坏了")
            ok = False
        else:
            print("✓ 版本变化触发重抽")

        # ---- 来源标注
        src_ent = {e.source for e in db.scalars(select(GraphEntity)).all()}
        src_rel = {r.source for r in db.scalars(select(GraphRelation)).all()}
        print(f"\n来源标注：实体 {src_ent} / 关系 {src_rel}")
        if "llm" not in src_ent:
            print("✗ 实体没标 llm")
            ok = False

        print()
        print("✓ B9-6 验证通过" if ok else "✗ B9-6 有问题")
        return 0 if ok else 1
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
