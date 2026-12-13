"""分批重建知识图谱：只抽 N 篇，余下的留待下次（走抽取缓存，不会重复花钱）。

## 为什么不用 `POST /domain/graph/build`

那个接口 `documents=None` → `select(Document)` **全表 337 篇**，每篇一次 LLM 调用（实测 ~20s），
整个构建在**一个 SQLite 写事务**里。2026-12-12 实测跑起来的后果：

1. 一轮要 ~1.9 小时
2. 期间 SQLite 写锁被占住，**登录都返回 500**（登录要写 `last_login_at` 和审计日志）
3. 客户端 180s 超时就断了，但服务端还在跑，看起来像"卡死"

所以 M1 按计划表里的降级线走：**先抽 30 篇**，够演示、够让 `domain_extractions > 0`
（迁移测试断言它），余下的分批补。

## 为什么分批是安全的

`extraction_cache` 按 `(document_id, ontology_id, version)` 存整篇结果。
已抽过的再建图**一次模型都不调**，直接 replay 缓存。所以：
今天抽 30 篇，明天再抽 30 篇，加起来 60 篇的缓存都在，第三轮只花未抽过那些的钱。

## 用法

    cd backend
    D:/WEIA/venvs/scia-backend/Scripts/python.exe ../_工作区/_tool/_build_graph_batched.py --limit 30
    # --limit 0 表示全量（会很久，且期间后端不能写）
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

BACKEND = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
) / "backend"
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.services.domain import graph as graph_service  # noqa: E402
from app.services.domain import extraction_cache  # noqa: E402


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=30, help="本次最多处理多少篇（0=全量）")
    ap.add_argument("--subject", help="只处理某个学科")
    args = ap.parse_args(argv)

    db = SessionLocal()
    try:
        stmt = select(Document)
        if args.subject:
            stmt = stmt.where(Document.subject == args.subject)
        docs = list(db.scalars(stmt).all())

        # 排序的三条理由（2026-12-13 实测后定的）：
        #
        # 1. **有全文的排最后**。全文文献一篇 90–177 个 chunk，每个 chunk 一次 LLM 调用；
        #    只有摘要的一篇 1–3 个 chunk。100 篇里混进 3 篇全文，chunk 从 208 涨到 609
        #    （+193%），而图谱的**广度**没变 —— 演示要看的是"实体够不够多"，
        #    不是"某几篇抽得多细"。所以先抽摘要类，把覆盖篇数拉满。
        # 2. 没摘要的再靠后（模型只看得到标题，抽不出东西）。
        # 3. 「是否已抽过」不在这里判断：本体 id 由 build 内部按学科分流决定，
        #    这里猜不出来；重复抽由 extraction_cache 自己兜住（命中缓存不调模型）。
        ordered = sorted(
            docs,
            key=lambda d: (
                2 if (d.file_key or "") else (0 if (d.abstract or "").strip() else 1),
                d.subject or "",
                d.title or "",
            ),
        )
        picked = ordered if args.limit == 0 else ordered[: args.limit]

        with_abs = sum(1 for d in picked if (d.abstract or "").strip())
        print(f"库内 {len(docs)} 篇；本次处理 {len(picked)} 篇（其中有摘要 {with_abs} 篇）")

        started = time.perf_counter()
        result = graph_service.build_graph(db, documents=picked)
        elapsed = time.perf_counter() - started

        print(f"\n耗时 {elapsed:.0f}s")
        for k in ("documents_processed", "entity_total", "relation_total", "duration_ms"):
            print(f"  {k:22} {result.get(k)}")
        print(f"  sources              {result.get('sources')}")

        from sqlalchemy import func

        from app.services.domain.extraction_cache import DomainExtraction

        n_ext = db.scalar(select(func.count()).select_from(DomainExtraction)) or 0
        print(f"  domain_extractions   {n_ext}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
